"""真实平台截图：旋转 → 撤销 → 再旋转，页面必须一直有内容。"""
import os
import sys

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

here = os.path.dirname(os.path.abspath(__file__))
out = os.path.join(here, "shots")

app = QApplication.instance() or QApplication(sys.argv)
win = MainWindow(Settings())
win._ask_on_close = False
win.resize(1360, 880)
win.show()
QTest.qWait(400)

cv = win.canvas
pdf = sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "samples", "sample_A.pdf")
win.open_files([pdf], -1)
QTest.qWait(700)


def shoot(name):
    win.grab().save(os.path.join(out, name))
    print("saved", name)


ref = cv.model.pages[0]
item = cv.items[ref.uid]
QTest.mouseClick(cv.viewport(), Qt.LeftButton, Qt.NoModifier,
                 cv.mapFromScene(item.sceneBoundingRect().center()))
QTest.qWait(120)

win.act_rot_right.trigger()
QTest.qWait(600)
print("旋转后 pm=", cv.items[ref.uid]._pm is not None, "w=", cv.items[ref.uid].display_width())
shoot("fix_1_rotated.png")

win.act_undo.trigger()
QTest.qWait(600)
print("撤销后 pm=", cv.items[ref.uid]._pm is not None, "w=", cv.items[ref.uid].display_width())
shoot("fix_2_undo.png")

win.act_rot_right.trigger()
QTest.qWait(600)
shoot("fix_3_rotate_again.png")
print("再旋转后 pm=", cv.items[ref.uid]._pm is not None, "w=", cv.items[ref.uid].display_width())

win.close()