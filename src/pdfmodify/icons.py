"""程序内绘制的矢量图标（不依赖外部资源，打包体积不增加）。

同一套图标在深色/浅色主题下重新着色，所以 make_icon(name, theme) 每次新画。
"""

from __future__ import annotations

import math
import os

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QIcon, QPainter,
                           QPainterPath, QPen, QPixmap, QLinearGradient)

from . import paths

SIZE = 64


def _pen(color: QColor, width: float = 5.0) -> QPen:
    pen = QPen(color, width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    return pen


def _arrow(painter: QPainter, tip: QPointF, direction: QPointF,
           length: float, spread: float, brush: QBrush) -> None:
    length_vec = math.hypot(direction.x(), direction.y()) or 1.0
    ux, uy = direction.x() / length_vec, direction.y() / length_vec
    px, py = -uy, ux
    base = QPointF(tip.x() - ux * length, tip.y() - uy * length)
    path = QPainterPath(tip)
    path.lineTo(base.x() + px * spread, base.y() + py * spread)
    path.lineTo(base.x() - px * spread, base.y() - py * spread)
    path.closeSubpath()
    painter.setPen(Qt.NoPen)
    painter.setBrush(brush)
    painter.drawPath(path)


def _rotate(painter: QPainter, color: QColor, clockwise: bool) -> None:
    """旋转 90°：左上角圆弧 + 切向箭头，右下角 "90°" 标注（互不压叠）。"""
    r, cx, cy = 12.5, 23.0, 21.0
    rect = QRectF(cx - r, cy - r, 2 * r, 2 * r)
    painter.setPen(_pen(color, 4.6))
    painter.setBrush(Qt.NoBrush)
    if clockwise:
        painter.drawArc(rect, 130 * 16, -250 * 16)
        end_deg = 130 - 250
        direction = QPointF(math.sin(math.radians(end_deg)), math.cos(math.radians(end_deg)))
    else:
        painter.drawArc(rect, 50 * 16, 250 * 16)
        end_deg = 50 + 250
        direction = QPointF(-math.sin(math.radians(end_deg)), -math.cos(math.radians(end_deg)))
    ang = math.radians(end_deg)
    tip = QPointF(cx + r * math.cos(ang), cy - r * math.sin(ang))
    _arrow(painter, tip, direction, 10, 6.5, QBrush(color))

    font = QFont("Segoe UI")
    font.setPixelSize(22)
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QPen(color))
    painter.drawText(QRectF(24, 34, 38, 26),
                     Qt.AlignRight | Qt.AlignVCenter, "90°")


def _history(painter: QPainter, color: QColor, mirror: bool = False) -> None:
    """撤销/重做：扁半圆弧 + 朝下的箭头（↩ / ↪）。

    刻意和旋转图标区分：这里不是整圈圆环、也没有 90° 标注，箭头是朝下的。
    """
    r, cx, cy = 15.0, 32.0, 29.0
    rect = QRectF(cx - r, cy - r, 2 * r, 2 * r)
    painter.setPen(_pen(color, 4.6))
    painter.setBrush(Qt.NoBrush)
    painter.drawArc(rect, 0, 180 * 16)          # 只画上半圈
    left_x, right_x = cx - r, cx + r
    tail = 12.0
    if mirror:
        painter.drawLine(QPointF(left_x, cy), QPointF(left_x, cy + tail))
        _arrow(painter, QPointF(right_x, cy + tail), QPointF(0, 1), 12, 7, QBrush(color))
    else:
        painter.drawLine(QPointF(right_x, cy), QPointF(right_x, cy + tail))
        _arrow(painter, QPointF(left_x, cy + tail), QPointF(0, 1), 12, 7, QBrush(color))


def _draw(name: str, painter: QPainter, color: QColor) -> None:
    painter.setBrush(Qt.NoBrush)
    painter.setPen(_pen(color, 5.0))

    if name == "open":
        path = QPainterPath(QPointF(10, 22))
        path.lineTo(10, 48)
        path.lineTo(54, 48)
        path.lineTo(54, 26)
        path.lineTo(30, 26)
        path.lineTo(24, 19)
        path.lineTo(10, 19)
        path.closeSubpath()
        painter.drawPath(path)

    elif name == "save":
        painter.drawLine(QPointF(32, 12), QPointF(32, 40))
        painter.drawLine(QPointF(20, 28), QPointF(32, 40))
        painter.drawLine(QPointF(44, 28), QPointF(32, 40))
        path = QPainterPath(QPointF(12, 36))
        path.lineTo(12, 52)
        path.lineTo(52, 52)
        path.lineTo(52, 36)
        painter.drawPath(path)

    elif name == "rotate_left":
        _rotate(painter, color, False)
    elif name == "rotate_right":
        _rotate(painter, color, True)
    elif name == "undo":
        _history(painter, color, False)
    elif name == "redo":
        _history(painter, color, True)

    elif name == "delete":
        painter.drawLine(QPointF(12, 20), QPointF(52, 20))
        painter.drawLine(QPointF(24, 20), QPointF(24, 13))
        painter.drawLine(QPointF(40, 20), QPointF(40, 13))
        painter.drawLine(QPointF(24, 13), QPointF(40, 13))
        path = QPainterPath(QPointF(17, 20))
        path.lineTo(20, 52)
        path.lineTo(44, 52)
        path.lineTo(47, 20)
        painter.drawPath(path)
        painter.drawLine(QPointF(28, 28), QPointF(29, 44))
        painter.drawLine(QPointF(36, 28), QPointF(35, 44))

    elif name == "nup":
        for x in (12, 34):
            for y in (12, 34):
                painter.drawRect(QRectF(x, y, 18, 18))

    elif name == "split":
        # 一张纸 + 中间虚线切缝（把一页按行列切成多张）
        painter.drawRect(QRectF(13, 10, 38, 44))
        cut = _pen(color, 3.2)
        cut.setStyle(Qt.DashLine)
        painter.setPen(cut)
        painter.drawLine(QPointF(32, 11), QPointF(32, 53))
        painter.drawLine(QPointF(14, 32), QPointF(50, 32))

    elif name == "crop":
        # 与 Word 裁剪图标一致的两道交错直角裁切标记
        painter.drawLine(QPointF(18, 9), QPointF(18, 42))
        painter.drawLine(QPointF(18, 42), QPointF(55, 42))
        painter.drawLine(QPointF(9, 22), QPointF(46, 22))
        painter.drawLine(QPointF(46, 22), QPointF(46, 55))
        # 交叠处两小段提示“可裁剪”
        inner = _pen(color, 3.0)
        painter.setPen(inner)
        painter.drawLine(QPointF(25, 22), QPointF(25, 35))
        painter.drawLine(QPointF(25, 35), QPointF(38, 35))

    elif name == "print":
        # 上方纸页 + 机身 + 下方出纸托盘
        painter.drawRect(QRectF(22, 10, 20, 18))
        painter.drawRect(QRectF(16, 26, 32, 16))
        painter.drawRect(QRectF(22, 40, 20, 12))
        painter.drawLine(QPointF(22, 33), QPointF(42, 33))

    elif name == "redact":
        painter.drawRect(QRectF(14, 10, 36, 44))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(color))
        painter.drawRect(QRectF(18, 24, 28, 14))

    elif name == "annot":
        # 标注：页面外框 + 一支斜放的笔
        painter.drawRect(QRectF(12, 10, 40, 44))
        pen = _pen(color, 3.6)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.drawLine(QPointF(20, 44), QPointF(23, 34))
        painter.drawLine(QPointF(23, 34), QPointF(40, 17))
        painter.drawLine(QPointF(40, 17), QPointF(46, 23))
        painter.drawLine(QPointF(46, 23), QPointF(29, 40))
        painter.drawLine(QPointF(29, 40), QPointF(20, 44))

    elif name == "watermark":
        # 水印：页面外框 + 页内多块斜向重复的短水印笔画
        painter.drawRect(QRectF(12, 10, 40, 44))
        inner = _pen(color, 4.0)
        painter.setPen(inner)
        for x0, y0 in ((18, 31), (31, 27), (20, 45), (33, 41)):
            painter.drawLine(QPointF(x0, y0), QPointF(x0 + 10, y0 - 10))

    elif name == "form":
        # 填写表单：一张表单纸 + 勾选框（已打勾）+ 输入框里的光标
        painter.drawRect(QRectF(12, 9, 40, 46))
        inner = _pen(color, 3.2)
        painter.setPen(inner)
        painter.drawRect(QRectF(18, 16, 11, 10))
        painter.drawLine(QPointF(20.5, 21), QPointF(22.8, 23.6))
        painter.drawLine(QPointF(22.8, 23.6), QPointF(26.6, 18.4))
        painter.drawLine(QPointF(33, 21), QPointF(46, 21))
        painter.drawRect(QRectF(18, 32, 28, 14))
        caret = _pen(color, 3.0)
        painter.setPen(caret)
        painter.drawLine(QPointF(23, 35.5), QPointF(23, 42.5))
        painter.drawLine(QPointF(21.2, 35.5), QPointF(24.8, 35.5))
        painter.drawLine(QPointF(21.2, 42.5), QPointF(24.8, 42.5))

    elif name == "sign":
        # 签名：页面外框 + 手写签名连笔 + 底部签字横线
        painter.drawRect(QRectF(12, 10, 40, 44))
        pen = _pen(color, 3.6)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        path = QPainterPath(QPointF(18, 39))
        path.cubicTo(QPointF(22, 29), QPointF(26, 45), QPointF(31, 36))
        path.cubicTo(QPointF(35, 30), QPointF(39, 44), QPointF(46, 33))
        painter.drawPath(path)
        underline = _pen(color, 3.0)
        painter.setPen(underline)
        painter.drawLine(QPointF(18, 47), QPointF(46, 47))

    elif name == "zoom_in" or name == "zoom_out":
        painter.drawEllipse(QRectF(12, 12, 28, 28))
        painter.drawLine(QPointF(38, 38), QPointF(52, 52))
        painter.drawLine(QPointF(19, 26), QPointF(33, 26))
        if name == "zoom_in":
            painter.drawLine(QPointF(26, 19), QPointF(26, 33))

    elif name == "find":
        # 查找：放大镜 + 镜片里两行"文字"，和放大/缩小（镜片里是 +/-）区分开
        painter.drawEllipse(QRectF(11, 11, 30, 30))
        painter.drawLine(QPointF(37, 37), QPointF(53, 53))
        lines = _pen(color, 3.4)
        painter.setPen(lines)
        painter.drawLine(QPointF(19, 23), QPointF(34, 23))
        painter.drawLine(QPointF(19, 30), QPointF(29, 30))

    elif name == "fit":
        painter.drawRect(QRectF(14, 11, 36, 42))
        painter.setBrush(QBrush(color))
        painter.setPen(Qt.NoPen)
        for cx, cy in ((14, 11), (50, 11), (14, 53), (50, 53)):
            painter.drawRect(QRectF(cx - 4, cy - 2, 8, 4))

    elif name == "extract":
        painter.drawRect(QRectF(12, 14, 23, 36))
        painter.drawLine(QPointF(30, 34), QPointF(52, 34))
        painter.drawLine(QPointF(44, 26), QPointF(52, 34))
        painter.drawLine(QPointF(44, 42), QPointF(52, 34))

    elif name == "assoc_on":
        # 文件菜单「PDF 已关联本程序」：绿色对勾
        painter.setPen(_pen(color, 7.0))
        painter.drawLine(QPointF(14, 34), QPointF(26, 46))
        painter.drawLine(QPointF(26, 46), QPointF(51, 18))

    elif name == "assoc_off":
        # 文件菜单「未关联」：红色叉
        painter.setPen(_pen(color, 7.0))
        painter.drawLine(QPointF(18, 18), QPointF(46, 46))
        painter.drawLine(QPointF(46, 18), QPointF(18, 46))

    elif name == "about":
        painter.drawEllipse(QRectF(12, 12, 40, 40))
        painter.drawLine(QPointF(32, 29), QPointF(32, 44))
        painter.setBrush(QBrush(color))
        painter.drawEllipse(QRectF(29, 19, 6, 6))

    else:  # 兜底：一个圆点
        painter.setBrush(QBrush(color))
        painter.drawEllipse(QRectF(24, 24, 16, 16))


def icon_color(theme: str, disabled: bool = False) -> QColor:
    if str(theme).lower() == "light":
        return QColor("#333A42")
    if disabled:
        # 显式给深色模式的禁用态用更暗的灰：Qt 自动灰度会把 #D8DCE2 只压到 #C0C1C4，
        # 在深色工具栏上几乎和可用图标一样亮。浅色仍交给 Qt 默认灰度（观感已合适）。
        from .theme import colors
        return QColor(colors(theme)["text_disabled"])
    return QColor("#D8DCE2")


def _render_icon(name: str, theme: str, disabled: bool = False) -> QPixmap:
    # 按 2 倍像素绘制（128px 源图缩到 17~20px 显示），小字与细线才不发糊
    scale = 2.0
    side = int(SIZE * scale)
    pm = QPixmap(side, side)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.TextAntialiasing, True)
    painter.scale(scale, scale)
    color = icon_color(theme, disabled)
    if not disabled:
        from .theme import colors
        if name == "assoc_on":
            color = QColor(colors(theme)["ok_muted"])
        elif name == "assoc_off":
            color = QColor(colors(theme)["danger_muted"])
    _draw(name, painter, color)
    painter.end()
    return pm


def make_icon(name: str, theme: str = "dark") -> QIcon:
    icon = QIcon(_render_icon(name, theme))
    if str(theme).lower() != "light":
        icon.addPixmap(_render_icon(name, theme, disabled=True), QIcon.Disabled, QIcon.Off)
    return icon


# 定稿图标参数（与 tests/icon_design_pdf.py 的 A 版一致）
_APP_BG = ("#F1513F", "#B71B16")     # 对角红渐变
_APP_WHITE = "#FFFFFF"
_APP_GOLD = "#FFD24D"                 # 亮金（D/F）
_APP_FONT = "Arial Black"
# A 版布局：P 居左（白，右对齐贴分界），D 右上 / F 右下（金，左对齐贴分界）
_APP_PAD = 0.12
_APP_GAP = 0.015
_APP_LEFT = 0.50
_APP_DF_FIT = 1.0
_APP_WIDE = 1.12                      # 横向拉宽系数


def _fit_app_font(letter: str, box_w: float, box_h: float, start: int) -> QFont:
    fs = start
    while fs > 24:
        f = QFont(_APP_FONT)
        f.setPixelSize(int(fs))
        f.setBold(True)
        fm = QFontMetrics(f)
        if fm.height() <= box_h and fm.horizontalAdvance(letter) <= box_w:
            return f
        fs -= 12
    f = QFont(_APP_FONT)
    f.setPixelSize(24)
    f.setBold(True)
    return f


def _draw_app_fill(p: QPainter, letter: str, rect: QRectF, color: QColor,
                   start: int, fit: float = 1.0, align: str = "center",
                   stretch_x: float = 1.0) -> None:
    """路径纵向撑满 rect 高度，stretch_x 横向拉宽；align 控制水平对齐。"""
    box_w = rect.width() * fit
    f = _fit_app_font(letter, box_w, rect.height(), start)
    fm = QFontMetrics(f)
    path = QPainterPath()
    path.addText(QPointF(0, fm.ascent()), f, letter)
    box = path.boundingRect()
    sy = rect.height() / box.height()

    if align == "left":
        hx, bx = rect.left(), box.left()
    elif align == "right":
        hx, bx = rect.right(), box.right()
    else:
        hx, bx = rect.center().x(), box.center().x()

    p.save()
    p.translate(hx, rect.center().y())
    p.scale(stretch_x, sy)
    p.translate(-bx, -box.center().y())
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(color))
    p.drawPath(path)
    p.restore()


def _paint_app_icon(painter: QPainter, size: int) -> None:
    """定稿图标：渐变红底 + 白 P（左）+ 金 D/F（右上/右下）。

    按 size 矢量重画，任何尺寸都不糊；ICO 导出与运行时窗口图标共用这套绘制。
    """
    radius = size * 0.215

    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor(_APP_BG[0]))
    grad.setColorAt(1.0, QColor(_APP_BG[1]))
    painter.setPen(Qt.NoPen)
    painter.setBrush(QBrush(grad))
    painter.drawRoundedRect(QRectF(0, 0, size, size), radius, radius)

    pad = _APP_PAD * size
    gap = _APP_GAP * size
    top = 0.15 * size
    bottom = 0.85 * size
    H = bottom - top
    W = size - 2 * pad
    left_w = _APP_LEFT * W
    right_w = W - gap - left_w

    white = QColor(_APP_WHITE)
    gold = QColor(_APP_GOLD)

    # 左列：P，右对齐贴列分界
    p_rect = QRectF(pad, top, left_w, H)
    _draw_app_fill(painter, "P", p_rect, white, 500, align="right", stretch_x=_APP_WIDE)

    # 右列：D 上 / F 下，左对齐贴列分界；各自撑满半行，中间只留一点空隙
    rx = pad + left_w + gap
    row_gap = 0.025 * size
    row_h = (H - row_gap) / 2
    d_rect = QRectF(rx, top, right_w, row_h)
    f_rect = QRectF(rx, top + row_h + row_gap, right_w, row_h)
    _draw_app_fill(painter, "D", d_rect, gold, 300, _APP_DF_FIT, align="left", stretch_x=_APP_WIDE)
    _draw_app_fill(painter, "F", f_rect, gold, 300, _APP_DF_FIT, align="left", stretch_x=_APP_WIDE)


_APP_ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)


_APP_ICON_CACHE: QIcon | None = None


def app_icon() -> QIcon:
    """窗口/任务栏图标：锚点图导出的红底 + 白 P + 金 D/F。

    优先用 assets\\app_icon_<size>.png（打包时已按尺寸单独出图、小尺寸做过内收和
    锐化），直接贴进去，不让 Qt 再插值一次；找不到资源才退回矢量画法。
    V7：结果缓存复用——main 里设置应用图标和主窗口 setWindowIcon 会各要一次，
    之前每次都重新读 10 张 PNG（约 11ms×2），现在只读一次。
    """
    global _APP_ICON_CACHE
    if _APP_ICON_CACHE is not None:
        return _APP_ICON_CACHE
    icon = QIcon()
    loaded = 0
    for size in _APP_ICON_SIZES:
        path = paths.resource("assets", f"app_icon_{size}.png")
        if not os.path.isfile(path):
            continue
        pm = QPixmap(path)
        if pm.isNull():
            continue
        if pm.width() != size:
            pm = pm.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        icon.addPixmap(pm)
        loaded += 1
    if loaded:
        _APP_ICON_CACHE = icon
        return icon

    size = 256
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.TextAntialiasing, True)
    _paint_app_icon(painter, size)
    painter.end()
    icon = QIcon(pm)
    _APP_ICON_CACHE = icon
    return icon