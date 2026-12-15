"""复现：导入 PDF 后点旋转，页面是否消失。"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)
settings = Settings()
win = MainWindow(settings)
win._ask_on_close = False
win.resize(1400, 900)
win.show()
QCoreApplication.processEvents()

sample = os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples", "sample_A.pdf")
win.open_files([sample], -1)
for _ in range(6):
    QCoreApplication.processEvents()
app.processEvents()

cv = win.canvas
cv.set_zoom(0.45)
for _ in range(4):
    QCoreApplication.processEvents()


def dump(tag):
    print(f"--- {tag}: zoom={cv.zoom:.3f} scene={cv.sceneRect().width():.0f}x{cv.sceneRect().height():.0f} "
          f"hscroll={cv.horizontalScrollBar().isVisible()} value={cv.horizontalScrollBar().value()}")
    for ref in cv.model.pages[:6]:
        item = cv.items.get(ref.uid)
        if item is None:
            print(f"  uid={ref.uid} 无图元")
            continue
        br = item.sceneBoundingRect()
        print(f"  p{ref.page_no} rot={ref.rotate} disp={item.display_width():.0f}x{item.display_height():.0f} "
              f"pos=({br.x():.0f},{br.y():.0f}) pm={'有' if item._pm else '无'} "
              f"pm_size={item._pm.width() if item._pm else 0}x{item._pm.height() if item._pm else 0} "
              f"sceneItem={item.scene() is not None} visible={item.isVisible()}")


dump("导入后")
cv.viewport().grab().save("shots/bug_0_before.png")

cv.select([cv.model.pages[0].uid])
win.rotate(90)
for _ in range(8):
    QCoreApplication.processEvents()
dump("旋转后")
cv.viewport().grab().save("shots/bug_1_after.png")

# 再转两次回到 270、0
win.rotate(90)
for _ in range(8):
    QCoreApplication.processEvents()
dump("旋转 180 后")
win.rotate(90)
for _ in range(8):
    QCoreApplication.processEvents()
dump("旋转 270 后")
cv.viewport().grab().save("shots/bug_2_after270.png")

win.close()