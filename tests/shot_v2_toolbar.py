"""真实平台截图：工具栏按钮间距（V2 细调）+ 拼版对话框。

运行：.venv\\Scripts\\python.exe tests\\shot_v2_toolbar.py
"""

from __future__ import annotations

import os
import sys
import time

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtWidgets import QApplication, QToolBar

from pdfmodify import templates
from pdfmodify.dialogs import NupDialog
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
    win.resize(1440, 300)
    win.show()
    pump(300)

    bar: QToolBar = [b for b in win.findChildren(QToolBar)][0]
    row = []
    for act in bar.actions():
        w = bar.widgetForAction(act)
        if w is not None:
            row.append((act.text() or "-", w.width(), w.x()))
    print("工具栏按钮：")
    for text, width, x in row:
        print(f"  {text:<10} 宽 {width:>3}px  x={x:>4}")
    win.grab().save(os.path.join(SHOTS, "V2_toolbar.png"))
    print("工具栏 -> V2_toolbar.png")

    # 拼版对话框（参数区）
    tpls = templates.load_templates(os.path.join(TMP, "templates.json"))
    dialog = NupDialog(tpls, selected=6, total=8, parent=win,
                       templates_path_override=os.path.join(TMP, "templates.json"))
    dialog.show()
    pump(300)
    dialog.grab().save(os.path.join(SHOTS, "V2_nup_dialog.png"))
    print(f"拼版对话框 -> V2_nup_dialog.png  ({dialog.width()}x{dialog.height()})")
    dialog.close()
    win.close()
    print("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())