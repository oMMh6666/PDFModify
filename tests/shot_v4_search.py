"""V4 真实平台截图：Ctrl+F 搜索条（文字 PDF 高亮 / 上一条下一条 / 纯图片提示 / 浅色）。

运行：.venv\\Scripts\\python.exe tests\\shot_v4_search.py
输出：docs\\img\\v4-search*.png
"""

from __future__ import annotations

import os
import sys
import time

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette, system_theme  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEMO = os.path.join(HERE, "demo")
SHOTS = os.path.join(ROOT, "docs", "img")
TMP = os.path.join(HERE, "tmp_v4")
os.makedirs(SHOTS, exist_ok=True)
os.makedirs(TMP, exist_ok=True)

A = os.path.join(DEMO, "demo_验收报告.pdf")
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
    apply_palette(app, system_theme())
    win = MainWindow(Settings(os.path.join(TMP, "settings.json")))
    win._ask_on_close = False
    win.resize(1440, 900)
    win.show()
    pump(350)

    # 1) 文字 PDF：Ctrl+F → 输入"文档"（6 页共 12 处）→ 下一条（同页第 2 处变橙色）
    win.open_files([A], -1)
    pump(600)
    win.act_find.trigger()
    pump(200)
    win.search_input.setText("文档")
    pump(500)
    win.btn_search_next.click()
    pump(500)
    save(win, "v4-search.png")

    # 2) 浅色主题（同一状态）
    win.apply_system_theme("light")
    pump(500)
    save(win, "v4-search-light.png")
    win.apply_system_theme(system_theme())
    pump(200)

    # 3) 纯图片 PDF：工具栏下方直接提示"纯图片 PDF … 不支持搜索"
    win.close_document(ask=False)
    pump(200)
    win.open_files([C], -1)
    pump(500)
    win.act_find.trigger()
    pump(400)
    save(win, "v4-search-image.png")

    win.close()
    pump(100)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())