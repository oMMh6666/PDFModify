"""真实平台截图：多文档来源配色（深色/浅色）+ 拖入文件的插入竖线。

运行：.venv\\Scripts\\python.exe tests\\shot_colors_real.py
"""

from __future__ import annotations

import os
import sys
import time

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QPoint, QPointF, QUrl
from PySide6.QtWidgets import QApplication

from pdfmodify.mainwindow import MainWindow
from pdfmodify.settings import Settings
from pdfmodify.theme import apply_palette

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
SHOTS = os.path.join(HERE, "shots")
TMP = os.path.join(HERE, "tmp_colors")
os.makedirs(SHOTS, exist_ok=True)
os.makedirs(TMP, exist_ok=True)


def pump(ms: int = 150) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


class _Mime:
    def __init__(self, paths):
        self._p = list(paths)

    def hasUrls(self):
        return True

    def urls(self):
        return [QUrl.fromLocalFile(p) for p in self._p]


class _Ev:
    def __init__(self, pos: QPoint, paths):
        self._m = _Mime(paths)
        self._pos = QPointF(pos)

    def mimeData(self):
        return self._m

    def position(self):
        return self._pos

    def acceptProposedAction(self):
        pass


def main() -> int:
    app = QApplication(sys.argv)
    settings_path = os.path.join(TMP, "settings.json")
    if os.path.exists(settings_path):
        os.remove(settings_path)  # 上次 toggle 会把主题存进去，导致截图颜色对不上
    settings = Settings(settings_path)
    apply_palette(app, "dark")
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1440, 900)
    win.show()
    pump(400)

    files = [os.path.join(SAMPLES, n) for n in
             ("sample_A.pdf", "sample_B.pdf", "sample_C_scan.pdf")]
    win.open_files(files, -1)
    pump(900)
    canvas = win.canvas
    canvas.set_zoom(0.32)
    pump(700)

    docs = []
    for ref in win.model.pages:
        if ref.doc_id not in docs:
            docs.append(ref.doc_id)
    print(f"页面 {len(win.model.pages)} 页，来源 {len(docs)} 个文档")
    for ref in win.model.pages:
        item = canvas.items[ref.uid]
        print(f"  doc={ref.doc_id} idx={item.source_index()} visible={item._back.isVisible()}")

    win.grab().save(os.path.join(SHOTS, "C1_colors_dark.png"))
    print("深色 -> C1_colors_dark.png")

    # 模拟"拖入一个新文件到第 3 页之前"
    pages = win.model.pages
    gap = max(12.0, 10.0 / canvas.zoom)
    rect = canvas.items[pages[2].uid].sceneBoundingRect()
    pos = canvas.mapFromScene(QPointF(rect.left() - gap / 2.0, rect.center().y()))
    canvas.dragEnterEvent(_Ev(pos, [os.path.join(SAMPLES, "sample_C_scan.pdf")]))
    pump(200)
    win.grab().save(os.path.join(SHOTS, "C2_insert_line.png"))
    print(f"插入竖线（index={canvas._drop_index}）-> C2_insert_line.png")
    canvas._clear_indicator()

    win.apply_system_theme("light")
    pump(700)
    win.grab().save(os.path.join(SHOTS, "C3_colors_light.png"))
    print("浅色 -> C3_colors_light.png")

    win.close()
    print("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())