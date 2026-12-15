"""真实平台（Windows 桌面、真实 DPI）整窗截图：验证放大后文字清晰。

用户复现文档：01.网络拓扑图(北京-成都-广州-上海).pdf 第 1 页
关键字：FujiXeroxApeosPort C3570IP

运行：.venv\\Scripts\\python.exe tests\\shot_detail_real.py
"""

from __future__ import annotations

import glob
import os
import sys
import time

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication

import fitz

from pdfmodify.mainwindow import MainWindow
from pdfmodify.settings import Settings
from pdfmodify.theme import apply_palette

HERE = os.path.dirname(os.path.abspath(__file__))
SHOTS = os.path.join(HERE, "shots")
TMP = os.path.join(HERE, "tmp_detail")
os.makedirs(SHOTS, exist_ok=True)
os.makedirs(TMP, exist_ok=True)

CANDIDATES = [
    r"D:\Users\xy.zhang\Desktop\01.网络拓扑图(北京-成都-广州-上海).pdf",
    os.path.join(os.path.expanduser("~"), "Desktop", "01.网络拓扑图(北京-成都-广州-上海).pdf"),
]


def pump(ms: int = 150) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def find_pdf() -> str | None:
    for path in CANDIDATES:
        if os.path.exists(path):
            return path
    hits = glob.glob(os.path.join(os.path.expanduser("~"), "Desktop", "*网络拓扑*.pdf"))
    return hits[0] if hits else None


def main() -> int:
    pdf = find_pdf()
    if not pdf:
        print("找不到复现文档")
        return 1

    app = QApplication(sys.argv)
    settings = Settings(os.path.join(TMP, "settings_real.json"))
    apply_palette(app, "dark")
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1440, 900)
    win.show()
    pump(400)

    win.open_files([pdf], -1)
    pump(800)
    canvas = win.canvas
    ref = win.model.pages[0]
    item = canvas.items[ref.uid]
    pw, ph = win.model.page_size(ref)

    doc = win.model.doc_of(ref)
    page = doc[ref.page_no]
    span = None
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for s in line["spans"]:
                if "FujiXerox" in s["text"]:
                    span = fitz.Rect(s["bbox"])
    if span is None:
        print("没找到关键字")
        return 1
    h0 = page.mediabox.height
    vx, vy = (h0 - span.y1 + h0 - span.y0) / 2, (span.x0 + span.x1) / 2

    print(f"真实 DPI = {canvas.dpr():.2f}")
    for zoom, name in ((2.0, "P_detail_real_2x.png"), (4.0, "P_detail_real_4x.png")):
        canvas.set_zoom(zoom)
        pump(300)
        du, dv = (ph - vy, vx) if ref.rotate % 360 == 90 else (vx, vy)
        canvas.centerOn(item.scenePos() + QPointF(du, dv))
        pump(1400)
        win.grab().save(os.path.join(SHOTS, name))
        print(f"zoom={zoom} 截图 -> {name}；detail={item.detail_rect()}")

    # 旋转 90° 后再看一眼（旋转后 claude 高清块要跟着对齐）
    canvas.selection = {ref.uid}
    win.rotate(90)
    pump(600)
    cref = next(r for r in win.model.pages if r.uid == ref.uid)
    citem = canvas.items[cref.uid]
    pw2, ph2 = win.model.page_size(cref)
    du, dv = (ph2 - vy, vx) if cref.rotate % 360 == 90 else (vx, vy)
    canvas.centerOn(citem.scenePos() + QPointF(du, dv))
    pump(1400)
    win.grab().save(os.path.join(SHOTS, "P_detail_real_rotated.png"))
    print(f"旋转后截图 -> P_detail_real_rotated.png；detail={citem.detail_rect()}")

    win.close()
    print("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())