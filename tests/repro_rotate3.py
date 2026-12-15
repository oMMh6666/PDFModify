"""复现 3：真实平台、按用户的动作走一遍（点页面 → 点工具栏旋转），抓整窗截图。"""
import os
import sys

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QCoreApplication, QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

here = os.path.dirname(os.path.abspath(__file__))
out = os.path.join(here, "shots")

app = QApplication.instance() or QApplication(sys.argv)
settings = Settings()
win = MainWindow(settings)
win._ask_on_close = False
win.resize(1360, 880)
win.show()
QTest.qWait(400)

cv = win.canvas


def shot(name):
    win.grab().save(os.path.join(out, name))
    print("saved", name)


def pump(ms=250):
    QTest.qWait(ms)


pdf = sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "samples", "sample_A.pdf")
win.open_files([pdf], -1)
pump(700)
print("zoom", round(cv.zoom, 3), "pages", len(cv.model.pages))
shot("rot_00_open.png")

# 点第一页中间
ref = cv.model.pages[0]
item = cv.items[ref.uid]
center = cv.mapFromScene(item.sceneBoundingRect().center())
QTest.mouseClick(cv.viewport(), Qt.LeftButton, Qt.NoModifier, center)
pump(150)
print("selection", len(cv.selection), "current", cv.current_uid == ref.uid)
shot("rot_01_selected.png")

# 点工具栏"右转"
win.act_rot_right.trigger()
pump(600)
ref = cv.model.pages[0]
print("after rotate rot=", ref.rotate, "disp=", round(cv.items[ref.uid].display_width()),
      round(cv.items[ref.uid].display_height()),
      "scroll=(", cv.horizontalScrollBar().value(), cv.verticalScrollBar().value(), ")",
      "pm=", cv.items[ref.uid]._pm is not None)
shot("rot_02_after.png")

# 再点一次（转 180）
win.act_rot_right.trigger()
pump(600)
shot("rot_03_after180.png")
print("180 disp=", round(cv.items[ref.uid].display_width()), round(cv.items[ref.uid].display_height()),
      "pm=", cv.items[ref.uid]._pm is not None)

win.close()