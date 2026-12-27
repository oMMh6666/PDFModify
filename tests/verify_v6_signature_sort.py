"""V6.4.2 签名下拉框排序自检：文件名升序（Windows 资源管理器顺序：中文拼音、数字按数值）。

运行：.venv\\Scripts\\python.exe tests\\verify_v6_signature_sort.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from PIL import Image  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify import paths  # noqa: E402
from pdfmodify.dialogs import SignatureDialog  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.signature import (list_signature_files, signature_display_name,  # noqa: E402
                                 sort_signature_paths)
from pdfmodify.theme import apply_palette  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_sigsort_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 100) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def make_png(path: str) -> None:
    img = Image.new("RGBA", (80, 30), (0, 0, 0, 0))
    for x in range(80):
        img.putpixel((x, 10), (230, 30, 30, 255) if x < 40 else (30, 60, 230, 255))
    img.save(path, format="PNG")


def main() -> None:
    app = QApplication(sys.argv)
    apply_palette(app, "dark")

    sig_dir = os.path.join(TMP, "signature")
    os.makedirs(sig_dir, exist_ok=True)
    src = os.path.join(TMP, "src.png")
    make_png(src)

    # 故意乱序创建：数字 10 在 2 前、中文乱序、英文倒序
    names = ["张三.png", "签名10.png", "李四.png", "B.png", "签名2.png",
             "白示例.png", "A.png", "王五.png"]
    for name in names:
        shutil.copyfile(src, os.path.join(sig_dir, name))
    expected_names = ["A.png", "B.png", "白示例.png", "李四.png", "签名2.png",
                      "签名10.png", "王五.png", "张三.png"]
    expected_display = [os.path.splitext(n)[0] for n in expected_names]

    print("\n[1. 签名列表 / 排序函数：文件名升序（拼音 + 自然数字）]")
    listed = list_signature_files(sig_dir)
    got_names = [os.path.basename(p) for p in listed]
    check("list_signature_files 按文件名升序（A→B、白→李→签→王→张、数字 2→10）",
          got_names == expected_names, str(got_names))
    check("数字按数值升序：签名2 在 签名10 之前",
          got_names.index("签名2.png") < got_names.index("签名10.png"))
    check("中文按拼音升序：白→李→签→王→张",
          got_names.index("白示例.png") < got_names.index("李四.png")
          < got_names.index("签名2.png") < got_names.index("王五.png")
          < got_names.index("张三.png"))
    shuffled = [os.path.join(sig_dir, n) for n in names]
    check("sort_signature_paths 对乱序输入也能输出升序",
          [os.path.basename(p) for p in sort_signature_paths(shuffled)] == expected_names)

    print("\n[2. 设置签名对话框下拉框：按文件名升序]")
    dlg = SignatureDialog(None, sig_dir)
    combo_names = [dlg.combo.itemText(i) for i in range(dlg.combo.count())]
    check("设置签名对话框的 combobox 按 PNG 文件名升序",
          combo_names == expected_display, str(combo_names))
    check("对话框 combobox 的 itemData 顺序与排序后的文件一致",
          [os.path.basename(dlg.combo.itemData(i)) for i in range(dlg.combo.count())] == expected_names)
    dlg.close()

    print("\n[3. 工具栏多签名下拉 combobox：按文件名升序]")
    orig_sig_dir = paths.signature_dir
    paths.signature_dir = lambda: sig_dir
    win = None
    try:
        win = MainWindow(Settings(os.path.join(TMP, "settings.json")))
        win._ask_on_close = False
        win.resize(1100, 820)
        win.show()
        pump(150)
        check("未打开页面时不出现工具栏签名下拉 combobox",
              win._sig_toolbar_combo is None)
        win.open_files([os.path.join(ROOT, "tests", "samples", "sample_A.pdf")], -1)
        pump(250)

        combo = win._sig_toolbar_combo
        check("多签名时工具栏下拉 combobox 存在且数量正确",
              combo is not None and combo.count() == len(expected_names))
        combo_texts = [combo.itemText(i) for i in range(combo.count())] if combo is not None else []
        check("工具栏签名下拉 combobox 按文件名升序",
              combo_texts == expected_display, str(combo_texts))
        combo_data = [os.path.basename(combo.itemData(i)) for i in range(combo.count())] if combo else []
        check("工具栏 combobox 的 itemData 顺序与升序文件名一致",
              combo_data == expected_names, str(combo_data))
        check("画布签名库本身也按升序保存",
              [os.path.basename(p) for p in win.canvas.signature_paths] == expected_names)

        # 即使外部乱序 set_signature_paths / 刷新，也保持升序
        win.canvas.set_signature_paths(list(reversed(listed)))
        check("乱序设置签名库后仍自动按文件名升序",
              [os.path.basename(p) for p in win.canvas.signature_paths] == expected_names)
        win._refresh_signature_library()
        combo = win._sig_toolbar_combo
        combo_texts = [combo.itemText(i) for i in range(combo.count())] if combo is not None else []
        check("刷新签名库后工具栏 combobox 仍按文件名升序",
              combo_texts == expected_display, str(combo_texts))

        # 右键「签名」下级菜单也按同一升序
        canvas = win.canvas
        canvas.resize(900, 700)
        canvas.show()
        pump(80)
        _menu, actions = canvas.build_browse_context_menu(canvas.viewport().rect().center())
        submenu = actions.get("signature_menu")
        sub_names = [a.text() for a in submenu.actions()] if submenu is not None else []
        check("右键「签名」下级菜单同样按文件名升序",
              sub_names == expected_display, str(sub_names))

        # 关闭文档后回到无页面状态：按钮置灰且下拉 combobox 消失
        win.close_document()
        pump(150)
        check("关闭文档后签名按钮禁用且下拉 combobox 消失",
              not win.model.pages and not win.act_signature.isEnabled()
              and win._sig_toolbar_combo is None and win._sig_toolbar_menu is None)
        win.close()
        pump(80)
    finally:
        paths.signature_dir = orig_sig_dir
        if win is not None:
            win._ask_on_close = False
            win.close()

    print(f"\n===== V6.4.2 签名下拉框排序自检：{len(PASS)} 项通过，{len(FAIL)} 项失败 =====")
    if FAIL:
        print("失败项：")
        for name in FAIL:
            print("  - " + name)
        sys.exit(1)


if __name__ == "__main__":
    main()