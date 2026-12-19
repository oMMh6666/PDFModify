"""全文搜索（Ctrl+F）的纯逻辑层：文本检测缓存、逐页匹配、显示坐标换算。

坐标约定（和 pageitem / canvas 一致）：
- pdfcore.search_page() 返回**页面视觉坐标**（page.rect 空间，含文档自身 /Rotate，不含用户旋转）；
- 画布上的 PageItem 本地坐标是**显示坐标**（视觉坐标再叠上用户追加的 ref.rotate）；
- 这里负责把视觉坐标矩形换算成显示坐标矩形，画布拿到后直接画在高亮层上。

缓存键都带页面版本号（model.version）：涂黑/撤销会 bump 版本，旧缓存自动失效。
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QRectF

from . import pdfcore
from .model import Model


@dataclass(frozen=True)
class SearchHit:
    """一处命中：哪一页（uid）+ 在这页显示坐标里的矩形（pt）。"""

    uid: str
    page_index: int      # 在 model.pages 里的序号（0 起）
    rect: QRectF         # 页面图元本地坐标（显示坐标，含用户旋转）


def visual_rect_to_display(x0: float, y0: float, x1: float, y1: float,
                           page_w: float, page_h: float, rotate: int) -> QRectF:
    """页面视觉坐标矩形 → 显示坐标矩形（叠加用户追加旋转 rotate）。

    正向映射（视觉 → 显示，顺时针转）：
      90° : (u, v) = (page_h - y, x)
      180°: (u, v) = (page_w - x, page_h - y)
      270°: (u, v) = (y, page_w - x)
    与 canvas._display_to_visual 的逆变换互为逆运算。
    """
    rot = int(rotate) % 360
    if rot == 90:
        u0, v0, u1, v1 = page_h - y1, x0, page_h - y0, x1
    elif rot == 180:
        u0, v0, u1, v1 = page_w - x1, page_h - y1, page_w - x0, page_h - y0
    elif rot == 270:
        u0, v0, u1, v1 = y0, page_w - x1, y1, page_w - x0
    else:
        u0, v0, u1, v1 = x0, y0, x1, y1
    return QRectF(u0, v0, max(0.0, u1 - u0), max(0.0, v1 - v0))


class SearchEngine:
    """在当前打开的页面集合里找文字。纯计算、不碰界面，方便单测。"""

    def __init__(self, model: Model) -> None:
        self.model = model
        # (doc_id, page_no, version) -> 有没有文字
        self._text_flags: dict[tuple[int, int, int], bool] = {}
        # (doc_id, page_no, version, query_casefold) -> 视觉坐标矩形列表
        self._hits: dict[tuple[int, int, int, str], list[tuple[float, float, float, float]]] = {}

    # ------------------------------------------------------------------ #
    def clear(self) -> None:
        self._text_flags.clear()
        self._hits.clear()

    def _prune(self) -> None:
        """丢掉已关闭文档/已被编辑覆盖的旧版本缓存，避免越攒越多。"""
        docs = self.model.docs
        pages = self.model.pages
        live = {(r.doc_id, r.page_no): self.model.ref_version(r) for r in pages}
        self._text_flags = {k: v for k, v in self._text_flags.items()
                            if k[0] in docs and live.get((k[0], k[1])) == k[2]}
        self._hits = {k: v for k, v in self._hits.items()
                      if k[0] in docs and live.get((k[0], k[1])) == k[2]}

    # ------------------------------------------------------------------ #
    def page_text_flag(self, ref) -> bool:
        key = (ref.doc_id, ref.page_no, self.model.ref_version(ref))
        flag = self._text_flags.get(key)
        if flag is None:
            doc = self.model.doc_of(ref)
            flag = pdfcore.page_has_text(doc, ref.page_no) if doc is not None else False
            self._text_flags[key] = flag
        return flag

    def has_any_text(self) -> bool:
        """当前加载的所有页面里，是否至少有 textual 的一页（有一页就算支持搜索）。"""
        self._prune()
        for ref in self.model.pages:
            if self.page_text_flag(ref):
                return True
        return False

    def page_counts(self) -> tuple[int, int]:
        """(有文字的页数, 总页数)——状态栏/提示用。"""
        self._prune()
        total = len(self.model.pages)
        with_text = sum(1 for ref in self.model.pages if self.page_text_flag(ref))
        return with_text, total

    # ------------------------------------------------------------------ #
    def search(self, query: str) -> list[SearchHit]:
        """按页面顺序返回全部命中。query 去掉首尾空白后为空 → 返回空列表。"""
        self._prune()
        text = (query or "").strip()
        if not text:
            return []
        folded = text.casefold()
        hits: list[SearchHit] = []
        for index, ref in enumerate(self.model.pages):
            version = self.model.ref_version(ref)
            key = (ref.doc_id, ref.page_no, version, folded)
            rects = self._hits.get(key)
            if rects is None:
                doc = self.model.doc_of(ref)
                rects = pdfcore.search_page(doc, ref.page_no, text) if doc is not None else []
                self._hits[key] = rects
            if not rects:
                continue
            pw, ph = self.model.page_size(ref)
            for x0, y0, x1, y1 in rects:
                display = visual_rect_to_display(x0, y0, x1, y1, pw, ph, ref.rotate)
                hits.append(SearchHit(uid=ref.uid, page_index=index, rect=display))
        return hits