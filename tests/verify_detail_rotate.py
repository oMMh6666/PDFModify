"""局部高清层的边界情形：旋转页面、滚动、缩放后是否还对齐、还清晰。

背景：高清块的坐标是"页面视觉坐标"（page.rect 空间），绘制时和基础位图
叠在同一个 rotate 后的 painter 里。旋转 90° 后视觉坐标不变、显示坐标变了，
最容易在这里错位，所以专门盯这一条。

运行：.venv\\Scripts\\python.exe tests\\verify_detail_rotate.py
"""

from __future__ import annotations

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
SAMPLES = os.path.join(HERE, "samples")
SHOTS = os.path.join(HERE, "shots")
TMP = os.path.join(HERE, "tmp_detail")
os.makedirs(SHOTS, exist_ok=True)
os.makedirs(TMP, exist_ok=True)

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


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


def visual_to_display(vx: float, vy: float, rotate: int,
                      pw: float, ph: float) -> tuple[float, float]:
    """视觉坐标（page.rect 空间）→ 显示坐标（含用户旋转）。"""
    rot = rotate % 360
    if rot == 90:
        return ph - vy, vx
    if rot == 180:
        return pw - vx, ph - vy
    if rot == 270:
        return vy, pw - vx
    return vx, vy


def main() -> int:
    app = QApplication(sys.argv)
    settings = Settings(os.path.join(TMP, "settings_rot.json"))
    apply_palette(app, "dark")
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump(200)

    pdf = os.path.join(SAMPLES, "sample_A.pdf")
    win.open_files([pdf], -1)
    pump(400)
    canvas = win.canvas
    ref = win.model.pages[0]

    # 找一段文字定位（放大后要看清楚的就是它）
    doc = win.model.doc_of(ref)
    page = doc[ref.page_no]
    span = None
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for s in line["spans"]:
                if len(s["text"].strip()) > 3:
                    span = fitz.Rect(s["bbox"])
                    text = s["text"].strip()
                    break
            if span:
                break
        if span:
            break
    check("样例页有文字", span is not None, text if span else "")
    vx, vy = (span.x0 + span.x1) / 2, (span.y0 + span.y1) / 2

    for rot in (0, 90, 180, 270):
        if rot:
            canvas.selection = {ref.uid}
            win.rotate(90)
            pump(250)
        cref = next(r for r in win.model.pages if r.uid == ref.uid)
        citem = canvas.items[cref.uid]
        pw, ph = win.model.page_size(cref)
        canvas.set_zoom(6.0)
        pump(150)
        du, dv = visual_to_display(vx, vy, cref.rotate, pw, ph)
        canvas.centerOn(citem.scenePos() + QPointF(du, dv))
        pump(900)

        rect = citem.detail_rect()
        need = citem.display_width() * canvas.zoom * canvas.dpr()
        base_w = citem._pm.width() if citem._pm else 0
        check(f"旋转 {cref.rotate}°: 需要高清层", base_w < need,
              f"base {base_w} < need {need:.0f}")
        check(f"旋转 {cref.rotate}°: 高清层已生成", rect is not None,
              f"{rect.width():.0f}×{rect.height():.0f}pt" if rect else "无")

        shot = os.path.join(SHOTS, f"detail_rot{cref.rotate}.png")
        canvas.viewport().grab().save(shot)

        saved = (citem._detail, citem._detail_rect, citem._detail_ppp, citem._detail_version)
        canvas._render_timer.stop()
        citem._detail = None
        citem.update()
        pump(250)
        shot_b = os.path.join(SHOTS, f"detail_rot{cref.rotate}_baseonly.png")
        canvas.viewport().grab().save(shot_b)
        citem._detail, citem._detail_rect, citem._detail_ppp, citem._detail_version = saved
        citem.update()
        canvas._schedule_render(0)
        pump(250)

        a = sharpness(QImage(shot).copy(430, 240, 500, 300))
        b = sharpness(QImage(shot_b).copy(430, 240, 500, 300))
        check(f"旋转 {cref.rotate}°: 中心区域更清晰", a > b * 1.2, f"{a:.0f} vs {b:.0f}")

    # 滚动后高清块要跟着换
    cref = next(r for r in win.model.pages if r.uid == ref.uid)
    citem = canvas.items[cref.uid]
    bar = canvas.verticalScrollBar()
    bar.setValue(min(bar.maximum(), 900))   # 停在第一页中部（后面的页不参与本项）
    pump(900)
    old_rect = citem.detail_rect()
    bar.setValue(min(bar.maximum(), 1500))
    pump(900)
    new_rect = citem.detail_rect()
    check("滚动后高清块重新定位", old_rect is not None and new_rect is not None
          and new_rect != old_rect,
          f"({old_rect.left():.0f},{old_rect.top():.0f}) → "
          f"({new_rect.left():.0f},{new_rect.top():.0f})" if old_rect and new_rect else "无")

    # 缩小时高清块不再需要，应该被放掉（省内存）
    canvas.set_zoom(0.4)
    pump(600)
    check("缩小后高清块被释放", citem.detail_rect() is None)

    win.close()
    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    for name in FAIL:
        print("  FAILED:", name)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())