"""V5.3 标注对象级编辑自检：

核心层：旋转后的矩形/椭圆/箭头/多行文本导出到 PDF，位置、朝向与画布口径一致；
界面层：选中标注出现属性编辑条、改色/改粗细/改旋转、矩形 8 手柄缩放、画布旋转手柄、
箭头端点编辑（把旋转角烘焙进端点）、文本实时改字 / 双击 / F2 预填编辑（不新增数量）、
取消选中恢复默认控件、编辑结果应用导出 / 页面旋转时标注保持视觉一致。

运行：.venv\\Scripts\\python.exe tests\\verify_v5_annot_edit.py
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
from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QPlainTextEdit  # noqa: E402

from pdfmodify import pdfcore  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.pageitem import Annotation, rotate_xy  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
TMP = tempfile.mkdtemp(prefix="pdfmodify_v5_annot_edit_")
SRC_FORM = os.path.join(SAMPLES, "差旅报销单-示例.pdf")
if not os.path.exists(SRC_FORM):
    sys.path.insert(0, HERE)
    from make_form_samples import ensure_samples
    SRC_FORM, _ = ensure_samples()

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def count_pixels(pix: fitz.Pixmap, rect_pt, pred, dpi: int = 144) -> int:
    z = dpi / 72.0
    x0 = max(0, int(rect_pt[0] * z))
    y0 = max(0, int(rect_pt[1] * z))
    x1 = min(pix.width, int(rect_pt[2] * z) + 1)
    y1 = min(pix.height, int(rect_pt[3] * z) + 1)
    n = pix.n
    data = pix.samples
    stride = pix.stride
    total = 0
    for y in range(y0, y1):
        row = y * stride
        for x in range(x0, x1):
            p = row + x * n
            if pred(data[p], data[p + 1], data[p + 2]):
                total += 1
    return total


def is_red(r, g, b) -> bool:
    return r > 150 and g < 130 and b < 130 and r - g > 60


def is_blue(r, g, b) -> bool:
    return b > 150 and r < 120 and b - r > 60


def is_green(r, g, b) -> bool:
    return g > 110 and g - r > 35 and g - b > 25


def text_lines(page: fitz.Page) -> list[dict]:
    out = []
    for blk in page.get_text("dict").get("blocks", []):
        if blk.get("type") != 0:
            continue
        for ln in blk.get("lines", []):
            txt = "".join(sp.get("text", "") for sp in ln.get("spans", []))
            out.append({"text": txt, "flat": "".join(txt.split()), "dir": ln.get("dir", (1, 0)),
                        "spans": ln.get("spans", [])})
    return out


def dir_close(d, deg: float, tol: float = 0.03) -> bool:
    rad = math.radians(deg)
    ex, ey = math.cos(rad), math.sin(rad)
    return abs(float(d[0]) - ex) < tol and abs(float(d[1]) - ey) < tol


# =========================================================================== #
# 一、核心层：旋转后的标注导出
# =========================================================================== #
def core_tests() -> None:
    print("== 核心层：旋转标注导出 ==")
    doc = fitz.open()
    page = doc.new_page(width=420, height=420)
    # 文本具体（近似框）中心口径：bbox 宽 = max_len*fontsize，高 = lines*fontsize*1.3
    text_pivot = (50 + 2 * 20 / 2.0, 40 + 20 * 1.3 / 2.0)
    specs = [
        {"shape": "rect", "rect": (80, 100, 180, 140), "color": "#E53935", "width": 3.0,
         "rotation": 90, "pivot": (130, 120)},
        {"shape": "ellipse", "rect": (40, 220, 120, 280), "color": "#1E88E5", "width": 3.0,
         "rotation": 45, "pivot": (80, 250)},
        {"shape": "arrow", "p1": (260, 80), "p2": (340, 80), "color": "#43A047", "width": 3.0,
         "rotation": 90, "pivot": (300, 80)},
        {"shape": "text", "pos": (50, 40), "text": "AB", "color": "#8E24AA", "width": 5.0,
         "rotation": 60, "pivot": text_pivot},
    ]
    applied = pdfcore.apply_page_annotations(doc, 0, specs)
    check("apply_page_annotations 接受 rotation/pivot：4 条全部应用", applied == 4, str(applied))
    page = doc.load_page(0)
    pix = page.get_pixmap(dpi=144, alpha=False)

    # 矩形原 (80,100)-(180,140)，绕 (130,120) 顺时针 90° → (110,70)-(150,170)
    red_new = count_pixels(pix, (142, 64, 158, 176), is_red)
    red_top = count_pixels(pix, (104, 64, 156, 77), is_red)
    red_old = count_pixels(pix, (118, 95, 142, 105), is_red)
    check("旋转矩形：转到新的竖边 / 横边位置（顺时针 90°，绕 pivot）",
          red_new >= 80 and red_top >= 40, f"right={red_new} top={red_top}")
    check("旋转矩形：旧的上边中段不再有描边", red_old == 0, f"old={red_old}")

    # 椭圆长轴水平时最右点 (120,250)，顺时针 45° → (108.28,278.28)
    blue_rot = count_pixels(pix, (98, 268, 118, 288), is_blue)
    blue_mid = count_pixels(pix, (116, 246, 124, 254), is_blue)
    blue_all = count_pixels(pix, (35, 215, 130, 290), is_blue)
    check("旋转椭圆：边界转到 45° 后的新位置，内部不填充",
          blue_rot >= 10 and blue_all >= 100 and blue_mid <= 4,
          f"rot={blue_rot} all={blue_all} old_axis={blue_mid}")

    # 箭头 p1(260,80)→p2(340,80) 绕 (300,80) 顺时针 90° → p1(300,40),p2(300,120) 向下
    green_shaft = count_pixels(pix, (293, 36, 307, 88), is_green)
    green_head = count_pixels(pix, (284, 100, 316, 128), is_green)
    green_old = count_pixels(pix, (312, 73, 342, 87), is_green)
    check("旋转箭头：整条线 + 箭头随 pivot 转到竖直向下",
          green_shaft >= 40 and green_head >= 30 and green_old == 0,
          f"shaft={green_shaft} head={green_head} old={green_old}")

    lines = text_lines(page)
    ab = next((ln for ln in lines if "AB" in ln["flat"]), None)
    check("旋转文本：文字仍可提取，导出朝向为顺时针 60°（y 向下）",
          ab is not None and dir_close(ab["dir"], 60.0),
          f"dir={ab['dir'] if ab else None}")
    if ab is not None:
        sp = ab["spans"][0] if ab["spans"] else {}
        check("旋转文本：颜色 / 字号保持（紫 #8E24AA、20pt）",
              int(sp.get("color", 0)) == 0x8E24AA and abs(float(sp.get("size", 0)) - 20.0) < 0.3,
              f"color={hex(int(sp.get('color', 0)))} size={sp.get('size')}")

    # 多行文本旋转：两行方向一致，且整块绕同一个 pivot 转
    doc2 = fitz.open()
    pg2 = doc2.new_page(width=420, height=420)
    txt = "第一行标注\nSecondLine"
    size = 4.0 * 4.0
    w = max(len(x) for x in txt.splitlines()) * size
    h = len(txt.splitlines()) * size * 1.3
    piv2 = (120 + w / 2.0, 120 + h / 2.0)
    pdfcore.apply_page_annotations(doc2, 0, [
        {"shape": "text", "pos": (120, 120), "text": txt, "color": "#E53935",
         "width": 4.0, "rotation": 30, "pivot": piv2},
    ])
    lines2 = text_lines(doc2.load_page(0))
    multi = [ln for ln in lines2 if "第一行" in ln["flat"] or "SecondLine" in ln["flat"]]
    check("多行文本旋转 30°：两行都导出且朝向一致",
          len(multi) >= 2 and all(dir_close(ln["dir"], 30.0) for ln in multi),
          f"lines={[(ln['flat'], tuple(round(v, 3) for v in ln['dir'])) for ln in multi]}")

    # 页面旋转映射：矩形/箭头坐标已经转过，不应再叠角度；文本需要同步转朝向
    r = Annotation("rect", "#E53935", 3.0, 50, 60, 150, 100, rotation=30)
    a = Annotation("arrow", "#E53935", 3.0, 60, 150, 160, 150, rotation=30)
    t = Annotation("text", "#E53935", 3.0, 70, 220, text="RotTxt", rotation=30)
    c = Annotation("rect", "#E53935", 3.0, 0, 0, 10, 10)
    p90 = rotate_xy(10, 0, 0, 0, 90)
    check("Annotation.rotate_xy 为 y 向下顺时针（屏幕/PDF 同口径）",
          abs(p90[0] - 0.0) < 1e-6 and abs(p90[1] - 10.0) < 1e-6, str(p90))
    doc.close()
    doc2.close()


# =========================================================================== #
# 二、界面层：选中后的对象级编辑
# =========================================================================== #
def ui_tests() -> None:
    print("\n== 界面层：选中标注后的编辑 ==")
    app = QApplication.instance() or QApplication(sys.argv)
    cfg = os.path.join(TMP, "settings.json")
    win = MainWindow(Settings(cfg))
    win._ask_on_close = False
    win.resize(1440, 920)
    win.show()
    pump(300)
    win.open_files([SRC_FORM])
    pump(600)
    win.act_annot.trigger()
    pump(150)
    c = win.canvas
    uid = c.model.pages[0].uid
    page = c.items[uid]
    state = {"edited": 0}
    c.annotationEdited.connect(lambda: state.__setitem__("edited", state["edited"] + 1))

    def vp(x: float, y: float) -> QPoint:
        p = page.mapToScene(float(x), float(y))
        return c.mapFromScene(p)

    def drag_view(p1: QPoint, p2: QPoint, steps: int = 5) -> None:
        QTest.mousePress(c.viewport(), Qt.LeftButton, Qt.NoModifier, p1)
        pump(30)
        for i in range(1, steps + 1):
            x = int(round(p1.x() + (p2.x() - p1.x()) * i / steps))
            y = int(round(p1.y() + (p2.y() - p1.y()) * i / steps))
            QTest.mouseMove(c.viewport(), QPoint(x, y))
            pump(18)
        QTest.mouseRelease(c.viewport(), Qt.LeftButton, Qt.NoModifier, p2)
        pump(90)

    def drag_page(ax: float, ay: float, bx: float, by: float, steps: int = 5) -> None:
        drag_view(vp(ax, ay), vp(bx, by), steps)

    def page_vp(x: float, y: float) -> QPoint:
        return vp(x, y)

    # ------------------------------------------------------------------ #
    print("\n[1. 选中新标注 → 出现属性编辑条，改色 / 粗细 / 旋转作用于该标注]")
    win.annot_shape_combo.setCurrentIndex(0)
    pump(60)
    drag_page(80, 80, 220, 150)
    sel = c.selected_annotation
    check("拖画矩形后自动选中，顶部出现属性编辑条、形状下拉禁用",
          sel is not None and c.annotation_count() == 1
          and win.annot_edit_bar.isVisible()
          and not win.annot_shape_combo.isEnabled()
          and "编辑矩形" in win.annot_label.text(),
          f"label={win.annot_label.text()!r}")
    ann = sel.annotation()
    win._annot_swatches["#1E88E5"].click()
    pump(80)
    check("选中状态点蓝色色块 → 只改选中矩形颜色，色板与配置同步",
          ann.color.upper() == "#1E88E5" and sel.annotation().color.upper() == "#1E88E5"
          and win._annot_swatches["#1E88E5"].isChecked()
          and str(Settings(cfg).get("annot_color")).upper() == "#1E88E5",
          f"color={ann.color}")
    win.annot_width_spin.setValue(7.5)
    pump(80)
    check("选中状态改粗细 7.5 → 滑条同步 75、只改该标注、写入配置",
          abs(ann.width - 7.5) < 0.01 and win.annot_width_slider.value() == 75
          and abs(float(Settings(cfg).get("annot_width")) - 7.5) < 0.01,
          f"width={ann.width} slider={win.annot_width_slider.value()}")
    win.annot_rot_spin.setValue(30)
    pump(80)
    check("旋转数字框输入 30 → 旋转滑条同步 30、标注 rotation=30",
          abs(ann.rotation - 30) < 0.01 and win.annot_rot_slider.value() == 30
          and abs(sel.annotation().rotation - 30) < 0.01,
          f"rot={ann.rotation} spin={win.annot_rot_spin.value()}")
    win.annot_rot_slider.setValue(60)
    pump(80)
    check("旋转滑条拖到 60 → 数字框同步 60°、标注 rotation=60",
          abs(ann.rotation - 60) < 0.01 and abs(win.annot_rot_spin.value() - 60) < 0.01,
          f"rot={ann.rotation} spin={win.annot_rot_spin.value()}")
    check("属性编辑条：非文本标注不显示内容输入框",
          not win.annot_text_edit.isVisible() and not win.annot_text_tag.isVisible())
    win.annot_rot_spin.setValue(0)
    pump(80)

    # ------------------------------------------------------------------ #
    print("\n[2. 画布手柄：矩形 8 手柄缩放 + 圆形旋转手柄]")
    sel = c.selected_annotation
    ann = sel.annotation()
    hkeys = set(sel.handle_positions())
    check("选中矩形显示 8 个缩放手柄 + 1 个旋转手柄",
          hkeys == {"nw", "n", "ne", "e", "se", "s", "sw", "w", "rotate"}, str(sorted(hkeys)))
    old_w, old_h = ann.x2 - ann.x1, ann.y2 - ann.y1
    hp = sel.handle_positions()["se"]
    start_page = sel.map_local_to_page(hp)
    target_local = QPointF(hp.x() + 30.0, hp.y() + 20.0)
    target_page = sel.map_local_to_page(target_local)
    drag_page(start_page.x(), start_page.y(), target_page.x(), target_page.y())
    check("拖矩形右下角手柄 → 宽 +30、高 +20，左上角不动",
          abs((ann.x2 - ann.x1) - (old_w + 30)) < 2.5
          and abs((ann.y2 - ann.y1) - (old_h + 20)) < 2.5
          and abs(ann.x1 - 80) < 2.5 and abs(ann.y1 - 80) < 2.5,
          f"w={ann.x2 - ann.x1:.1f} h={ann.y2 - ann.y1:.1f} x1={ann.x1:.1f} y1={ann.y1:.1f}")

    rh = sel.handle_positions()["rotate"]
    piv = ann.pivot()
    start_page = sel.map_local_to_page(rh)
    radius = math.hypot(rh.x() - piv.x(), rh.y() - piv.y())
    end_page = QPointF(piv.x() + radius, piv.y())
    drag_page(start_page.x(), start_page.y(), end_page.x(), end_page.y(), steps=7)
    check("拖上方圆形旋转手柄：从正上方拖到正右方 → 顺时针 +90°",
          abs(ann.rotation - 90.0) < 3.0
          and abs(win.annot_rot_spin.value() - round(ann.rotation)) < 1.5
          and abs(win.annot_rot_slider.value() - int(round(ann.rotation))) <= 1,
          f"rot={ann.rotation:.1f} spin={win.annot_rot_spin.value()} slider={win.annot_rot_slider.value()}")

    # 旋转后再缩放：把鼠标逆旋转到本地坐标，宽度沿本地轴变化，旋转角不变
    sel = c.selected_annotation
    ann = sel.annotation()
    b = ann.bbox()
    old_w, old_h = b.width(), b.height()
    rot0 = ann.rotation
    hp = sel.handle_positions()["e"]
    start_page = sel.map_local_to_page(hp)
    target_page = sel.map_local_to_page(QPointF(hp.x() + 35.0, hp.y()))
    drag_page(start_page.x(), start_page.y(), target_page.x(), target_page.y(), steps=6)
    b = ann.bbox()
    check("旋转 90° 后拖右侧手柄缩放：本地宽 +35、高不变、旋转角保持",
          abs(b.width() - (old_w + 35)) < 3.0 and abs(b.height() - old_h) < 3.0
          and abs(ann.rotation - rot0) < 1.0,
          f"w={b.width():.1f} h={b.height():.1f} rot={ann.rotation:.1f}")

    # ------------------------------------------------------------------ #
    print("\n[3. 文本标注：属性条实时改字 / 双击 / F2 预填编辑，不新增对象]")
    win.btn_annot_deselect.click()
    pump(100)
    check("点「完成编辑」→ 取消选中、编辑条收起、形状下拉恢复可用",
          c.selected_annotation is None and not win.annot_edit_bar.isVisible()
          and win.annot_shape_combo.isEnabled())
    win.annot_shape_combo.setCurrentIndex(3)
    pump(60)
    click_pt = page_vp(70, 330)
    QTest.mouseClick(c.viewport(), Qt.LeftButton, Qt.NoModifier, click_pt)
    pump(100)
    editor = c._annot_text["editor"] if c._annot_text else None
    check("文本形状：点页弹出内嵌多行输入框", isinstance(editor, QPlainTextEdit), str(type(editor).__name__))
    if editor is not None:
        editor.setPlainText("OldText")
        QTest.keyClick(editor, Qt.Key_Return, Qt.ControlModifier)
        pump(140)
    texts = [a for a in c.annotations[uid] if a.shape == "text"]
    check("提交新建文本 → 新增 1 条并自动选中，内容输入框显示原文字",
          len(texts) == 1 and c.selected_annotation is not None
          and c.selected_annotation.annotation() is texts[0]
          and win.annot_edit_bar.isVisible()
          and win.annot_text_edit.isVisible()
          and win.annot_text_edit.toPlainText() == "OldText",
          f"count={c.annotation_count()} text={win.annot_text_edit.toPlainText()!r}")
    tal = texts[0]
    win._annot_swatches["#43A047"].click()
    pump(70)
    win.annot_width_spin.setValue(5.0)
    pump(70)
    win.annot_rot_spin.setValue(45)
    pump(70)
    check("选中文本改色 / 字号(粗细 5→20pt) / 旋转 45 都只改这条文本",
          tal.color.upper() == "#43A047" and abs(tal.width - 5.0) < 0.01
          and abs(tal.rotation - 45.0) < 0.01 and c.annotation_count() == 2,
          f"{tal.color} w={tal.width} rot={tal.rotation}")

    win.annot_text_edit.setFocus()
    win.annot_text_edit.selectAll()
    QTest.keyClicks(win.annot_text_edit, "NewText")
    pump(140)
    check("属性条实时改字：文本内容变为 NewText，不新增标注、其他属性保留",
          tal.text == "NewText" and c.annotation_count() == 2
          and tal.color.upper() == "#43A047" and abs(tal.width - 5.0) < 0.01
          and abs(tal.rotation - 45.0) < 0.01 and c.selected_annotation is not None
          and c.selected_annotation.annotation() is tal,
          f"text={tal.text!r} count={c.annotation_count()}")

    sel = c.selected_annotation
    center_page = sel.map_local_to_page(sel.content_rect().center())
    QTest.mouseDClick(c.viewport(), Qt.LeftButton, Qt.NoModifier,
                      page_vp(center_page.x(), center_page.y()))
    pump(130)
    ed = c._annot_text["editor"] if c._annot_text else None
    check("双击已有文本 → 打开编辑框、预填 NewText、编辑同一对象",
          isinstance(ed, QPlainTextEdit) and ed.toPlainText() == "NewText"
          and c._annot_text.get("existing") is sel,
          f"text={ed.toPlainText() if ed else None!r}")
    if ed is not None:
        ed.setPlainText("DoubleEdit")
        QTest.keyClick(ed, Qt.Key_Return, Qt.ControlModifier)
        pump(140)
    check("双击改字提交 → 替换同一条文本（数量仍 2），颜色/字号/旋转保留",
          tal.text == "DoubleEdit" and c.annotation_count() == 2
          and tal.color.upper() == "#43A047" and abs(tal.width - 5.0) < 0.01
          and abs(tal.rotation - 45.0) < 0.01,
          f"text={tal.text!r} count={c.annotation_count()}")

    c.setFocus()
    QTest.keyClick(c, Qt.Key_F2)
    pump(110)
    ed = c._annot_text["editor"] if c._annot_text else None
    check("选中文本按 F2 → 同样打开预填编辑框",
          isinstance(ed, QPlainTextEdit) and ed.toPlainText() == "DoubleEdit")
    if ed is not None:
        ed.setPlainText("F2Edit")
        QTest.keyClick(ed, Qt.Key_Return, Qt.ControlModifier)
        pump(130)
    check("F2 改字提交 → 同对象更新为 F2Edit，不新增数量",
          tal.text == "F2Edit" and c.annotation_count() == 2, f"text={tal.text!r}")

    c.setFocus()
    QTest.keyClick(c, Qt.Key_F2)
    pump(100)
    ed = c._annot_text["editor"] if c._annot_text else None
    if ed is not None:
        ed.setPlainText("")
        QTest.keyClick(ed, Qt.Key_Return, Qt.ControlModifier)
        pump(100)
    check("编辑已有文本清空后 Ctrl+Enter → 视为取消，不删除标注",
          tal.text == "F2Edit" and c.annotation_count() == 2 and c.selected_annotation is not None)
    c.setFocus()
    QTest.keyClick(c, Qt.Key_F2)
    pump(100)
    ed = c._annot_text["editor"] if c._annot_text else None
    if ed is not None:
        ed.setPlainText("ShouldNotSave")
        QTest.keyClick(ed, Qt.Key_Escape)
        pump(90)
    check("编辑已有文本按 Esc → 取消修改，内容仍是 F2Edit",
          c._annot_text is None and tal.text == "F2Edit" and c.annotation_count() == 2)

    # ------------------------------------------------------------------ #
    print("\n[4. 箭头：旋转后拖端点 → 旋转角烘焙进端点，坐标跟随鼠标]")
    win.btn_annot_deselect.click()
    pump(80)
    win.annot_shape_combo.setCurrentIndex(2)
    pump(60)
    drag_page(80, 230, 220, 230)
    sel = c.selected_annotation
    arrow = sel.annotation()
    check("拖画箭头并自动选中；手柄为 p1 / p2 / rotate",
          arrow.shape == "arrow" and set(sel.handle_positions()) == {"p1", "p2", "rotate"},
          str(sorted(sel.handle_positions())))
    win.annot_rot_spin.setValue(90)
    pump(80)
    p2_page = sel.map_local_to_page(QPointF(arrow.x2, arrow.y2))
    drag_page(p2_page.x(), p2_page.y(), 240, 270, steps=5)
    check("旋转 90° 的箭头拖 p2 → 旋转角归 0，端点变为新位置，p1 保持视觉原位",
          abs(arrow.rotation) < 0.01 and abs(arrow.x2 - 240) < 4 and abs(arrow.y2 - 270) < 4
          and abs(arrow.x1 - 150) < 4 and abs(arrow.y1 - 160) < 4,
          f"rot={arrow.rotation:.1f} p1=({arrow.x1:.1f},{arrow.y1:.1f}) p2=({arrow.x2:.1f},{arrow.y2:.1f})")

    # ------------------------------------------------------------------ #
    print("\n[5. 应用标注：编辑后的旋转标注导出正确、原 PDF 内容保留]")
    rect_ann = c.annotations[uid][0]
    local_bb = rect_ann.bbox()
    vis_bb = rect_ann.visual_bbox()
    check("矩形旋转约 90° 后视觉外接框与本地框宽高互换",
          abs(vis_bb.width() - local_bb.height()) < 3.0
          and abs(vis_bb.height() - local_bb.width()) < 3.0
          and vis_bb.height() > vis_bb.width() + 80
          and local_bb.width() > local_bb.height() + 20,
          f"local={local_bb.width():.1f}x{local_bb.height():.1f} vis={vis_bb.width():.1f}x{vis_bb.height():.1f}")
    doc = c.model.doc_of(c.model.pages[0])
    orig_page = doc.load_page(0)
    orig_words = {w[4] for w in orig_page.get_text("words")}
    orig_xrefs = orig_page.get_contents()
    win.btn_annot_apply.click()
    pump(400)
    check("点「应用标注」→ 待应用清零、编辑条收起、形状下拉恢复",
          c.annotation_count() == 0 and c.selected_annotation is None
          and not win.annot_edit_bar.isVisible() and win.annot_shape_combo.isEnabled())
    dpage = doc.load_page(0)
    now_words = {w[4] for w in dpage.get_text("words")}
    check("应用后原 PDF 文字保留、原内容流引用仍在（只是叠加在上方）",
          orig_words <= now_words and all(x in dpage.get_contents() for x in orig_xrefs),
          f"orig_words={len(orig_words)} now={len(now_words)}")
    lines = text_lines(dpage)
    ed_line = next((ln for ln in lines if "F2Edit" in ln["flat"]), None)
    check("导出 PDF 里编辑后的文本为 F2Edit，朝向与画布旋转 45° 一致",
          ed_line is not None and dir_close(ed_line["dir"], 45.0),
          f"dir={ed_line['dir'] if ed_line else None}")
    if ed_line is not None and ed_line["spans"]:
        sp = ed_line["spans"][0]
        check("导出文本保留编辑后的颜色 #43A047 / 字号约 20pt",
              int(sp.get("color", 0)) == 0x43A047 and abs(float(sp.get("size", 0)) - 20.0) < 0.4,
              f"color={hex(int(sp.get('color', 0)))} size={sp.get('size')}")
    dpix = dpage.get_pixmap(dpi=144, alpha=False)
    blue_vis = count_pixels(dpix, (vis_bb.left() - 5, vis_bb.top() - 5,
                                   vis_bb.right() + 5, vis_bb.bottom() + 5), is_blue)
    cy = local_bb.center().y()
    blue_old_side = count_pixels(dpix, (local_bb.left() - 6, cy - 8,
                                        local_bb.left() + 6, cy + 8), is_blue)
    check("导出 PDF 里的旋转矩形按旋转后位置绘制（视觉框内有蓝描边，旧左边位置没有）",
          blue_vis >= 80 and blue_old_side == 0, f"vis={blue_vis} old_left_mid={blue_old_side}")
    green_arrow = count_pixels(dpix, (75, 150, 260, 290), is_green)
    check("导出 PDF 里有编辑后的绿色箭头", green_arrow >= 80, f"green={green_arrow}px")

    # ------------------------------------------------------------------ #
    print("\n[6. 页面旋转时未应用标注保持视觉一致：矩形/箭头不叠角度，文本同步转朝向]")
    win.btn_clear_annotations.click()
    pump(120)
    ref = c.model.find(uid)
    w0, h0 = c.model.display_size(ref)
    ra = Annotation("rect", "#E53935", 3.0, 50, 60, 150, 100, rotation=30)
    aa = Annotation("arrow", "#E53935", 3.0, 60, 150, 160, 150, rotation=30)
    ta = Annotation("text", "#E53935", 3.0, 70, 220, text="RotTxt", rotation=30)
    c.annotations[uid] = [ra, aa, ta]
    c._sync_annotations()
    pump(100)
    c.rotate_annotations([uid], 90)
    with c.model.edit("旋转页面"):
        c.model.rotate_refs([uid], 90)
    pump(200)
    rb = ra.bbox()
    rc = ra.pivot()
    check("页面右转 90°：矩形坐标转过去（宽高互换）、自身旋转角不重复叠加",
          abs(ra.rotation - 30) < 0.01
          and abs(rb.width() - 40) < 1.0 and abs(rb.height() - 100) < 1.0
          and abs(rc.x() - (h0 - 80)) < 1.5 and abs(rc.y() - 100) < 1.5,
          f"rot={ra.rotation:.1f} bbox={rb.width():.1f}x{rb.height():.1f} center=({rc.x():.1f},{rc.y():.1f})")
    check("页面右转 90°：箭头两端点同步映射、旋转角保持 30",
          abs(aa.rotation - 30) < 0.01
          and abs(aa.x1 - (h0 - 150)) < 1.5 and abs(aa.y1 - 60) < 1.5
          and abs(aa.x2 - (h0 - 150)) < 1.5 and abs(aa.y2 - 160) < 1.5,
          f"rot={aa.rotation:.1f} p1=({aa.x1:.1f},{aa.y1:.1f}) p2=({aa.x2:.1f},{aa.y2:.1f})")
    tw, th = len("RotTxt") * ta.text_font_size(), ta.text_font_size() * 1.3
    tc = ta.pivot()
    check("页面右转 90°：文本中心映射、旋转角 +90（30→120）保持朝向",
          abs(ta.rotation - 120) < 0.01
          and abs(tc.x() - (h0 - 227.8)) < 2.0 and abs(tc.y() - 106) < 2.0,
          f"rot={ta.rotation:.1f} center=({tc.x():.1f},{tc.y():.1f}) size={tw:.1f}x{th:.1f}")

    win.close()
    pump(150)
    app.processEvents()


def main() -> int:
    core_tests()
    ui_tests()
    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：")
        for name in FAIL:
            print("  - " + name)
    print("临时目录：" + TMP)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())