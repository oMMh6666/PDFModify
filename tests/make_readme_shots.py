"""生成 README 用的界面截图（真实平台渲染，不能用 offscreen：字体库不加载会变方块）。

运行：.venv\\Scripts\\python.exe tests\\make_readme_shots.py
输出：docs\\img\\*.png
"""

from __future__ import annotations

import os
import sys
import time

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QPoint, QRectF
from PySide6.QtWidgets import QApplication

from pdfmodify.dialogs import NupDialog
from pdfmodify.mainwindow import MainWindow
from pdfmodify.settings import Settings
from pdfmodify.theme import apply_palette

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEMO = os.path.join(HERE, "demo")
SHOTS = os.path.join(ROOT, "docs", "img")
TMP = os.path.join(HERE, "tmp_readme")
os.makedirs(SHOTS, exist_ok=True)
os.makedirs(TMP, exist_ok=True)

A = os.path.join(DEMO, "demo_验收报告.pdf")
B = os.path.join(DEMO, "demo_报价单.pdf")
C = os.path.join(HERE, "samples", "sample_C_scan.pdf")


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
    apply_palette(app, "dark")
    win = MainWindow(Settings(os.path.join(TMP, "settings.json")))
    win._ask_on_close = False
    win.resize(1440, 900)
    win.show()
    pump(400)

    # 1) 主界面：三份不同来源的文档，背面按来源染色，页外勾选框
    win.open_files([A, B, C], -1)
    pump(600)
    win.canvas.set_zoom(0.34)
    pump(200)
    win.canvas.horizontalScrollBar().setValue(0)
    win.canvas.verticalScrollBar().setValue(0)
    pump(500)
    # 把光标停在两页之间，顺便拍出"插入位置"的竖线
    cv = win.canvas
    ref = win.model.pages[2]
    item = cv.items[ref.uid]
    left = cv.mapFromScene(item.sceneBoundingRect().left() - 6, 0)
    cv._update_drop_indicator(QPoint(int(left.x()) + 4, 300))
    pump(300)
    save(win, "01-main.png")
    cv._clear_indicator()
    pump(100)

    # 2) 标记密文：保持当前视图，页面上已有两处待应用的黑框
    win.canvas.clear_marks()
    win._set_redact_mode(True)
    pump(200)
    cv.set_zoom(0.9)
    pump(200)
    cv.center_on_ref(win.model.pages[0].uid)
    pump(400)
    uid0 = win.model.pages[0].uid
    uid1 = win.model.pages[1].uid
    cv.marks[uid0] = [QRectF(46, 428, 380, 30), QRectF(46, 336, 300, 26)]
    cv.marks[uid1] = [QRectF(46, 150, 330, 28)]
    cv._sync_boxes()
    cv.marksChanged.emit(cv.mark_count())
    cv.viewport().update()
    pump(400)
    save(win, "02-redact.png")
    win._set_redact_mode(False)
    pump(200)

    # 3) 拼版对话框
    dialog = NupDialog(win._templates, len(win.model.pages), len(win.model.pages), win)
    dialog.show()
    pump(500)
    save(dialog, "03-nup.png")
    dialog.close()
    pump(100)

    # 4) 浅色主题主界面（同一份文档）
    # 深浅色现在自动跟随系统，截图需要浅色时直接指定主题（apply_system_theme 带参数仅测试/截图用）
    win.apply_system_theme("light")
    pump(400)
    win.canvas.set_zoom(0.34)
    win.canvas.verticalScrollBar().setValue(0)
    pump(600)
    save(win, "04-light.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())