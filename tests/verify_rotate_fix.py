"""旋转修复后的验证：旋转/撤销/再旋转，页面内容必须一直在；标密框旋转后仍压住同一段文字。"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QCoreApplication, QRectF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

here = os.path.dirname(os.path.abspath(__file__))
app = QApplication.instance() or QApplication(sys.argv)
fails = []


def check(name, ok, extra=""):
    print(("[OK]  " if ok else "[FAIL]") + " " + name + (f"  {extra}" if extra else ""))
    if not ok:
        fails.append(name)


def pump(n=12):
    for _ in range(n):
        QCoreApplication.processEvents()


def ink(canvas, uid):
    img = canvas.viewport().grab().toImage()
    item = canvas.items.get(uid)
    if item is None:
        return -1.0
    r = canvas.mapFromScene(item.sceneBoundingRect()).boundingRect().intersected(canvas.viewport().rect())
    if r.width() < 8 or r.height() < 8:
        return -2.0
    inner = r.adjusted(4, 4, -4, -4)
    total = dark = 0
    for y in range(inner.top(), inner.bottom(), 3):
        for x in range(inner.left(), inner.right(), 3):
            c = img.pixelColor(x, y)
            total += 1
            if c.red() < 210 or c.green() < 210 or c.blue() < 210:
                dark += 1
    return dark / max(1, total)


win = MainWindow(Settings())
win._ask_on_close = False
win.resize(1360, 880)
win.show()
pump()
win.open_files([os.path.join(here, "samples", "sample_A.pdf")], -1)
pump(15)
cv = win.canvas
ref = cv.model.pages[0]
uid = ref.uid
cv.select([uid])

base = ink(cv, uid)
check("导入后页面有内容", base > 0.002, f"墨迹={base:.3f}")

win.rotate(90)
pump(15)
check("右转后页面仍有内容", ink(cv, uid) > 0.002, f"墨迹={ink(cv, uid):.3f}")
check("右转后图元尺寸已换", abs(cv.items[uid].display_width() - 842) < 0.5)

win.act_undo.trigger()
pump(15)
check("撤销回到竖版", cv.model.pages[0].rotate == 0)
check("撤销后图元仍是最新引用", cv.items[uid].ref is cv.model.pages[0])
check("撤销后页面仍有内容", ink(cv, uid) > 0.002, f"墨迹={ink(cv, uid):.3f}")

win.rotate(90)
pump(12)
win.rotate(90)
pump(12)
check("连转两次到 180", cv.model.pages[0].rotate == 180)
check("180 度页面仍有内容", ink(cv, uid) > 0.002, f"墨迹={ink(cv, uid):.3f}")
win.rotate(90)
pump(12)
check("转到 270 仍有内容", ink(cv, uid) > 0.002, f"墨迹={ink(cv, uid):.3f}")
win.rotate(90)
pump(12)
check("转回 0 度", cv.model.pages[0].rotate == 0)

# 高倍缩放下旋转，页面不能跑到视口外看不见
cv.set_zoom(2.5)
pump(10)
ref = cv.model.pages[0]
cv.centerOn(cv.items[ref.uid])
pump(6)
win.rotate(90)
pump(15)
r = cv.mapFromScene(cv.items[uid].sceneBoundingRect()).boundingRect()
check("高倍旋转后页面还在视口里", cv.viewport().rect().intersects(r),
      f"page_rect={r.x()},{r.y()},{r.width():.0f}x{r.height():.0f}")

# 标密框跟着旋转：先画框压住 MARKER-A-001，旋转后再应用，那段字必须消失
cv.set_zoom(0.9)
pump(8)
while cv.model.pages[0].rotate:
    win.rotate(90)
    pump(6)
cv.set_zoom(0.9)
pump(8)
win._set_redact_mode(True)
pump(12)
page = cv.model.pages[0]
item = cv.items[uid]
# 找 MARKER 文字位置（视觉坐标→本地显示坐标，此时 rotate=0 两者一致）
doc = win.model.doc_of(page)
rects = doc[page.page_no].search_for("MARKER-A-001")
check("找到样张标记文字", bool(rects))
if rects:
    vr = rects[0]
    box = QRectF(vr.x0 - 4, vr.y0 - 4, vr.width + 8, vr.height + 6)
    cv.marks[uid] = [box]
    cv._sync_boxes()
    pump(6)
    check("标密框已生成", len(cv.items[uid].boxes) == 1, f"{len(cv.items[uid].boxes)}")

    win.rotate(90)          # 框要跟着转
    pump(15)
    check("旋转后标密框还在", len(cv.items[uid].boxes) == 1, f"marks={len(cv.marks.get(uid, []))}")
    cv._sync_boxes()
    marks_after = cv.marks.get(uid, [])
    check("旋转后标密框坐标已换算", bool(marks_after) and marks_after[0] != box,
          f"{box} -> {marks_after[0] if marks_after else None}")

    ok = win.canvas.apply_marks()
    pump(15)
    text = win.model.doc_of(cv.model.pages[0])[cv.model.pages[0].page_no].get_text()
    check("旋转后应用涂黑，同一段文字被删掉", "MARKER-A-001" not in text,
          f"apply={ok} 文字仍在={('MARKER-A-001' in text)}")
    check("旋转后涂黑没误删别的字", "KEEP-THIS-LINE" in text or "This text stays" in text)

win.close()
print()
print("结论：" + ("全部通过" if not fails else f"{len(fails)} 项失败 {fails}"))
sys.exit(1 if fails else 0)