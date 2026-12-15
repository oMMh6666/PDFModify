"""真实平台导出工具栏图标检查图（含 20px 实际显示尺寸）。"""
import os
import sys

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtGui import QColor, QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify import icons  # noqa: E402

app = QApplication(sys.argv)
out_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots")

names = ["undo", "redo", "rotate_left", "rotate_right", "open", "save", "print", "delete",
         "extract", "nup", "redact", "zoom_in", "zoom_out", "fit", "theme", "about"]
cell, pad = 110, 12
cols = 5
rows = (len(names) + cols - 1) // cols
W = cols * (cell + pad) + pad
H = rows * (cell + pad) + pad
sheet = QPixmap(W, H)
sheet.fill(QColor("#202226"))
p = QPainter(sheet)
p.setRenderHint(QPainter.Antialiasing, True)
for index, name in enumerate(names):
    row, col = divmod(index, cols)
    x = pad + col * (cell + pad)
    y = pad + row * (cell + pad)
    p.fillRect(QRectF(x, y, cell, cell), QColor("#2A2D31"))
    icons.make_icon(name, "dark").paint(p, x + 10, y + 10, cell - 20, cell - 20)
p.end()
sheet.save(os.path.join(out_dir, "icons_check_big.png"))
print("big", sheet.width(), sheet.height())

# 20px 实际显示尺寸（放大 5 倍看清）
line = QPixmap(26 * len(names) + 12, 52)
line.fill(QColor("#202226"))
p = QPainter(line)
for index, name in enumerate(names):
    icons.make_icon(name, "dark").paint(p, 6 + index * 26, 14, 24, 24)
p.end()
line.save(os.path.join(out_dir, "icons_check_20px.png"))
print("20px row", line.width(), line.height())

# 单独放大 20px 那一排
line.scaled(line.width() * 5, line.height() * 5).save(os.path.join(out_dir, "icons_check_20px_x5.png"))
