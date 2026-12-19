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

import fitz
from PySide6.QtCore import QObject, Signal

from . import paths, pdfcore

_LOG = logging.getLogger(__name__)


@dataclass
class DocInfo:
    doc_id: int
    doc: fitz.Document
    path: str
    name: str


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
    # 撤销栈变化
    historyChanged = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._docs: dict[int, DocInfo] = {}
        self._pages: list[PageRef] = []
        self._next_doc_id = 1
        self._undo: list[tuple] = []
        self._redo: list[tuple] = []
        self._versions: dict[tuple[int, int], int] = {}
        self._sizes: dict[tuple[int, int], tuple[float, float]] = {}
        self._tmp_seq = 0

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
        """页面视觉尺寸（pt，已含文档自身 /Rotate）。"""
        key = (ref.doc_id, ref.page_no)
        cached = self._sizes.get(key)
        if cached:
            return cached
        doc = self.doc_of(ref)
        if doc is None:
            return (595.28, 841.89)
        try:
            size = pdfcore.page_size_pt(doc, ref.page_no)
        except pdfcore.PdfError:
            size = (595.28, 841.89)
        self._sizes[key] = size
        return size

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
        self.contentChanged.emit(doc_id, page_no)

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
        """打开一个 PDF 并登记，返回 (文档信息, 页引用列表)。不改变页面顺序。"""
        doc = pdfcore.open_document(path, password)
        doc_id = self._next_doc_id
        self._next_doc_id += 1
        info = DocInfo(doc_id=doc_id, doc=doc, path=os.path.abspath(path),
                       name=os.path.basename(path))
        self._docs[doc_id] = info
        refs = [PageRef(doc_id, i) for i in range(doc.page_count)]
        return info, refs

    def add_generated_document(self, doc: fitz.Document, name: str) -> list[PageRef]:
        """登记一个内存中生成的文档（拼版结果）。"""
        doc_id = self._next_doc_id
        self._next_doc_id += 1
        self._docs[doc_id] = DocInfo(doc_id=doc_id, doc=doc, path="", name=name)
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
        snap = self.snapshot_path("redact")
        try:
            pdfcore.snapshot_page(doc, ref.page_no, snap)
        except pdfcore.PdfError as exc:
            _LOG.warning("标密快照失败: %s", exc)
            snap = ""

        outcomes: list[pdfcore.RedactOutcome] = []
        for x, y, w, h in rects:
            outcomes.append(pdfcore.redact_region(doc, ref.page_no, fitz.Rect(x, y, x + w, y + h)))

        if snap:
            self._push_undo(("page", ref.doc_id, ref.page_no, snap, "标密"))
            self.historyChanged.emit()
        self.bump(ref.doc_id, ref.page_no)
        return outcomes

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
    def close_all(self) -> None:
        for info in self._docs.values():
            pdfcore.close_quietly(info.doc)
        self._docs.clear()
        self._pages.clear()
        self._sizes.clear()
        self._versions.clear()
        # 撤销栈里存的是已关闭文档的页引用/快照，留着会指向关掉的文档
        self._undo.clear()
        self._redo.clear()
        self.historyChanged.emit()

    def stats(self) -> str:
        return f"{len(self._docs)} 个文件 · {len(self._pages)} 页"