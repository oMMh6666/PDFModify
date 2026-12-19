"""真实平台（Windows）截图：验证中文字体、深色主题、真实渲染。

运行：.venv\\Scripts\\python.exe tests\\shot_real.py
"""

from __future__ import annotations

import os
import sys
import time

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QFont, QFontDatabase, QMouseEvent
from PySide6.QtWidgets import QApplication

from pdfmodify.mainwindow import MainWindow
from pdfmodify.settings import Settings
from pdfmodify.theme import apply_palette

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
SHOTS = os.path.join(HERE, "shots")


def pump(ms=200):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.01)


def send(canvas, kind, pos, mods=Qt.NoModifier, buttons=Qt.LeftButton):
    types = {"press": QEvent.MouseButtonPress, "move": QEvent.MouseMove,
             "release": QEvent.MouseButtonRelease}
    ev = QMouseEvent(types[kind], QPointF(pos),
                     QPointF(canvas.viewport().mapToGlobal(pos)),
                     Qt.LeftButton, buttons, mods)
    {"press": canvas.mousePressEvent, "move": canvas.mouseMoveEvent,
     "release": canvas.mouseReleaseEvent}[kind](ev)


def main():
    app = QApplication(sys.argv)
    settings = Settings(os.path.join(SHOTS, "_tmp_settings.json"))
    settings.set("window", [1360, 880])
    apply_palette(app, "dark")
    app.setFont(QFont("Microsoft YaHei UI", 9))

    families = QFontDatabase.families()
    print("字体数量:", len(families), "| 有微软雅黑:", any("YaHei" in f for f in families))
    print("默认字体:", app.font().family())

    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump(400)

    win.open_files([os.path.join(SAMPLES, "sample_A.pdf"),
                    os.path.join(SAMPLES, "sample_B.pdf"),
                    os.path.join(SAMPLES, "sample_C_scan.pdf")], -1)
    pump(500)
    win.grab().save(os.path.join(SHOTS, "R1_single.png"))

    canvas = win.canvas
    canvas.set_zoom(0.30)
    pump(400)
    for uid in [r.uid for r in win.model.pages[:3]]:
        canvas.selection.add(uid)
    canvas._apply_selection_to_items()
    canvas.selectionChanged.emit()
    pump(200)
    win.grab().save(os.path.join(SHOTS, "R2_multi.png"))

    # 拖动落点竖线
    first = win.model.pages[0]
    press = canvas.mapFromScene(canvas.items[first.uid].sceneBoundingRect()).boundingRect().center()
    gap = max(12.0, 10.0 / canvas.zoom)
    r = canvas.items[win.model.pages[6].uid].sceneBoundingRect()
    target = canvas.mapFromScene(QPointF(r.left() - gap / 2, r.center().y()))
    send(canvas, "press", press)
    send(canvas, "move", press + QPoint(10, 4))
    send(canvas, "move", target)
    pump(150)
    win.grab().save(os.path.join(SHOTS, "R3_drag.png"))
    send(canvas, "release", target, buttons=Qt.NoButton)
    pump(200)
    win.act_undo.trigger()
    pump(200)

    # 标密
    canvas.select([win.model.pages[0].uid])
    win._set_redact_mode(True)
    pump(400)
    item = canvas.items[win.model.pages[0].uid]
    rect = canvas.mapFromScene(item.sceneBoundingRect()).boundingRect()
    p1 = QPoint(int(rect.left() + rect.width() * 0.10), int(rect.top() + rect.height() * 0.13))
    p2 = QPoint(int(rect.left() + rect.width() * 0.66), int(rect.top() + rect.height() * 0.185))
    send(canvas, "press", p1)
    send(canvas, "move", QPoint((p1.x() + p2.x()) // 2, p1.y()))
    send(canvas, "move", p2)
    send(canvas, "release", p2, buttons=Qt.NoButton)
    pump(250)
    p3 = QPoint(int(rect.left() + rect.width() * 0.12), int(rect.top() + rect.height() * 0.30))
    p4 = QPoint(int(rect.left() + rect.width() * 0.52), int(rect.top() + rect.height() * 0.36))
    send(canvas, "press", p3)
    send(canvas, "move", p4)
    send(canvas, "release", p4, buttons=Qt.NoButton)
    pump(250)
    win.grab().save(os.path.join(SHOTS, "R4_redact.png"))

    print("marks:", canvas.mark_count())
    win._apply_marks()
    pump(500)
    win.grab().save(os.path.join(SHOTS, "R5_applied.png"))

    win._set_redact_mode(False)
    pump(200)
    canvas.set_zoom(0.5)
    pump(300)
    win.grab().save(os.path.join(SHOTS, "R6_browse.png"))

    win.close()
    print("done")


if __name__ == "__main__":
    main()
