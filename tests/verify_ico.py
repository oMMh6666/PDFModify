"""校验导出的 app.ico：从 ICO 加载各尺寸拼一张预览图（真实平台）。"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

app = QApplication([])
ICON = os.path.join(ROOT, "assets", "app.ico")
SIZES = [16, 24, 32, 48, 64, 96, 128, 256]
icon = QIcon(ICON)
cell, label_h = 300, 50
canvas = QPixmap(cell * len(SIZES), cell + label_h)
canvas.fill(Qt.GlobalColor.darkGray)
cp = QPainter(canvas)
for i, s in enumerate(SIZES):
    pm = icon.pixmap(s, s)
    x = i * cell + (cell - s) // 2
    y = (cell - s) // 2
    cp.drawPixmap(x, y, pm)
    f = QFont("Segoe UI"); f.setPixelSize(24)
    cp.setFont(f); cp.setPen(Qt.GlobalColor.white)
    cp.drawText(QRectF(i * cell, cell, cell, label_h), Qt.AlignHCenter | Qt.AlignVCenter, f"{s}px")
cp.end()
out = os.path.join(ROOT, "tests", "shots", "icon", "ico_verify.png")
canvas.save(out)
print("saved", out, "available=", icon.availableSizes().__len__())
