"""V5.4 页面顶部页码标签自检：

多页文档每页顶部的勾选框右侧显示当前页序「第 N 页」：
文案按页面顺序生成、位置紧挨勾选框右侧且与勾选框垂直居中、不压在页面内容上；
深/浅主题和 100%~200% 缩放时保持固定屏幕字号与间距，不裁切；真实绘制出文字像素；
选中页仍可正常点勾选框；进入标注/填写等模式时随勾选框一起隐藏。

运行：.venv\\Scripts\\python.exe tests\\verify_v5_page_labels.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from PySide6.QtCore import QPoint, QRectF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
TMP = tempfile.mkdtemp(prefix="pdfmodify_v5_page_labels_")
SAMPLE_A = os.path.join(SAMPLES, "sample_A.pdf")

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def count_text_pixels(image, rect: QRectF, bg_rgb) -> int:
    """统计 label 矩形内与背景色明显不同的像素数（文字描画像素）。"""
    x0 = max(0, int(rect.left()))
    y0 = max(0, int(rect.top()))
    x1 = min(image.width(), int(rect.right()) + 1)
    y1 = min(image.height(), int(rect.bottom()) + 1)
    n = 0
    br, bg, bb = bg_rgb
    for y in range(y0, y1):
        for x in range(x0, x1):
            c = image.pixelColor(x, y)
            if abs(c.red() - br) + abs(c.green() - bg) + abs(c.blue() - bb) > 45:
                n += 1
    return n


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    cfg = os.path.join(TMP, "settings.json")
    win = MainWindow(Settings(cfg))
    win._ask_on_close = False
    win.resize(1440, 920)
    win.show()
    pump(300)
    win.open_files([SAMPLE_A], -1)
    pump(650)
    c = win.canvas
    c.set_zoom(0.32)
    pump(350)
    c.horizontalScrollBar().setValue(0)
    c.verticalScrollBar().setValue(0)
    pump(180)

    print("== 页面顶部页码标签 ==")
    n = len(win.model.pages)
    check("样张为 5 页且多页时显示顶部勾选框", n == 5 and c._show_checkboxes(), f"{n} 页")
    labels = [c.page_label(i) for i in range(n)]
    check("页码文案按顺序为「第 1 页」…「第 5 页」",
          labels == [f"第 {i + 1} 页" for i in range(n)], str(labels))

    vp_rect = c.viewport().rect()
    geom_ok = True
    clip_ok = True
    inside_ok = True
    rects = []
    details = []
    for i, ref in enumerate(win.model.pages):
        item = c.items[ref.uid]
        page_view = c.mapFromScene(item.sceneBoundingRect()).boundingRect()
        box = c._checkbox_rect_for(page_view)
        lr = c._page_label_rect_for(page_view, i)
        rects.append(lr)
        gap = lr.left() - box.right()
        center_dy = abs(lr.center().y() - box.center().y())
        if not (gap >= 6.0 and center_dy <= 1.5 and not lr.intersects(QRectF(box))):
            geom_ok = False
            details.append(f"#{i + 1} gap={gap:.1f} dy={center_dy:.1f}")
        if lr.top() < 1 or lr.bottom() > page_view.top() + 1 or lr.intersects(QRectF(page_view)):
            clip_ok = False
            details.append(f"#{i + 1} label={lr} page_top={page_view.top()}")
        if not vp_rect.contains(lr.toRect()):
            inside_ok = False
            details.append(f"#{i + 1} 越出视口 {lr}")
    check("每页页码都在勾选框右侧、垂直居中、与勾选框不重叠",
          geom_ok, "; ".join(details[:3]) or f"gap=8px")
    check("每页页码都在页面外的顶部空白带里，不压页面内容且没被顶边裁掉",
          clip_ok, "; ".join(details[:2]) or f"first_top={rects[0].top():.1f}")
    check("5 页的页码都在当前视口内（缩小到 5 页同屏时全部可见）",
          inside_ok and len(rects) == 5, "; ".join(details[:2]))

    # 同一行页面：页码 y 对齐、x 随页面从左到右递增
    ys = [round(r.center().y(), 1) for r in rects]
    xs = [r.left() for r in rects]
    check("同一行页码水平对齐并按页面顺序从左到右排列",
          max(ys) - min(ys) <= 0.6 and all(xs[i] < xs[i + 1] for i in range(len(xs) - 1)),
          f"ys={ys}")

    # 真实绘制：每页页码区域都有文字像素（不是空白/被页面盖住）
    img = c.viewport().grab().toImage()
    bg = c.backgroundBrush().color()
    counts = [count_text_pixels(img, r, (bg.red(), bg.green(), bg.blue())) for r in rects]
    check("每页页码都实际绘制出文字像素（5 页全部有字）",
          all(n >= 12 for n in counts), f"pixels={counts}")

    # 字号/尺寸不随缩放变化：0.32 / 1.0 / 2.0 下 label 矩形宽高一致、仍在勾选框右侧
    sizes = []
    for z in (0.32, 1.0, 2.0):
        c.set_zoom(z)
        pump(260)
        c.horizontalScrollBar().setValue(0)
        c.verticalScrollBar().setValue(0)
        pump(100)
        ref0 = win.model.pages[0]
        pv0 = c.mapFromScene(c.items[ref0.uid].sceneBoundingRect()).boundingRect()
        b0 = c._checkbox_rect_for(pv0)
        l0 = c._page_label_rect_for(pv0, 0)
        sizes.append((round(l0.width(), 1), round(l0.height(), 1), round(l0.left() - b0.right(), 1)))
        check(f"缩放 {int(z * 100)}%：第 1 页页码仍在勾选框右侧、顶部未裁切",
              l0.left() - b0.right() >= 6.0
              and abs(l0.center().y() - b0.center().y()) <= 1.5
              and l0.top() >= 1 and l0.bottom() <= pv0.top() + 1,
              f"label={l0} box={b0}")
    same_size = all(abs(s[0] - sizes[0][0]) < 1.0 and abs(s[1] - sizes[0][1]) < 1.0
                    and abs(s[2] - sizes[0][2]) < 1.0 for s in sizes)
    check("页码字号/间距固定为屏幕像素，不随页面缩放变形", same_size, str(sizes))

    # 点第 2 页勾选框仍正常选中；页码仍绘制
    c.set_zoom(0.32)
    pump(300)
    c.horizontalScrollBar().setValue(0)
    c.verticalScrollBar().setValue(0)
    pump(120)
    ref1 = win.model.pages[1]
    pv1 = c.mapFromScene(c.items[ref1.uid].sceneBoundingRect()).boundingRect()
    box1 = c._checkbox_rect_for(pv1)
    QTest.mouseClick(c.viewport(), Qt.LeftButton, Qt.NoModifier, box1.center())
    pump(180)
    img2 = c.viewport().grab().toImage()
    lr1 = c._page_label_rect_for(pv1, 1)
    check("点第 2 页勾选框仍正常选中，页码标签仍在",
          ref1.uid in c.selection
          and count_text_pixels(img2, lr1, (bg.red(), bg.green(), bg.blue())) >= 12,
          f"selected={ref1.uid in c.selection} pixels={count_text_pixels(img2, lr1, (bg.red(), bg.green(), bg.blue()))}")

    # 切到标注模式：勾选框条隐藏，页码跟随隐藏（不单独残留在页面上）
    win.act_annot.trigger()
    pump(180)
    check("进入标注模式后勾选框条隐藏（页码随勾选框一起隐藏）", not c._show_checkboxes())
    win.act_annot.trigger()
    pump(160)
    check("退出标注回到浏览模式后页码恢复显示", c._show_checkboxes())

    # 页面顺序改变后，页码按新的页序重新编号（第 1 页换人，但文案仍是第 1 页）
    old_uid = win.model.pages[0].uid
    win.model.move_refs([old_uid], 2)
    pump(260)
    now = win.model.pages
    check("页面重排后页码按当前页序重排（新第 1 页 = 原第 2 页）",
          now[0].uid != old_uid and c.page_label(0) == "第 1 页" and c.page_label(2) == "第 3 页"
          and len(now) == 5,
          f"new_first={now[0].uid != old_uid} labels={[c.page_label(i) for i in range(5)]}")

    # 浅色主题：文字颜色切到浅色主题的正文色，仍实际渲染出像素
    win.apply_system_theme("light")
    pump(350)
    c.set_zoom(0.32)
    pump(250)
    c.horizontalScrollBar().setValue(0)
    c.verticalScrollBar().setValue(0)
    pump(120)
    img3 = c.viewport().grab().toImage()
    lr_light = c._page_label_rect_for(
        c.mapFromScene(c.items[win.model.pages[0].uid].sceneBoundingRect()).boundingRect(), 0)
    light_pixels = count_text_pixels(img3, lr_light,
                                     (bg.red(), bg.green(), bg.blue()) if not c._light else (233, 235, 238))
    check("浅色主题下页码也正常绘制（文字像素可见）",
          c._light and light_pixels >= 12, f"pixels={light_pixels}")

    win._ask_on_close = False
    win.close()
    pump(120)
    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：")
        for name in FAIL:
            print("  - " + name)
    print("临时目录：" + TMP)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())