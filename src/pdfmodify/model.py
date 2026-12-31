"""页面模型：文档登记、页面顺序、撤销栈。

设计要点：
- 页面顺序**只存在模型里**，绝不调用 doc.delete_page() 去"删页"——
  否则源文档页号错位，页面会串。
- 每页有 uid，标密框、选中态、渲染缓存都以 uid 为键，排序/删页后依然稳定。
- 撤销分两类：页面列表快照（排序/删除/旋转/拼版），以及单页内容快照（标密涂黑）。
- 撤销的"根"是首次打开文档后的状态：第一次导入（空 → 有页）不入撤销栈，并清空历史，
  所以 Ctrl+Z 最多撤到刚打开时的样子，不可能把打开的文档整个撤没、回到空白（刚启动软件）状态。
  之后再拖入/追加的文件仍然算一步可撤销的导入。关闭文档（close_all）会清空撤销/重做。
"""

from __future__ import annotations

import logging
import os
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterable, Iterator

from ._lazy import lazy_module

fitz = lazy_module("fitz")  # V7：延迟导入，启动时不加载 PyMuPDF
from PySide6.QtCore import QObject, QThread, Signal

from . import paths, pdfcore
from .streamloader import PageInfoLoader

_LOG = logging.getLogger(__name__)

# V7.8：网络盘大 PDF 边读边加载
# 文件在网络共享上且不小于 8MB 时，打开后不立即逐页取全部尺寸：
# 先用第 1 页尺寸作等比例占位让首屏立刻出来，其余页面尺寸/表单检测放后台线程。
STREAM_MIN_BYTES = 8 * 1024 * 1024
DEFAULT_PAGE_PT = (595.28, 841.89)  # A4 兜底


@dataclass
class DocInfo:
    doc_id: int
    doc: fitz.Document
    path: str
    name: str
    kind: str = "pdf"       # "pdf" 普通 PDF；"image" 拖入图片生成的内存单/多页文档（V7.7）


class PageRef:
    """一页的引用：来源文档 + 页号 + 用户追加旋转。"""

    __slots__ = ("doc_id", "page_no", "rotate", "uid")

    def __init__(self, doc_id: int, page_no: int, rotate: int = 0, uid: str | None = None) -> None:
        self.doc_id = doc_id
        self.page_no = int(page_no)
        self.rotate = int(rotate) % 360
        self.uid = uid or uuid.uuid4().hex

    def clone(self) -> "PageRef":
        return PageRef(self.doc_id, self.page_no, self.rotate, self.uid)

    def __repr__(self) -> str:  # 调试用
        return f"PageRef(doc={self.doc_id}, p={self.page_no}, r={self.rotate})"


class Model(QObject):
    # 页面列表整体变化（导入/删除/排序/旋转/拼版）
    structureChanged = Signal()
    # 单页内容变化（涂黑/撤销涂黑），参数 doc_id, page_no
    contentChanged = Signal(int, int)
    # 一批页面内容同时变化（大量页面加水印、撤销/重做水印与表单等），参数 [(doc_id, page_no), ...]
    contentBatchChanged = Signal(object)
    # 撤销栈变化
    historyChanged = Signal()
    # V7.8：后台加载的页面尺寸到达且与占位尺寸不同，参数 [(doc_id, page_no), ...]
    pageSizesResolved = Signal(object)
    # V7.8：后台表单检测完成（是否有可填写控件），参数 doc_id, bool
    fillableChecked = Signal(int, bool)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._docs: dict[int, DocInfo] = {}
        self._pages: list[PageRef] = []
        self._next_doc_id = 1
        self._undo: list[tuple] = []
        self._redo: list[tuple] = []
        self._versions: dict[tuple[int, int], int] = {}
        self._sizes: dict[tuple[int, int], tuple[float, float]] = {}
        # 表单字段缓存：(doc_id, page_no, version) -> [FormField]；版本一变自然失效
        self._form_cache: dict[tuple[int, int, int], list[pdfcore.FormField]] = {}
        # 每份文档是否含可填写控件：doc_id -> bool（撤销还原会清掉重算）
        self._fillable_cache: dict[int, bool] = {}
        # 每份文档是否存在任何表单控件（含不可填写的）：doc_id -> bool，供 document_has_forms 快速判断
        self._has_forms_cache: dict[int, bool] = {}
        self._tmp_seq = 0
        # ---- V7.8 后台逐页加载状态 ----
        # 正在后台取尺寸的文档：doc_id -> 第 1 页尺寸（所有未返回页的等比例占位尺寸）
        self._pending_size_docs: dict[int, tuple[float, float]] = {}
        # 后台表单检测还没完成的文档
        self._fillable_pending: set[int] = set()
        self._loaders: dict[int, PageInfoLoader] = {}
        self._retired_loaders: list[PageInfoLoader] = []  # 没能立刻 join 的线程，留住引用防析构崩溃

    # ------------------------------------------------------------------ #
    # 基础访问
    # ------------------------------------------------------------------ #
    @property
    def pages(self) -> list[PageRef]:
        return self._pages

    @property
    def docs(self) -> dict[int, DocInfo]:
        return self._docs

    def __len__(self) -> int:
        return len(self._pages)

    def doc_of(self, ref: PageRef) -> fitz.Document | None:
        info = self._docs.get(ref.doc_id)
        return info.doc if info else None

    def info_of(self, ref: PageRef) -> DocInfo | None:
        return self._docs.get(ref.doc_id)

    def page_size(self, ref: PageRef) -> tuple[float, float]:
        """页面视觉尺寸（pt，已含文档自身 /Rotate）。

        V7.8：网络大文件在后台加载未完成时，未取到的页先返回第 1 页尺寸作占位
        （不写入缓存，后台真实尺寸到达后立即覆盖并通知画布重排）。
        """
        key = (ref.doc_id, ref.page_no)
        cached = self._sizes.get(key)
        if cached:
            return cached
        estimate = self._pending_size_docs.get(ref.doc_id)
        if estimate is not None and self._versions.get(key, 0) == 0:
            return estimate
        doc = self.doc_of(ref)
        if doc is None:
            return DEFAULT_PAGE_PT
        try:
            size = pdfcore.page_size_pt(doc, ref.page_no)
        except pdfcore.PdfError:
            size = DEFAULT_PAGE_PT
        self._sizes[key] = size
        return size

    def ensure_page_size(self, ref: PageRef) -> tuple[float, float]:
        """立即取某页的精确尺寸（需要精确几何的功能调用，比如水印预览）。"""
        key = (ref.doc_id, ref.page_no)
        cached = self._sizes.get(key)
        if cached is not None:
            return cached
        estimate = self._pending_size_docs.get(ref.doc_id)
        info = self._docs.get(ref.doc_id)
        if info is None:
            return DEFAULT_PAGE_PT
        try:
            size = pdfcore.page_size_pt(info.doc, ref.page_no)
        except pdfcore.PdfError:
            size = estimate or DEFAULT_PAGE_PT
        self._sizes[key] = size
        if (estimate is not None and (abs(size[0] - estimate[0]) > 0.01
                                      or abs(size[1] - estimate[1]) > 0.01)):
            self.pageSizesResolved.emit([(ref.doc_id, ref.page_no)])
        return size

    def ensure_all_sizes(self) -> None:
        """把后台还没取完的页面尺寸同步补齐（打印预览/拆页等需要精确几何前调用）。

        后台线程本身不停：它还会继续完成表单检测，只是它的尺寸结果会被忽略。
        """
        for doc_id in list(self._pending_size_docs):
            estimate = self._pending_size_docs.pop(doc_id)
            info = self._docs.get(doc_id)
            if info is None:
                continue
            changed: list[tuple[int, int]] = []
            try:
                n = info.doc.page_count
            except Exception:  # noqa: BLE001
                continue
            for pno in range(n):
                key = (doc_id, pno)
                if key in self._sizes:
                    continue
                try:
                    size = pdfcore.page_size_pt(info.doc, pno)
                except pdfcore.PdfError:
                    size = estimate
                self._sizes[key] = size
                if abs(size[0] - estimate[0]) > 0.01 or abs(size[1] - estimate[1]) > 0.01:
                    changed.append((doc_id, pno))
            if changed:
                self.pageSizesResolved.emit(changed)

    def has_pending_sizes(self) -> bool:
        """是否还有后台页面尺寸正在加载。"""
        return bool(self._pending_size_docs)

    def display_size(self, ref: PageRef) -> tuple[float, float]:
        """把用户旋转算进去后的显示尺寸（宽, 高，pt）。"""
        w, h = self.page_size(ref)
        if ref.rotate % 180 == 90:
            return h, w
        return w, h

    def version(self, doc_id: int, page_no: int) -> int:
        return self._versions.get((doc_id, page_no), 0)

    def ref_version(self, ref: PageRef) -> int:
        return self.version(ref.doc_id, ref.page_no)

    def bump(self, doc_id: int, page_no: int) -> None:
        key = (doc_id, page_no)
        # 同一源页可能被多个 PageRef 引用，全部要失效
        self._versions[key] = self._versions.get(key, 0) + 1
        self._sizes.pop(key, None)
        for cache_key in [k for k in self._form_cache if k[0] == doc_id and k[1] == page_no]:
            self._form_cache.pop(cache_key, None)
        self.contentChanged.emit(doc_id, page_no)

    def _bump_batch(self, pages: Iterable[tuple[int, int]]) -> None:
        """批量失效页面版本并只发一次批量信号（大量页面加水印/撤销时避免逐页刷界面）。"""
        changes: list[tuple[int, int]] = []
        seen: set[tuple[int, int]] = set()
        for doc_id, page_no in pages:
            key = (int(doc_id), int(page_no))
            if key in seen:
                continue
            seen.add(key)
            self._versions[key] = self._versions.get(key, 0) + 1
            self._sizes.pop(key, None)
            changes.append(key)
        if changes:
            self.contentBatchChanged.emit(changes)

    def find(self, uid: str) -> PageRef | None:
        for ref in self._pages:
            if ref.uid == uid:
                return ref
        return None

    def index_of(self, uid: str) -> int:
        for i, ref in enumerate(self._pages):
            if ref.uid == uid:
                return i
        return -1

    # ------------------------------------------------------------------ #
    # 打开文档
    # ------------------------------------------------------------------ #
    def open_document(self, path: str, password: str | None = None) -> tuple[DocInfo, list[PageRef]]:
        """打开一个 PDF 并登记，返回 (文档信息, 页引用列表)。不改变页面顺序。

        V7.8：网络共享盘上 ≥8MB 的 PDF 走“边读边加载”——立即返回，
        页面尺寸先用第 1 页做等比例占位，其余在后台线程逐页取回后增量更新。
        """
        doc = pdfcore.open_document(path, password)
        doc_id = self._next_doc_id
        self._next_doc_id += 1
        info = DocInfo(doc_id=doc_id, doc=doc, path=os.path.abspath(path),
                       name=os.path.basename(path))
        self._docs[doc_id] = info
        refs = [PageRef(doc_id, i) for i in range(doc.page_count)]
        if self._should_stream(path, len(refs)):
            self._start_background_scan(doc_id, path, password)
        return info, refs

    @staticmethod
    def _should_stream(path: str, page_count: int) -> bool:
        """是否启用后台逐页加载：网络路径 + 文件 ≥ 8MB + 多页。"""
        if page_count < 2:
            return False
        try:
            if os.path.getsize(path) < STREAM_MIN_BYTES:
                return False
        except OSError:
            return False
        return pdfcore.is_network_path(path)

    def _start_background_scan(self, doc_id: int, path: str, password: str | None) -> None:
        info = self._docs[doc_id]
        try:
            estimate = pdfcore.page_size_pt(info.doc, 0)
        except pdfcore.PdfError:
            estimate = DEFAULT_PAGE_PT
        self._sizes[(doc_id, 0)] = estimate
        self._pending_size_docs[doc_id] = estimate
        self._fillable_pending.add(doc_id)
        loader = PageInfoLoader(doc_id, path, password, start_page=1, parent=self)
        loader.batchReady.connect(self._on_loader_batch)
        loader.formScanDone.connect(self._on_loader_form_done)
        loader.formsChecked.connect(self._on_loader_forms_checked)
        loader.scanFinished.connect(self._on_loader_finished)
        self._loaders[doc_id] = loader
        # 低优先级：后台扫页面信息不能和首屏渲染/滚动抢 CPU
        loader.start(QThread.Priority.LowPriority)

    # ---- 后台加载线程回主线程后的处理 ----
    def _on_loader_batch(self, doc_id: int, batch: object) -> None:
        estimate = self._pending_size_docs.get(doc_id)
        if estimate is None or doc_id not in self._docs:
            return
        changed: list[tuple[int, int]] = []
        for pno, w, h in batch:  # type: ignore[misc]
            key = (doc_id, int(pno))
            if self._versions.get(key, 0) != 0:
                continue  # 打开后被编辑过的页，尺寸以编辑后的文档为准（page_size 会同步取）
            w = float(w)
            h = float(h)
            old = self._sizes.get(key, estimate)
            self._sizes[key] = (w, h)
            if abs(old[0] - w) > 0.01 or abs(old[1] - h) > 0.01:
                changed.append(key)
        if changed:
            self.pageSizesResolved.emit(changed)

    def _on_loader_form_done(self, doc_id: int, has_fillable: bool) -> None:
        self._fillable_pending.discard(doc_id)
        if doc_id not in self._docs:
            return
        self._fillable_cache[doc_id] = bool(has_fillable)
        self.fillableChecked.emit(doc_id, bool(has_fillable))

    def _on_loader_forms_checked(self, doc_id: int, has_any_form: bool) -> None:
        if doc_id not in self._docs:
            return
        self._has_forms_cache[doc_id] = bool(has_any_form)

    def _on_loader_finished(self, doc_id: int) -> None:
        self._pending_size_docs.pop(doc_id, None)
        loader = self._loaders.pop(doc_id, None)
        if loader is not None:
            loader.wait(200)   # 线程已走到 finally，这里只是回收对象

    def open_image(self, path: str) -> tuple[DocInfo, list[PageRef]]:
        """把拖入的图片转成内存 PDF 页面并登记（kind="image"）。"""
        doc = pdfcore.open_image_document(path)
        doc_id = self._next_doc_id
        self._next_doc_id += 1
        info = DocInfo(doc_id=doc_id, doc=doc, path=os.path.abspath(path),
                       name=os.path.basename(path), kind="image")
        self._docs[doc_id] = info
        refs = [PageRef(doc_id, i) for i in range(doc.page_count)]
        return info, refs

    def add_generated_document(self, doc: fitz.Document, name: str) -> list[PageRef]:
        """登记一个内存中生成的文档（拼版结果）。"""
        doc_id = self._next_doc_id
        self._next_doc_id += 1
        self._docs[doc_id] = DocInfo(doc_id=doc_id, doc=doc, path="", name=name, kind="pdf")
        return [PageRef(doc_id, i) for i in range(doc.page_count)]

    # ------------------------------------------------------------------ #
    # 编辑（全部走上下文管理器，自动压撤销栈）
    # ------------------------------------------------------------------ #
    @contextmanager
    def edit(self, label: str, *, record: bool = True) -> Iterator[None]:
        """包住一次改动：有变化就记一步撤销。

        record=False 用于"首次打开文档"：改动照样生效并通知界面，但不入撤销栈，
        同时清空撤销/重做——让刚打开的文档成为新的撤销根（不能再撤回到空白状态）。
        """
        before = self._snapshot()
        try:
            yield
        finally:
            if self._snapshot() != before:
                if record:
                    self._push_undo(("pages", before, label))
                else:
                    self._undo.clear()
                    self._redo.clear()
                self.structureChanged.emit()
                self.historyChanged.emit()

    def _snapshot(self) -> list[tuple]:
        return [(p.doc_id, p.page_no, p.rotate, p.uid) for p in self._pages]

    def _restore(self, snap: list[tuple]) -> None:
        self._pages = [PageRef(d, n, r, u) for (d, n, r, u) in snap]

    def _push_undo(self, entry: tuple) -> None:
        self._undo.append(entry)
        if len(self._undo) > 80:
            self._undo.pop(0)
        self._redo.clear()

    # ---- 列表操作 ----
    def insert_refs(self, refs: Iterable[PageRef], index: int | None = None) -> None:
        refs = list(refs)
        if index is None or index < 0 or index > len(self._pages):
            index = len(self._pages)
        self._pages[index:index] = refs

    def remove_refs(self, uids: Iterable[str]) -> int:
        drop = set(uids)
        before = len(self._pages)
        self._pages = [p for p in self._pages if p.uid not in drop]
        return before - len(self._pages)

    def move_refs(self, uids: Iterable[str], target_index: int) -> None:
        """把 uids 的页整体移动到 target_index（相对"移除这些页之后"的列表）。"""
        moving = [p for p in self._pages if p.uid in set(uids)]
        if not moving:
            return
        rest = [p for p in self._pages if p.uid not in set(uids)]
        target = max(0, min(int(target_index), len(rest)))
        self._pages = rest[:target] + moving + rest[target:]

    def rotate_refs(self, uids: Iterable[str], delta: int) -> None:
        uids = set(uids)
        for ref in self._pages:
            if ref.uid in uids:
                ref.rotate = (ref.rotate + int(delta)) % 360

    def replace_refs(self, uids: Iterable[str], new_refs: Iterable[PageRef]) -> None:
        """把 uids 的页替换为 new_refs（拼版用），插入位置 = 被替换页的第一处。"""
        uids = set(uids)
        new_refs = list(new_refs)
        if not uids:
            self._pages.extend(new_refs)
            return
        index = None
        result: list[PageRef] = []
        for ref in self._pages:
            if ref.uid in uids:
                if index is None:
                    index = len(result)
                continue
            result.append(ref)
        at = index if index is not None else len(result)
        self._pages = result[:at] + new_refs + result[at:]

    # ------------------------------------------------------------------ #
    # 单页内容编辑（标密）
    # ------------------------------------------------------------------ #
    def snapshot_path(self, tag: str = "snap") -> str:
        self._tmp_seq += 1
        return os.path.join(paths.cache_dir(), f"{tag}_{os.getpid()}_{self._tmp_seq}.pdf")

    def apply_redactions(self, ref: PageRef, rects: list[tuple[float, float, float, float]]
                         ) -> list[pdfcore.RedactOutcome]:
        """对一页施加若干视觉矩形（pt）。返回每块的结果。"""
        doc = self.doc_of(ref)
        if doc is None:
            return []
        # 带表单控件的文档：单页快照 insert_pdf 复制不了控件，撤销会把表单弄丢，
        # 所以改用整份文档快照（体积大一点，但控件/已填内容原样保留）。
        has_forms = self._document_has_forms(ref.doc_id, doc)
        snap = self.snapshot_path("redact")
        try:
            if has_forms:
                pdfcore.snapshot_document(doc, snap)
            else:
                pdfcore.snapshot_page(doc, ref.page_no, snap)
        except pdfcore.PdfError as exc:
            _LOG.warning("标密快照失败: %s", exc)
            snap = ""

        outcomes: list[pdfcore.RedactOutcome] = []
        for x, y, w, h in rects:
            outcomes.append(pdfcore.redact_region(doc, ref.page_no, fitz.Rect(x, y, x + w, y + h)))

        if snap:
            if has_forms:
                self._push_undo(("docform", [(ref.doc_id, (ref.page_no,), snap)], "标密"))
            else:
                self._push_undo(("page", ref.doc_id, ref.page_no, snap, "标密"))
            self.historyChanged.emit()
        self.bump(ref.doc_id, ref.page_no)
        return outcomes

    def apply_annotations(self, ref: PageRef, annotations: list[dict]) -> int:
        """把标注叠加到一页最上方（不改原内容），可撤销。返回应用条数。"""
        doc = self.doc_of(ref)
        if doc is None or not annotations:
            return 0
        has_forms = self._document_has_forms(ref.doc_id, doc)
        snap = self.snapshot_path("annot")
        try:
            if has_forms:
                pdfcore.snapshot_document(doc, snap)
            else:
                pdfcore.snapshot_page(doc, ref.page_no, snap)
        except pdfcore.PdfError as exc:
            _LOG.warning("标注快照失败: %s", exc)
            snap = ""
        count = pdfcore.apply_page_annotations(doc, ref.page_no, annotations)
        if count <= 0:
            return 0
        if snap:
            if has_forms:
                self._push_undo(("docform", [(ref.doc_id, (ref.page_no,), snap)], "标注"))
            else:
                self._push_undo(("page", ref.doc_id, ref.page_no, snap, "标注"))
            self.historyChanged.emit()
        self.bump(ref.doc_id, ref.page_no)
        return count

    def apply_signatures(self, ref: PageRef, signatures: list[dict]) -> int:
        """把待应用的签名图片叠加到一页最上方（保留透明通道），可撤销。返回应用条数。"""
        doc = self.doc_of(ref)
        if doc is None or not signatures:
            return 0
        has_forms = self._document_has_forms(ref.doc_id, doc)
        snap = self.snapshot_path("sign")
        try:
            if has_forms:
                pdfcore.snapshot_document(doc, snap)
            else:
                pdfcore.snapshot_page(doc, ref.page_no, snap)
        except pdfcore.PdfError as exc:
            _LOG.warning("签名快照失败: %s", exc)
            snap = ""
        count = pdfcore.apply_page_annotations(doc, ref.page_no, signatures)
        if count <= 0:
            return 0
        if snap:
            if has_forms:
                self._push_undo(("docform", [(ref.doc_id, (ref.page_no,), snap)], "签名"))
            else:
                self._push_undo(("page", ref.doc_id, ref.page_no, snap, "签名"))
            self.historyChanged.emit()
        self.bump(ref.doc_id, ref.page_no)
        return count

    def edit_text_block(self, ref: PageRef, block_index: int, new_text: str,
                        expected_text: str | None = None) -> tuple[bool, str]:
        """把一页的某个文本块替换为 new_text（原位写回原文本块的位置），可整步撤销。

        返回 (是否改动, 给用户看的说明)；失败时文档回滚到编辑前状态，不留半改状态。
        """
        doc = self.doc_of(ref)
        if doc is None:
            return False, "文档已关闭"
        has_forms = self._document_has_forms(ref.doc_id, doc)
        snap = self.snapshot_path("text")
        try:
            if has_forms:
                pdfcore.snapshot_document(doc, snap)
            else:
                pdfcore.snapshot_page(doc, ref.page_no, snap)
        except pdfcore.PdfError as exc:
            _LOG.warning("文本编辑快照失败: %s", exc)
            snap = ""
        try:
            changed, message = pdfcore.replace_text_block(
                doc, ref.page_no, block_index, new_text, expected_text=expected_text)
        except Exception as exc:  # noqa: BLE001
            if snap:
                try:
                    if has_forms:
                        restored = pdfcore.open_document(snap)
                        info = self._docs.get(ref.doc_id)
                        if info is not None:
                            old_doc = info.doc
                            info.doc = restored
                            pdfcore.close_quietly(old_doc)
                        self._drop_form_cache(ref.doc_id)
                    else:
                        pdfcore.restore_page(doc, ref.page_no, snap)
                    self.bump(ref.doc_id, ref.page_no)
                except Exception as restore_exc:  # noqa: BLE001
                    _LOG.warning("文本编辑失败后回滚失败 doc=%s page=%s: %s",
                                 ref.doc_id, ref.page_no, restore_exc)
                try:
                    os.remove(snap)
                except OSError:
                    pass
            return False, str(exc) or "编辑文本块失败"
        if not changed:
            if snap:
                try:
                    os.remove(snap)
                except OSError:
                    pass
            return False, message
        if snap:
            if has_forms:
                self._push_undo(("docform", [(ref.doc_id, (ref.page_no,), snap)], "编辑文字"))
            else:
                self._push_undo(("page", ref.doc_id, ref.page_no, snap, "编辑文字"))
            self.historyChanged.emit()
        self.bump(ref.doc_id, ref.page_no)
        return True, message

    def apply_watermarks(self, refs: Iterable[PageRef], spec: dict) -> tuple[int, int]:
        """把文字水印叠加到指定页最上方（不改原内容），同步一次性完成，整步可撤销。

        同一源文档只做一次整份快照，多页/多文档一次应用记一步撤销；任一份快照失败或
        任一页写水印失败时恢复原文档并清理快照，不留下半应用状态；返回 (成功页数, 水印块数)。
        """
        grouped: dict[int, list[int]] = {}
        for ref in refs:
            grouped.setdefault(ref.doc_id, [])
            try:
                pno = int(ref.page_no)
            except (TypeError, ValueError):
                continue
            if pno not in grouped[ref.doc_id]:
                grouped[ref.doc_id].append(pno)
        if not grouped:
            return 0, 0

        entries: list[tuple[int, tuple[int, ...], str]] = []
        made: list[str] = []
        try:
            for doc_id, page_nos in grouped.items():
                info = self._docs.get(doc_id)
                if info is None:
                    continue
                ordered = tuple(sorted(p for p in page_nos if 0 <= p < info.doc.page_count))
                if not ordered:
                    continue
                snap = self.snapshot_path("watermark")
                pdfcore.snapshot_document(info.doc, snap)
                made.append(snap)
                entries.append((doc_id, ordered, snap))
        except Exception as exc:
            for path in made:
                try:
                    os.remove(path)
                except OSError:
                    pass
            if isinstance(exc, pdfcore.PdfError):
                raise
            raise pdfcore.PdfError(f"水印快照失败：{exc}") from exc
        if not entries:
            return 0, 0

        branches: list[tuple[int, tuple[int, ...], str]] = []
        touched: list[tuple[int, int]] = []
        total_pages = 0
        total_tiles = 0
        try:
            for doc_id, ordered, snap in entries:
                info = self._docs.get(doc_id)
                if info is None:
                    try:
                        os.remove(snap)
                    except OSError:
                        pass
                    continue
                applied_pages, tiles = pdfcore.apply_watermark_pages(info.doc, list(ordered), spec)
                if applied_pages <= 0:
                    try:
                        os.remove(snap)
                    except OSError:
                        pass
                    continue
                total_pages += applied_pages
                total_tiles += tiles
                branches.append((doc_id, ordered, snap))
                touched.extend((doc_id, pno) for pno in ordered)
        except Exception:
            # 失败回滚：把本次改动过的文档换回快照，并清理所有工作快照
            restore_changes: list[tuple[int, int]] = []
            for doc_id, ordered, snap in entries:
                info = self._docs.get(doc_id)
                if info is not None and os.path.isfile(snap):
                    try:
                        restored = pdfcore.open_document(snap)
                        old_doc = info.doc
                        info.doc = restored
                        pdfcore.close_quietly(old_doc)
                        self._drop_form_cache(doc_id)
                        restore_changes.extend((doc_id, pno) for pno in ordered)
                    except Exception as restore_exc:  # noqa: BLE001
                        _LOG.warning("水印失败后恢复文档失败 doc=%s: %s", doc_id, restore_exc)
                try:
                    os.remove(snap)
                except OSError:
                    pass
            if restore_changes:
                self._bump_batch(restore_changes)
            raise

        if branches:
            self._push_undo(("docform", branches, "水印"))
            self.historyChanged.emit()
        for doc_id, _ordered, _snap in branches:
            self._drop_form_cache(doc_id)
        if touched:
            self._bump_batch(touched)
        return total_pages, total_tiles

    def crop_page(self, ref: PageRef, visual_rect: tuple[float, float, float, float]) -> bool:
        """按页面视觉坐标 (x0, y0, x1, y1) 裁剪一页（设置 CropBox），可撤销。"""
        doc = self.doc_of(ref)
        if doc is None:
            return False
        has_forms = self._document_has_forms(ref.doc_id, doc)
        snap = self.snapshot_path("crop")
        try:
            if has_forms:
                pdfcore.snapshot_document(doc, snap)
            else:
                pdfcore.snapshot_page(doc, ref.page_no, snap)
        except pdfcore.PdfError as exc:
            _LOG.warning("裁剪快照失败: %s", exc)
            snap = ""
        if not pdfcore.crop_page(doc, ref.page_no, fitz.Rect(*visual_rect)):
            return False
        if snap:
            if has_forms:
                self._push_undo(("docform", [(ref.doc_id, (ref.page_no,), snap)], "裁剪"))
            else:
                self._push_undo(("page", ref.doc_id, ref.page_no, snap, "裁剪"))
            self.historyChanged.emit()
        self.bump(ref.doc_id, ref.page_no)
        return True

    # ------------------------------------------------------------------ #
    # 表单填写（V5）
    # ------------------------------------------------------------------ #
    def form_fields(self, ref: PageRef) -> list[pdfcore.FormField]:
        """一页上的表单控件列表（带缓存，随页版本失效）。"""
        doc = self.doc_of(ref)
        if doc is None:
            return []
        key = (ref.doc_id, ref.page_no, self.version(ref.doc_id, ref.page_no))
        cached = self._form_cache.get(key)
        if cached is not None:
            return cached
        try:
            fields = pdfcore.page_form_fields(doc, ref.page_no)
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("读取表单失败 doc=%s page=%s: %s", ref.doc_id, ref.page_no, exc)
            fields = []
        if len(self._form_cache) > 256:
            self._form_cache.clear()
        self._form_cache[key] = fields
        return fields

    def _drop_form_cache(self, doc_id: int) -> None:
        for cache_key in [k for k in self._form_cache if k[0] == doc_id]:
            self._form_cache.pop(cache_key, None)
        self._fillable_cache.pop(doc_id, None)
        self._has_forms_cache.pop(doc_id, None)

    def _document_has_forms(self, doc_id: int, doc: fitz.Document) -> bool:
        """文档里有没有表单控件；流式打开的文档复用后台扫描结果，避免同步全页扫描卡界面。"""
        cached = self._has_forms_cache.get(doc_id)
        if cached is not None:
            return cached
        result = pdfcore.document_has_forms(doc)
        self._has_forms_cache[doc_id] = result
        return result

    def has_fillable_fields(self) -> bool:
        """当前打开的文档里有没有可填写的表单字段（文本域 / 复选框）。"""
        for doc_id in list(self._docs):
            cached = self._fillable_cache.get(doc_id)
            if cached is None:
                if doc_id in self._fillable_pending:
                    # V7.8：这个文档正在后台扫描表单控件，先按“没有”处理，
                    # 扫描完成会发 fillableChecked 信号让界面刷新一次按钮状态。
                    continue
                info = self._docs.get(doc_id)
                cached = False
                if info is not None:
                    for pno in range(info.doc.page_count):
                        try:
                            if any(f.editable for f in pdfcore.page_form_fields(info.doc, pno)):
                                cached = True
                                break
                        except Exception:  # noqa: BLE001
                            continue
                self._fillable_cache[doc_id] = cached
            if cached:
                return True
        return False

    def apply_form(self, edits: list[tuple[PageRef, dict[int, object]]]) -> pdfcore.FormApplyResult:
        """把界面里填好的值写入文档。

        edits: [(页引用, {控件 xref: 新值})]，一次调用（可跨多页/多文档）算一步撤销。
        撤销用整份文档快照（("docform", ...)），因为单页快照保不住表单控件。
        """
        result = pdfcore.FormApplyResult()
        if not edits:
            return result
        grouped: dict[int, list] = {}
        for ref, values in edits:
            doc = self.doc_of(ref)
            if doc is None or not values:
                continue
            if ref.doc_id not in grouped:
                grouped[ref.doc_id] = [doc, {}, set()]
            grouped[ref.doc_id][1].update(values)
            grouped[ref.doc_id][2].add(ref.page_no)
        if not grouped:
            return result

        branches: list[tuple[int, tuple[int, ...], str]] = []
        touched: list[tuple[int, list[int]]] = []
        for doc_id, (doc, updates, pages) in grouped.items():
            snap = self.snapshot_path("form")
            try:
                pdfcore.snapshot_document(doc, snap)
            except pdfcore.PdfError as exc:
                _LOG.warning("表单快照失败: %s", exc)
                snap = ""
            one = pdfcore.apply_form_values(doc, updates)
            result.ok += one.ok
            result.changed += one.changed
            result.errors.extend(one.errors)
            if not one.changed:
                continue
            pages.update(one.pages)
            ordered = tuple(sorted(pages))
            if snap:
                branches.append((doc_id, ordered, snap))
            touched.append((doc_id, list(ordered)))
        if branches:
            self._push_undo(("docform", branches, "填写表单"))
            self.historyChanged.emit()
        for doc_id, pages in touched:
            self._drop_form_cache(doc_id)
            for pno in pages:
                self.bump(doc_id, pno)
        return result

    def export_items(self, refs: Iterable[PageRef] | None = None) -> list[pdfcore.ExportItem]:
        refs = list(refs if refs is not None else self._pages)
        items = []
        for ref in refs:
            doc = self.doc_of(ref)
            if doc is not None:
                items.append(pdfcore.ExportItem(doc, ref.page_no, ref.rotate))
        return items

    # ------------------------------------------------------------------ #
    # 撤销 / 重做
    # ------------------------------------------------------------------ #
    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> str:
        if not self._undo:
            return ""
        entry = self._undo.pop()
        label = self._undo_entry(entry, to_redo=True)
        self.historyChanged.emit()
        return label

    def redo(self) -> str:
        if not self._redo:
            return ""
        entry = self._redo.pop()
        label = self._undo_entry(entry, to_redo=False)
        self.historyChanged.emit()
        return label

    def _undo_entry(self, entry: tuple, *, to_redo: bool) -> str:
        if entry[0] == "pages":
            label = entry[2]
            current = self._snapshot()
            self._restore(entry[1])
            target = self._redo if to_redo else self._undo
            target.append(("pages", current, label))
            self.structureChanged.emit()
            return label

        if entry[0] == "docform":
            # 整份文档快照（填写表单 / 带表单文档的涂黑）：换回旧文档对象，同时把当前状态存成反向快照
            _, branches, label = entry
            current: list[tuple[int, tuple[int, ...], str]] = []
            restored_pages: list[tuple[int, int]] = []
            for doc_id, page_nos, snap_path in branches:
                info = self._docs.get(doc_id)
                if info is None:
                    continue
                cur_snap = self.snapshot_path("undo")
                try:
                    pdfcore.snapshot_document(info.doc, cur_snap)
                    new_doc = pdfcore.open_document(snap_path)
                except pdfcore.PdfError as exc:
                    _LOG.warning("撤销/重做表单失败: %s", exc)
                    continue
                old_doc = info.doc
                info.doc = new_doc
                pdfcore.close_quietly(old_doc)
                current.append((doc_id, tuple(page_nos), cur_snap))
                self._drop_form_cache(doc_id)
                for pno in page_nos:
                    restored_pages.append((doc_id, int(pno)))
            target = self._redo if to_redo else self._undo
            if current:
                target.append(("docform", current, label))
            if restored_pages:
                self._bump_batch(restored_pages)
            return label

        _, doc_id, page_no, snap_path, label = entry
        info = self._docs.get(doc_id)
        if info is None:
            return label
        current_snap = self.snapshot_path("undo")
        try:
            pdfcore.snapshot_page(info.doc, page_no, current_snap)
            pdfcore.restore_page(info.doc, page_no, snap_path)
        except pdfcore.PdfError as exc:
            _LOG.warning("撤销/重做标密失败: %s", exc)
            return label
        target = self._redo if to_redo else self._undo
        target.append(("page", doc_id, page_no, current_snap, label))
        self.bump(doc_id, page_no)
        return label

    # ------------------------------------------------------------------ #
    def _cancel_loaders(self) -> None:
        """停掉所有后台加载线程（关闭文档/退出前调用）。"""
        loaders = list(self._loaders.values())
        self._loaders.clear()
        for loader in loaders:
            loader.stop()
        for loader in loaders:
            if loader is QThread.currentThread():
                continue
            if not loader.wait(3000):
                # 网络盘偶尔一次读卡住：保留引用防 QThread 运行中被析构，让它自己结束
                self._retired_loaders.append(loader)

    def close_all(self) -> None:
        self._cancel_loaders()
        for info in self._docs.values():
            pdfcore.close_quietly(info.doc)
        self._docs.clear()
        self._pages.clear()
        self._sizes.clear()
        self._versions.clear()
        self._form_cache.clear()
        self._fillable_cache.clear()
        self._has_forms_cache.clear()
        self._pending_size_docs.clear()
        self._fillable_pending.clear()
        # 撤销栈里存的是已关闭文档的页引用/快照，留着会指向关掉的文档
        self._undo.clear()
        self._redo.clear()
        self.historyChanged.emit()

    def stats(self) -> str:
        return f"{len(self._docs)} 个文件 · {len(self._pages)} 页"
