"""画布上的页面图元与标密框图元。

坐标约定（非常重要）：
- 页面图元的本地坐标 = **显示点(pt)**，即"用户看到的页面"，已含用户旋转。
  90/270 度时本地矩形是 (page_h, page_w)。
- 位图本身是 MuPDF 渲染出来的正立页面（已含文档 /Rotate），画的时候按 ref.rotate
  在 painter 上转，所以图元本地坐标始终是"看到的样子"。
- 标密框也是本地坐标，因此缩放/旋转页面时不需要重算，导出时再把
  "显示坐标 → 页面视觉坐标（去用户旋转）→ 内容坐标（去 /Rotate）"逐级映射。
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QFontDatabase, QFontMetricsF, QPainter,
                           QPainterPath, QPainterPathStroker, QPen, QPixmap, QPolygonF, QTransform)
from PySide6.QtWidgets import QApplication, QGraphicsItem, QGraphicsObject, QGraphicsRectItem

from .textstyle import (DEFAULT_ANNOT_FONT, is_default_style, line_runs, normalize_char_styles,
                        normalize_style, reconcile_styles)

PAGE_BG = QColor("#FFFFFF")
PLACEHOLDER_BG = QColor("#3A3D42")
BORDER = QColor("#4A4D52")
BORDER_SELECTED = QColor("#2F7BF6")

HANDLE_PT = 4.0          # 手柄半边长（pt）
HANDLE_HIT_PT = 7.0      # 手柄命中半径（pt）
MIN_BOX_PT = 3.0         # 标密框最小尺寸
MIN_ANNOT_PT = 4.0       # 标注最小尺寸（太小的拖动忽略）


def arrow_geometry(x1: float, y1: float, x2: float, y2: float,
                   width: float) -> tuple[tuple[float, float], list[tuple[float, float]]] | None:
    """箭头的线段终点与三角箭头（纯数学，画布和 PDF 导出共用同一口径）。

    返回 (线段终点, [尖端, 左翼, 右翼])；起终点重合时返回 None。
    """
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy)
    if length < 0.01:
        return None
    ux, uy = dx / length, dy / length
    px, py = -uy, ux
    head = min(max(8.0, width * 3.5), length * 0.85)
    bx, by = x2 - ux * head, y2 - uy * head
    half = head * 0.42
    return ((bx, by), [(x2, y2), (bx + px * half, by + py * half),
                       (bx - px * half, by - py * half)])


def rotate_xy(x: float, y: float, cx: float, cy: float, deg: float) -> tuple[float, float]:
    """绕 (cx, cy) 顺时针旋转 deg 度（屏幕/PDF 的 y 向下坐标系）。"""
    if abs(deg) < 1e-9:
        return x, y
    rad = math.radians(deg)
    c, s = math.cos(rad), math.sin(rad)
    dx, dy = x - cx, y - cy
    return cx + dx * c - dy * s, cy + dx * s + dy * c


def norm_angle(deg: float) -> float:
    return float(deg) % 360.0


_QT_DEFAULT_FONT_CHECKED = False


def _ensure_qt_default_font() -> None:
    """Qt 字体库为空时（如 offscreen 无字体环境）加载默认中文字体，保证量宽与真实桌面一致。"""
    global _QT_DEFAULT_FONT_CHECKED
    if _QT_DEFAULT_FONT_CHECKED or QApplication.instance() is None:
        return
    _QT_DEFAULT_FONT_CHECKED = True
    try:
        if QFontDatabase.families():
            return
        from . import systemfonts
        resolved = systemfonts.resolve_font(DEFAULT_ANNOT_FONT)
        if resolved is not None and os.path.isfile(resolved.path):
            QFontDatabase.addApplicationFont(resolved.path)
    except Exception:  # noqa: BLE001
        pass


def annotation_font(font_size: float, family: str = "", bold: bool = False,
                    italic: bool = False) -> QFont:
    """标注文本在画布上的字体（支持指定本机字体族与粗/斜体）。

    页面图元坐标是 pt（1 场景单位 = 1 PDF pt），而 QFont 的 pointSizeF 会按
    屏幕逻辑 DPI（通常 96）放大 4/3；这里必须用 pixelSize，画布字号才和导出
    PDF 的 fontsize 一致，也不会出现选区/旋转中心比实际文字偏大的错位。
    """
    _ensure_qt_default_font()
    font = QFont(str(family or "").strip() or DEFAULT_ANNOT_FONT)
    font.setPixelSize(max(1, int(round(float(font_size)))))
    if bold:
        font.setBold(True)
    if italic:
        font.setItalic(True)
    return font


def annotation_text_size(text: str, font_size: float, char_styles=None) -> tuple[float, float]:
    """文本标注在页面坐标里的实际内容框尺寸（画布绘制、选中框、旋转中心共用）。"""
    lines = text.splitlines() or [""]
    # PDF 叠加文字固定按 fontsize*(0.88 + 行号*1.22) 的基线、lineSpacing=1.22*fontsize
    # 绘制；画布内容框与基线用同一口径，导出前后文字上下/行距才不会漂。
    height = font_size * (1.14 + (len(lines) - 1) * 1.22)
    styles = normalize_char_styles(text, char_styles) if char_styles else []
    styled = bool(styles) and any(not is_default_style(s) for s in styles)
    if QApplication.instance() is not None:
        _ensure_qt_default_font()
        if not styled:
            metrics = QFontMetricsF(annotation_font(font_size))
            width = max(metrics.horizontalAdvance(line) for line in lines)
            return max(1.0, width), max(1.0, height)
        width = 1.0
        for runs in line_runs(text, styles):
            line_w = 0.0
            for seg, st in runs:
                if not seg:
                    continue
                f = annotation_font(font_size, st["font"], st["bold"], st["italic"])
                line_w += QFontMetricsF(f).horizontalAdvance(seg)
            width = max(width, line_w)
        return max(1.0, width), max(1.0, height)
    # 无 GUI 的纯核心测试兜底（不创建 QFontMetrics）
    return (max(1.0, max(len(line) for line in lines) * font_size),
            max(1.0, height))


@dataclass
class Annotation:
    """一条待应用的标注（坐标 = 页面显示坐标 pt，含用户旋转）。"""

    shape: str               # rect / ellipse / arrow / text
    color: str
    width: float
    x1: float
    y1: float
    x2: float = 0.0
    y2: float = 0.0
    text: str = ""
    rotation: float = 0.0    # 绕 pivot 顺时针旋转角度（度，0~360）
    # V8.1：文本逐字符样式，长度与 text 对齐；空列表 = 全部默认（微软雅黑、不加粗、不倾斜）
    char_styles: list[dict] = field(default_factory=list)

    def clone(self) -> "Annotation":
        return Annotation(self.shape, self.color, self.width,
                          self.x1, self.y1, self.x2, self.y2, self.text, self.rotation,
                          [dict(s) for s in self.char_styles])

    def normalized_char_styles(self) -> list[dict]:
        if not self.text:
            return []
        return normalize_char_styles(self.text, self.char_styles)

    def has_custom_text_style(self) -> bool:
        return any(not is_default_style(s) for s in self.normalized_char_styles())

    def apply_char_style(self, start: int, end: int, *, font: str | None = None,
                         bold: bool | None = None, italic: bool | None = None) -> bool:
        """给 [start, end) 范围内的字符设置字体 / 粗体 / 斜体；返回是否真的改了。"""
        if self.shape != "text" or not self.text:
            return False
        n = len(self.text)
        a = max(0, min(n, int(start)))
        b = max(0, min(n, int(end)))
        if a > b:
            a, b = b, a
        if a == b:
            return False
        styles = self.normalized_char_styles()
        changed = False
        new_font = str(font).strip() if font is not None else None
        for i in range(a, b):
            st = styles[i]
            if new_font is not None and st["font"] != new_font:
                st["font"] = new_font
                changed = True
            if bold is not None and bool(st["bold"]) != bool(bold):
                st["bold"] = bool(bold)
                changed = True
            if italic is not None and bool(st["italic"]) != bool(italic):
                st["italic"] = bool(italic)
                changed = True
        if changed:
            self.char_styles = styles
        return changed

    def set_text(self, new_text: str) -> bool:
        """修改文字并尽量保留原逐字符样式（未变部分样式对齐，新字符继承邻近样式）。"""
        value = str(new_text)
        if value == self.text:
            return False
        self.char_styles = reconcile_styles(self.text, self.char_styles, value)
        self.text = value
        return True

    def text_font_size(self) -> float:
        # 标注栏只有一个“粗细”控件：形状当线宽，文本按 ×4 当字号（默认 3 → 12pt）
        return max(6.0, float(self.width) * 4.0)

    def bbox(self) -> QRectF:
        if self.shape in ("rect", "ellipse"):
            return QRectF(self.x1, self.y1, self.x2 - self.x1, self.y2 - self.y1).normalized()
        if self.shape == "arrow":
            return QRectF(QPointF(self.x1, self.y1), QPointF(self.x2, self.y2)).normalized()
        # text 的实际边界按字体量；画布与导出共用这个框的中心作为旋转中心
        width, height = annotation_text_size(self.text, self.text_font_size(),
                                             self.normalized_char_styles())
        return QRectF(self.x1, self.y1, width, height)

    def pivot(self) -> QPointF:
        """旋转中心：图形外接框中心（文本用近似框，画布与 PDF 共用同一口径）。"""
        return self.bbox().center()

    def visual_bbox(self) -> QRectF:
        """旋转后的视觉外接框（用于移动边界限制）。"""
        rect = self.bbox()
        if abs(norm_angle(self.rotation)) < 1e-6:
            return rect
        cx, cy = self.pivot().x(), self.pivot().y()
        corners = [rotate_xy(x, y, cx, cy, self.rotation)
                   for x, y in ((rect.left(), rect.top()), (rect.right(), rect.top()),
                                (rect.right(), rect.bottom()), (rect.left(), rect.bottom()))]
        xs = [p[0] for p in corners]
        ys = [p[1] for p in corners]
        return QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))

    def translate(self, dx: float, dy: float) -> None:
        self.x1 += dx
        self.y1 += dy
        self.x2 += dx
        self.y2 += dy


class AnnotationItem(QGraphicsObject):
    """浮在页面之上的标注图元：只描边/写字，不填充、不擦除原页面内容。

    选中后显示编辑手柄：矩形/椭圆 8 个缩放手柄，箭头 2 个端点手柄，所有形状都有
    上方圆形旋转手柄；拖动即可原地修改，Del 删除。
    """

    def __init__(self, canvas, uid: str, annotation: Annotation, page: "PageItem") -> None:
        super().__init__(page)
        self.canvas = canvas
        self.uid = uid
        self.page = page
        self.ann = annotation
        # 最近一次已提交给 QGraphicsScene 索引的几何副本：画布里的 Annotation 列表
        # 与这里的 self.ann 共享同一个可变对象，拖动/旋转/缩放/改字号/再编辑文本都是
        # 先原地改它、再调 set_annotation()。若直接 prepareGeometryChange，boundingRect
        # 已是新值，Qt 的 QGraphicsSceneBspTreeIndex 会按新矩形去旧叶子 removeAll，
        # 旧矩形叶子残留指针；之后“应用标注”删除图元再重绘就会踩悬空指针崩溃
        # （0xC0000005，Qt6Widgets QGraphicsSceneBspTree::items）。先回退旧副本，
        # 让索引按旧几何把我安全移出去，再换成新几何。（与 SignatureItem._committed_sig 同款）
        self._committed_ann = annotation.clone()
        self.selected = False
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setAcceptHoverEvents(False)
        self.setZValue(60)

    def annotation(self) -> Annotation:
        return self.ann

    def set_annotation(self, annotation: Annotation) -> None:
        if annotation is self.ann:
            # 同一个对象被原地改了几何：先换回已提交的旧副本，让 prepareGeometryChange
            # 按旧 boundingRect 正确地从场景索引里移除，再换上新几何。
            self.ann = self._committed_ann
        self.prepareGeometryChange()
        self.ann = annotation
        self._committed_ann = annotation.clone()
        self.update()

    def set_selected(self, selected: bool) -> None:
        if selected != self.selected:
            self.prepareGeometryChange()
            self.selected = selected
            self.update()

    def _zoom(self) -> float:
        return max(0.05, float(getattr(self.canvas, "zoom", 1.0)))

    def _font(self) -> QFont:
        return annotation_font(self.ann.text_font_size())

    def content_rect(self) -> QRectF:
        ann = self.ann
        if ann.shape in ("rect", "ellipse", "arrow"):
            return ann.bbox()
        width, height = annotation_text_size(ann.text, ann.text_font_size(),
                                             ann.normalized_char_styles())
        return QRectF(ann.x1, ann.y1, width, height)

    def map_local_to_page(self, pt: QPointF) -> QPointF:
        """把一个未旋转的本地坐标点按当前旋转角映射到页面显示坐标。"""
        x, y = rotate_xy(pt.x(), pt.y(), self.ann.pivot().x(), self.ann.pivot().y(),
                         self.ann.rotation)
        return QPointF(x, y)

    def map_page_to_local(self, pt: QPointF) -> QPointF:
        """页面显示坐标 → 未旋转的标注本地坐标（旋转的逆变换）。"""
        x, y = rotate_xy(pt.x(), pt.y(), self.ann.pivot().x(), self.ann.pivot().y(),
                         -self.ann.rotation)
        return QPointF(x, y)

    def rotation_handle_pos(self) -> QPointF:
        rect = self.content_rect()
        return QPointF(rect.center().x(), rect.top() - 26.0 / self._zoom())

    def handle_positions(self) -> dict[str, QPointF]:
        """选中时的编辑手柄（未旋转本地坐标）。名：nw/n/ne/e/se/s/sw/w、p1/p2、rotate。"""
        rect = self.content_rect()
        out: dict[str, QPointF] = {}
        if self.ann.shape in ("rect", "ellipse"):
            cx, cy = rect.center().x(), rect.center().y()
            out = {
                "nw": QPointF(rect.left(), rect.top()), "n": QPointF(cx, rect.top()),
                "ne": QPointF(rect.right(), rect.top()), "e": QPointF(rect.right(), cy),
                "se": QPointF(rect.right(), rect.bottom()), "s": QPointF(cx, rect.bottom()),
                "sw": QPointF(rect.left(), rect.bottom()), "w": QPointF(rect.left(), cy),
            }
        elif self.ann.shape == "arrow":
            out = {"p1": QPointF(self.ann.x1, self.ann.y1),
                   "p2": QPointF(self.ann.x2, self.ann.y2)}
        out["rotate"] = self.rotation_handle_pos()
        return out

    def hit_handle(self, page_local: QPointF, zoom: float | None = None) -> str | None:
        """鼠标在页面本地坐标 page_local 上命中的手柄名；未选中或没命中返回 None。"""
        if not self.selected:
            return None
        local = self.map_page_to_local(page_local)
        z = max(0.05, float(zoom) if zoom else self._zoom())
        radius = max(6.0, 9.0 / z)
        best_name, best_d = None, None
        for name, pt in self.handle_positions().items():
            d = math.hypot(local.x() - pt.x(), local.y() - pt.y())
            if d <= radius and (best_d is None or d < best_d):
                best_name, best_d = name, d
        return best_name

    def shape(self) -> QPainterPath:  # noqa: N802
        """实际命中区域（不含选中时扩大的手柄包围盒）。

        这样旋转/缩放手柄附近点空白处不会误选到整条标注，拖新标注也不会被选中扩大框吃掉。
        """
        ann = self.ann
        z = self._zoom()
        margin = max(2.5, 5.0 / z)
        path = QPainterPath()
        if ann.shape in ("rect", "ellipse"):
            rect = self.content_rect().adjusted(-margin, -margin, margin, margin)
            if ann.shape == "rect":
                path.addRect(rect)
            else:
                path.addEllipse(rect)
        elif ann.shape == "arrow":
            geom = arrow_geometry(ann.x1, ann.y1, ann.x2, ann.y2, float(ann.width))
            if geom is not None:
                (bx, by), head = geom
                line = QPainterPath()
                line.moveTo(ann.x1, ann.y1)
                line.lineTo(bx, by)
                stroker = QPainterPathStroker()
                stroker.setWidth(max(10.0 / z, float(ann.width) + 8.0 / z))
                path.addPath(stroker.createStroke(line))
                poly = QPainterPath()
                poly.addPolygon(QPolygonF([QPointF(x, y) for x, y in head]))
                path.addPath(poly)
        else:
            path.addRect(self.content_rect().adjusted(-margin, -margin, margin, margin))
        if abs(norm_angle(ann.rotation)) >= 1e-6:
            cx, cy = ann.pivot().x(), ann.pivot().y()
            tf = QTransform()
            tf.translate(cx, cy)
            tf.rotate(ann.rotation)
            tf.translate(-cx, -cy)
            path = tf.map(path)
        return path

    def boundingRect(self) -> QRectF:  # noqa: N802
        pad = max(float(self.ann.width), 8.0) + 6.0
        base = self.content_rect().adjusted(-pad, -pad, pad, pad)
        if self.selected:
            extra = 30.0 / self._zoom()
            base = base.adjusted(-extra, -extra, extra, extra)
        if abs(norm_angle(self.ann.rotation)) >= 1e-6:
            cx, cy = self.ann.pivot().x(), self.ann.pivot().y()
            xs, ys = [], []
            for x, y in ((base.left(), base.top()), (base.right(), base.top()),
                         (base.right(), base.bottom()), (base.left(), base.bottom())):
                rx, ry = rotate_xy(x, y, cx, cy, self.ann.rotation)
                xs.append(rx)
                ys.append(ry)
            return QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
        return base

    def paint(self, painter: QPainter, option, widget=None) -> None:
        ann = self.ann
        painter.setRenderHint(QPainter.Antialiasing, True)
        color = QColor(ann.color)
        if not color.isValid():
            color = QColor("#E53935")
        pen = QPen(color, max(0.2, float(ann.width)))
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)

        pivot = ann.pivot()
        painter.save()
        # 裁剪后页面变小：待应用标注保持原坐标不动，只绘制留在当前页面范围内的部分。
        painter.setClipRect(self.page.page_rect_pt())
        if abs(norm_angle(ann.rotation)) >= 1e-6:
            painter.translate(pivot)
            painter.rotate(ann.rotation)
            painter.translate(-pivot)

        if ann.shape == "rect":
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(ann.bbox())
        elif ann.shape == "ellipse":
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(ann.bbox())
        elif ann.shape == "arrow":
            geom = arrow_geometry(ann.x1, ann.y1, ann.x2, ann.y2, float(ann.width))
            if geom is not None:
                (bx, by), head = geom
                painter.setPen(pen)
                painter.drawLine(QPointF(ann.x1, ann.y1), QPointF(bx, by))
                painter.setPen(Qt.NoPen)
                painter.setBrush(QBrush(color))
                painter.drawPolygon(QPolygonF([QPointF(x, y) for x, y in head]))
        elif ann.shape == "text" and ann.text:
            painter.setPen(QPen(color))
            painter.setBrush(Qt.NoBrush)
            # 与 pdfcore 的逐行基线 (y + fontsize*(0.88 + i*1.22)) 对齐：
            # 用 QRectF + AlignTop 时 Qt 按字体 lineSpacing 放基线，导出后会上下偏 2~3pt，
            # 旋转后再放大成明显错位；逐行 drawText(QPointF) 本身就按基线绘制。
            fs = ann.text_font_size()
            styles = ann.normalized_char_styles()
            styled = any(not is_default_style(st) for st in styles)
            if not styled:
                font = self._font()
                painter.setFont(font)
                for i, line in enumerate(ann.text.splitlines() or [ann.text]):
                    painter.drawText(QPointF(ann.x1, ann.y1 + fs * (0.88 + i * 1.22)), line)
            else:
                for i, runs in enumerate(line_runs(ann.text, styles)):
                    baseline = ann.y1 + fs * (0.88 + i * 1.22)
                    x = ann.x1
                    for seg, st in runs:
                        if not seg:
                            continue
                        f = annotation_font(fs, st["font"], st["bold"], st["italic"])
                        painter.setFont(f)
                        painter.drawText(QPointF(x, baseline), seg)
                        x += QFontMetricsF(f).horizontalAdvance(seg)

        if self.selected:
            zoom = self._zoom()
            rect = self.content_rect()
            frame = rect.adjusted(-3.0, -3.0, 3.0, 3.0)
            sel = QPen(QColor("#2F7BF6"), 1.2, Qt.DashLine)
            sel.setCosmetic(True)
            painter.setPen(sel)
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(frame)

            edge = QPen(QColor("#2F7BF6"), 1.4)
            edge.setCosmetic(True)
            hs = max(2.6, 4.2 / zoom)
            handles = self.handle_positions()
            rot_pt = handles.get("rotate")
            if rot_pt is not None:
                painter.setPen(edge)
                painter.setBrush(QColor("#FFFFFF"))
                painter.drawLine(QPointF(frame.center().x(), frame.top()), rot_pt)
                painter.drawEllipse(rot_pt, hs, hs)
            for name, pt in handles.items():
                if name == "rotate":
                    continue
                painter.setPen(edge)
                painter.setBrush(QColor("#FFFFFF"))
                painter.drawRect(QRectF(pt.x() - hs, pt.y() - hs, hs * 2, hs * 2))
        painter.restore()


@dataclass
class Signature:
    """一条待应用的签名图片（坐标 = 页面显示坐标 pt，含用户旋转）。"""

    image_path: str
    x1: float
    y1: float
    x2: float
    y2: float
    rotation: float = 0.0    # 绕 pivot 顺时针旋转角度（度，0~360）

    def clone(self) -> "Signature":
        return Signature(self.image_path, self.x1, self.y1, self.x2, self.y2, self.rotation)

    def bbox(self) -> QRectF:
        return QRectF(self.x1, self.y1, self.x2 - self.x1, self.y2 - self.y1).normalized()

    def pivot(self) -> QPointF:
        return self.bbox().center()

    def visual_bbox(self) -> QRectF:
        """旋转后的视觉外接框（用于移动/缩放边界限制）。"""
        rect = self.bbox()
        if abs(norm_angle(self.rotation)) < 1e-6:
            return rect
        cx, cy = self.pivot().x(), self.pivot().y()
        corners = [rotate_xy(x, y, cx, cy, self.rotation)
                   for x, y in ((rect.left(), rect.top()), (rect.right(), rect.top()),
                                (rect.right(), rect.bottom()), (rect.left(), rect.bottom()))]
        xs = [p[0] for p in corners]
        ys = [p[1] for p in corners]
        return QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))

    def translate(self, dx: float, dy: float) -> None:
        self.x1 += dx
        self.y1 += dy
        self.x2 += dx
        self.y2 += dy


class SignatureItem(QGraphicsObject):
    """浮在页面之上的签名图片图元：带透明通道的 PNG，支持拖动/缩放/旋转。"""

    def __init__(self, canvas, uid: str, signature: Signature, page: "PageItem",
                 pixmap: QPixmap | None = None) -> None:
        super().__init__(page)
        self.canvas = canvas
        self.uid = uid
        self.page = page
        self.sig = signature
        self.selected = False
        self._pixmap = pixmap if pixmap is not None else QPixmap(signature.image_path)
        # 最近一次已提交给 QGraphicsScene 索引的几何副本：即使调用方原地改了
        # signature（和外部列表共享同一个对象），也能先按旧几何安全通知场景，
        # 避免 QGraphicsScene 的 BSP 索引残留旧矩形导致 Qt 绘制/删除时崩溃。
        self._committed_sig = signature.clone()
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setAcceptHoverEvents(False)
        self.setZValue(70)

    def signature(self) -> Signature:
        return self.sig

    def set_signature(self, signature: Signature) -> None:
        if signature is self.sig:
            # 同一个对象被原地改了几何：先换回已提交的旧副本，让 prepareGeometryChange
            # 按旧 boundingRect 正确地从场景索引里移除，再换上新几何。
            self.sig = self._committed_sig
        self.prepareGeometryChange()
        old_path = self.sig.image_path
        self.sig = signature
        self._committed_sig = signature.clone()
        if signature.image_path != old_path or self._pixmap.isNull():
            self._pixmap = QPixmap(signature.image_path)
        self.update()

    def set_selected(self, selected: bool) -> None:
        if selected != self.selected:
            self.prepareGeometryChange()
            self.selected = selected
            self.update()

    def _zoom(self) -> float:
        return max(0.05, float(getattr(self.canvas, "zoom", 1.0)))

    def content_rect(self) -> QRectF:
        return self.sig.bbox()

    def map_local_to_page(self, pt: QPointF) -> QPointF:
        x, y = rotate_xy(pt.x(), pt.y(), self.sig.pivot().x(), self.sig.pivot().y(),
                         self.sig.rotation)
        return QPointF(x, y)

    def map_page_to_local(self, pt: QPointF) -> QPointF:
        x, y = rotate_xy(pt.x(), pt.y(), self.sig.pivot().x(), self.sig.pivot().y(),
                         -self.sig.rotation)
        return QPointF(x, y)

    def rotation_handle_pos(self) -> QPointF:
        rect = self.content_rect()
        return QPointF(rect.center().x(), rect.top() - 26.0 / self._zoom())

    def handle_positions(self) -> dict[str, QPointF]:
        rect = self.content_rect()
        cx, cy = rect.center().x(), rect.center().y()
        out = {
            "nw": QPointF(rect.left(), rect.top()), "n": QPointF(cx, rect.top()),
            "ne": QPointF(rect.right(), rect.top()), "e": QPointF(rect.right(), cy),
            "se": QPointF(rect.right(), rect.bottom()), "s": QPointF(cx, rect.bottom()),
            "sw": QPointF(rect.left(), rect.bottom()), "w": QPointF(rect.left(), cy),
        }
        out["rotate"] = self.rotation_handle_pos()
        return out

    def hit_handle(self, page_local: QPointF, zoom: float | None = None) -> str | None:
        if not self.selected:
            return None
        local = self.map_page_to_local(page_local)
        z = max(0.05, float(zoom) if zoom else self._zoom())
        radius = max(6.0, 9.0 / z)
        best_name, best_d = None, None
        for name, pt in self.handle_positions().items():
            d = math.hypot(local.x() - pt.x(), local.y() - pt.y())
            if d <= radius and (best_d is None or d < best_d):
                best_name, best_d = name, d
        return best_name

    def shape(self) -> QPainterPath:  # noqa: N802
        z = self._zoom()
        margin = max(2.5, 5.0 / z)
        path = QPainterPath()
        path.addRect(self.content_rect().adjusted(-margin, -margin, margin, margin))
        if abs(norm_angle(self.sig.rotation)) >= 1e-6:
            cx, cy = self.sig.pivot().x(), self.sig.pivot().y()
            tf = QTransform()
            tf.translate(cx, cy)
            tf.rotate(self.sig.rotation)
            tf.translate(-cx, -cy)
            path = tf.map(path)
        return path

    def boundingRect(self) -> QRectF:  # noqa: N802
        pad = 10.0
        base = self.content_rect().adjusted(-pad, -pad, pad, pad)
        if self.selected:
            extra = 30.0 / self._zoom()
            base = base.adjusted(-extra, -extra, extra, extra)
        if abs(norm_angle(self.sig.rotation)) >= 1e-6:
            cx, cy = self.sig.pivot().x(), self.sig.pivot().y()
            xs, ys = [], []
            for x, y in ((base.left(), base.top()), (base.right(), base.top()),
                         (base.right(), base.bottom()), (base.left(), base.bottom())):
                rx, ry = rotate_xy(x, y, cx, cy, self.sig.rotation)
                xs.append(rx)
                ys.append(ry)
            return QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
        return base

    def paint(self, painter: QPainter, option, widget=None) -> None:
        sig = self.sig
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        pivot = sig.pivot()
        painter.save()
        # 裁剪后页面变小：待应用签名保持原坐标不动，只绘制留在当前页面范围内的部分。
        painter.setClipRect(self.page.page_rect_pt())
        if abs(norm_angle(sig.rotation)) >= 1e-6:
            painter.translate(pivot)
            painter.rotate(sig.rotation)
            painter.translate(-pivot)
        rect = self.content_rect()
        if not self._pixmap.isNull():
            painter.drawPixmap(rect, self._pixmap, QRectF(self._pixmap.rect()))
        if self.selected:
            zoom = self._zoom()
            frame = rect.adjusted(-3.0, -3.0, 3.0, 3.0)
            sel = QPen(QColor("#2F7BF6"), 1.2, Qt.DashLine)
            sel.setCosmetic(True)
            painter.setPen(sel)
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(frame)

            edge = QPen(QColor("#2F7BF6"), 1.4)
            edge.setCosmetic(True)
            hs = max(2.6, 4.2 / zoom)
            handles = self.handle_positions()
            rot_pt = handles.get("rotate")
            if rot_pt is not None:
                painter.setPen(edge)
                painter.setBrush(QColor("#FFFFFF"))
                painter.drawLine(QPointF(frame.center().x(), frame.top()), rot_pt)
                painter.drawEllipse(rot_pt, hs, hs)
            for name, pt in handles.items():
                if name == "rotate":
                    continue
                painter.setPen(edge)
                painter.setBrush(QColor("#FFFFFF"))
                painter.drawRect(QRectF(pt.x() - hs, pt.y() - hs, hs * 2, hs * 2))
        painter.restore()


class SourceBackdropItem(QGraphicsItem):
    """页面背后的来源色衬底（V7.7）：PDF 页画实色细边，图片页画统一色羽化柔边。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._page_rect = QRectF()
        self._outer = QRectF()
        self._color = QColor(0, 0, 0, 0)
        self._feather = False
        self._core = 0.0
        self.setFlag(QGraphicsItem.ItemStacksBehindParent, True)
        self.setZValue(-1)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setAcceptHoverEvents(False)
        self.setVisible(False)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(self._outer)

    def set_style(self, page_rect: QRectF, color: QColor, *,
                  feather: bool = False, pad: float = 0.0, core: float = 0.0) -> None:
        self.prepareGeometryChange()
        self._page_rect = QRectF(page_rect)
        self._outer = self._page_rect.adjusted(-pad, -pad, pad, pad)
        self._color = QColor(color)
        self._feather = bool(feather)
        self._core = max(0.0, float(core))
        self.update()

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: D401
        if self._color.alpha() <= 0 or self._outer.isEmpty():
            return
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        if not self._feather:
            painter.setBrush(self._color)
            painter.drawRect(self._page_rect.adjusted(-self._pad_or_zero(), -self._pad_or_zero(),
                                                      self._pad_or_zero(), self._pad_or_zero()))
            return
        # 羽化：从最外圈向内多层叠加圆角矩形，外侧淡、靠近页边更实，形成柔和光晕；
        # 页面本体由父项盖在上面，所以只露出页边外的一圈渐淡边缘。
        steps = 7
        outer_pad = max(-self._outer.x(), 0.0)
        core = min(max(self._core, 0.5), outer_pad)
        radius = max(1.0, core * 1.6)
        base_alpha = self._color.alpha()
        for i in range(steps):
            t = i / float(steps - 1) if steps > 1 else 1.0  # 0 最外圈 -> 1 最内圈
            spread = outer_pad + (core - outer_pad) * t
            col = QColor(self._color)
            col.setAlpha(max(0, min(255, int(round(base_alpha * (0.10 + 0.90 * (t ** 1.7)))))))
            painter.setBrush(col)
            painter.drawRoundedRect(self._page_rect.adjusted(-spread, -spread, spread, spread),
                                    radius, radius)

    def _pad_or_zero(self) -> float:
        return max(-self._outer.x(), 0.0)


class PageItem(QGraphicsObject):
    """一页（显示为位图，含选中边框）。"""

    def __init__(self, canvas, ref) -> None:
        super().__init__()
        self.canvas = canvas
        self.ref = ref
        self._w, self._h = canvas.model.display_size(ref)   # 显示尺寸（含用户旋转）
        self._pw, self._ph = canvas.model.page_size(ref)    # 页面视觉尺寸（不含用户旋转）
        self._selected = False
        self._pm: QPixmap | None = None
        self._pm_bucket = 0
        self._pm_version = -1
        self._pm_error = ""
        # 局部高清层：放大超过整页位图档位上限时，只覆盖"视口 ∩ 页面"那一块。
        # 坐标是**页面视觉坐标**（page.rect 空间，含 /Rotate，不含用户旋转），
        # 所以旋转页面不影响它，和基础位图在同一个绘制坐标系里叠加即可。
        self._detail: QPixmap | None = None
        self._detail_rect: QRectF | None = None
        self._detail_ppp = 0.0
        self._detail_version = -1
        self.boxes: list["RedactBox"] = []
        self.annotations: list["AnnotationItem"] = []
        self.signatures: list["SignatureItem"] = []
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setAcceptHoverEvents(False)
        self.setCacheMode(QGraphicsItem.NoCache)

        # 背面衬底：同来源文档的页面同一颜色，多文档时一眼能看出哪几页来自同一个文件。
        # 做成子图元（z=-1）而不是扩大 boundingRect，避免影响布局间距和命中测试。
        self._source_index = -1
        self._source_image = False
        self._back = SourceBackdropItem(self)
        self._back.setVisible(False)

    # ---- 几何 ----
    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(0.0, 0.0, self._w, self._h)

    def set_ref(self, ref) -> None:
        """换成模型当前这一页的 PageRef 对象。

        撤销/重做时 model 会重建 PageRef（uid 不变、对象换了），图元必须跟着换，
        否则它读到的还是旧的旋转角/版本号 —— 页面就会原地画错或者看着"空了"。
        """
        if ref is self.ref:
            return
        self.ref = ref
        self.sync_geometry()

    def display_width(self) -> float:
        return self._w

    def display_height(self) -> float:
        return self._h

    def sync_geometry(self) -> bool:
        """按当前 ref 的旋转角刷新显示尺寸。

        旋转时**原地改**，不删了重建：位图先留着继续显示（下一档渲染好再替换），
        用户点一下旋转不会看到页面闪成空白/占位块。返回 True 表示尺寸变了。
        """
        w, h = self.canvas.model.display_size(self.ref)
        pw, ph = self.canvas.model.page_size(self.ref)
        if (abs(w - self._w) < 0.01 and abs(h - self._h) < 0.01
                and abs(pw - self._pw) < 0.01 and abs(ph - self._ph) < 0.01):
            return False
        self.prepareGeometryChange()
        self._w, self._h = w, h
        self._pw, self._ph = pw, ph
        self.update()
        self.update_backdrop()
        return True

    def page_rect_pt(self) -> QRectF:
        return QRectF(0.0, 0.0, self._w, self._h)

    # ---- 背面衬底（来源文档配色 / 图片页统一色 + 羽化边）----
    def source_index(self) -> int:
        return self._source_index

    def is_image_source(self) -> bool:
        return self._source_image

    def set_source_index(self, index: int, image: bool = False) -> None:
        self._source_index = int(index)
        self._source_image = bool(image)
        self.update_backdrop()

    def update_backdrop(self) -> None:
        """按当前来源序号/是否图片、缩放与主题刷新背面衬底的尺寸和颜色。"""
        if self._source_index < 0 and not self._source_image:
            if self._back.isVisible():
                self._back.setVisible(False)
            return
        from .theme import doc_color, image_source_color

        zoom = max(0.001, float(getattr(self.canvas, "zoom", 1.0)))
        page_rect = QRectF(0.0, 0.0, self._w, self._h)
        if self._source_image:
            # 图片页：固定统一色 + 羽化柔边（约 7px 屏幕宽，并在页边留 2px 实边）
            core = max(0.8, 2.0 / zoom)
            pad = core + max(2.5, 5.5 / zoom)
            self._back.set_style(page_rect, image_source_color(self.canvas.is_dark()),
                                 feather=True, pad=pad, core=core)
        else:
            # PDF 来源色：屏幕上始终约 4px 宽的一圈实色，缩小看也不会糊成一片
            pad = max(1.2, 4.0 / zoom)
            self._back.set_style(page_rect, doc_color(self._source_index, self.canvas.is_dark()),
                                 feather=False, pad=pad)
        self._back.setVisible(True)

    def set_selected(self, selected: bool) -> None:
        if selected != self._selected:
            self._selected = selected
            self.update()

    def is_selected(self) -> bool:
        return self._selected

    # ---- 位图 ----
    def reset_pixmap(self) -> None:
        self._pm = None
        self._pm_bucket = 0
        self._pm_version = -1
        self._pm_error = ""
        self.drop_detail()
        self.update()

    def pm_error(self) -> str:
        return self._pm_error

    def pm_bucket(self) -> int:
        return self._pm_bucket

    def pm_version(self) -> int:
        return self._pm_version

    def ensure_pixmap(self) -> bool:
        """确保当前档位位图到位。返回 True 表示做了渲染工作。"""
        canvas = self.canvas
        need = max(32.0, self._w * canvas.zoom * canvas.dpr())
        from .render import bucket_for  # 局部导入，避免循环

        bucket = bucket_for(need)
        version = canvas.model.ref_version(self.ref)
        if self._pm is not None and self._pm_bucket == bucket and self._pm_version == version:
            return False
        pm = canvas.cache.exact(self.ref.doc_id, self.ref.page_no, bucket, version)
        if pm is None:
            doc = canvas.model.doc_of(self.ref)
            if doc is None:
                self._pm_error = "文档已关闭"
                self.update()
                return False
            pm = canvas.render_page(doc, self.ref.page_no, bucket)
            if pm is not None:
                canvas.cache.store(self.ref.doc_id, self.ref.page_no, bucket, version, pm)
        if pm is None:
            # 渲染失败也要说清楚，否则页面上只剩一块深色，看着像"这页没了"
            if not self._pm_error:
                self._pm_error = "这一页渲染失败"
            self.update()
            return False
        self._pm = pm
        self._pm_bucket = bucket
        self._pm_version = version
        self._pm_error = ""
        self.update()
        return True

    # ---- 局部高清层 ----
    def drop_detail(self) -> None:
        if self._detail is not None or self._detail_rect is not None:
            self._detail = None
            self._detail_rect = None
            self._detail_ppp = 0.0
            self._detail_version = -1
            self.update()

    def detail_rect(self) -> QRectF | None:
        return self._detail_rect

    def detail_ppp(self) -> float:
        return self._detail_ppp

    def detail_version(self) -> int:
        return self._detail_version

    def set_detail(self, pm: QPixmap, rect_visual: QRectF, ppp: float, version: int) -> None:
        self._detail = pm
        self._detail_rect = QRectF(rect_visual)
        self._detail_ppp = float(ppp)
        self._detail_version = int(version)
        self.update()

    def needs_detail(self, zoom: float, dpr: float) -> bool:
        """整页位图已经不够密了（尤其被档位上限封顶时）才需要局部高清层。"""
        if self._pm is None:
            return False
        need = max(32.0, self._w * zoom * dpr)
        return self._pm.width() < need * 0.95

    def detail_covers(self, area: QRectF, ppp: float, version: int) -> bool:
        """已有高清块是否够用：版本对、区域包含、像素密度不小于需要的 95%。"""
        if self._detail is None or self._detail_rect is None:
            return False
        if self._detail_version != version:
            return False
        if self._detail_ppp < ppp * 0.95:
            return False
        return self._detail_rect.adjusted(-0.5, -0.5, 0.5, 0.5).contains(area)

    # ---- 绘制 ----
    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: D401
        rect = self.boundingRect()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        if self._pm is not None:
            painter.fillRect(rect, PAGE_BG)
            painter.save()
            painter.translate(self._w / 2.0, self._h / 2.0)
            if self.ref.rotate:
                painter.rotate(self.ref.rotate)
            target = QRectF(-self._pw / 2.0, -self._ph / 2.0, self._pw, self._ph)
            painter.drawPixmap(target, self._pm, QRectF(self._pm.rect()))
            # 高清层盖在同一视觉坐标位置上：放大时这一块是重新按屏幕像素密度渲的。
            # painter 此刻原点在页面中心（视觉坐标原点系是左上角），所以要减半宽高。
            if self._detail is not None and self._detail_rect is not None:
                r = self._detail_rect.translated(-self._pw / 2.0, -self._ph / 2.0)
                painter.drawPixmap(r, self._detail, QRectF(self._detail.rect()))
            painter.restore()
        else:
            painter.fillRect(rect, self.canvas.placeholder_bg())
            painter.setPen(self.canvas.placeholder_text())
            font = QFont()
            font.setPointSizeF(max(6.0, min(self._w, self._h) * 0.05))
            painter.setFont(font)
            try:
                index = self.canvas.model.index_of(self.ref.uid) + 1
            except Exception:  # noqa: BLE001
                index = 0
            head = f"第 {index} 页" if index else "这一页"
            if self._pm_error:
                painter.drawText(rect, Qt.AlignCenter,
                                 f"{head}没渲染出来\n{self._pm_error}\n按 F5 重新渲染")
            else:
                painter.drawText(rect, Qt.AlignCenter, f"{head}\n渲染中…")

        # 填写表单模式下的复选框叠层（V5，只在 form 模式下绘制）
        self.canvas.paint_form_overlay(painter, self.ref.uid)

        # 搜索命中高亮叠在页面内容之上（选中边框之下）
        self.canvas.paint_search_marks(painter, self.ref.uid)

        # 文字选区高亮叠在页面内容之上（V6.1，同样在选中边框之下）
        self.canvas.paint_text_selection(painter, self.ref.uid)

        pen = QPen(BORDER_SELECTED if self._selected else self.canvas.border_color())
        pen.setCosmetic(True)
        pen.setWidth(2 if self._selected else 1)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(rect)

    def itemChange(self, change, value):  # noqa: N802
        return super().itemChange(change, value)


class RedactBox(QGraphicsObject):
    """一个待应用的标密框：可移动、可拖边角缩放。"""

    # 手柄顺序：左上 上 右上 右 右下 下 左下 左
    HANDLES = ("tl", "t", "tr", "r", "br", "b", "bl", "l")

    def __init__(self, canvas, uid: str, rect: QRectF, page: PageItem) -> None:
        super().__init__(page)
        self.canvas = canvas
        self.uid = uid
        self.page = page
        self.selected = False
        self._rect = QRectF(rect).normalized()
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setAcceptHoverEvents(False)

    # ---- 几何 ----
    def rect_pt(self) -> QRectF:
        return QRectF(self._rect)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return self._rect.adjusted(-HANDLE_PT - 1, -HANDLE_PT - 1, HANDLE_PT + 1, HANDLE_PT + 1)

    def set_rect(self, rect: QRectF, notify: bool = True) -> None:
        rect = rect.normalized()
        bounds = self.page.page_rect_pt()
        x0 = max(bounds.left(), min(rect.left(), bounds.right() - MIN_BOX_PT))
        y0 = max(bounds.top(), min(rect.top(), bounds.bottom() - MIN_BOX_PT))
        x1 = min(bounds.right(), max(rect.right(), x0 + MIN_BOX_PT))
        y1 = min(bounds.bottom(), max(rect.bottom(), y0 + MIN_BOX_PT))
        new = QRectF(x0, y0, x1 - x0, y1 - y0)
        if new == self._rect:
            return
        self.prepareGeometryChange()
        self._rect = new
        self.update()
        if notify:
            self.canvas.mark_changed(self)

    def set_selected(self, selected: bool) -> None:
        if selected != self.selected:
            self.selected = selected
            self.update()

    # ---- 手柄 ----
    def handle_points(self) -> list[tuple[str, float, float]]:
        r = self._rect
        cx, cy = r.center().x(), r.center().y()
        return [
            ("tl", r.left(), r.top()), ("t", cx, r.top()), ("tr", r.right(), r.top()),
            ("r", r.right(), cy), ("br", r.right(), r.bottom()), ("b", cx, r.bottom()),
            ("bl", r.left(), r.bottom()), ("l", r.left(), cy),
        ]

    def hit_handle(self, pos) -> str | None:
        for name, hx, hy in self.handle_points():
            if abs(pos.x() - hx) <= HANDLE_HIT_PT and abs(pos.y() - hy) <= HANDLE_HIT_PT:
                return name
        return None

    # ---- 绘制 ----
    def paint(self, painter: QPainter, option, widget=None) -> None:
        painter.save()
        # 裁剪后页面变小：待应用涂黑框只绘制留在当前页面范围内的部分。
        painter.setClipRect(self.page.page_rect_pt())
        painter.setRenderHint(QPainter.Antialiasing, True)
        # 预览就按"真黑块"来画（留一点点透，方便确认压到了什么）
        painter.fillRect(self._rect, QColor(0, 0, 0, 215))

        pen = QPen(QColor("#FF5A5A") if not self.selected else QColor("#FFD166"))
        pen.setCosmetic(True)
        pen.setWidth(1)
        pen.setStyle(Qt.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(self._rect)

        if self.selected:
            painter.setPen(QPen(QColor("#FFD166"), 0))
            painter.setBrush(QBrush(QColor("#FFFFFF")))
            for _name, hx, hy in self.handle_points():
                painter.drawRect(QRectF(hx - HANDLE_PT, hy - HANDLE_PT, HANDLE_PT * 2, HANDLE_PT * 2))
        painter.restore()