"""V5.2 标注自检：核心层（叠加上层不改原内容 / 4 种形状 / 渲染 / 保存）+ 界面层
（工具栏同栏「标注」/ 标注条形状·颜色·粗细 / 配置记住最后选项 / 拖动绘制 / 文本输入 /
移动删除撤销 / 应用与保存自动应用 / 失败回退默认）。

运行：.venv\\Scripts\\python.exe tests\\verify_v5_annot.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QTextCursor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDoubleSpinBox, QMenu, QPlainTextEdit, QSlider, QToolBar  # noqa: E402

from pdfmodify import pdfcore  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import (  # noqa: E402
    ANNOT_COLORS, ANNOT_DEFAULT_COLOR, ANNOT_DEFAULT_SHAPE, ANNOT_DEFAULT_WIDTH,
    ANNOT_SHAPES, Settings,
)

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
TMP = tempfile.mkdtemp(prefix="pdfmodify_v5_annot_")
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
    return b > 160 and r < 110 and b - r > 70


# =========================================================================== #
# 一、核心层
# =========================================================================== #
def core_tests() -> None:
    print("== 核心层 ==")
    check("默认标注选项：矩形 / 红色 / 3pt",
          ANNOT_DEFAULT_SHAPE == "rect" and ANNOT_DEFAULT_COLOR == "#E53935"
          and ANNOT_DEFAULT_WIDTH == 3.0)
    shapes = [k for k, _ in ANNOT_SHAPES]
    check("形状恰好 4 种：矩形 椭圆 箭头 文本",
          shapes == ["rect", "ellipse", "arrow", "text"], str(ANNOT_SHAPES))
    colors = [v.upper() for _label, v in ANNOT_COLORS]
    check("常用颜色齐全（红橙黄绿青蓝紫品红黑灰 ≥8 种）",
          len(colors) >= 8 and "#E53935" in colors and len(set(colors)) == len(colors),
          f"{len(colors)} 种")
    defaults = Settings(os.path.join(TMP, "defaults.json"))
    check("Settings 默认记住 标注形状/颜色/粗细",
          defaults.get("annot_shape") == "rect" and defaults.get("annot_color") == "#E53935"
          and float(defaults.get("annot_width")) == 3.0)

    # --- 空白页：4 种形状 + 叠层不改原内容 ---
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 72), "原始内容 Original", fontsize=14)
    original_words = {w[4] for w in page.get_text("words")}
    original_contents = doc.xref_get_key(page.xref, "Contents")[1]
    import re
    original_xrefs = [int(m) for m in re.findall(r"(\d+)\s+0\s+R", original_contents)]
    specs = [
        {"shape": "rect", "rect": (80, 140, 260, 230), "color": "#E53935", "width": 3.0},
        {"shape": "ellipse", "rect": (320, 140, 500, 230), "color": "#1E88E5", "width": 3.0},
        {"shape": "arrow", "p1": (80, 300), "p2": (260, 300), "color": "#E53935", "width": 3.0},
        {"shape": "text", "pos": (80, 360), "text": "标注文本ABC", "color": "#E53935", "width": 3.0},
    ]
    applied = pdfcore.apply_page_annotations(doc, 0, specs)
    check("apply_page_annotations 应用 4 条标注", applied == 4, str(applied))
    page = doc.load_page(0)
    new_contents = doc.xref_get_key(page.xref, "Contents")[1]
    check("原始页面内容流引用一个不少（只在上方叠加新层）",
          all(re.search(rf"\b{x}\s+0\s+R", new_contents) for x in original_xrefs),
          f"orig={original_xrefs} now={new_contents}")
    new_words = {w[4] for w in page.get_text("words")}
    check("原始文字全部保留，未被标注覆盖或删除",
          original_words <= new_words, f"orig={len(original_words)} now={len(new_words)}")
    check("标注文本可读回（'标注文本' 在页面里）", "标注文本" in "".join(page.get_text().split()))

    pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
    red_rect = count_pixels(pix, (75, 135, 265, 235), is_red)
    red_rect_inner = count_pixels(pix, (105, 155, 235, 215), is_red)
    blue_oval = count_pixels(pix, (315, 135, 505, 235), is_blue)
    blue_oval_inner = count_pixels(pix, (355, 165, 465, 205), is_blue)
    red_arrow = count_pixels(pix, (75, 285, 270, 315), is_red)
    red_text = count_pixels(pix, (75, 345, 230, 385), is_red)
    check("矩形：红色描边可见", red_rect >= 200, f"{red_rect} px")
    check("矩形：内部不填充，不遮盖原内容", red_rect_inner == 0, f"内部红像素 {red_rect_inner}")
    check("椭圆：蓝色描边可见", blue_oval >= 150, f"{blue_oval} px")
    check("椭圆：内部不填充", blue_oval_inner == 0, f"内部蓝像素 {blue_oval_inner}")
    check("箭头：红线 + 箭头可见", red_arrow >= 150, f"{red_arrow} px")
    check("文本：红色中文/英文可见", red_text >= 80, f"{red_text} px")

    saved = os.path.join(TMP, "core_annotated.pdf")
    doc.save(saved, garbage=3, deflate=True)
    doc.close()
    reopened = fitz.open(saved)
    check("保存后标注仍在（重新打开绘制数/文字仍在）",
          len(reopened.load_page(0).get_drawings()) >= 4
          and "标注文本" in "".join(reopened.load_page(0).get_text().split()))
    reopened.close()

    # --- 差旅报销单合成样张：表单控件与原内容在叠加标注后原样保留 ---
    form_doc = fitz.open(SRC_FORM)
    fpage = form_doc.load_page(0)
    f_words = {w[4] for w in fpage.get_text("words")}
    f_contents = form_doc.xref_get_key(fpage.xref, "Contents")[1]
    f_xrefs = [int(m) for m in re.findall(r"(\d+)\s+0\s+R", f_contents)]
    n_widgets = len(list(fpage.widgets()))
    n_images = len(fpage.get_images(full=True))
    count = pdfcore.apply_page_annotations(form_doc, 0, [
        {"shape": "rect", "rect": (60, 60, 200, 120), "color": "#E53935", "width": 4.0},
        {"shape": "text", "pos": (60, 700), "text": "表单旁标注", "color": "#43A047", "width": 3.0},
    ])
    fpage = form_doc.load_page(0)
    f_new_contents = form_doc.xref_get_key(fpage.xref, "Contents")[1]
    check("表单 PDF：叠加 2 条标注", count == 2, str(count))
    check("表单 PDF：18 个控件原样保留", len(list(fpage.widgets())) == n_widgets == 18)
    check("表单 PDF：原始文字与原内容流引用全保留",
          f_words <= {w[4] for w in fpage.get_text("words")}
          and all(re.search(rf"\b{x}\s+0\s+R", f_new_contents) for x in f_xrefs))
    check("表单 PDF：原始图片对象数不变", len(fpage.get_images(full=True)) == n_images)
    form_doc.close()

    # --- 无效输入不崩溃 ---
    bad = fitz.open()
    bad.new_page()
    n_bad = pdfcore.apply_page_annotations(bad, 0, [
        {"shape": "rect", "rect": (0, 0, 0, 0)},
        {"shape": "arrow", "p1": (10, 10), "p2": (10, 10)},
        {"shape": "text", "pos": (10, 10), "text": "   "},
        {"shape": "unknown"},
    ])
    check("空矩形/重合箭头/空文本/未知形状被忽略且不报错", n_bad == 0, str(n_bad))
    bad.close()


# =========================================================================== #
# 二、界面层
# =========================================================================== #
def ui_tests() -> None:
    print("\n== 界面层（offscreen） ==")
    app = QApplication.instance() or QApplication(sys.argv)
    cfg = os.path.join(TMP, "ui_settings.json")
    win = MainWindow(Settings(cfg))
    win._ask_on_close = False
    win.resize(1440, 920)
    win.show()
    pump(200)

    print("\n[1. 工具栏 / 菜单入口：涂黑后同一栏增加「标注」]")
    toolbar = win.findChild(QToolBar)
    actions = [a for a in toolbar.actions() if not a.isSeparator()]
    labels = [toolbar.widgetForAction(a).text() for a in actions if toolbar.widgetForAction(a)]
    check("工具栏短文字顺序：涂黑 后紧跟 标注，且在同一栏",
          "标注" in labels and labels.index("标注") == labels.index("涂黑") + 1,
          str(labels))
    groups, cur = [], []
    for a in toolbar.actions():
        if a.isSeparator():
            if cur:
                groups.append(tuple(cur)); cur = []
        else:
            b = toolbar.widgetForAction(a)
            cur.append(b.text() if b is not None else a.text())
    if cur:
        groups.append(tuple(cur))
    check("分组：删页/提取/拼版/拆页/裁剪 一栏；填表/涂黑/标注/水印 同一栏；签名单独一栏",
          ("删页", "提取", "拼版", "拆页", "裁剪") in groups
          and ("填表", "涂黑", "标注", "水印") in groups and ("签名",) in groups, str(groups))
    check("act_annot 存在、checkable、有图标，未打开文档时禁用",
          win.act_annot.isCheckable() and not win.act_annot.icon().isNull() and not win.act_annot.isEnabled())
    edit_texts = []
    for menu in win.findChildren(QMenu):
        texts = [a.text() for a in menu.actions()]
        if "标注" in texts:
            edit_texts = texts
            break
    check("编辑菜单里有「标注」", "标注" in edit_texts, str(edit_texts))

    win.open_files([SRC_FORM])
    pump(400)
    check("打开文档后 act_annot 启用", win.act_annot.isEnabled() and len(win.model.pages) == 1)
    check("初始标注条隐藏", not win.annot_bar.isVisible())
    win.act_annot.trigger()
    pump(200)
    c = win.canvas
    uid = c.model.pages[0].uid
    page = c.items[uid]
    check("触发标注 → canvas.mode=annot、按钮勾选、标注条显示",
          c.mode == "annot" and win.act_annot.isChecked() and win.annot_bar.isVisible(),
          f"mode={c.mode}")
    check("工具栏/菜单其他模式按钮未被同时勾选",
          not win.act_redact.isChecked() and not win.act_form.isChecked()
          and not win.redact_bar.isVisible() and not win.form_bar.isVisible())

    print("\n[2. 标注条：形状 4 种 / 常用颜色默认红 / 横向滑条+手动输入]")
    combo = win.annot_shape_combo
    combo_texts = [combo.itemText(i) for i in range(combo.count())]
    check("形状只有：矩形 椭圆 箭头 文本 4 种",
          combo_texts == ["矩形", "椭圆", "箭头", "文本"] and combo.count() == 4, str(combo_texts))
    check("默认形状矩形", combo.currentText() == "矩形" and c.annot_shape == "rect")
    check("颜色是常见色板（≥8 个），默认选中红色",
          len(win._annot_swatches) >= 8 and c.annot_color.upper() == "#E53935"
          and win._annot_swatches["#E53935"].isChecked(), f"{len(win._annot_swatches)} 个")
    check("粗细控件：QSlider 横向 + QDoubleSpinBox 可手动输入",
          isinstance(win.annot_width_slider, QSlider)
          and win.annot_width_slider.orientation() == Qt.Horizontal
          and isinstance(win.annot_width_spin, QDoubleSpinBox)
          and win.annot_width_spin.isEnabled()
          and abs(win.annot_width_spin.value() - 3.0) < 0.01
          and win.annot_width_spin.suffix().strip() == "pt",
          f"spin={win.annot_width_spin.value()} suffix={win.annot_width_spin.suffix()!r}")
    check("粗细范围 0.5–100 pt，步进可拖可输",
          abs(win.annot_width_slider.minimum() - 5) <= 1
          and abs(win.annot_width_slider.maximum() - 1000) <= 1
          and abs(win.annot_width_spin.minimum() - 0.5) < 0.01
          and abs(win.annot_width_spin.maximum() - 100.0) < 0.01,
          f"slider={win.annot_width_slider.minimum()}..{win.annot_width_slider.maximum()}")

    print("\n[3. 拖画：矩形 / 椭圆 / 箭头；点页输入文本]")
    def vp(lx, ly):
        return c.mapFromScene(page.mapToScene(lx, ly))

    def drag(ax, ay, bx, by):
        p1, p2 = vp(ax, ay), vp(bx, by)
        QTest.mousePress(c.viewport(), Qt.LeftButton, Qt.NoModifier, p1)
        QTest.mouseMove(c.viewport(), QPoint((p1.x() + p2.x()) // 2, (p1.y() + p2.y()) // 2))
        QTest.mouseMove(c.viewport(), p2)
        QTest.mouseRelease(c.viewport(), Qt.LeftButton, Qt.NoModifier, p2)
        pump(80)

    combo.setCurrentIndex(0); drag(70, 70, 210, 130)
    combo.setCurrentIndex(1); drag(240, 70, 350, 130)
    combo.setCurrentIndex(2); drag(70, 160, 210, 190)
    check("画布拖出 3 条形状：矩形 / 椭圆 / 箭头",
          c.annotation_count() == 3
          and [a.shape for a in c.annotations[uid]] == ["rect", "ellipse", "arrow"],
          str([a.shape for a in c.annotations[uid]]))
    check("新标注使用默认样式：红色 #E53935、粗细 3.0",
          all(a.color.upper() == "#E53935" and abs(a.width - 3.0) < 0.01 for a in c.annotations[uid]))

    combo.setCurrentIndex(3)
    p = vp(70, 230)
    QTest.mouseClick(c.viewport(), Qt.LeftButton, Qt.NoModifier, p)
    pump(100)
    editor = c._annot_text["editor"] if c._annot_text else None
    check("文本形状：点击页面弹出内嵌多行输入框",
          isinstance(editor, QPlainTextEdit), str(type(editor).__name__))
    if editor is not None:
        editor.setPlainText("重点看这里")
        editor.moveCursor(QTextCursor.MoveOperation.End)
        QTest.keyClick(editor, Qt.Key_Return)
        QTest.keyClicks(editor, "line2")
        pump(80)
        still_editing = c._annot_text is not None and editor.toPlainText() == "重点看这里\nline2"
        QTest.keyClick(editor, Qt.Key_Return, Qt.ControlModifier)
        pump(120)
    else:
        still_editing = False
    texts = [a for a in c.annotations[uid] if a.shape == "text"]
    check("输入中文，Enter 换行不提交，Ctrl+Enter 提交 → 生成两行文本标注（已标 4 处）",
          still_editing and c.annotation_count() == 4 and len(texts) == 1
          and texts[0].text == "重点看这里\nline2"
          and "已标 4 处" in win.annot_label.text(),
          f"count={c.annotation_count()} text={texts[0].text if texts else None!r} label={win.annot_label.text()!r}")
    check("待应用标注计入未保存改动（标题带 *）", win.is_dirty())

    print("\n[4. 修改选项：颜色 / 滑条 / 手动输入，写入 settings.json 并可恢复]")
    win._annot_swatches["#1E88E5"].click()
    pump(80)
    check("点蓝色色块 → 当前颜色变蓝且只选中蓝色",
          c.annot_color.upper() == "#1E88E5"
          and win._annot_swatches["#1E88E5"].isChecked()
          and not win._annot_swatches["#E53935"].isChecked())
    win.annot_width_slider.setValue(80)  # 8.0 pt
    pump(80)
    check("横向拖滑条到 8.0 → 手动输入框同步 8.0、画布样式 8.0",
          abs(win.annot_width_spin.value() - 8.0) < 0.01 and abs(c.annot_width - 8.0) < 0.01,
          f"spin={win.annot_width_spin.value()} canvas={c.annot_width}")
    win.annot_width_spin.setValue(100.0)  # 手动输入上限
    pump(80)
    check("手动输入 100 → 滑条同步到 1000、画布样式 100",
          win.annot_width_slider.value() == 1000 and abs(c.annot_width - 100.0) < 0.01,
          f"slider={win.annot_width_slider.value()} canvas={c.annot_width}")
    win.annot_width_spin.setValue(6.5)  # 手动输入
    pump(80)
    check("手动输入 6.5 → 滑条同步到 65、画布样式 6.5",
          win.annot_width_slider.value() == 65 and abs(c.annot_width - 6.5) < 0.01,
          f"slider={win.annot_width_slider.value()} canvas={c.annot_width}")
    combo.setCurrentIndex(1)  # 椭圆
    pump(80)
    drag(240, 160, 350, 210)
    last = c.annotations[uid][-1]
    check("新画的椭圆使用新选项（蓝色、6.5pt、椭圆）",
          last.shape == "ellipse" and last.color.upper() == "#1E88E5"
          and abs(last.width - 6.5) < 0.01, f"{last.shape} {last.color} {last.width}")
    reloaded = Settings(cfg)
    check("配置文件 settings.json 已记住最后选项（椭圆/蓝/6.5）",
          reloaded.get("annot_shape") == "ellipse"
          and str(reloaded.get("annot_color")).upper() == "#1E88E5"
          and abs(float(reloaded.get("annot_width")) - 6.5) < 0.01,
          f"shape={reloaded.get('annot_shape')} color={reloaded.get('annot_color')} width={reloaded.get('annot_width')}")

    print("\n[5. 选中 / Del 删除 / Ctrl+Z 撤销上一条 / 清除]")
    before = c.annotation_count()
    # 刚画完的最后一条处于选中态，按 Del 删除
    c.setFocus()
    QTest.keyClick(c, Qt.Key_Delete)
    pump(100)
    check("选中新标注按 Del → 删除该标注，不删页面",
          c.annotation_count() == before - 1 and len(c.model.pages) == 1,
          f"{before} → {c.annotation_count()}")
    win.undo()
    pump(100)
    check("标注模式 Ctrl+Z → 撤销上一条未应用标注",
          c.annotation_count() == before - 2 and len(c.model.pages) == 1,
          f"count={c.annotation_count()}")
    win.btn_clear_annotations.click()
    pump(120)
    check("点「清除标注」→ 待应用清零、按钮禁用",
          c.annotation_count() == 0 and not win.btn_annot_apply.isEnabled()
          and not win.btn_clear_annotations.isEnabled())
    # 拖动已有的标注：点标注内部按住拖动，坐标跟随且不改变形状/颜色
    combo.setCurrentIndex(0); drag(70, 70, 210, 130)
    ann = c.annotations[uid][-1]
    old = (ann.x1, ann.y1, ann.x2, ann.y2)
    p1, p2 = vp(140, 100), vp(190, 130)
    QTest.mousePress(c.viewport(), Qt.LeftButton, Qt.NoModifier, p1)
    QTest.mouseMove(c.viewport(), p2)
    QTest.mouseRelease(c.viewport(), Qt.LeftButton, Qt.NoModifier, p2)
    pump(100)
    check("拖动已有标注：整条平移约 +50/+30pt，形状与颜色不变",
          abs((ann.x1 - old[0]) - 50) < 4 and abs((ann.y1 - old[1]) - 30) < 4
          and abs((ann.x2 - ann.x1) - (old[2] - old[0])) < 0.5
          and ann.shape == "rect" and ann.color.upper() == "#1E88E5",
          f"dx={ann.x1 - old[0]:.1f} dy={ann.y1 - old[1]:.1f}")
    win.btn_clear_annotations.click()
    pump(100)

    print("\n[6. 应用标注：浮在原 PDF 上方，不改原内容；可 Ctrl+Z 撤销/重做]")
    combo.setCurrentIndex(0); drag(70, 70, 210, 130)       # 蓝矩形
    combo.setCurrentIndex(2); drag(70, 150, 220, 190)      # 蓝箭头
    combo.setCurrentIndex(3)
    p = vp(70, 230); QTest.mouseClick(c.viewport(), Qt.LeftButton, Qt.NoModifier, p); pump(80)
    editor = c._annot_text["editor"] if c._annot_text else None
    if editor is not None:
        editor.setPlainText("界面标注ABC")
        QTest.keyClick(editor, Qt.Key_Return, Qt.ControlModifier)
        pump(100)
    doc = c.model.doc_of(c.model.pages[0])
    orig_words = {w[4] for w in doc.load_page(0).get_text("words")}
    orig_contents = doc.xref_get_key(doc.load_page(0).xref, "Contents")[1]
    import re
    orig_xrefs = [int(m) for m in re.findall(r"(\d+)\s+0\s+R", orig_contents)]
    win.btn_annot_apply.click()
    pump(300)
    doc = c.model.doc_of(c.model.pages[0])
    dpage = doc.load_page(0)
    now_words = {w[4] for w in dpage.get_text("words")}
    now_contents = doc.xref_get_key(dpage.xref, "Contents")[1]
    check("点「应用标注」→ 待应用清零、页面上已有标注",
          c.annotation_count() == 0 and "界面标注" in "".join(dpage.get_text().split()))
    check("应用后原 PDF 文字、控件、内容流引用全部保留（不覆盖原内容）",
          orig_words <= now_words and len(list(dpage.widgets())) == 18
          and all(re.search(rf"\b{x}\s+0\s+R", now_contents) for x in orig_xrefs))
    dpix = dpage.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
    check("应用后页面渲染出蓝色标注",
          count_pixels(dpix, (65, 65, 215, 135), is_blue) >= 100
          and count_pixels(dpix, (65, 145, 225, 195), is_blue) >= 80)
    win.undo()
    pump(250)
    doc = c.model.doc_of(c.model.pages[0])
    check("Ctrl+Z 撤销应用：标注消失、原内容还在",
          "界面标注" not in "".join(doc.load_page(0).get_text().split())
          and orig_words <= {w[4] for w in doc.load_page(0).get_text("words")})
    win.redo()
    pump(250)
    doc = c.model.doc_of(c.model.pages[0])
    check("Ctrl+Y 重做：标注回来",
          "界面标注" in "".join(doc.load_page(0).get_text().split()))

    print("\n[7. 保存前自动应用 + 导出 PDF 带标注]")
    combo.setCurrentIndex(0); drag(260, 300, 380, 360)
    check("画一条未应用的矩形用于保存测试", c.annotation_count() == 1)
    import pdfmodify.mainwindow as mwmod
    orig_dialog = mwmod.SaveDialog

    class RejectDialog(orig_dialog):
        def exec(self):
            return 0

    mwmod.SaveDialog = RejectDialog
    try:
        win.save_as()
        pump(250)
    finally:
        mwmod.SaveDialog = orig_dialog
    doc = c.model.doc_of(c.model.pages[0])
    dpix = doc.load_page(0).get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
    check("保存前自动把未应用标注叠进页面（不会漏掉）",
          c.annotation_count() == 0
          and count_pixels(dpix, (255, 295, 385, 365), is_blue) >= 100)
    out = os.path.join(TMP, "ui_annotated_export.pdf")
    written, problems = pdfcore.export_pages(win.model.export_items(), out)
    edoc = fitz.open(out)
    epage = edoc.load_page(0)
    epix = epage.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
    check("界面模型导出 PDF：页数正常、标注在、原文字与控件在",
          written == 1 and not problems and len(list(epage.widgets())) == 18
          and "界面标注" in "".join(epage.get_text().split())
          and count_pixels(epix, (255, 295, 385, 365), is_blue) >= 100,
          f"written={written} problems={problems}")
    edoc.close()

    print("\n[8. 标注条在窄窗口（900px）不裁切、不重叠；配置非法值回退默认]")
    if win.canvas.mode != "annot":
        win.act_annot.trigger()
    pump(150)
    win.resize(900, 700)
    pump(300)
    bar = win.annot_bar
    widgets = [win.annot_label, win.annot_shape_combo, win.annot_width_slider,
               win.annot_width_spin, win.btn_clear_annotations, win.btn_annot_apply, win.btn_leave_annot]
    widgets += list(win._annot_swatches.values())
    ok_fit = True
    detail = []
    for w in widgets:
        p = w.mapTo(bar, QPoint(0, 0))
        good = p.x() >= 0 and p.x() + w.width() <= bar.width() and p.y() >= 0 \
            and p.y() + w.height() <= bar.height() and w.width() >= min(w.sizeHint().width(), w.minimumWidth() or 0) - 1
        if not good:
            ok_fit = False
            detail.append((type(w).__name__, p.x(), w.width(), w.sizeHint().width(), bar.width()))
    check("900px 窗口下标注条全部控件在条内且不裁切", bar.isVisible() and ok_fit, str(detail))
    if win.canvas.mode == "annot":
        win.act_annot.trigger()
    pump(100)

    bad_cfg = os.path.join(TMP, "bad_settings.json")
    with open(bad_cfg, "w", encoding="utf-8") as fh:
        json.dump({"annot_shape": "bogus", "annot_color": "#123456", "annot_width": 999}, fh)
    bad_win = MainWindow(Settings(bad_cfg))
    bad_win._ask_on_close = False
    check("配置里形状/颜色/粗细非法 → 回退矩形/红/3.0 不崩溃",
          bad_win._annot_shape == "rect" and bad_win._annot_color.upper() == "#E53935"
          and abs(bad_win._annot_width - 3.0) < 0.01,
          f"{bad_win._annot_shape} {bad_win._annot_color} {bad_win._annot_width}")
    bad_win.close()

    restored_cfg = os.path.join(TMP, "restored_settings.json")
    rset = Settings(restored_cfg)
    rset.set("annot_shape", "ellipse"); rset.set("annot_color", "#1E88E5"); rset.set("annot_width", 6.5)
    rset.save()
    restored = MainWindow(Settings(restored_cfg))
    restored._ask_on_close = False
    check("重新打开程序恢复上次标注选项（形状/颜色/粗细 → 控件与画布）",
          restored.annot_shape_combo.currentData() == "ellipse"
          and restored.canvas.annot_shape == "ellipse"
          and restored.canvas.annot_color.upper() == "#1E88E5"
          and restored._annot_swatches["#1E88E5"].isChecked()
          and abs(restored.annot_width_slider.value() - 65) <= 1
          and abs(restored.annot_width_spin.value() - 6.5) < 0.01
          and abs(restored.canvas.annot_width - 6.5) < 0.01)
    restored.close()

    win.close_document(ask=False)
    pump(150)
    win.close()
    pump(100)


def main() -> int:
    core_tests()
    ui_tests()
    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败列表：")
        for name in FAIL:
            print("  - " + name)
    print(f"临时目录：{TMP}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())