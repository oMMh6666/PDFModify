"""V6.4 工具栏签名栏自检：去掉缩小/放大只留适合；标注后新增签名栏（提示/唯一签名居中/多签名下拉）。

运行：.venv\\Scripts\\python.exe tests\\verify_v6_signature_tool.py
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
from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox, QToolButton  # noqa: E402

from pdfmodify import paths  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.signature import (delete_signature_file, import_signature_png,  # noqa: E402
                                 signature_display_name)
from pdfmodify.theme import apply_palette  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_sigtool_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def make_rgba_png(path: str, color=(230, 30, 30, 255), w: int = 120, h: int = 60) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    for y in range(h):
        for x in range(w):
            if x < w // 2:
                img.putpixel((x, y), color)
            else:
                img.putpixel((x, y), (30, 60, 230, 255))
    img.save(path, format="PNG")
    return path


def make_two_page_pdf(path: str) -> str:
    doc = fitz.open()
    p1 = doc.new_page(width=400, height=600)
    p1.insert_text((40, 60), "signature toolbar page 1", fontsize=14)
    p2 = doc.new_page(width=500, height=700)
    p2.insert_text((40, 60), "signature toolbar page 2", fontsize=14)
    doc.save(path)
    doc.close()
    return path


def main() -> None:
    app = QApplication(sys.argv)
    apply_palette(app, "dark")

    sig_dir = os.path.join(TMP, "signature")
    orig_sig_dir = paths.signature_dir
    paths.signature_dir = lambda: sig_dir
    win = None
    try:
        win = MainWindow(Settings(os.path.join(TMP, "settings.json")))
        win._ask_on_close = False
        win.resize(1360, 880)
        win.show()
        pump()

        print("\n[1. 工具栏结构与图标]")
        bar = win.toolbar
        acts = [a for a in bar.actions() if not a.isSeparator()]
        btn_sig = bar.widgetForAction(win.act_signature)
        check("工具栏移除缩小/放大按钮，保留「适合」",
              win.act_zoom_in not in acts and win.act_zoom_out not in acts
              and win.act_fit_page in acts,
              str([bar.widgetForAction(a).text() for a in acts if bar.widgetForAction(a)]))
        check("「适合」仍在工具栏最后一栏",
              bar.actions()[-1] is win.act_fit_page
              and bool(bar.actions()[-2].isSeparator()))
        check("「签名」在「标注」之后且单独一栏",
              win.act_signature in acts
              and acts.index(win.act_signature) == acts.index(win.act_annot) + 1
              and bool(bar.actions()[bar.actions().index(win.act_signature) - 1].isSeparator())
              and bool(bar.actions()[bar.actions().index(win.act_signature) + 1].isSeparator()),
              str([a.text() for a in bar.actions()]))
        check("签名按钮有图标、短文字「签名」、图标在上下文字",
              btn_sig is not None and btn_sig.text() == "签名"
              and not win.act_signature.icon().isNull()
              and btn_sig.toolButtonStyle() == Qt.ToolButtonTextUnderIcon)
        check("视图菜单仍保留放大/缩小/适合及快捷键",
              win.act_zoom_in.shortcut().toString() in ("Ctrl++", "Ctrl+=")
              and win.act_zoom_out.shortcut().toString() == "Ctrl+-"
              and win.act_fit_page.shortcut().toString() == "Ctrl+0",
              f"{win.act_zoom_in.shortcut().toString()} / {win.act_zoom_out.shortcut().toString()} / {win.act_fit_page.shortcut().toString()}")
        check("未打开文档时签名按钮禁用、不出现下拉 combobox",
              not win.act_signature.isEnabled()
              and win._sig_toolbar_menu is None and win._sig_toolbar_combo is None
              and win.canvas.page_for_view_center() is None)

        print("\n[2. 未设置签名：按钮禁用、不出现下拉/不置入]")
        shown = []
        orig_info = QMessageBox.information
        QMessageBox.information = staticmethod(lambda *a, **k: shown.append(a))
        try:
            win.act_signature.trigger()
            pump(60)
        finally:
            QMessageBox.information = orig_info
        check("未设置签名时签名按钮禁用", not win.act_signature.isEnabled())
        check("禁用状态下触发不弹设置提示、不置入签名",
              not shown and win.canvas.signature_count() == 0)

        print("\n[3. 单一签名：点击直接在当前页居中置入]")
        src1 = make_rgba_png(os.path.join(TMP, "src1", "签名一.png"))
        saved1, _ = import_signature_png(src1, sig_dir)
        win._refresh_signature_library()
        check("刷新签名库后画布有一张签名", win.canvas.signature_paths == [saved1])
        btn_sig = bar.widgetForAction(win.act_signature)
        check("有签名但未打开页面：签名按钮仍禁用、无下拉层",
              not win.act_signature.isEnabled()
              and win._sig_toolbar_menu is None and win._sig_toolbar_combo is None)
        check("唯一签名时按钮无下拉菜单（点击直接置入）",
              win._sig_toolbar_menu is None and win._sig_toolbar_combo is None)

        pdf = make_two_page_pdf(os.path.join(TMP, "two_pages.pdf"))
        win.open_files([pdf])
        pump(400)
        canvas = win.canvas
        check("打开页面且有签名后签名按钮恢复可用",
              win.act_signature.isEnabled() and canvas.mode == "browse")
        refs = list(win.model.pages)
        page1 = canvas.items[refs[0].uid]
        page2 = canvas.items[refs[1].uid]
        canvas.fit_page()
        pump(200)
        canvas.centerOn(page2.mapToScene(page2.page_rect_pt().center()))
        pump(250)
        check("滚动到第二页后 page_for_view_center 是第二页",
              canvas.page_for_view_center() is page2,
              f"{canvas.page_for_view_center().ref.page_no if canvas.page_for_view_center() else None}")

        QTest.mouseClick(btn_sig, Qt.LeftButton)
        pump(150)
        check("点击一次置入一个签名", canvas.signature_count() == 1, str(canvas.signature_count()))
        check("签名落在当前页（第二页），第一页没有",
              len(page2.signatures) == 1 and len(page1.signatures) == 0)
        sig = page2.signatures[0].signature()
        center2 = page2.page_rect_pt().center()
        check("签名中心精确位于第二页页面中心",
              abs(sig.pivot().x() - center2.x()) < 0.6 and abs(sig.pivot().y() - center2.y()) < 0.6,
              f"pivot=({sig.pivot().x():.1f},{sig.pivot().y():.1f}) center=({center2.x():.1f},{center2.y():.1f})")
        check("置入的是该签名 PNG 且默认保持宽高比",
              sig.image_path == saved1
              and abs((sig.x2 - sig.x1) / (sig.y2 - sig.y1) - 2.0) < 0.05)
        check("签名条自动出现且提示应用", win.signature_bar.isVisible()
              and "1" in win.signature_label.text(), win.signature_label.text())
        canvas.clear_signatures()
        pump(100)

        # 回到第一页，再点一次：置入第一页中央
        canvas.centerOn(page1.mapToScene(page1.page_rect_pt().center()))
        pump(250)
        check("滚动回第一页后 page_for_view_center 是第一页",
              canvas.page_for_view_center() is page1)
        win.act_signature.trigger()
        pump(120)
        sig1 = page1.signatures[0].signature() if page1.signatures else None
        center1 = page1.page_rect_pt().center()
        check("滚动换页后再次点击置入到当前页（第一页）居中",
              canvas.signature_count() == 1 and sig1 is not None
              and abs(sig1.pivot().x() - center1.x()) < 0.6
              and abs(sig1.pivot().y() - center1.y()) < 0.6)
        canvas.clear_signatures()
        pump(100)

        print("\n[4. 多个签名：点击弹出带缩略图的下拉 combobox，选中后当前页居中]")
        src2 = make_rgba_png(os.path.join(TMP, "src2", "签名二.png"), color=(20, 160, 40, 255),
                             w=100, h=50)
        saved2, _ = import_signature_png(src2, sig_dir)
        win._refresh_signature_library()
        btn_sig = bar.widgetForAction(win.act_signature)
        combo = win._sig_toolbar_combo
        check("多签名时签名按钮已准备下拉层（含 combobox）",
              win._sig_toolbar_menu is not None and btn_sig is win._sig_button
              and btn_sig.popupMode() == QToolButton.DelayedPopup)
        check("下拉菜单内置 combobox，条目数与签名数一致",
              combo is not None and combo.count() == 2
              and len(win.canvas.signature_paths) == 2)
        check("combobox 每项都带图片缩略图（非空）且尺寸合适",
              combo is not None and all(not combo.itemIcon(i).isNull() for i in range(combo.count()))
              and combo.iconSize().width() >= 100 and combo.iconSize().height() >= 36,
              f"{combo.iconSize().width()}x{combo.iconSize().height()}" if combo else "")
        check("combobox 条目按 PNG 文件名升序（与排序后的签名库一致）",
              combo is not None
              and [combo.itemText(i) for i in range(combo.count())]
              == [signature_display_name(p) for p in win.canvas.signature_paths],
              str([combo.itemText(i) for i in range(combo.count())]) if combo else "")
        idx1 = combo.findData(saved1) if combo is not None else -1
        idx2 = combo.findData(saved2) if combo is not None else -1
        check("combobox 条目数据保存对应 PNG 路径（两张都在且索引正确）",
              combo is not None and idx1 >= 0 and idx2 >= 0 and idx1 != idx2
              and combo.itemData(idx1) == saved1 and combo.itemData(idx2) == saved2)

        # 模拟真实点击工具栏「签名」按钮：应弹出带 combo 的下拉层，不直接放签名
        count_before = canvas.signature_count()
        QTest.mouseClick(btn_sig, Qt.LeftButton)
        pump(120)
        check("点击工具栏签名按钮弹出下拉层（含图片 combobox），且不直接置入",
              win._sig_toolbar_menu is not None and win._sig_toolbar_menu.isVisible()
              and canvas.signature_count() == count_before)
        # 当前仍在第一页
        check("选择前当前页为第一页", canvas.page_for_view_center() is page1)
        combo.setCurrentIndex(idx2)
        combo.activated.emit(idx2)
        pump(150)
        check("选中后下拉层关闭", not win._sig_toolbar_menu.isVisible())
        check("在下拉框选中第二张签名后置入一个签名",
              canvas.signature_count() == 1 and len(page1.signatures) == 1
              and len(page2.signatures) == 0)
        chosen = page1.signatures[-1].signature()
        check("置入的正是 combobox 中选中的第二张 PNG，并位于当前页居中",
              chosen.image_path == saved2
              and abs(chosen.pivot().x() - center1.x()) < 0.6
              and abs(chosen.pivot().y() - center1.y()) < 0.6,
              os.path.basename(chosen.image_path))
        canvas.clear_signatures()
        pump(100)

        # 删到只剩一张 → 恢复直接置入；删空 → 恢复设置提示
        delete_signature_file(saved2, sig_dir)
        win._refresh_signature_library()
        btn_sig = bar.widgetForAction(win.act_signature)
        check("删到一张后按钮恢复直接置入（无下拉层、无下拉框）",
              win._sig_toolbar_menu is None and win._sig_toolbar_combo is None
              and len(win.canvas.signature_paths) == 1)
        win.act_signature.trigger()
        pump(120)
        check("删到一张后点击工具栏按钮仍直接当前页居中置入",
              canvas.signature_count() == 1 and page1.signatures[-1].signature().image_path == saved1)
        canvas.clear_signatures()
        pump(60)

        delete_signature_file(saved1, sig_dir)
        win._refresh_signature_library()
        btn_sig = bar.widgetForAction(win.act_signature)
        check("删空后按钮禁用（无下拉层、无 combobox）且不出现签名",
              win._sig_toolbar_menu is None and win._sig_toolbar_combo is None
              and not win.canvas.signature_paths and not win.act_signature.isEnabled())
        shown.clear()
        QMessageBox.information = staticmethod(lambda *a, **k: shown.append(a))
        try:
            win.act_signature.trigger()
            pump(60)
        finally:
            QMessageBox.information = orig_info
        check("删空后按钮禁用、触发不弹提示也不置入", not shown and canvas.signature_count() == 0)

        print("\n[5. 非浏览模式禁用签名栏；切回浏览恢复]")
        import_signature_png(src1, sig_dir)
        win._refresh_signature_library()
        pump(100)
        check("重新有签名后按钮恢复可用", win.act_signature.isEnabled())
        win.act_annot.trigger()
        pump(120)
        check("进入标注模式时工具栏签名按钮禁用", not win.act_signature.isEnabled())
        win.act_annot.trigger()
        pump(120)
        check("退出标注模式回到浏览时签名按钮恢复可用",
              canvas.mode == "browse" and win.act_signature.isEnabled())
        win.act_redact.trigger()
        pump(120)
        check("进入标密模式时工具栏签名按钮禁用",
              canvas.mode == "redact" and not win.act_signature.isEnabled())
        win.act_redact.trigger()
        pump(120)
        check("退出标密模式后签名按钮恢复可用",
              canvas.mode == "browse" and win.act_signature.isEnabled())

        win.close()
        pump(80)
    finally:
        paths.signature_dir = orig_sig_dir
        if win is not None:
            win._ask_on_close = False
            win.close()

    print(f"\n===== V6.4 工具栏签名栏自检：{len(PASS)} 项通过，{len(FAIL)} 项失败 =====")
    if FAIL:
        print("失败项：")
        for name in FAIL:
            print("  - " + name)
        sys.exit(1)


if __name__ == "__main__":
    main()