"""验证：界面里放大到很大时，矢量文字（非图片）不糊。

用用户的复现文档第 1 页 "FujiXeroxApeosPort C3570IP" 那行字：
- 先看整页位图（旧效果：被 2600px 档位上限封顶后拉伸）是什么样；
- 再看加了局部高清层之后的同一块。
两次都从真实画布截图，不造假。

运行：.venv\\Scripts\\python.exe tests\\shot_detail_ui.py
"""

from __future__ import annotations

import glob
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QPointF
from PySide6.QtGui import QImage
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

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def find_pdf() -> str | None:
    for path in CANDIDATES:
        if os.path.exists(path):
            return path
    for path in glob.glob(os.path.join(os.path.expanduser("~"), "Desktop", "*网络拓扑*.pdf")):
        return path
    return None


def sharpness(img: QImage) -> float:
    g = img.convertToFormat(QImage.Format_Grayscale8)
    w, h = g.width(), g.height()
    if w < 3 or h < 3:
        return 0.0
    bits = bytes(g.constBits())
    stride = g.bytesPerLine()
    vals = []
    for y in range(1, h - 1):
        row = y * stride
        for x in range(1, w - 1):
            i = row + x
            vals.append(4 * bits[i] - bits[i - 1] - bits[i + 1] - bits[i - stride] - bits[i + stride])
    if not vals:
        return 0.0
    mean = sum(vals) / len(vals)
    return sum((v - mean) ** 2 for v in vals) / len(vals)


def center_crop(img: QImage, w: int = 460, h: int = 180) -> QImage:
    """只取视口中心那一块（文字就在中间），否则整屏白底会把锐度稀释掉。"""
    x = max(0, (img.width() - w) // 2)
    y = max(0, (img.height() - h) // 2)
    return img.copy(x, y, min(w, img.width()), min(h, img.height()))


def main() -> int:
    pdf = find_pdf()
    if not pdf:
        print("找不到复现文档，跳过")
        return 1
    print(f"复现文档：{pdf}")

    app = QApplication(sys.argv)
    settings = Settings(os.path.join(TMP, "settings.json"))
    apply_palette(app, "dark")
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump(200)

    win.open_files([pdf], -1)
    pump(500)
    canvas = win.canvas
    check("导入成功", len(win.model.pages) >= 1, f"{len(win.model.pages)} 页")

    ref = win.model.pages[0]
    pw, ph = win.model.page_size(ref)          # 视觉尺寸（page.rect 空间）
    print(f"  第 1 页视觉尺寸 {pw:.0f}×{ph:.0f}pt，旋转 {ref.rotate}")

    # 关键字位置：文字在未旋转坐标里的 bbox → 视觉坐标（/Rotate=90 顺时针）
    doc = win.model.doc_of(ref)
    page = doc[ref.page_no]
    span = None
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for s in line["spans"]:
                if "FujiXerox" in s["text"]:
                    span = fitz.Rect(s["bbox"])
    check("找到关键字 FujiXeroxApeosPort C3570IP", span is not None)
    if span is None:
        return 1
    h0 = page.mediabox.height
    vx0, vy0 = h0 - span.y1, span.x0
    print(f"  关键字视觉坐标 ({vx0:.0f},{vy0:.0f})")

    # 视觉坐标 → 显示坐标（90° 顺时针：u = ph - Y, v = X）
    if ref.rotate % 360 == 90:
        du, dv = ph - vy0, vx0
    elif ref.rotate % 360 == 180:
        du, dv = pw - vx0, ph - vy0
    elif ref.rotate % 360 == 270:
        du, dv = vy0, pw - vx0
    else:
        du, dv = vx0, vy0

    item = canvas.items[ref.uid]
    for zoom in (2.0, 4.0):
        canvas.set_zoom(zoom)
        pump(150)
        canvas.centerOn(item.scenePos() + QPointF(du, dv))
        pump(700)          # 等 base + detail 渲染完
        pm = item._pm
        base_w = pm.width() if pm is not None else 0
        rect = item.detail_rect()
        check(f"zoom={zoom}: 需要高清层", base_w < item.display_width() * zoom * canvas.dpr(),
              f"base {base_w}px < 需要 {item.display_width() * zoom * canvas.dpr():.0f}px")
        check(f"zoom={zoom}: 高清层已生成", rect is not None,
              f"{rect.width():.0f}×{rect.height():.0f}pt" if rect else "无")

        shot_detail = os.path.join(SHOTS, f"detail_ui_zoom{int(zoom)}.png")
        canvas.viewport().grab().save(shot_detail)

        # 对照：临时去掉高清层，同一位置再抓一张（先停渲染定时器，免得又被补回来）
        saved = (item._detail, item._detail_rect, item._detail_ppp, item._detail_version)
        canvas._render_timer.stop()
        item._detail = None
        item.update()
        pump(250)
        shot_base = os.path.join(SHOTS, f"detail_ui_zoom{int(zoom)}_baseonly.png")
        canvas.viewport().grab().save(shot_base)
        item._detail, item._detail_rect, item._detail_ppp, item._detail_version = saved
        item.update()
        canvas._schedule_render(0)
        pump(200)

        a = sharpness(center_crop(QImage(shot_detail)))
        b = sharpness(center_crop(QImage(shot_base)))
        check(f"zoom={zoom}: 高清层更清晰", a > b * 1.15, f"{a:.0f} vs {b:.0f}")
        print(f"    截图 -> {os.path.basename(shot_detail)} / {os.path.basename(shot_base)}")

    # 高倍下的稳定性
    canvas.set_zoom(8.0)
    pump(900)
    check("zoom=8 不崩", canvas.zoom > 7.9, f"{canvas.zoom:.2f}")
    canvas.viewport().grab().save(os.path.join(SHOTS, "detail_ui_zoom8.png"))

    win.close()
    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    for name in FAIL:
        print("  FAILED:", name)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())