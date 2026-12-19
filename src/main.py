"""程序入口。"""

from __future__ import annotations

import logging
import os
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from pdfmodify import APP_NAME, pdfcore
from pdfmodify.icons import app_icon
from pdfmodify.mainwindow import MainWindow
from pdfmodify.settings import Settings
from pdfmodify.theme import apply_palette, system_theme


def _setup_logging() -> None:
    level = logging.DEBUG if os.environ.get("PDFMODIFY_DEBUG") else logging.WARNING
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def main() -> int:
    _setup_logging()
    if "--smoke" in sys.argv:  # 打包后核心层自检：结果写到 exe 旁边的 smoke_report.txt
        from pdfmodify.paths import app_dir
        from pdfmodify import smoke

        return smoke.run(os.path.join(app_dir(), "smoke_report.txt"))

    if sys.platform == "win32":
        try:  # 任务栏图标与窗口归属（不然任务栏显示成 python.exe）
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PDFModify.Desktop.1")
        except Exception:  # noqa: BLE001
            pass

    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    # 应用级图标：对话框/任务栏都用这一套多尺寸图，别退化成 Qt 默认图标
    app.setWindowIcon(app_icon())

    settings = Settings()
    # 深浅色自动跟随系统（没有手动切换、没有配置项）
    apply_palette(app, system_theme())
    app.setFont(QFont("Microsoft YaHei UI", 9))

    window = MainWindow(settings)
    # 运行中系统切了深色/浅色，界面跟着变（Qt 6.5+ 的 colorSchemeChanged；没有就只在启动时读一次）
    hints = app.styleHints()
    if hasattr(hints, "colorSchemeChanged"):
        hints.colorSchemeChanged.connect(lambda *_: window.apply_system_theme())
    window.show()

    args = sys.argv[1:]
    files = pdfcore.iter_pdf_paths(args)
    if files:
        QTimer.singleShot(30, lambda: window.open_files(files, -1))

    # 自检/打包测速用：--exit-after 毫秒
    if "--exit-after" in args:
        try:
            delay = int(args[args.index("--exit-after") + 1])
        except (IndexError, ValueError):
            delay = 1000
        QTimer.singleShot(max(0, delay), app.quit)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())