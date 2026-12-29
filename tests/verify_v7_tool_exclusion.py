"""回归自检（V7.1.3）：
1) 标注原地改几何（拖动 / 改字号 / 再编辑文字）后「应用标注」不再踩 QGraphicsScene BSP
   悬空指针崩溃（0xC0000005）；应用后旧矩形里查不到残留的 AnnotationItem。
2) 工具不穿插：裁剪 / 标注 / 签名 三者同一时刻只能有一个待应用，
   进入其它工具会被拦截并提示，按钮状态同步置灰。

运行：.venv\\Scripts\\python.exe tests\\verify_v7_tool_exclusion.py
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
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.pageitem import AnnotationItem  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_toolexcl_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def make_pdf(path: str) -> str:
    doc = fitz.open()
    page = doc.new_page(width=1200, height=900)
    page.insert_text((60, 60), "tool exclusion regression page", fontsize=18)
    doc.save(path)
    doc.close()
    return path


def make_sig(path: str) -> str:
    img = Image.new("RGBA", (120, 60), (0, 0, 0, 0))
    for y in range(60):
        for x in range(120):
            img.putpixel((x, y), (220, 30, 30, 255) if x < 60 else (30, 60, 220, 255))
    img.save(path, format="PNG")
    return path


def add_text_annotation(win, width: float, text: str = "测试文本标注"):
    """进入标注模式 → 点页面 → 输入文本 → Ctrl+Enter 确认（自动选中）。"""
    c = win.canvas
    if c.mode != "annot":
        win.act_annot.trigger()
        pump(150)
    c.set_annotation_style(shape="text", width=width)
    pump(60)
    uid = win.model.pages[0].uid
    page = c.items[uid]
    r = page.page_rect_pt()
    vp = c.mapFromScene(page.mapToScene(r.width() * 0.2, r.height() * 0.2))
    QTest.mouseClick(c.viewport(), Qt.LeftButton, Qt.NoModifier, vp)
    pump(200)
    state = c._annot_text
    if state is None:
        return None
    ed = state["editor"]
    ed.setPlainText(text)
    pump(80)
    QTest.keyClick(ed, Qt.Key_Return, Qt.ControlModifier)
    pump(250)
    return c.selected_annotation


def settle(win) -> None:
    """派发 deleteLater 并强制重绘 —— 真程序里 exec() 事件循环会做这一步。"""
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    pump(120)
    win.canvas.viewport().repaint()
    pump(200)


def names(items):
    return [type(x).__name__ for x in items]


def main() -> None:
    app = QApplication(sys.argv)
    pdf = make_pdf(os.path.join(TMP, "tool.pdf"))
    sig = make_sig(os.path.join(TMP, "sig.png"))
    win = MainWindow(Settings(os.path.join(TMP, "settings.json")))
    win._ask_on_close = False
    win.resize(1000, 900)
    win.show()
    pump(200)
    win.open_files([pdf])
    pump(500)
    c = win.canvas
    sc = c.scene()
    uid = win.model.pages[0].uid

    print("\n[1. 文本标注拖动后「应用标注」不崩，且 BSP 旧矩形无残留]")
    sel = add_text_annotation(win, 12.0)
    check("文本标注已创建并选中", sel is not None and c.annotation_count() == 1,
          f"sel={sel is not None} count={c.annotation_count()}")
    b_old = QRectF(sel.sceneBoundingRect())
    vp0 = c.mapFromScene(sel.sceneBoundingRect().center())
    QTest.mousePress(c.viewport(), Qt.LeftButton, Qt.NoModifier, vp0)
    pump(20)
    for i in range(1, 7):
        QTest.mouseMove(c.viewport(), QPoint(int(vp0.x() + 180 * i / 6), int(vp0.y() + 120 * i / 6)))
        pump(20)
    QTest.mouseRelease(c.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(vp0.x() + 180, vp0.y() + 120))
    pump(250)
    b_new = QRectF(sel.sceneBoundingRect())
    check("拖动后包围盒确实移动了", b_new != b_old, f"{b_old} -> {b_new}")
    check("拖动后旧矩形区域不再能查到这条标注（索引已正确移除）",
          "AnnotationItem" not in names(sc.items(b_old)), str(names(sc.items(b_old))))
    win.btn_annot_apply.click()
    pump(400)
    check("应用标注成功、待应用数量归零", c.annotation_count() == 0 and win.model.pages, str(c.annotation_count()))
    sel = None
    settle(win)
    check("deleteLater 析构 + 重绘无崩溃，旧矩形只剩 PageItem",
          names(sc.items(b_old)) == ["PageItem"], str(names(sc.items(b_old))))

    print("\n[2. 文本标注改小字号后「应用标注」不崩]")
    sel = add_text_annotation(win, 41.5, "测试文本标注测试")
    check("大字文本标注已创建并选中", sel is not None and c.annotation_count() == 1)
    b_big = QRectF(sel.sceneBoundingRect())
    ok_changed = c.update_selected_annotation(width=6.0)
    pump(150)
    b_small = QRectF(sel.sceneBoundingRect())
    check("属性条改字号生效且包围盒缩小", ok_changed and b_small.width() < b_big.width(),
          f"{b_big.width():.1f} -> {b_small.width():.1f}")
    # 旧矩形右侧远离新矩形的那一小块：正常应只剩 PageItem；若 BSP 旧叶子残留才会查到标注
    probe_far = QRectF(b_big.right() - 30.0, b_big.center().y() - 10.0, 20.0, 20.0)
    check("缩小后旧矩形里远离新框的区域查不到这条标注",
          not probe_far.intersects(b_small) and "AnnotationItem" not in names(sc.items(probe_far)),
          f"probe={probe_far} got={names(sc.items(probe_far))}")
    win.btn_annot_apply.click()
    pump(400)
    sel = None
    settle(win)
    check("改字号应用后重绘无崩溃，旧矩形只剩 PageItem",
          c.annotation_count() == 0 and names(sc.items(b_big)) == ["PageItem"],
          str(names(sc.items(b_big))))

    print("\n[3. 有未应用标注：不能裁剪、不能置入签名]")
    c.set_signature_paths([sig])
    sel = add_text_annotation(win, 12.0, "标注中")
    check("进入标注模式且有待应用标注", c.mode == "annot" and c.annotation_count() == 1)
    check("有待应用标注时「裁剪」置灰", not win.act_crop.isEnabled())
    shown = []
    orig_info = QMessageBox.information
    QMessageBox.information = staticmethod(lambda *a, **k: shown.append(a))
    try:
        win._set_crop_mode(True)      # 绕过置灰直接调用，也要被拦截并提示
        pump(80)
        check("强行进裁剪被拦截，仍留在标注模式", c.mode == "annot", c.mode)
        check("给出“还有未应用的标注”提示", bool(shown) and "未应用的标注" in str(shown[-1]), str(shown[-1:]))
        shown.clear()
        win._place_signature_centered(sig)
        pump(80)
        check("强行置入签名被拦截，签名数为 0", c.signature_count() == 0 and bool(shown)
              and "未应用的标注" in str(shown[-1]), str(shown[-1:]))
    finally:
        QMessageBox.information = orig_info
    win.act_annot.trigger()   # 退出标注回浏览（标注仍待应用）
    pump(150)
    check("退出标注回浏览、但标注仍待应用时，裁剪 / 签名仍置灰",
          c.mode == "browse" and c.annotation_count() == 1
          and not win.act_crop.isEnabled() and not win.act_signature.isEnabled(),
          f"mode={c.mode} cnt={c.annotation_count()} crop={win.act_crop.isEnabled()} sig={win.act_signature.isEnabled()}")
    menu, _acts = c.build_browse_context_menu(QPoint(50, 50))
    sig_actions = [a for a in menu.actions() if a.text() == "签名"]
    check("右键菜单「签名」在有未应用标注时禁用",
          bool(sig_actions) and not sig_actions[0].isEnabled(),
          str([(a.text(), a.isEnabled()) for a in menu.actions()]))
    win.act_annot.trigger()   # 回到标注模式准备应用
    pump(150)
    win.btn_annot_apply.click()
    pump(400)
    check("应用标注后待应用归零、裁剪恢复可用", c.annotation_count() == 0 and win.act_crop.isEnabled(),
          f"cnt={c.annotation_count()} crop={win.act_crop.isEnabled()}")
    if c.mode == "annot":
        win.act_annot.trigger()   # 退出标注回浏览
        pump(150)
    check("退出标注回浏览后签名入口恢复可用",
          c.mode == "browse" and win.act_signature.isEnabled() and win.act_annot.isEnabled(),
          f"mode={c.mode} sig={win.act_signature.isEnabled()} annot={win.act_annot.isEnabled()}")

    print("\n[4. 裁剪未应用：不能进标注、不能置入签名]")
    win.act_crop.trigger()
    pump(200)
    check("已进入裁剪模式", c.mode == "crop")
    check("裁剪模式中「标注」「签名」置灰", not win.act_annot.isEnabled() and not win.act_signature.isEnabled())
    shown.clear()
    orig_info = QMessageBox.information
    QMessageBox.information = staticmethod(lambda *a, **k: shown.append(a))
    try:
        win._set_annot_mode(True)
        pump(80)
        check("裁剪未完成时强行进标注被拦截，仍留在裁剪模式", c.mode == "crop", c.mode)
        check("给出“裁剪还没有完成”提示", bool(shown) and "裁剪还没有完成" in str(shown[-1]), str(shown[-1:]))
        shown.clear()
        win._place_signature_centered(sig)
        pump(80)
        check("裁剪未完成时置入签名被拦截", c.signature_count() == 0 and bool(shown)
              and "裁剪还没有完成" in str(shown[-1]), str(shown[-1:]))
    finally:
        QMessageBox.information = orig_info
    check("画布层 place_signature_at 在裁剪中也拒绝", not c.place_signature_at(c.items[uid], QPointF(100, 100), sig))
    win.act_crop.trigger()          # 退出裁剪
    pump(200)
    check("退出裁剪回到浏览：标注 / 签名恢复可用",
          c.mode == "browse" and win.act_annot.isEnabled() and win.act_signature.isEnabled())

    print("\n[5. 有未应用签名：不能裁剪、不能进标注、不能置入第二张]")
    win._place_signature_centered(sig)
    pump(200)
    check("签名置入成功", c.signature_count() == 1, str(c.signature_count()))
    check("有未应用签名时「裁剪」「标注」置灰", not win.act_crop.isEnabled() and not win.act_annot.isEnabled())
    shown.clear()
    orig_info = QMessageBox.information
    QMessageBox.information = staticmethod(lambda *a, **k: shown.append(a))
    try:
        win._set_crop_mode(True)
        pump(80)
        check("有未应用签名时强行进裁剪被拦截", c.mode == "browse", c.mode)
        check("给出“还有未应用的签名”提示", bool(shown) and "未应用的签名" in str(shown[-1]), str(shown[-1:]))
        shown.clear()
        win._set_annot_mode(True)
        pump(80)
        check("有未应用签名时强行进标注被拦截", c.mode == "browse", c.mode)
        check("同样提示“还有未应用的签名”", bool(shown) and "未应用的签名" in str(shown[-1]), str(shown[-1:]))
        shown.clear()
        c.place_signature_at(c.items[uid], QPointF(100, 100), sig)
        pump(80)
        check("有未应用标注以外的场景签名可正常再置入（无标注）", c.signature_count() == 2, str(c.signature_count()))
    finally:
        QMessageBox.information = orig_info
    win.btn_signature_apply.click()
    pump(600)
    check("应用签名后待应用归零，裁剪 / 标注入口恢复可用",
          c.signature_count() == 0 and win.act_crop.isEnabled() and win.act_annot.isEnabled(),
          f"sig={c.signature_count()} crop={win.act_crop.isEnabled()} annot={win.act_annot.isEnabled()}")

    print(f"\n==== 结果：{len(PASS)} 通过，{len(FAIL)} 失败 ====")
    if FAIL:
        for name in FAIL:
            print("  FAIL:", name)
    win.close()
    pump(100)
    QApplication.processEvents()
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()