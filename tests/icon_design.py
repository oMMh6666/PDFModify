"""图标设计稿（候选，先不接进程序）。

红底 + 粗体 PDF + 右侧斜放艺术 M。矢量绘制，每个尺寸独立按该尺寸重画，
放大不糊；导出 1024 主图 + 多尺寸检验拼图。

运行：.venv\\Scripts\\python.exe tests\\icon_design.py
"""

from __future__ import annotations

import os
import sys

# 注意：必须用真实 windows 平台——offscreen 插件下 Qt 字体库不加载，
# 所有字体回退成空字形（只画 .notdef 轮廓框）。这里不强制 offscreen。
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QLinearGradient,
                           QPainter, QPainterPath, QPen, QPixmap)

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "shots", "icon")
os.makedirs(OUT, exist_ok=True)

from PySide6.QtWidgets import QApplication

app = QApplication([])

S = 1024
PDF_FONT = "Arial Black"
M_FONT = "Segoe UI"
M_ANGLE = -12.0
GOLD = "#FFD24D"

import math

VARIANTS = {
    "A": {
        "bg": "#F1513F", "bg2": "#B71B16", "angle": -12.0,
        "pdf": "#FFFFFF", "m": "#FFD24D", "m_style": "thin",
    },
    "B": {
        "bg": "#F1513F", "bg2": "#B71B16", "angle": -12.0,
        "pdf": "#FFFFFF", "m": "#FFE08A", "m_style": "thin",
    },
    "C": {
        "bg": "#F1513F", "bg2": "#B71B16", "angle": -12.0,
        "pdf": "#FFFFFF", "m": "#F0B429", "m_style": "thin",
    },
    "D": {
        "bg": "#F1513F", "bg2": "#B71B16", "angle": -16.0,
        "pdf": "#FFFFFF", "m": "#FFD24D", "m_style": "thin",
    },
    "E": {
        "bg": "#F1513F", "bg2": "#B71B16", "angle": -12.0,
        "pdf": "#FFFFFF", "m": "#FFD24D", "m_style": "thin", "m_big": True,
    },
}


def _measure(font: QFont, text: str) -> tuple[int, int, int]:
    fm = QFontMetrics(font)
    return fm.horizontalAdvance(text), fm.height(), fm.ascent()


def render(variant: str, size: int) -> QPixmap:
    cfg = VARIANTS[variant]
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    scale = size / S
    radius = size * 0.215

    # 红底（圆角方形）
    p.setPen(Qt.NoPen)
    if cfg["bg2"]:
        grad = QLinearGradient(0, 0, size, size)
        grad.setColorAt(0.0, QColor(cfg["bg"]))
        grad.setColorAt(1.0, QColor(cfg["bg2"]))
        p.setBrush(QBrush(grad))
    else:
        p.setBrush(QBrush(QColor(cfg["bg"])))
    p.drawRoundedRect(QRectF(0, 0, size, size), radius, radius)

    # PDF 字
    pdf_font = QFont(PDF_FONT)
    pdf_font.setPixelSize(int(300 * scale))
    pdf_font.setBold(True)
    m_font = QFont(M_FONT)
    m_big = cfg.get("m_big", False)
    m_font.setPixelSize(int((520 if m_big else 470) * scale))
    m_font.setWeight(QFont.Weight.Normal)

    # 自适应：总宽超出画布 84% 时等比缩小字号；gap 收紧，整组向中心聚拢
    gap = 10 * scale
    pw, ph, pascent = _measure(pdf_font, "PDF")
    mw, mh, mascent = _measure(m_font, "M")
    ang = math.radians(cfg["angle"])
    # 旋转后 M 的水平投影宽度，防止出血
    proj_w = mw * math.cos(ang) + mh * abs(math.sin(ang))
    avail = size * 0.84
    total = pw + gap + proj_w
    if total > avail:
        k = avail / total
        pdf_font.setPixelSize(int(pdf_font.pixelSize() * k))
        m_font.setPixelSize(int(m_font.pixelSize() * k))
        pw, ph, pascent = _measure(pdf_font, "PDF")
        mw, mh, mascent = _measure(m_font, "M")
        proj_w = mw * math.cos(ang) + mh * abs(math.sin(ang))
        total = pw + gap + proj_w

    center = size / 2
    # Arial Black 行距偏大，字形视觉重心偏下，整体上移补偿
    y_shift = -0.03 * size

    pdf_x = center - total / 2
    pdf_rect = QRectF(pdf_x, (size - ph) / 2 + y_shift, pw, ph)
    pdf_color = QColor(cfg["pdf"])
    p.setFont(pdf_font)
    p.setPen(pdf_color)
    p.setBrush(QBrush(pdf_color))
    p.drawText(pdf_rect, Qt.AlignHCenter | Qt.AlignVCenter, "PDF")

    # 右侧斜 M
    m_cx = center + total / 2 - proj_w / 2
    m_cy = size / 2 + y_shift - 0.015 * size
    m_color = QColor(cfg["m"])
    p.save()
    p.translate(m_cx, m_cy)
    p.rotate(cfg["angle"])

    if cfg["m_style"] == "outline":
        path = QPainterPath()
        baseline = mascent - mh / 2
        path.addText(QPointF(-mw / 2, baseline), m_font, "M")
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(m_color, 14 * scale, Qt.SolidLine, Qt.SquareCap, Qt.RoundJoin))
        p.drawPath(path)
    else:
        m_rect = QRectF(-mw / 2, -mh / 2, mw, mh)
        p.setFont(m_font)
        p.setPen(m_color)
        p.setBrush(QBrush(m_color))
        p.drawText(m_rect, Qt.AlignHCenter | Qt.AlignVCenter, "M")
    p.restore()

    p.end()
    return pm


def main() -> int:
    # 1024 主图
    for name in VARIANTS:
        pm = render(name, S)
        pm.save(os.path.join(OUT, f"icon_{name}_1024.png"))
        print(f"  主图 {name} -> icon_{name}_1024.png")

    # 变体对比横排（256px，标注 A~E）
    labels = list(VARIANTS.keys())
    cell = 320
    label_h = 56
    cmp = QPixmap(cell * len(labels), cell + label_h)
    cmp.fill(QColor("#2A2C30"))
    cp = QPainter(cmp)
    cp.setRenderHint(QPainter.Antialiasing, True)
    for i, name in enumerate(labels):
        icon = render(name, 256)
        x = i * cell + (cell - 256) // 2
        y = (cell - 256) // 2
        cp.drawPixmap(x, y, icon)
        font = QFont("Segoe UI"); font.setPixelSize(28); font.setBold(True)
        cp.setFont(font); cp.setPen(QColor("#E6E9EE"))
        cp.drawText(QRectF(i * cell, cell, cell, label_h),
                    Qt.AlignHCenter | Qt.AlignVCenter, name)
    cp.end()
    cmp.save(os.path.join(OUT, "icon_compare.png"))
    print("  变体对比 -> icon_compare.png")

    # 多尺寸检验拼图（A 版）
    sizes = [16, 24, 32, 48, 64, 96, 128, 256]
    canvas_w = cell * len(sizes)
    canvas_h = cell + label_h
    canvas = QPixmap(canvas_w, canvas_h)
    canvas.fill(QColor("#2A2C30"))
    cp = QPainter(canvas)
    cp.setRenderHint(QPainter.Antialiasing, True)
    for i, size in enumerate(sizes):
        icon = render("A", size)
        x = i * cell + (cell - size) // 2
        y = (cell - size) // 2
        cp.drawPixmap(x, y, icon)
        font = QFont("Segoe UI"); font.setPixelSize(26)
        cp.setFont(font); cp.setPen(QColor("#E6E9EE"))
        cp.drawText(QRectF(i * cell, cell, cell, label_h),
                    Qt.AlignHCenter | Qt.AlignVCenter, f"{size}px")
    cp.end()
    canvas.save(os.path.join(OUT, "icon_A_sizes.png"))
    print(f"  尺寸拼图 -> icon_A_sizes.png")
    print(f"输出目录：{OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())