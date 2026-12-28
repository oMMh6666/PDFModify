"""程序入口。"""

from __future__ import annotations

import os
import sys
import time

# V7 启动计时（只在设置环境变量 PDFMODIFY_PROFILE=1 时生效，平时零开销）：
# 每个阶段把「进程创建至今的毫秒数」写一行到 %TEMP%\\pdfmodify_startup.log，
# 含 PyInstaller 引导和模块 import，用来量化“从启动到窗口可见”各阶段耗时。
_PROFILE = bool(os.environ.get("PDFMODIFY_PROFILE"))
_T0 = time.perf_counter()


def _process_age_ms() -> float:
    """进程创建至今的毫秒数（Windows；失败时退回模块 import 之后的相对时间）。"""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.windll.kernel32
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME),
                                                 ctypes.POINTER(wintypes.FILETIME),
                                                 ctypes.POINTER(wintypes.FILETIME),
                                                 ctypes.POINTER(wintypes.FILETIME)]
            creation, exit_time, kernel, user = (wintypes.FILETIME() for _ in range(4))
            if not kernel32.GetProcessTimes(kernel32.GetCurrentProcess(), ctypes.byref(creation),
                                            ctypes.byref(exit_time), ctypes.byref(kernel),
                                            ctypes.byref(user)):
                raise OSError("GetProcessTimes failed")
            now = wintypes.FILETIME()
            kernel32.GetSystemTimeAsFileTime(ctypes.byref(now))
            created = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
            current = (now.dwHighDateTime << 32) | now.dwLowDateTime
            return (current - created) / 10000.0
        except Exception:  # noqa: BLE001
            pass
    return (time.perf_counter() - _T0) * 1000.0


def _mark(label: str) -> None:
    if not _PROFILE:
        return
    import tempfile

    path = os.path.join(tempfile.gettempdir(), "pdfmodify_startup.log")
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"{_process_age_ms():8.1f} ms  {label}\n")
    except OSError:
        pass


if _PROFILE:
    import tempfile

    try:
        open(os.path.join(tempfile.gettempdir(), "pdfmodify_startup.log"), "w", encoding="utf-8").close()
    except OSError:
        pass
_mark("入口模块开始（PyInstaller 引导 + Python 启动完成）")

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

_mark("PySide6(QtCore/QtGui/QtWidgets) import 完成")

from pdfmodify import APP_NAME  # noqa: E402
from pdfmodify.icons import app_icon  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette, system_theme  # noqa: E402

_mark("项目模块 import 完成")


def _setup_logging() -> None:
    import logging

    level = logging.DEBUG if os.environ.get("PDFMODIFY_DEBUG") else logging.WARNING
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def main() -> int:
    _mark("main() 开始")
    _setup_logging()
    if "--smoke" in sys.argv:  # 打包后核心层自检：结果写到 exe 旁边的 smoke_report.txt
        from pdfmodify import smoke
        from pdfmodify.paths import app_dir

        return smoke.run(os.path.join(app_dir(), "smoke_report.txt"))

    if sys.platform == "win32":
        try:  # 任务栏图标与窗口归属（不然任务栏显示成 python.exe）
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PDFModify.Desktop.1")
        except Exception:  # noqa: BLE001
            pass

    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    _mark("QApplication 创建完成")
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    # 应用级图标：对话框/任务栏都用这一套多尺寸图，别退化成 Qt 默认图标
    app.setWindowIcon(app_icon())

    settings = Settings()
    # 深浅色自动跟随系统（没有手动切换、没有配置项）
    apply_palette(app, system_theme())
    app.setFont(QFont("Microsoft YaHei UI", 9))
    _mark("设置/主题/字体完成")

    window = MainWindow(settings)
    _mark("MainWindow 构建完成")
    # 运行中系统切了深色/浅色，界面跟着变（Qt 6.5+ 的 colorSchemeChanged；没有就只在启动时读一次）
    hints = app.styleHints()
    if hasattr(hints, "colorSchemeChanged"):
        hints.colorSchemeChanged.connect(lambda *_: window.apply_system_theme())
    window.show()
    _mark("window.show() 返回")
    app.processEvents()
    _mark("首帧事件处理完成（窗口已可见）")

    args = sys.argv[1:]
    files = []
    if args:
        from pdfmodify import pdfcore  # V7：只有带文件参数时才需要（会顺带加载 PyMuPDF）

        files = pdfcore.iter_pdf_paths(args)
    if files:
        QTimer.singleShot(30, lambda: window.open_files(files, -1))
    _mark("进入事件循环")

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