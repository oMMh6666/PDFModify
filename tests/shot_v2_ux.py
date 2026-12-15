"""真实平台截图：工具栏新文案 + 页面外勾选框 + 标记密文保持视图。

运行：.venv\\Scripts\\python.exe tests\\shot_v2_ux.py
"""

from __future__ import annotations

import os
import sys
import time

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtWidgets import QApplication, QToolBar

from pdfmodify.mainwindow import MainWindow
from pdfmodify.settings import Settings
from pdfmodify.theme import apply_palette

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
SHOTS = os.path.join(HERE, "shots")
TMP = os.path.join(HERE, "tmp_v2")
os.makedirs(SHOTS, exist_ok=True)
os.makedirs(TMP, exist_ok=True)


def pump(ms: int = 150) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def main() -> int:
    app = QApplication(sys.argv)
    apply_palette(app, "dark")
    win = MainWindow(Settings(os.path.join(TMP, "settings.json")))
    win._ask_on_close = False
    win.resize(1400, 860)
    win.show()
    pump(250)

    bar: QToolBar = win.findChildren(QToolBar)[0]
    print("工具栏：")
    for act in bar.actions():
        w = bar.widgetForAction(act)
        if w is not None:
            print(f"  {act.text() or '<分隔>':<16} 宽 {w.width():>4}px")
    print(f"工具栏总宽 {bar.width()}px")

    win.open_files([os.path.join(SAMPLES, n) for n in
                    ("sample_A.pdf", "sample_B.pdf", "sample_C_scan.pdf")], -1)
    pump(400)
    win.canvas.select([win.model.pages[0].uid, win.model.pages[1].uid])
    win.canvas.set_zoom(0.36)
    win.canvas.verticalScrollBar().setValue(0)
    pump(400)
    win.grab().save(os.path.join(SHOTS, "V2_ux_checkboxes.png"))
    print("勾选框（页外）-> V2_ux_checkboxes.png")

    # 标记密文：保持当前视图
    win.canvas.set_zoom(0.8)
    win.canvas.center_on_ref(win.model.pages[0].uid)
    pump(250)
    z0 = win.canvas.zoom
    win._set_redact_mode(True)
    pump(400)
    print(f"进入标记密文：zoom {z0:.3f} -> {win.canvas.zoom:.3f}")
    win.grab().save(os.path.join(SHOTS, "V2_redact_keep_view.png"))
    print("标记密文 -> V2_redact_keep_view.png")

    win._set_redact_mode(False)
    pump(150)
    win.close()
    print("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())