"""把定稿图标导出为多尺寸 ICO（每个尺寸独立矢量重画，嵌入 PNG）。

必须在真实 windows 平台跑——offscreen 插件字体库不加载，字会变成空轮廓。
运行：.venv\\Scripts\\python.exe scripts\\export_icon.py
"""

from __future__ import annotations

import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from pdfmodify.icons import _paint_app_icon

ICON = os.path.join(ROOT, "assets", "app.ico")
SIZES = [16, 24, 32, 48, 64, 128, 256]

# 模块级保留 QApplication 实例（脚本生命周期内不能被回收）
_app = QApplication([])


def main() -> int:
    chunks: list[bytes] = []
    for size in SIZES:
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        _paint_app_icon(painter, size)
        painter.end()

        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        pm.save(buf, "PNG")
        chunks.append(bytes(buf.data()))

    offset = 6 + 16 * len(SIZES)
    entries: list[bytes] = []
    body = b""
    for size, png in zip(SIZES, chunks):
        dim = 0 if size == 256 else size  # ICO 里 256 记 0
        entries.append(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset))
        body += png
        offset += len(png)

    ico = struct.pack("<HHH", 0, 1, len(SIZES)) + b"".join(entries) + body
    os.makedirs(os.path.dirname(ICON), exist_ok=True)
    with open(ICON, "wb") as handle:
        handle.write(ico)
    print(f"ICO -> {ICON} ({len(ico)} bytes, sizes={SIZES})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
