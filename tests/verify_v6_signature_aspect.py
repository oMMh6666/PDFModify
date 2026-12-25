"""V6.4.1 签名缩放纵横比自检：默认横纵等比例，按住 Shift 才自由缩放（不锁比例）。

运行：.venv\\Scripts\\python.exe tests\\verify_v6_signature_aspect.py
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
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify import paths  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_sigaspect_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 80) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def mouse(canvas, kind: str, pos: QPoint, modifiers=Qt.NoModifier) -> None:
    types = {"press": QEvent.MouseButtonPress, "move": QEvent.MouseMove,
             "release": QEvent.MouseButtonRelease}
    buttons = Qt.NoButton if kind == "release" else Qt.LeftButton
    event = QMouseEvent(types[kind], QPointF(pos),
                        QPointF(canvas.viewport().mapToGlobal(pos)),
                        Qt.LeftButton, buttons, modifiers)
    if kind == "press":
        canvas.mousePressEvent(event)
    elif kind == "move":
        canvas.mouseMoveEvent(event)
    else:
        canvas.mouseReleaseEvent(event)


def make_rgba_png(path: str) -> str:
    img = Image.new("RGBA", (160, 50), (0, 0, 0, 0))
    for y in range(50):
        for x in range(160):
            img.putpixel((x, y), (230, 30, 30, 255) if x < 80 else (30, 60, 230, 255))
    img.save(path, format="PNG")
    return path


def ratio_of(sig) -> float:
    box = sig.bbox()
    return box.width() / max(1e-9, box.height())


def main() -> None:
    app = QApplication(sys.argv)
    apply_palette(app, "dark")

    sig_dir = os.path.join(TMP, "signature")
    orig_sig_dir = paths.signature_dir
    paths.signature_dir = lambda: sig_dir

    png = make_rgba_png(os.path.join(TMP, "签名.png"))
    os.makedirs(sig_dir, exist_ok=True)
    Image.open(png).save(os.path.join(sig_dir, "签名.png"), format="PNG")

    pdf = os.path.join(TMP, "page.pdf")
    doc = fitz.open()
    pg = doc.new_page(width=600, height=500)
    pg.insert_text((40, 60), "signature aspect ratio test", fontsize=14)
    doc.save(pdf)
    doc.close()

    win = MainWindow(Settings(os.path.join(TMP, "settings.json")))
    win._ask_on_close = False
    win.resize(1000, 820)
    win.show()
    pump(120)
    win.open_files([pdf])
    pump(300)
    canvas = win.canvas
    page = canvas.items[win.model.pages[0].uid]
    canvas.fit_page()
    pump(200)
    canvas.set_signature_paths([os.path.join(sig_dir, "签名.png")])
    page_center = QPointF(300.0, 250.0)
    base_ratio = 160.0 / 50.0

    def fresh(rotation: float = 0.0):
        canvas.clear_signatures()
        pump(20)
        ok = canvas.place_signature_at(page, page_center)
        assert ok and len(page.signatures) == 1
        item = page.signatures[0]
        if abs(rotation) > 1e-6:
            s = item.signature().clone()
            s.rotation = rotation
            canvas._commit_signature(page, item, s)
        pump(20)
        return item, item.signature()

    def drag(item, handle: str, delta: QPointF, modifiers=Qt.NoModifier):
        h_local = item.map_local_to_page(item.handle_positions()[handle])
        start_vp = canvas.mapFromScene(page.mapToScene(h_local))
        target_local = h_local + delta
        target_vp = canvas.mapFromScene(page.mapToScene(target_local))
        mouse(canvas, "press", start_vp, modifiers)
        assert canvas._sig_transform is not None and canvas._sig_transform.get("kind") == "resize"
        mouse(canvas, "move", target_vp, modifiers)
        mouse(canvas, "release", target_vp, modifiers)
        pump(40)
        return item.signature()

    print("\n[1. 默认角手柄：横纵等比例缩放]")
    item, sig0 = fresh()
    check("初始签名保持 PNG 宽高比", abs(ratio_of(sig0) - base_ratio) < 1e-6,
          f"ratio={ratio_of(sig0):.4f} base={base_ratio:.4f}")
    old = sig0.bbox()
    # 只横向拖动右下角：若锁比例，高度也必须跟着长大
    sig = drag(item, "se", QPointF(60.0, 0.0))
    new = sig.bbox()
    check("拖动右下角只横移 → 宽高同时变大（不再自由拉伸）",
          new.width() > old.width() + 10 and new.height() > old.height() + 5,
          f"{old.width():.1f}x{old.height():.1f} -> {new.width():.1f}x{new.height():.1f}")
    check("默认缩放后仍严格保持原图宽高比",
          abs(ratio_of(sig) - base_ratio) < 1e-3, f"ratio={ratio_of(sig):.4f}")
    check("右下角缩放时对角（左上角）保持固定",
          abs(new.left() - old.left()) < 0.15 and abs(new.top() - old.top()) < 0.15,
          f"left {old.left():.2f}->{new.left():.2f}, top {old.top():.2f}->{new.top():.2f}")

    print("\n[2. 按住 Shift：自由缩放，不锁横纵比]")
    item, sig0 = fresh()
    old = sig0.bbox()
    sig = drag(item, "se", QPointF(60.0, 0.0), modifiers=Qt.ShiftModifier)
    new = sig.bbox()
    check("Shift + 横向拖右下角 → 只变宽不变高",
          new.width() > old.width() + 40 and abs(new.height() - old.height()) < 0.4,
          f"{old.width():.1f}x{old.height():.1f} -> {new.width():.1f}x{new.height():.1f}")
    check("Shift 自由缩放后宽高比明显改变（不再锁定）",
          abs(ratio_of(sig) - base_ratio) > 0.5, f"ratio={ratio_of(sig):.4f}")
    check("Shift 自由缩放同样保持对角固定",
          abs(new.left() - old.left()) < 0.15 and abs(new.top() - old.top()) < 0.15)

    print("\n[3. 边手柄默认也锁比例：对边中点固定、垂直方向居中]")
    item, sig0 = fresh()
    old = sig0.bbox()
    sig_e = drag(item, "e", QPointF(40.0, 0.0))
    new_e = sig_e.bbox()
    check("拖右边手柄：宽高同时变大且保持比例",
          new_e.width() > old.width() + 10 and new_e.height() > old.height() + 2
          and abs(ratio_of(sig_e) - base_ratio) < 1e-3,
          f"{old.width():.1f}x{old.height():.1f} -> {new_e.width():.1f}x{new_e.height():.1f} ratio={ratio_of(sig_e):.4f}")
    check("拖右边手柄：左边固定、上下围绕原中心线对称扩展",
          abs(new_e.left() - old.left()) < 0.15
          and abs(new_e.center().y() - old.center().y()) < 0.15,
          f"left {old.left():.2f}->{new_e.left():.2f}, cy {old.center().y():.2f}->{new_e.center().y():.2f}")

    item, sig0 = fresh()
    old = sig0.bbox()
    sig_s = drag(item, "s", QPointF(0.0, 30.0))
    new_s = sig_s.bbox()
    check("拖下边手柄：宽高同时变大且保持比例",
          new_s.height() > old.height() + 8 and new_s.width() > old.width() + 20
          and abs(ratio_of(sig_s) - base_ratio) < 1e-3,
          f"{old.width():.1f}x{old.height():.1f} -> {new_s.width():.1f}x{new_s.height():.1f} ratio={ratio_of(sig_s):.4f}")
    check("拖下边手柄：上边固定、左右围绕原中心线对称扩展",
          abs(new_s.top() - old.top()) < 0.15
          and abs(new_s.center().x() - old.center().x()) < 0.15,
          f"top {old.top():.2f}->{new_s.top():.2f}, cx {old.center().x():.2f}->{new_s.center().x():.2f}")

    print("\n[4. 四个角 / 上下左右边全部默认锁比例]")
    for handle, delta in (("nw", QPointF(-40, 0)), ("ne", QPointF(35, 10)),
                          ("sw", QPointF(-30, -12)), ("se", QPointF(25, -15)),
                          ("w", QPointF(-35, 0)), ("s", QPointF(0, 24))):
        item, sig0 = fresh()
        before = sig0.bbox()
        after = drag(item, handle, delta).bbox()
        check(f"手柄 {handle} 默认等比例缩放",
              abs(ratio_of_rect(after) - base_ratio) < 1e-3
              and after.width() >= 8 and after.height() >= 8,
              f"{before.width():.1f}x{before.height():.1f} -> {after.width():.1f}x{after.height():.1f}")

    print("\n[5. 最小尺寸与页面边界：比例不变、不越界]")
    item, sig0 = fresh()
    sig_min = drag(item, "se", QPointF(-500.0, -500.0))
    bmin = sig_min.bbox()
    check("拖到极小：尺寸不小于最小限制且保持比例",
          bmin.width() >= 8.0 - 1e-6 and bmin.height() >= 8.0 - 1e-6
          and abs(ratio_of(sig_min) - base_ratio) < 1e-3,
          f"{bmin.width():.2f}x{bmin.height():.2f} ratio={ratio_of(sig_min):.4f}")

    item, sig0 = fresh()
    sig_far = drag(item, "se", QPointF(900.0, 900.0))
    bfar = sig_far.bbox()
    bounds = page.page_rect_pt()
    check("拖出页面外：签名仍留在页面内且保持原图比例",
          bounds.contains(bfar) and abs(ratio_of(sig_far) - base_ratio) < 1e-3,
          f"{bfar.width():.1f}x{bfar.height():.1f} right={bfar.right():.1f} bottom={bfar.bottom():.1f}")

    print("\n[6. 旋转后的签名默认仍锁比例，对角锚点不动]")
    item, sig0 = fresh(rotation=45.0)
    old_ratio = ratio_of(sig0)
    old_nw = item.map_local_to_page(item.handle_positions()["nw"])
    se_local = item.map_local_to_page(item.handle_positions()["se"])
    # 沿右下角当前朝向再往外拖（在页面坐标里直接斜向放大）
    target = se_local + QPointF(55.0, 55.0)
    start_vp = canvas.mapFromScene(page.mapToScene(se_local))
    target_vp = canvas.mapFromScene(page.mapToScene(target))
    mouse(canvas, "press", start_vp)
    mouse(canvas, "move", target_vp)
    mouse(canvas, "release", target_vp)
    pump(40)
    sig_rot = item.signature()
    new_nw = item.map_local_to_page(item.handle_positions()["nw"])
    check("旋转 45° 后拖动角手柄默认仍保持原图宽高比",
          abs(sig_rot.rotation - 45.0) < 0.2 and abs(ratio_of(sig_rot) - old_ratio) < 1e-3,
          f"rot={sig_rot.rotation:.1f} ratio={ratio_of(sig_rot):.4f} old={old_ratio:.4f}")
    check("旋转后的等比例缩放：对角锚点（左上角）世界位置保持固定",
          (new_nw - old_nw).manhattanLength() < 0.3,
          f"delta=({new_nw.x() - old_nw.x():.2f},{new_nw.y() - old_nw.y():.2f})")

    print("\n[7. 拖动中按 Shift / 松开 Shift 动态切换（从同一个原点重新计算）]")
    item, sig0 = fresh()
    old = sig0.bbox()
    se_local = item.map_local_to_page(item.handle_positions()["se"])
    start_vp = canvas.mapFromScene(page.mapToScene(se_local))
    mid_local = se_local + QPointF(50.0, 0.0)
    mid_vp = canvas.mapFromScene(page.mapToScene(mid_local))
    mouse(canvas, "press", start_vp)
    mouse(canvas, "move", mid_vp, Qt.NoModifier)
    prop_box = item.signature().bbox()
    check("前半段未按 Shift：保持比例", abs(ratio_of(item.signature()) - base_ratio) < 1e-3)
    mouse(canvas, "move", mid_vp, Qt.ShiftModifier)
    free_box = item.signature().bbox()
    check("中途按住 Shift：立即切成自由缩放（高度回到原值）",
          abs(free_box.height() - old.height()) < 0.4 and free_box.width() > old.width() + 30,
          f"{prop_box.width():.1f}x{prop_box.height():.1f} -> {free_box.width():.1f}x{free_box.height():.1f}")
    mouse(canvas, "move", mid_vp, Qt.NoModifier)
    back_box = item.signature().bbox()
    check("松开 Shift：重新回到等比例缩放",
          abs(ratio_of(item.signature()) - base_ratio) < 1e-3
          and abs(back_box.width() - prop_box.width()) < 0.2
          and abs(back_box.height() - prop_box.height()) < 0.2)
    mouse(canvas, "release", mid_vp)

    win.close()
    pump(60)
    paths.signature_dir = orig_sig_dir
    print(f"\n===== V6.4.1 签名等比例缩放自检：{len(PASS)} 项通过，{len(FAIL)} 项失败 =====")
    if FAIL:
        print("失败项：")
        for name in FAIL:
            print("  - " + name)
        sys.exit(1)


def ratio_of_rect(rect) -> float:
    return rect.width() / max(1e-9, rect.height())


if __name__ == "__main__":
    main()