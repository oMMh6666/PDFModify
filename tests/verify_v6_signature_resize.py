"""V6.3.1 回归：大页面放大签名后应用不崩溃（QGraphicsScene 几何索引一致性）。

运行：.venv\\Scripts\\python.exe tests\\verify_v6_signature_resize.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PIL import Image  # noqa: E402
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify import pdfcore  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.pageitem import SignatureItem  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_sigresize_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 100) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def mouse(canvas, kind: str, pos: QPoint) -> None:
    types = {"press": QEvent.MouseButtonPress, "move": QEvent.MouseMove,
             "release": QEvent.MouseButtonRelease}
    buttons = Qt.NoButton if kind == "release" else Qt.LeftButton
    event = QMouseEvent(types[kind], QPointF(pos),
                        QPointF(canvas.viewport().mapToGlobal(pos)),
                        Qt.LeftButton, buttons, Qt.NoModifier)
    if kind == "press":
        canvas.mousePressEvent(event)
    elif kind == "move":
        canvas.mouseMoveEvent(event)
    else:
        canvas.mouseReleaseEvent(event)


def make_rgba_png(path: str) -> str:
    img = Image.new("RGBA", (114, 39), (0, 0, 0, 0))
    for y in range(39):
        for x in range(114):
            img.putpixel((x, y), (230, 30, 30, 255) if x < 57 else (30, 60, 230, 255))
    img.save(path, format="PNG")
    return path


def scene_sig_items(canvas, scene_rect: QRectF) -> list[SignatureItem]:
    return [it for it in canvas.scene().items(scene_rect) if isinstance(it, SignatureItem)]


def main() -> None:
    app = QApplication(sys.argv)
    apply_palette(app, "dark")

    pdf = os.path.join(TMP, "big.pdf")
    doc = fitz.open()
    # 和真实拓扑图页面同量级的大页：约 6457 x 4566 pt
    p = doc.new_page(width=6457.54, height=4566.4)
    p.insert_text((100, 100), "big page", fontsize=40)
    doc.save(pdf)
    doc.close()
    sig_png = make_rgba_png(os.path.join(TMP, "示例签名.png"))

    win = MainWindow(Settings(os.path.join(TMP, "settings.json")))
    win._ask_on_close = False
    win.resize(958, 1000)
    win.show()
    pump()
    win.open_files([pdf])
    pump(250)
    canvas = win.canvas
    page = canvas.items[win.model.pages[0].uid]
    canvas.fit_page()
    pump(300)
    canvas.set_signature_paths([sig_png])

    center = QPointF(page.display_width() / 2.0, page.display_height() / 2.0)
    ok = canvas.place_signature_at(page, center)
    pump()
    check("大页面置入签名成功", ok and canvas.signature_count() == 1)
    sig_item = page.signatures[0]
    sig = sig_item.signature()
    old_rect = sig.visual_bbox()
    old_scene_rect = page.mapToScene(old_rect).boundingRect()
    check("放大前场景索引能命中签名", sig_item in scene_sig_items(canvas, old_scene_rect))

    # 分多步拖右下角手柄放大签名（模拟真实鼠标拖动，每步都会改几何）
    se_local = sig_item.map_local_to_page(sig_item.handle_positions()["se"])
    se_vp = canvas.mapFromScene(page.mapToScene(se_local))
    mouse(canvas, "press", se_vp)
    check("按住缩放手柄进入 resize 状态",
          canvas._sig_transform is not None and canvas._sig_transform.get("kind") == "resize")
    target_local = QPointF(page.display_width() * 0.82, page.display_height() * 0.72)
    target_vp = canvas.mapFromScene(page.mapToScene(target_local))
    steps = 8
    for i in range(1, steps + 1):
        frac = i / steps
        pos = QPoint(int(se_vp.x() + (target_vp.x() - se_vp.x()) * frac),
                     int(se_vp.y() + (target_vp.y() - se_vp.y()) * frac))
        mouse(canvas, "move", pos)
        # 强制场景查询/重绘，真实 GUI 里这时会走 QGraphicsScene BSP 索引
        canvas.scene().items(canvas.mapToScene(canvas.viewport().rect()).boundingRect())
        canvas.viewport().grab()
    mouse(canvas, "release", target_vp)
    pump(120)
    sig = sig_item.signature()
    check("拖动后签名明显放大", sig.bbox().width() > old_rect.width() * 4,
          f"{old_rect.width():.0f} -> {sig.bbox().width():.0f}")

    new_rect = sig.visual_bbox()
    new_scene_rect = page.mapToScene(new_rect).boundingRect()
    check("放大后新位置索引能命中签名", sig_item in scene_sig_items(canvas, new_scene_rect))

    # 再把右下角往回拖成小尺寸：放大时覆盖过的右侧区域不应残留在场景索引里
    se2_local = sig_item.map_local_to_page(sig_item.handle_positions()["se"])
    se2_vp = canvas.mapFromScene(page.mapToScene(se2_local))
    small_local = QPointF(sig.x1 + 110, sig.y1 + 45)
    small_vp = canvas.mapFromScene(page.mapToScene(small_local))
    mouse(canvas, "press", se2_vp)
    mouse(canvas, "move", small_vp)
    mouse(canvas, "release", small_vp)
    pump(80)
    canvas.scene().items(canvas.mapToScene(canvas.viewport().rect()).boundingRect())
    far_probe = QRectF(new_rect.right() - 20, new_rect.bottom() - 20, 4, 4)
    far_scene = page.mapToScene(far_probe).boundingRect()
    check("缩回后旧的大矩形不再索引到签名",
          sig_item not in scene_sig_items(canvas, far_scene),
          f"width={sig_item.signature().bbox().width():.0f}")

    # 复用同一对象直接改几何再 set_signature（旧测试/外部写法）也必须保持索引一致
    sig_same = sig_item.signature()
    old_w = sig_same.bbox().width()
    sig_same.x1 -= 200
    sig_same.y1 -= 100
    sig_same.x2 += 200
    sig_same.y2 += 100
    sig_item.set_signature(sig_same)
    canvas.scene().items(canvas.mapToScene(canvas.viewport().rect()).boundingRect())
    check("原地改几何后 set_signature 仍能正确更新",
          abs(sig_item.signature().bbox().width() - old_w - 400) < 0.1,
          f"{sig_item.signature().bbox().width():.1f}")

    # 应用：真正触发 QGraphicsScene 删除签名图元 + 页面重渲染
    res = canvas.apply_signatures()
    pump(500)
    check("放大后应用签名成功且无崩溃", "已应用签名 1 处" in res, res)
    check("应用后画布上不再有待应用签名", canvas.signature_count() == 0)
    remaining = [it for it in canvas.scene().items() if isinstance(it, SignatureItem)]
    check("应用后场景里没有残留签名图元（无悬挂索引）", len(remaining) == 0, str(len(remaining)))
    check("应用后模型可撤销", win.model.can_undo())

    # 导出确认落盘正常
    out = os.path.join(TMP, "out.pdf")
    written, problems = pdfcore.export_pages(win.model.export_items(), out,
                                             pdfcore.SaveOptions(owner_pw="pw"))
    check("放大后的签名可正常导出", written == 1 and not problems and os.path.isfile(out),
          f"written={written} problems={problems}")

    win.close()
    pump()

    print(f"\n===== 大页面签名缩放回归：{len(PASS)} 项通过，{len(FAIL)} 项失败 =====")
    if FAIL:
        print("失败项：")
        for item in FAIL:
            print("  -", item)
        raise SystemExit(1)


if __name__ == "__main__":
    main()