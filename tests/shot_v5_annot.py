"""V5.3 真实桌面截图：标注模式（深色 + 应用后 + 浅色），用于 README。

含选中标注后的属性编辑条 / 旋转缩放手柄。
运行：.venv\\Scripts\\python.exe tests\\shot_v5_annot.py
输出：docs\\img\\v5-annot.png / v5-annot-applied.png / v5-annot-light.png
"""
from __future__ import annotations

import os
import sys
import time

os.environ.pop("QT_QPA_PLATFORM", None)
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify import pdfcore  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette, system_theme  # noqa: E402

SHOTS = os.path.join(ROOT, "docs", "img")
TMP = os.path.join(HERE, "tmp_v5")
os.makedirs(SHOTS, exist_ok=True)
os.makedirs(TMP, exist_ok=True)
SAMPLE = os.path.join(HERE, "samples", "差旅报销单-示例.pdf")
if not os.path.exists(SAMPLE):
    sys.path.insert(0, HERE)
    from make_form_samples import ensure_samples
    SAMPLE, _ = ensure_samples()


def pump(ms: int = 200) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def save(widget, name: str) -> None:
    path = os.path.join(SHOTS, name)
    widget.grab().save(path)
    print("saved", path)


def draw_annotations(win: MainWindow, fields: dict) -> None:
    c = win.canvas
    uid = c.model.pages[0].uid
    page = c.items[uid]

    def vp(lx, ly):
        return c.mapFromScene(page.mapToScene(lx, ly))

    def drag(ax, ay, bx, by):
        p1, p2 = vp(ax, ay), vp(bx, by)
        QTest.mousePress(c.viewport(), Qt.LeftButton, Qt.NoModifier, p1)
        QTest.mouseMove(c.viewport(), QPoint((p1.x() + p2.x()) // 2, (p1.y() + p2.y()) // 2))
        QTest.mouseMove(c.viewport(), p2)
        QTest.mouseRelease(c.viewport(), Qt.LeftButton, Qt.NoModifier, p2)
        pump(100)

    tx0, ty0, tx1, ty1 = fields["fill_6"].rect
    mx0, my0, mx1, my1 = fields["fill_4"].rect
    combo = win.annot_shape_combo

    # 1) 红色矩形圈住「合计」栏
    win._annot_swatches["#E53935"].click()
    win.annot_width_spin.setValue(3.0)
    combo.setCurrentIndex(0)
    pump(80)
    drag(tx0 - 8, ty0 - 7, tx1 + 8, ty1 + 7)

    # 2) 蓝色椭圆圈住「餐饮费」栏
    win._annot_swatches["#1E88E5"].click()
    win.annot_width_spin.setValue(2.5)
    combo.setCurrentIndex(1)
    pump(80)
    drag(mx0 - 10, my0 - 6, mx1 + 10, my1 + 6)

    # 3) 橙色箭头指向合计
    win._annot_swatches["#FB8C00"].click()
    win.annot_width_spin.setValue(3.0)
    combo.setCurrentIndex(2)
    pump(80)
    ax, ay = tx0 - 150, ty1 + 26
    bx, by = tx0 - 16, ty0 + 6
    drag(ax, ay, bx, by)

    # 4) 绿色文本标注
    win._annot_swatches["#43A047"].click()
    win.annot_width_spin.setValue(3.5)
    combo.setCurrentIndex(3)
    pump(80)
    QTest.mouseClick(c.viewport(), Qt.LeftButton, Qt.NoModifier, vp(tx0 - 150, ty1 + 46))
    pump(120)
    editor = c._annot_text["editor"] if c._annot_text else None
    if editor is not None:
        editor.setPlainText("合计需复核")
        QTest.keyClick(editor, Qt.Key_Return, Qt.ControlModifier)
    pump(250)

    # 5) 选中红色矩形并稍微旋转：展示 V5.3 的手柄与属性编辑条
    if page.annotations:
        c._select_annotation(page.annotations[0])
        win.annot_rot_spin.setValue(12)
        pump(260)


def main() -> int:
    app = QApplication(sys.argv)
    apply_palette(app, system_theme())
    cfg = os.path.join(TMP, "settings_annot.json")
    if os.path.exists(cfg):
        os.remove(cfg)
    win = MainWindow(Settings(cfg))
    win._ask_on_close = False
    win.resize(1440, 920)
    win.show()
    pump(350)

    win.open_files([SAMPLE], -1)
    pump(650)
    ref = win.model.pages[0]
    fields = {f.name: f for f in win.model.form_fields(ref)}
    win.act_annot.trigger()
    pump(450)
    draw_annotations(win, fields)
    pump(350)
    save(win, "v5-annot.png")

    # 应用标注 → 叠加进 PDF 页面（不改原内容）
    win.btn_annot_apply.click()
    pump(900)
    save(win, "v5-annot-applied.png")

    out_pdf = os.path.join(TMP, "v5-annotated.pdf")
    written, problems = pdfcore.export_pages(win.model.export_items(), out_pdf)
    print("exported", out_pdf, written, problems)

    # 浅色主题下的标注模式
    win.undo()
    pump(400)
    win.apply_system_theme("light")
    pump(500)
    win.act_annot.trigger()
    pump(450)
    draw_annotations(win, fields)
    pump(350)
    save(win, "v5-annot-light.png")

    win.close()
    pump(150)
    print("final sample valid:", fitz.open(out_pdf).page_count if os.path.exists(out_pdf) else "missing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())