"""V3 真实平台走一遍：拆分对话框 → 拆分结果 → 文件菜单（关联 PDF 打开）。

运行：.venv\\Scripts\\python.exe tests\\shot_v3_ux.py
截图输出到 tests\\shots\\V3_*.png
"""

from __future__ import annotations

import os
import sys
import time

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

from pdfmodify import templates  # noqa: E402
from pdfmodify.dialogs import SplitDialog  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
SHOTS = os.path.join(HERE, "shots")
TMP = os.path.join(HERE, "tmp_v3")
os.makedirs(SHOTS, exist_ok=True)
os.makedirs(TMP, exist_ok=True)

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"  [{'OK' if ok else 'FAIL'}]   {name}" + (f"  {detail}" if detail else ""))


def pump(ms: int = 150) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def main() -> int:
    app = QApplication(sys.argv)
    apply_palette(app, "dark")
    tpl_path = os.path.join(TMP, "split_templates.json")
    if os.path.exists(tpl_path):
        os.remove(tpl_path)

    win = MainWindow(Settings(os.path.join(TMP, "settings.json")))
    win._ask_on_close = False
    win.resize(1400, 900)
    win.show()
    pump(250)
    win.open_files([os.path.join(SAMPLES, "sample_A.pdf")], -1)
    pump(700)
    check("打开 5 页", len(win.model.pages) == 5, str(len(win.model.pages)))

    # ---- 1. 拆分对话框 ----
    sizes = [win.model.display_size(r) for r in win.model.pages]
    dlg = SplitDialog(templates.load_split_templates(tpl_path), sizes, sizes, win, tpl_path)
    dlg.show()
    pump(300)
    dlg.spin_cols.setValue(2)
    dlg.spin_rows.setValue(2)
    dlg.spin_ov_x.setValue(5.0)
    dlg.spin_ov_y.setValue(5.0)
    pump(250)
    dlg.grab().save(os.path.join(SHOTS, "V3_split_dialog.png"))
    print("对话框截图 -> V3_split_dialog.png")
    check("对话框结果行：5 页 → 20 张，带重合度", "共 20 张" in dlg.result_label.text() and "重叠" in dlg.result_label.text(),
          dlg.result_label.text())
    tpl = dlg.template()
    check("模板带重合度 5×5mm", abs(tpl.overlap_x_mm - 5.0) < 1e-6 and abs(tpl.overlap_y_mm - 5.0) < 1e-6)
    dlg.close()
    pump(150)

    # ---- 2. 真的拆：选中第 1 页原位替换 ----
    first = win.model.pages[0]
    win.canvas.select([first.uid])
    pump(150)
    ok = win.apply_split(tpl, [first], replace_in_place=True)
    pump(900)
    check("apply_split 成功，5 页 → 8 页", ok and len(win.model.pages) == 8, str(len(win.model.pages)))
    win.canvas.fit_page()
    pump(500)
    win.grab().save(os.path.join(SHOTS, "V3_split_result.png"))
    print("拆分结果截图 -> V3_split_result.png")

    # ---- 3. 文件菜单（提取/拼版/拆分已移出，保留关联 PDF 打开） ----
    file_menu = None
    for m in win.findChildren(QMenu):
        if m.title() == "文件":
            file_menu = m
            break
    check("找到「文件」菜单", file_menu is not None)
    if file_menu is not None:
        pos = win.mapToGlobal(QPoint(40, 44))
        file_menu.popup(pos)
        pump(500)
        file_menu.grab().save(os.path.join(SHOTS, "V3_file_menu.png"))
        print("文件菜单截图 -> V3_file_menu.png")
        print("菜单项：", [a.text() for a in file_menu.actions() if a.text()])
        check("文件菜单里不再有「拆分页面」「提取选中页」「拼版」",
              all(a.text() not in ("提取选中页", "拼版", "拆分页面") for a in file_menu.actions()),
              [a.text() for a in file_menu.actions() if a.text()])
        check("文件菜单里有「关联 PDF 打开」（未关联/已关联）",
              any("关联 PDF 打开" in a.text() or "PDF 已关联" in a.text() for a in file_menu.actions()),
              [a.text() for a in file_menu.actions() if "关联" in a.text()])
        file_menu.close()
        pump(100)
        win.grab().save(os.path.join(SHOTS, "V3_main_with_split.png"))

    win.close()
    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())