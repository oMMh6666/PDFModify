"""页面文字层（V6.1）：鼠标悬停命中、拖选与纯文本复制。

坐标约定和 pageitem / search 一致：
- MuPDF `get_text("rawdict")` 给出的字符矩形是**未旋转的内容坐标**，
  文档自带 /Rotate 时先乘 `page.rotation_matrix` 换成页面视觉坐标（page.rect 空间）；
- 再经 `search.visual_rect_to_display` 叠上用户追加旋转 `ref.rotate`，得到
  PageItem 本地坐标（显示点 pt），和画布命中、标注、标密框共用同一套坐标。

本模块不碰界面和剪贴板：只负责把一页的文字拆成"按阅读顺序排列的字符 + 行"，
提供命中、就近取字符、选区文字拼装和选区高亮矩形。
"""

from __future__ import annotations

from dataclasses import dataclass

from ._lazy import lazy_module

fitz = lazy_module("fitz")  # V7：延迟导入，启动时不加载 PyMuPDF
from PySide6.QtCore import QPointF, QRectF

from .search import visual_rect_to_display

# 字符命中框的上下边界（相对基线，按字号比例）：
# rawdict 的字符 bbox 往往带整行字体度量，上下行贴得紧时会互相压住；
# 用基线 ± 字号比例裁一条贴合正文的带，悬停/拖选不会串到隔壁行。
_ASCENT_RATIO = 0.85
_DESCENT_RATIO = 0.25


@dataclass
class TextChar:
    """一个可见字符及其在 PageItem 本地坐标里的矩形（显示点 pt）。"""

    ch: str
    rect: QRectF
    line: int
    index: int = 0
    block: int = 0


@dataclass
class TextLine:
    chars: list[TextChar]
    rect: QRectF
    block: int = 0


class PageTextLayout:
    """一页的文字布局。空布局（扫描页/无文字页/读取失败）也合法。"""

    def __init__(self, lines: list[TextLine]) -> None:
        self.lines: list[TextLine] = lines
        self.chars: list[TextChar] = [c for line in lines for c in line.chars]
        # block（MuPDF 文本块，通常是一段/一个文本对象）-> (首字符序号, 末字符序号)
        self.blocks: dict[int, tuple[int, int]] = {}
        for char in self.chars:
            span = self.blocks.get(char.block)
            if span is None:
                self.blocks[char.block] = (char.index, char.index)
            else:
                self.blocks[char.block] = (span[0], char.index)

    def is_empty(self) -> bool:
        return not self.chars

    def __len__(self) -> int:
        return len(self.chars)

    # ------------------------------------------------------------------ #
    # 命中
    # ------------------------------------------------------------------ #
    def hit_char(self, point: QPointF) -> int | None:
        """点正好落在某个字符的命中框里 → 返回该字符全局序号；否则 None。"""
        x, y = point.x(), point.y()
        for line in self.lines:
            lr = line.rect
            if y < lr.top() - 0.75 or y > lr.bottom() + 0.75:
                continue
            if x < lr.left() - 0.75 or x > lr.right() + 0.75:
                continue
            for char in line.chars:
                if char.rect.contains(point):
                    return char.index
        return None

    def nearest_char(self, point: QPointF) -> int | None:
        """拖选时把任意位置（行间、行尾、页外）吸到最近的字符。

        先按"纵向距离为主、横向距离为辅"选行，再在该行里选横向最近的字符。
        所选行里点在字符左侧 → 行首，右侧 → 行尾。
        """
        if not self.chars:
            return None
        x, y = point.x(), point.y()
        best_line: TextLine | None = None
        best_score: float | None = None
        for line in self.lines:
            r = line.rect
            dx = r.left() - x if x < r.left() else (x - r.right() if x > r.right() else 0.0)
            dy = r.top() - y if y < r.top() else (y - r.bottom() if y > r.bottom() else 0.0)
            score = dy * 8.0 + dx
            if best_score is None or score < best_score:
                best_score = score
                best_line = line
        if best_line is None:
            return None
        # 行内按到字符矩形的二维距离取最近字符：横排行看 x，竖排（旋转后）看 y；
        # 点在字符左边/右边/上边/下边时都会吸到行首或行尾。
        best_index = best_line.chars[0].index
        best_dist: float | None = None
        for char in best_line.chars:
            r = char.rect
            if r.contains(point):
                return char.index
            dx = r.left() - x if x < r.left() else (x - r.right() if x > r.right() else 0.0)
            dy = r.top() - y if y < r.top() else (y - r.bottom() if y > r.bottom() else 0.0)
            dist = dx * dx + dy * dy
            if best_dist is None or dist < best_dist:
                best_dist = dist
                best_index = char.index
        return best_index

    # ------------------------------------------------------------------ #
    # 选区
    # ------------------------------------------------------------------ #
    def block_range(self, index: int) -> tuple[int, int] | None:
        """字符 index 所在的文本对象（MuPDF 文本块）的全部文字范围（含两端）。"""
        if not (0 <= index < len(self.chars)):
            return None
        return self.blocks.get(self.chars[index].block)

    def block_text(self, index: int) -> str:
        span = self.block_range(index)
        if span is None:
            return ""
        return self.selected_text(span[0], span[1])

    def clamp_range(self, start: int, end: int) -> tuple[int, int]:
        a, b = (start, end) if start <= end else (end, start)
        a = max(0, min(a, len(self.chars) - 1))
        b = max(0, min(b, len(self.chars) - 1))
        return a, b

    def selected_text(self, start: int, end: int) -> str:
        """选区 [start, end]（含两端）的纯文字：行内原样拼接，跨行补一个换行。"""
        if not self.chars:
            return ""
        a, b = self.clamp_range(start, end)
        parts: list[str] = []
        prev_line: int | None = None
        for index in range(a, b + 1):
            char = self.chars[index]
            if prev_line is not None and char.line != prev_line:
                parts.append("\n")
            parts.append(char.ch)
            prev_line = char.line
        return "".join(parts)

    def selection_rects(self, start: int, end: int) -> list[QRectF]:
        """选区高亮矩形：同一行相邻字符合并成一条，跨行拆成多条。"""
        if not self.chars:
            return []
        a, b = self.clamp_range(start, end)
        runs: list[QRectF] = []
        current: QRectF | None = None
        current_line: int | None = None
        for index in range(a, b + 1):
            char = self.chars[index]
            if current is not None and char.line == current_line:
                current = current.united(char.rect)
            else:
                if current is not None:
                    runs.append(current)
                current = QRectF(char.rect)
                current_line = char.line
        if current is not None:
            runs.append(current)
        return runs


_EMPTY = PageTextLayout([])


def empty_layout() -> PageTextLayout:
    return _EMPTY


def _display_rect(page, rotated: bool,
                  x0: float, y0: float, x1: float, y1: float,
                  page_w: float, page_h: float, rotate: int) -> QRectF:
    """内容坐标矩形 → 页面视觉坐标（去 /Rotate）→ 显示坐标（叠用户旋转）。"""
    if rotated:
        p0 = fitz.Point(x0, y0) * page.rotation_matrix
        p1 = fitz.Point(x1, y1) * page.rotation_matrix
        vx0, vx1 = sorted((float(p0.x), float(p1.x)))
        vy0, vy1 = sorted((float(p0.y), float(p1.y)))
    else:
        vx0, vy0, vx1, vy1 = x0, y0, x1, y1
    return visual_rect_to_display(vx0, vy0, vx1, vy1, page_w, page_h, rotate)


def build_page_text_layout(doc: fitz.Document, page_no: int, rotate: int,
                           page_w: float, page_h: float) -> PageTextLayout:
    """从 PDF 页提取按阅读顺序排列的字符层（含文档自身旋转与用户旋转）。

    提取失败 / 无文字 / 扫描页返回空布局，不抛异常。
    """
    if doc is None or not (0 <= page_no < doc.page_count):
        return _EMPTY
    try:
        page = doc[page_no]
        raw = page.get_text("rawdict")
    except Exception:  # noqa: BLE001
        return _EMPTY
    rotated = (page.rotation % 360) != 0
    lines_out: list[TextLine] = []
    total_chars = 0
    for block_index, block in enumerate(raw.get("blocks", [])):
        if block.get("type", 0) != 0:
            continue  # 图片块
        for line in block.get("lines", []):
            direction = line.get("dir", (1.0, 0.0)) or (1.0, 0.0)
            horizontal = abs(float(direction[0])) >= 0.9
            pending: list[tuple[str, QRectF]] = []
            for span in line.get("spans", []):
                size = float(span.get("size", 10.0) or 10.0)
                for item in span.get("chars", []):
                    ch = item.get("c", "")
                    if not ch or ch in ("\n", "\r", "\x00"):
                        continue
                    bbox = item.get("bbox", (0.0, 0.0, 0.0, 0.0))
                    x0, y0, x1, y1 = (float(v) for v in bbox)
                    if horizontal and size > 0.0:
                        origin = item.get("origin", (x0, y0))
                        baseline = float(origin[1])
                        y0 = baseline - size * _ASCENT_RATIO
                        y1 = baseline + size * _DESCENT_RATIO
                    if x1 < x0:
                        x0, x1 = x1, x0
                    if y1 < y0:
                        y0, y1 = y1, y0
                    rect = _display_rect(page, rotated, x0, y0, x1, y1,
                                         page_w, page_h, rotate)
                    if rect.width() <= 0.01:
                        # 组合附加符号 / 零宽字符并到前一个字符上，避免多出一个选不中的点
                        if pending and (ch.isspace() is False):
                            prev_ch, prev_rect = pending[-1]
                            pending[-1] = (prev_ch + ch, prev_rect)
                        continue
                    pending.append((ch, rect))
            if not pending:
                continue
            line_no = len(lines_out)
            chars = [TextChar(ch, rect, line_no, total_chars + i, block_index)
                     for i, (ch, rect) in enumerate(pending)]
            total_chars += len(chars)
            line_rect = QRectF(chars[0].rect)
            for char in chars[1:]:
                line_rect = line_rect.united(char.rect)
            lines_out.append(TextLine(chars, line_rect, block_index))
    if not lines_out:
        return _EMPTY
    return PageTextLayout(lines_out)