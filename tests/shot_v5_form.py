"""V5 真实平台截图：填写表单模式（内联输入框 + 复选框）→ 应用后的成品与浅色主题。

运行：.venv\\Scripts\\python.exe tests\\shot_v5_form.py
输出：docs\\img\\v5-form.png / v5-form-applied.png / v5-form-light.png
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
from PySide6.QtCore import QPoint  # noqa: E402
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


def main() -> int:
    app = QApplication(sys.argv)
    apply_palette(app, system_theme())
    win = MainWindow(Settings(os.path.join(TMP, "settings.json")))
    win._ask_on_close = False
    win.resize(1440, 920)
    win.show()
    pump(350)

    win.open_files([SAMPLE], -1)
    pump(600)
    win.act_form.trigger()
    pump(500)

    canvas = win.canvas
    uid = canvas.model.pages[0].uid
    fields = {f.name: f for f in canvas._form_fields[uid]}
    editors = {x: p.widget() for x, p in canvas._form_proxies[uid].items()}
    values = {
        "fill_16": "王小明",
        "fill_17": "研发测试部",
        "fill_18": "高级工程师",
        "fill_19": "13800138000",
        "fill_20": "上海 → 深圳",
        "fill_22": "2026-12-22",
        "fill_23": "2026-12-25",
        "undefined": "网约车",
        "fill_2": "1280",
        "fill_3": "960",
        "fill_4": "320",
        "fill_5": "100",
        "fill_6": "2660",
    }
    for name, text in values.items():
        editors[int(fields[name].xref)].setText(text)
    editors[int(fields["fill_21"].xref)].setPlainText("客户现场技术支持\n第二天：现场联调\n第三天：验收")
    pump(200)

    # 勾选：飞机、高铁（点画布上的复选框）
    item = canvas.items[uid]
    for name in ("Check Box1", "Check Box2"):
        disp = canvas._visual_to_display_rect(canvas.model.pages[0], fields[name].rect)
        vp = canvas.mapFromScene(item.mapToScene(disp.center()))
        QTest.mouseClick(canvas.viewport(), Qt_LeftButton, Qt_NoModifier, vp)
        pump(120)
    pump(300)
    save(win, "v5-form.png")

    # 点「应用填写」→ 退出填写模式，页面重绘为成品
    win.btn_form_apply.click()
    pump(900)
    save(win, "v5-form-applied.png")

    # 导出这份成品 PDF 供核对
    out_pdf = os.path.join(TMP, "v5-form-filled.pdf")
    written, problems = pdfcore.export_pages(win.model.export_items(), out_pdf)
    print("exported", out_pdf, written, problems)

    # 浅色主题下的填写模式
    win.undo()
    pump(400)
    win.apply_system_theme("light")
    pump(500)
    win.act_form.trigger()
    pump(500)
    canvas = win.canvas
    uid = canvas.model.pages[0].uid
    fields = {f.name: f for f in canvas._form_fields[uid]}
    editors = {x: p.widget() for x, p in canvas._form_proxies[uid].items()}
    for name in ("fill_16", "fill_17", "fill_19", "fill_20"):
        editors[int(fields[name].xref)].setText(values[name])
    editors[int(fields["fill_21"].xref)].setPlainText("客户现场技术支持\n第二天：现场联调")
    dispatch_checkbox_click(canvas, uid, fields, "Check Box1")
    pump(400)
    save(win, "v5-form-light.png")

    win.close()
    pump(150)
    print("final sample valid:", fitz.open(out_pdf).page_count if os.path.exists(out_pdf) else "missing")
    return 0


try:
    from PySide6.QtCore import Qt

    Qt_LeftButton = Qt.LeftButton
    Qt_NoModifier = Qt.NoModifier
except Exception:  # noqa: BLE001
    Qt_LeftButton = Qt_NoModifier = None


def dispatch_checkbox_click(canvas, uid: str, fields: dict, name: str) -> None:
    from PySide6.QtCore import Qt

    canvas._toggle_form_checkbox_at(canvas.mapFromScene(
        canvas.items[uid].mapToScene(canvas._visual_to_display_rect(canvas.model.pages[0], fields[name].rect).center())))
    QTest.qWait(80)
    _ = Qt


if __name__ == "__main__":
    raise SystemExit(main())