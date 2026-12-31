# -*- coding: utf-8 -*-
"""V8.1.1 页面右键菜单第一项「标注」（单独一栏）自检。

运行：.venv\\Scripts\\python.exe tests\\verify_v8_1_1_context_annot.py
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
from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify import __version__  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_v811_ctx_annot_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def make_pdf(path: str) -> None:
    doc = fitz.open()
    page = doc.new_page(width=420, height=320)
    page.insert_text((50, 90), "Page Context Menu Sample", fontsize=14)
    doc.save(path)
    doc.close()


def make_signature(path: str) -> None:
    from PIL import Image

    img = Image.new("RGBA", (80, 36), (0, 0, 0, 0))
    for y in range(36):
        for x in range(80):
            if 10 <= x < 70 and 8 <= y < 28:
                img.putpixel((x, y), (30, 60, 200, 255))
    img.save(path, format="PNG")


def main() -> None:
    app = QApplication(sys.argv)

    pdf_path = os.path.join(TMP, "ctx.pdf")
    make_pdf(pdf_path)
    sig_path = os.path.join(TMP, "ctx_sig.png")
    make_signature(sig_path)

    settings = Settings(os.path.join(TMP, "settings.json"))
    apply_palette(app, "dark")
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump(200)
    win.open_files([pdf_path], -1)
    pump(350)
    canvas = win.canvas
    ref = win.model.pages[0]
    page = canvas.items[ref.uid]
    canvas.ensure_visible(ref.uid)
    pump(150)
    pos = canvas.mapFromScene(page.mapToScene(QPointF(210, 160)))

    # ================================================================== #
    print("[1. 菜单结构：第一项「标注」单独一栏]")
    # ================================================================== #
    menu, actions = canvas.build_browse_context_menu(pos)
    acts = menu.actions()
    labels = [a.text() for a in acts]
    expected = ["标注", "", "复制", "编辑", "全选本页文字", "取消选择", "", "签名"]
    check("右键菜单第一项是「标注」", len(acts) >= 2 and acts[0].text() == "标注",
          str(labels))
    check("「标注」下面是分隔线（单独一栏），再往后才是「复制」",
          len(acts) >= 3 and acts[1].isSeparator() and acts[2].text() == "复制",
          str(labels))
    check("菜单其余项顺序保持不变（复制/编辑/全选/取消选择/签名）",
          labels == expected, str(labels))
    check("菜单 actions 字典提供 annot 且可用",
          actions.get("annot") is acts[0] and actions["annot"].isEnabled()
          and "标注" in actions["annot"].toolTip(), actions["annot"].toolTip())
    check("「签名」仍在菜单最下方",
          acts[-1].text() == "签名" and actions.get("signature") is acts[-1])

    # ================================================================== #
    print("\n[2. 点击「标注」进入标注模式（有文字选区也先清掉）]")
    # ================================================================== #
    canvas.select_all_text_on_page(ref.uid)
    pump(50)
    check("先选中本页文字（供验证进入标注时清理选区）", canvas.has_text_selection())
    menu2, actions2 = canvas.build_browse_context_menu(pos)
    check("有文字选区时右键第一项仍是独立可用的「标注」",
          menu2.actions()[0].text() == "标注"
          and menu2.actions()[1].isSeparator()
          and actions2["annot"].isEnabled())
    canvas._context_choice(actions2["annot"], actions2, pos)
    pump(160)
    check("点右键菜单「标注」进入标注模式",
          canvas.mode == "annot" and win.act_annot.isChecked()
          and win.annot_bar.isVisible(),
          f"mode={canvas.mode} checked={win.act_annot.isChecked()} bar={win.annot_bar.isVisible()}")
    check("进入标注后原文字选区被清掉", not canvas.has_text_selection())
    check("标注条处于标注模式提示（与工具栏入口一致）",
          "标注" in win.annot_label.text() or win.annot_bar.isVisible(),
          win.annot_label.text())

    # 退出标注回浏览，菜单恢复
    win.act_annot.trigger()
    pump(120)
    check("退出标注回浏览模式", canvas.mode == "browse" and not win.act_annot.isChecked())
    menu3, actions3 = canvas.build_browse_context_menu(pos)
    check("回到浏览模式后右键菜单第一项仍是「标注」",
          menu3.actions()[0].text() == "标注"
          and menu3.actions()[1].isSeparator()
          and actions3["annot"].isEnabled())

    # ================================================================== #
    print("\n[3. 工具互斥：有未应用签名时右键「标注」置灰并提示]")
    # ================================================================== #
    canvas.set_signature_paths([sig_path])
    placed = canvas.place_signature_at(page, QPointF(150, 160), sig_path)
    pump(150)
    win._refresh_actions()
    pump(80)
    check("置入一张未应用签名", placed and canvas.signature_count() == 1,
          f"placed={placed} count={canvas.signature_count()}")
    check("工具栏「标注」随之禁用", not win.act_annot.isEnabled())
    menu4, actions4 = canvas.build_browse_context_menu(pos)
    check("有未应用签名时右键第一项「标注」仍单独一栏但置灰",
          menu4.actions()[0].text() == "标注"
          and menu4.actions()[1].isSeparator()
          and not actions4["annot"].isEnabled()
          and "签名" in actions4["annot"].toolTip(),
          actions4["annot"].toolTip())
    canvas._context_choice(actions4["annot"], actions4, pos)
    pump(100)
    hint_text = win.lbl_hint.text()
    check("置灰时点它不会进入标注，并提示未应用签名",
          canvas.mode == "browse" and not win.act_annot.isChecked()
          and "签名" in hint_text,
          repr(hint_text))

    win.close()
    pump(100)

    # ================================================================== #
    print("\n[4. 版本号与文档同步]")
    # ================================================================== #
    check("版本号升至 8.1.1", __version__ == "8.1.1", __version__)
    readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
    build_src = open(os.path.join(ROOT, "build.py"), encoding="utf-8").read()
    check("README 写入页面右键菜单「标注」入口与 V8.1.1",
          "## V8.1 更新" in readme and "V8.1.1" in readme
          and "右键" in readme and "单独" in readme
          and "PDFModify-8.1.1-win64.zip" in readme
          and "PDFModify_V8.1.1" in readme)
    check("README 定位为轻量级原文本修改 + 标注文字格式增强，去掉「不改文字」旧描述",
          "轻量级 PDF 原文本修改" in readme and "标注文字格式增强" in readme
          and "不删改原 PDF 内容" not in readme
          and "不删除或改写原文字" not in readme
          and "只加不删" not in readme
          and "不编辑页面里已有的正文文字" not in readme)
    check("build.py 使用说明同步右键菜单「标注」入口",
          "右键选第一项「标注」" in build_src and "单独一栏" in build_src
          and "页面右键菜单第一项「标注」" in build_src)

    print("\n" + "=" * 60)
    print(f"V8.1.1 页面右键菜单标注入口自检：{len(PASS)} 项通过，{len(FAIL)} 项失败")
    if FAIL:
        for name in FAIL:
            print("  失败：", name)
    print("临时目录：", TMP)
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
