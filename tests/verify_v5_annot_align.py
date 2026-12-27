"""V5.5.1 标注错位回归自检：

修复并验证三类会让标注「错位」的根因：
A. 文本标注尺寸/旋转中心口径不一致：
   - 画布原来用 QFont.setPointSizeF（96DPI 下按 4/3 放大），比导出 PDF 字号大；
   - Annotation.bbox()/pivot() 用 len*字号 近似，和图元实际字体内容框错位，
     选中框/手柄/旋转中心不在文字真实中心上。
   现在统一为 pixelSize + 实际字体宽度 + 与 PDF 相同的逐行基线口径。
B. 用户旋转页面（左转/右转，即 PageRef.rotate）后应用标注：
   文本是有向的，导出角要减去页面用户旋转角，pos 要按视觉中心换算；否则旋转
   90/180/270 后文本方向/位置错位（矩形/椭圆/箭头按对称性/端点映射本来就一致）。
C. 源 PDF 页面自带 /Rotate（90/180/270）：show_pdf_page 的 rect 作用在未旋转
   页面坐标里，直接贴 page.rect 会被页面 /Rotate 再转一次，所有标注构件整体错位。
   现在贴到反旋转后的页面矩形并 rotate=page.rotation。

另外做真实桌面像素级对比见 tests/verify_v5_annot_align_desktop.py。

运行：.venv\\Scripts\\python.exe tests\\verify_v5_annot_align.py
"""
from __future__ import annotations

import math
import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify import pdfcore  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.pageitem import (  # noqa: E402
    Annotation, AnnotationItem, annotation_font, annotation_text_size, norm_angle,
)
from pdfmodify.settings import Settings  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "samples", "sample_A.pdf")
TMP = tempfile.mkdtemp(prefix="pdfmodify_v5_annot_align_")
PASS, FAIL = [], []
APP = None


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        APP.processEvents()
        time.sleep(0.005)


def new_window(tag: str) -> MainWindow:
    win = MainWindow(Settings(os.path.join(TMP, f"settings_{tag}.json")))
    win._ask_on_close = False
    win.resize(1440, 920)
    win.show()
    pump(250)
    win.open_files([SAMPLE], -1)
    pump(450)
    win.act_annot.trigger()
    pump(150)
    return win


def find_span(page: fitz.Page, needle: str):
    """返回 (line, span)。get_text 的 bbox 是未旋转坐标，调用方按需 * rotation_matrix。"""
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                if needle in span.get("text", ""):
                    return line, span
    return None, None


def close_win(win: MainWindow) -> None:
    win.close()
    pump(130)


def pixel_bbox(pix: fitz.Pixmap, pred) -> tuple[int, int, int, int] | None:
    xs, ys = [], []
    for y in range(pix.height):
        for x in range(pix.width):
            r, g, b = pix.pixel(x, y)
            if pred(r, g, b):
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def main() -> int:
    global APP
    APP = QApplication.instance() or QApplication(sys.argv[:1])
    # 先创建窗口再测核心度量，确保 QFontMetrics 可用
    win = new_window("basic")
    c = win.canvas
    uid = c.model.pages[0].uid
    page_item = c.items[uid]

    print("== A. 文本标注尺寸 / 旋转中心口径 ==")
    f12 = annotation_font(12.0)
    check("文本画布字体用 pixelSize（不再被 pointSizeF 按 96DPI 放大 4/3）",
          f12.pixelSize() == 12 and abs(f12.pointSizeF() + 1.0) < 1e-6,
          f"pixelSize={f12.pixelSize()} pointSizeF={f12.pointSizeF():.2f}")
    w1, h1 = annotation_text_size("单行文字", 12.0)
    w3, h3 = annotation_text_size("第一行\n第二行\n第三行", 12.0)
    check("文本内容框高度按 PDF 逐行基线口径：单行 1.14×字号、多行每行 +1.22×字号",
          abs(h1 - 12.0 * 1.14) < 1e-6 and abs(h3 - 12.0 * (1.14 + 2 * 1.22)) < 1e-6,
          f"h1={h1:.2f} h3={h3:.2f}")

    ann = Annotation("text", "#8E24AA", 4.0, 60, 340, text="标注ABC", rotation=0)
    item = AnnotationItem(c, uid, ann, page_item)
    bb, cr, pv = ann.bbox(), item.content_rect(), ann.pivot()
    check("文本 Annotation.bbox() 与图元实际内容框完全一致（选中框/命中不再偏）",
          abs(bb.width() - cr.width()) < 0.02 and abs(bb.height() - cr.height()) < 0.02
          and abs(bb.x() - cr.x()) < 0.02 and abs(bb.y() - cr.y()) < 0.02,
          f"bbox={bb.width():.1f}x{bb.height():.1f} rect={cr.width():.1f}x{cr.height():.1f}")
    check("文本旋转中心 pivot() == 图元内容框中心",
          abs(pv.x() - cr.center().x()) < 0.02 and abs(pv.y() - cr.center().y()) < 0.02,
          f"pivot=({pv.x():.1f},{pv.y():.1f}) center=({cr.center().x():.1f},{cr.center().y():.1f})")
    item.setParentItem(None)
    item.deleteLater()
    pump(80)

    print("\n== B. 旋转文本不跑位（绕真实内容中心原地旋转） ==")
    c.annotations[uid] = [Annotation("text", "#8E24AA", 4.0, 60, 340, text="标注ABC", rotation=0)]
    c._sync_annotations()
    c.annotationsChanged.emit(c.annotation_count())
    pump(100)
    tex = c.annotations[uid][0]
    aitem = page_item.annotations[0]
    c._select_annotation(aitem)
    pump(100)
    before_c = tex.pivot()
    before_rect_c = aitem.content_rect().center()
    win.annot_rot_spin.setValue(90)
    pump(120)
    after_c = tex.pivot()
    after_rect_c = aitem.content_rect().center()
    check("属性条把文本旋转 90°：bbox/pivot/内容框中心原地不动、rotation=90",
          abs(tex.rotation - 90) < 0.01
          and math.hypot(after_c.x() - before_c.x(), after_c.y() - before_c.y()) < 0.05
          and math.hypot(after_rect_c.x() - before_rect_c.x(),
                         after_rect_c.y() - before_rect_c.y()) < 0.05,
          f"rot={tex.rotation:.2f} pivot Δ=({after_c.x()-before_c.x():.2f},{after_c.y()-before_c.y():.2f}) "
          f"rect Δ=({after_rect_c.x()-before_rect_c.x():.2f},{after_rect_c.y()-before_rect_c.y():.2f})")
    close_win(win)

    print("\n== C. 用户旋转页面后应用标注：视觉位置/朝向与旋转前一致 ==")
    baseline_box = baseline_dir = None
    for R in (0, 90, 180, 270):
        win = new_window(f"user_rot_{R}")
        c = win.canvas
        uid = c.model.pages[0].uid
        ref = c.model.find(uid)
        c.annotations[uid] = [
            Annotation("text", "#8E24AA", 4.0, 60, 340, text="对齐测试", rotation=30)
        ]
        c._sync_annotations()
        c.annotationsChanged.emit(c.annotation_count())
        pump(100)
        if R:
            c.select([uid])
            for _ in range(R // 90):
                win.rotate(90)
                pump(280)
            pump(200)
        ann = c.annotations[uid][0]
        expected_rot = norm_angle(30.0 + R)
        c.apply_annotations()
        pump(300)
        pg = c.model.doc_of(ref).load_page(ref.page_no)
        line, span = find_span(pg, "对齐测试")
        if span is None:
            check(f"用户旋转 {R}°：应用后 PDF 里找到文本标注", False, "未找到 span")
            close_win(win)
            continue
        # 底层 PDF 没有被 set_rotation，get_text 的 bbox 已是页面视觉坐标
        box = fitz.Rect(span["bbox"])
        direction = line.get("dir", (1.0, 0.0))
        if R == 0:
            baseline_box, baseline_dir = box, direction
            exp = (math.cos(math.radians(30)), math.sin(math.radians(30)))
            ok = (abs(direction[0] - exp[0]) < 0.03 and abs(direction[1] - exp[1]) < 0.03
                  and abs((box.x0 + box.x1) / 2 - 92.0) < 6.0
                  and abs((box.y0 + box.y1) / 2 - 349.12) < 6.0)
            check("用户旋转 0°（基准）：30° 文本导出方向/中心与画布一致", ok,
                  f"dir=({direction[0]:.3f},{direction[1]:.3f}) center=({(box.x0+box.x1)/2:.1f},{(box.y0+box.y1)/2:.1f})")
        else:
            check(f"用户旋转 {R}°：画布文本自身旋转角 = 30+{R}={expected_rot:.0f}",
                  abs(ann.rotation - expected_rot) < 0.01, f"rot={ann.rotation:.1f}")
            dbox = max(abs(box.x0 - baseline_box.x0), abs(box.y0 - baseline_box.y0),
                       abs(box.x1 - baseline_box.x1), abs(box.y1 - baseline_box.y1))
            check(f"用户旋转 {R}°：应用后文本视觉包围盒与基准一致（无错位）",
                  dbox < 2.5,
                  f"Δbox={dbox:.2f} box=({box.x0:.1f},{box.y0:.1f},{box.x1:.1f},{box.y1:.1f})")
            check(f"用户旋转 {R}°：应用后文本方向与基准一致（朝向没被多转）",
                  abs(direction[0] - baseline_dir[0]) < 0.03
                  and abs(direction[1] - baseline_dir[1]) < 0.03,
                  f"dir=({direction[0]:.3f},{direction[1]:.3f}) base=({baseline_dir[0]:.3f},{baseline_dir[1]:.3f})")
        close_win(win)

    print("\n== D. 源 PDF 自带 /Rotate 的页面：叠加标注不再被页面旋转二次错位 ==")
    red_base_box = None
    text_base_box = None
    for R in (0, 90, 180, 270):
        doc = fitz.open()
        pg = doc.new_page(width=300, height=200)
        if R:
            pg.set_rotation(R)
        pg = doc.load_page(0)
        tw, th = annotation_text_size("标记Hi", 12.0)
        pivot_t = (20 + tw / 2.0, 120 + th / 2.0)
        n = pdfcore.apply_page_annotations(doc, 0, [
            {"shape": "rect", "rect": (20, 30, 90, 70), "color": "#E53935",
             "width": 4.0, "rotation": 0},
            {"shape": "text", "pos": (20, 120), "text": "标记Hi", "color": "#8E24AA",
             "width": 3.0, "rotation": 0, "pivot": pivot_t},
        ])
        pg = doc.load_page(0)
        pix = pg.get_pixmap(dpi=72, alpha=False)
        red = pixel_bbox(pix, lambda r, g, b: r > 150 and g < 120 and b < 120 and r - g > 60)
        # 红色矩形描边 4pt → 视觉包围盒约 (18,28)-(92,72)
        red_ok = (n == 2 and red is not None
                  and abs(red[0] - 18) <= 4 and abs(red[1] - 28) <= 4
                  and abs(red[2] - 91) <= 4 and abs(red[3] - 71) <= 4)
        check(f"固有 /Rotate={R}°：矩形叠加视觉落点 ≈ (20,30)-(90,70)", red_ok,
              f"n={n} red={red}")
        if R == 0:
            red_base_box = red
        _line, span = find_span(pg, "标记")
        if span is None:
            check(f"固有 /Rotate={R}°：叠加文本可提取", False)
        else:
            vbox = fitz.Rect(span["bbox"]) * pg.rotation_matrix
            if R == 0:
                text_base_box = vbox
                ok = (abs(vbox.x0 - 20.0) < 4 and abs(vbox.y0 - 118.0) < 4
                      and vbox.width > vbox.height)
                check("固有 /Rotate=0°（基准）：文本叠加视觉落点 ≈ (20,118) 且横向", ok,
                      f"vbox=({vbox.x0:.1f},{vbox.y0:.1f},{vbox.x1:.1f},{vbox.y1:.1f})")
            elif text_base_box is not None:
                d = max(abs(vbox.x0 - text_base_box.x0), abs(vbox.y0 - text_base_box.y0),
                        abs(vbox.x1 - text_base_box.x1), abs(vbox.y1 - text_base_box.y1))
                check(f"固有 /Rotate={R}°：文本叠加视觉包围盒与 0° 基准一致（≤3pt）",
                      d < 3.0 and vbox.width > vbox.height,
                      f"Δ={d:.2f} vbox=({vbox.x0:.1f},{vbox.y0:.1f},{vbox.x1:.1f},{vbox.y1:.1f})")
        doc.close()

    print("\n== E. 文本标注应用后宽度与画布一致（所见即所得） ==")
    text = "中文English混合测试"
    tw, _th = annotation_text_size(text, 20.0)
    doc = fitz.open()
    pg = doc.new_page(width=420, height=220)
    n = pdfcore.apply_page_annotations(doc, 0, [
        {"shape": "text", "pos": (30, 80), "text": text, "color": "#8E24AA",
         "width": 5.0, "rotation": 0},
    ])
    pg = doc.load_page(0)
    _line, span = find_span(pg, "中文")
    pdf_w = fitz.Rect(span["bbox"]).width if span is not None else 0.0
    check("应用标注后导出文本宽度与画布内容框一致（不再被拉宽）",
          n == 1 and span is not None and abs(pdf_w - tw) <= max(2.0, tw * 0.04),
          f"canvas={tw:.1f} pdf={pdf_w:.1f}")
    font_names = " ".join(str(f[3]) for f in pg.get_fonts())
    check("文本标注使用与画布相同的微软雅黑字体",
          "YaHei" in font_names or "Microsoft" in font_names, font_names)
    doc.close()

    print(f"\n结果：通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：")
        for name in FAIL:
            print("  - " + name)
    print("临时目录：" + TMP)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())