"""真实平台截图：空状态、色板、对话框、浅色主题、多文件多页。"""

from __future__ import annotations

import os
import sys
import time

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from pdfmodify.dialogs import NupDialog, PasswordDialog, SaveDialog
from pdfmodify.mainwindow import MainWindow
from pdfmodify.settings import Settings
from pdfmodify.templates import load_templates
from pdfmodify.theme import apply_palette

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
SHOTS = os.path.join(HERE, "shots")


def pump(ms=250):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.01)


def main():
    app = QApplication(sys.argv)
    settings = Settings(os.path.join(SHOTS, "_tmp_settings.json"))
    settings.set("window", [1360, 880])
    apply_palette(app, "dark")
    app.setFont(QFont("Microsoft YaHei UI", 9))

    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump(400)
    win.grab().save(os.path.join(SHOTS, "S1_empty.png"))

    dlg = SaveDialog("D:/示例/合并输出.pdf", 8, win)
    dlg.show()
    pump(300)
    dlg.grab().save(os.path.join(SHOTS, "S2_save_dialog.png"))
    dlg.close()

    nup = NupDialog(load_templates(), 5, 8, win)
    nup.show()
    pump(300)
    nup.grab().save(os.path.join(SHOTS, "S3_nup_dialog.png"))
    nup.close()

    pwd = PasswordDialog("发票2026.pdf", win)
    pwd.show()
    pump(250)
    pwd.grab().save(os.path.join(SHOTS, "S4_password.png"))
    pwd.close()

    win.open_files([os.path.join(SAMPLES, "sample_A.pdf")], -1)
    pump(400)
    win.apply_system_theme("light")
    pump(400)
    win.grab().save(os.path.join(SHOTS, "S5_light_theme.png"))
    win.apply_system_theme("dark")
    pump(300)

    win.close()
    print("done")


if __name__ == "__main__":
    main()
