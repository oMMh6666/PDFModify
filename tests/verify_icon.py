"""核对接入后的图标：运行时 app_icon() 与 ICO 内嵌各尺寸，拼对比图。真实平台运行。"""
from __future__ import annotations

import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QFont, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from pdfmodify.icons import app_icon

app = QApplication([])

OUT = os.path.join(ROOT, "tests", "shots", "icon")
os.makedirs(OUT, exist_ok=True)

sizes = [16, 24, 32, 48, 64, 96, 128, 256]
cell, label_h = 320, 56
canvas = QPixmap(cell * len(sizes), cell + label_h)
canvas.fill(__import__("PySide6.QtGui", fromlist=["QColor"]).QColor("#2A2C30"))
cp = QPainter(canvas)
cp.setRenderHint(QPainter.Antialiasing, True)
icon = app_icon()
for i, size in enumerate(sizes):
    pm = icon.pixmap(size, size)
    cp.drawPixmap(i * cell + (cell - size) // 2, (cell - size) // 2, pm)
    f = QFont("Segoe UI"); f.setPixelSize(26)
    cp.setFont(f); cp.setPen(__import__("PySide6.QtGui", fromlist=["QColor"]).QColor("#E6E9EE"))
    cp.drawText(QRectF(i * cell, cell, cell, label_h), Qt.AlignHCenter | Qt.AlignVCenter, f"{size}px")
cp.end()
canvas.save(os.path.join(OUT, "app_icon_runtime.png"))

# 解析 ICO 内嵌 PNG 尺寸
ico_path = os.path.join(ROOT, "assets", "app.ico")
data = open(ico_path, "rb").read()
_, _, count = struct.unpack("<HHH", data[:6])
print(f"ICO entries={count}, bytes={len(data)}")
for i in range(count):
    off = 6 + 16 * i
    w, h = data[off], data[off + 1]
    dim = 256 if w == 0 else w
    print(f"  entry {i}: {dim}px")
print("saved runtime ->", OUT)
