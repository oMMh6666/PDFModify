"""PDF 字母组合图标候选（P 左 / D 右上 / F 右下），先不接进程序。

红渐变底保留；去掉 M。三字母 Arial Black 粗白，撑满框，保证任务栏小尺寸可辨。
矢量绘制，每个尺寸独立重画，放大不糊。

运行：.venv\\Scripts\\python.exe tests\\icon_design_pdf.py
"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QLinearGradient,
                           QPainter, QPainterPath, QPixmap)
from PySide6.QtWidgets import QApplication

app = QApplication([])

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "shots", "icon")
os.makedirs(OUT, exist_ok=True)

S = 1024
FONT = "Arial Black"
BG = ("#F1513F", "#B71B16")
WHITE = "#FFFFFF"
GOLD = "#FFD24D"

VARIANTS = {
    "A": {"pdf": WHITE, "df": GOLD, "gap": 0.015, "pad": 0.12, "left": 0.50, "dffit": 1.0, "wide": 1.12},
    "B": {"pdf": WHITE, "df": WHITE, "gap": 0.015, "pad": 0.12, "left": 0.50, "dffit": 1.0, "wide": 1.12},
    "C": {"pdf": WHITE, "df": GOLD, "gap": 0.012, "pad": 0.11, "left": 0.55, "dffit": 1.0, "wide": 1.16},
    "D": {"pdf": WHITE, "df": GOLD, "gap": 0.03, "pad": 0.13, "left": 0.46, "dffit": 0.9, "wide": 1.0},
}


def _fit_font(letter: str, box_w: float, box_h: float, start: int) -> QFont:
    fs = start
    while fs > 24:
        f = QFont(FONT)
        f.setPixelSize(int(fs))
        f.setBold(True)
        fm = QFontMetrics(f)
        if fm.height() <= box_h and fm.horizontalAdvance(letter) <= box_w:
            return f
        fs -= 12
    f = QFont(FONT)
    f.setPixelSize(24)
    f.setBold(True)
    return f


def _draw_fill(p: QPainter, letter: str, rect: QRectF, color: QColor, start: int,
               fit: float = 1.0, align: str = "center", stretch_x: float = 1.0) -> None:
    """按宽度 fit 字号，路径纵向拉伸撑满 rect 高度；stretch_x 横向再拉宽。

    align: 水平对齐方式（center/left/right）。分列排布时 P 右对齐、DF 左对齐，
    让中间只剩列间距，避免各自居中留下的内侧留白在大尺寸下被放大。
    """
    box_w = rect.width() * fit
    f = _fit_font(letter, box_w, rect.height(), start)
    fm = QFontMetrics(f)
    path = QPainterPath()
    path.addText(QPointF(0, fm.ascent()), f, letter)
    box = path.boundingRect()
    sy = rect.height() / box.height()

    if align == "left":
        hx = rect.left()
        bx = box.left()
    elif align == "right":
        hx = rect.right()
        bx = box.right()
    else:
        hx = rect.center().x()
        bx = box.center().x()

    p.save()
    p.translate(hx, rect.center().y())
    p.scale(stretch_x, sy)
    p.translate(-bx, -box.center().y())
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(color))
    p.drawPath(path)
    p.restore()


def render(variant: str, size: int) -> QPixmap:
    cfg = VARIANTS[variant]
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    scale = size / S
    radius = size * 0.215

    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor(BG[0]))
    grad.setColorAt(1.0, QColor(BG[1]))
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(grad))
    p.drawRoundedRect(QRectF(0, 0, size, size), radius, radius)

    pad = cfg["pad"] * size
    gap = cfg["gap"] * size
    top = 0.15 * size
    bottom = 0.85 * size
    H = bottom - top
    W = size - 2 * pad
    left_w = cfg["left"] * W
    right_w = W - gap - left_w

    # 左列：P，右对齐贴列分界
    p_rect = QRectF(pad, top, left_w, H)
    _draw_fill(p, "P", p_rect, QColor(cfg["pdf"]), 500, align="right", stretch_x=cfg["wide"])

    # 右列：D 上 / F 下，左对齐贴列分界；各自撑满半行，中间只留一点空隙
    rx = pad + left_w + gap
    row_gap = 0.025 * size
    row_h = (H - row_gap) / 2
    d_rect = QRectF(rx, top, right_w, row_h)
    f_rect = QRectF(rx, top + row_h + row_gap, right_w, row_h)
    _draw_fill(p, "D", d_rect, QColor(cfg["df"]), 300, cfg["dffit"], align="left", stretch_x=cfg["wide"])
    _draw_fill(p, "F", f_rect, QColor(cfg["df"]), 300, cfg["dffit"], align="left", stretch_x=cfg["wide"])

    p.end()
    return pm


def main() -> int:
    for name in VARIANTS:
        render(name, S).save(os.path.join(OUT, f"pdf_{name}_1024.png"))
        print(f"  主图 {name}")

    # 变体对比
    labels = list(VARIANTS.keys())
    cell, label_h = 320, 56
    cmp = QPixmap(cell * len(labels), cell + label_h)
    cmp.fill(QColor("#2A2C30"))
    cp = QPainter(cmp)
    cp.setRenderHint(QPainter.Antialiasing, True)
    for i, name in enumerate(labels):
        icon = render(name, 256)
        cp.drawPixmap(i * cell + (cell - 256) // 2, (cell - 256) // 2, icon)
        f = QFont("Segoe UI"); f.setPixelSize(28); f.setBold(True)
        cp.setFont(f); cp.setPen(QColor("#E6E9EE"))
        cp.drawText(QRectF(i * cell, cell, cell, label_h), Qt.AlignHCenter | Qt.AlignVCenter, name)
    cp.end()
    cmp.save(os.path.join(OUT, "pdf_compare.png"))

    # 多尺寸拼图（A 版）
    sizes = [16, 24, 32, 48, 64, 96, 128, 256]
    canvas = QPixmap(cell * len(sizes), cell + label_h)
    canvas.fill(QColor("#2A2C30"))
    cp = QPainter(canvas)
    cp.setRenderHint(QPainter.Antialiasing, True)
    for i, size in enumerate(sizes):
        icon = render("A", size)
        cp.drawPixmap(i * cell + (cell - size) // 2, (cell - size) // 2, icon)
        f = QFont("Segoe UI"); f.setPixelSize(26)
        cp.setFont(f); cp.setPen(QColor("#E6E9EE"))
        cp.drawText(QRectF(i * cell, cell, cell, label_h), Qt.AlignHCenter | Qt.AlignVCenter, f"{size}px")
    cp.end()
    canvas.save(os.path.join(OUT, "pdf_A_sizes.png"))
    print(f"输出目录：{OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
