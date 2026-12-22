"""V5.5.1 标注错位真实桌面像素回归（需要 Windows 桌面，不要设 QT_QPA_PLATFORM=offscreen）。

在真实的 Qt Windows 字体/绘制环境下，对同一组 5 个标注（矩形 / 椭圆 / 箭头 /
横排文本 / 旋转 30° 文本）比较「点应用标注前（画布浮层）」和「点应用标注后
（已烧进页面的叠加层）」彩色像素包围盒：

1) 普通页面：应用前后每个构件的屏幕位置应在几个像素内一致；
   验证画布字号（pixelSize）、基线、逐行位置、旋转中心与 PDF 导出对齐。
2) 页面右转 90° 后应用：前后每个构件仍在原位（文本不翻转/不漂移）。

运行：.venv\\Scripts\\python.exe tests\\verify_v5_annot_align_desktop.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.pageitem import Annotation  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "samples", "sample_A.pdf")
TMP = tempfile.mkdtemp(prefix="pdfmodify_v5_annot_align_desktop_")
PASS, FAIL = [], []
APP = None
TOL = 6  # 允许抗锯齿/描边 1~2px 与 PDF 字体度量微小差异


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 200) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        APP.processEvents()
        time.sleep(0.008)


def page_screen_region(win) -> tuple[int, int, int, int]:
    """当前页在窗口截图里的屏幕矩形（内缩 8px，避开页面选中蓝框和顶部工具栏）。"""
    c = win.canvas
    uid = c.model.pages[0].uid
    pg = c.items[uid]
    sr = pg.sceneBoundingRect()
    tl = c.mapFromScene(sr.topLeft())
    br = c.mapFromScene(sr.bottomRight())
    off = c.viewport().mapTo(win, QPoint(0, 0))
    x0 = min(tl.x(), br.x()) + off.x() + 8
    y0 = min(tl.y(), br.y()) + off.y() + 8
    x1 = max(tl.x(), br.x()) + off.x() - 8
    y1 = max(tl.y(), br.y()) + off.y() - 8
    return max(0, x0), max(0, y0), x1, y1


def color_mask_bbox(img, rgb: tuple[int, int, int], region: tuple[int, int, int, int],
                    tol: int = 30):
    """在页面区域内找某标注颜色的像素包围盒（原 PDF 为纯黑白文本，无彩色干扰）。"""
    r0, g0, b0 = rgb
    x0, y0, x1, y1 = region
    xs, ys = [], []
    for y in range(max(0, y0), min(img.height(), y1)):
        for x in range(max(0, x0), min(img.width(), x1)):
            col = img.pixelColor(x, y)
            r, g, b = col.red(), col.green(), col.blue()
            if abs(r - r0) <= tol and abs(g - g0) <= tol and abs(b - b0) <= tol:
                # 排除近黑/近白与浅灰，防止抗锯齿噪点
                if max(r, g, b) - min(r, g, b) >= 55 and max(r, g, b) >= 90:
                    xs.append(x)
                    ys.append(y)
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


SHAPES = [
    ("矩形", (229, 57, 53)),      # #E53935
    ("椭圆", (30, 136, 229)),     # #1E88E5
    ("箭头", (67, 160, 71)),      # #43A047
    ("文本", (142, 36, 170)),     # #8E24AA
    ("旋转文本", (251, 140, 0)),  # #FB8C00
]


def make_annotations():
    return [
        Annotation("rect", "#E53935", 3.5, 50, 70, 190, 135, rotation=20),
        Annotation("ellipse", "#1E88E5", 3.5, 50, 175, 200, 235, rotation=0),
        Annotation("arrow", "#43A047", 3.5, 50, 290, 230, 345, rotation=0),
        Annotation("text", "#8E24AA", 4.0, 50, 400, text="标注测试", rotation=0),
        Annotation("text", "#FB8C00", 4.0, 50, 480, text="旋转文字", rotation=30),
    ]


def new_window(tag: str) -> MainWindow:
    win = MainWindow(Settings(os.path.join(TMP, f"settings_{tag}.json")))
    win._ask_on_close = False
    win.resize(1440, 920)
    win.show()
    pump(400)
    win.open_files([SAMPLE], -1)
    pump(650)
    win.act_annot.trigger()
    pump(200)
    c = win.canvas
    uid = c.model.pages[0].uid
    c.annotations[uid] = make_annotations()
    c._sync_annotations()
    c.annotationsChanged.emit(c.annotation_count())
    c.clear_annotation_selection()
    pump(350)
    return win


def compare_before_after(tag: str, rotate90: bool) -> None:
    print(f"\n== {tag} ==")
    win = new_window(tag)
    c = win.canvas
    if rotate90:
        uid = c.model.pages[0].uid
        c.select([uid])
        win.rotate(90)
        pump(750)
    before = win.grab().toImage()
    region = page_screen_region(win)
    boxes_before = {}
    for name, rgb in SHAPES:
        boxes_before[name] = color_mask_bbox(before, rgb, region)
    win.btn_annot_apply.click()
    pump(1000)
    after = win.grab().toImage()
    region_after = page_screen_region(win)
    check(f"{tag}：应用后待应用标注清零（已烧进页面）",
          c.annotation_count() == 0, f"count={c.annotation_count()}")
    for name, _rgb in SHAPES:
        b = boxes_before[name]
        a = color_mask_bbox(after, _rgb, region_after)
        if b is None or a is None:
            check(f"{tag}：{name} 应用前后都在画布上渲染出来", False,
                  f"before={b} after={a}")
            continue
        diff = max(abs(a[i] - b[i]) for i in range(4))
        check(f"{tag}：{name} 应用前后屏幕位置一致（各边偏差 ≤{TOL}px）",
              diff <= TOL, f"before={b} after={a} maxΔ={diff}px")
    win.close()
    pump(200)


def main() -> int:
    global APP
    APP = QApplication.instance() or QApplication(sys.argv[:1])
    platform = APP.platformName()
    if platform in ("offscreen", "minimal"):
        print(f"当前 Qt 平台是 {platform}，本测试必须用真实 Windows 桌面运行。")
        return 2
    print(f"Qt 平台：{platform}")
    compare_before_after("普通页面应用标注", rotate90=False)
    compare_before_after("页面右转 90° 后应用标注", rotate90=True)
    print(f"\n结果：通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：")
        for name in FAIL:
            print("  - " + name)
    print("临时目录：" + TMP)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())