"""V2 自检：拼版模板参数回填 / 保存回模板 / 另存为新模板 + 工具栏间距。

运行：.venv\\Scripts\\python.exe tests\\verify_nup_templates.py
"""

from __future__ import annotations

import json
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtWidgets import QApplication, QToolBar

from pdfmodify import templates
from pdfmodify.dialogs import NupDialog
from pdfmodify.mainwindow import MainWindow
from pdfmodify.settings import Settings
from pdfmodify.templates import TEMPLATE_SCHEMA, NupTemplate

HERE = os.path.dirname(os.path.abspath(__file__))
SHOTS = os.path.join(HERE, "shots")
TMP = os.path.join(HERE, "tmp_nup")
os.makedirs(SHOTS, exist_ok=True)
os.makedirs(TMP, exist_ok=True)

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"  [{'OK' if ok else 'FAIL'}]   {name}" + (f"  {detail}" if detail else ""))


def pump(ms: int = 80) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def fresh_path(name: str) -> str:
    path = os.path.join(TMP, name)
    if os.path.exists(path):
        os.remove(path)
    return path


def main() -> int:
    app = QApplication(sys.argv)
    path = fresh_path("templates.json")
    tpls = templates.load_templates(path)
    print(f"初始模板：{[t.name for t in tpls]}")

    # ---------------- 1. 选中即回填 ----------------
    print("\n[A. 选中模板自动回填参数]")
    dialog = NupDialog(tpls, selected=6, total=8, templates_path_override=path)
    dialog.show()
    pump(120)
    tpl = dialog.edited_template()
    check("下拉里只有一个内置模板", dialog.combo.count() == 1, str(dialog.combo.count()))
    check("回填名称", dialog.edit_name.text() == "发票 2×2", dialog.edit_name.text())
    check("回填纸张", dialog.cmb_paper.currentText() == "A4", dialog.cmb_paper.currentText())
    check("回填方向", dialog.cmb_orientation.currentData() == "landscape",
          str(dialog.cmb_orientation.currentData()))
    check("回填列数", dialog.spin_cols.value() == 2, str(dialog.spin_cols.value()))
    check("回填行数", dialog.spin_rows.value() == 2, str(dialog.spin_rows.value()))
    check("回填外边距", abs(dialog.spin_margin.value() - 8.0) < 1e-6, str(dialog.spin_margin.value()))
    check("回填横向间距", abs(dialog.spin_gap_x.value() - 5.0) < 1e-6, str(dialog.spin_gap_x.value()))
    check("回填纵向间距", abs(dialog.spin_gap_y.value() - 5.0) < 1e-6, str(dialog.spin_gap_y.value()))
    check("回填自动旋转", dialog.chk_rotate.isChecked() is True)
    check("回填后未改动时保存按钮禁用", not dialog.btn_save.isEnabled())

    # ---------------- 2. 改参数 → 保存到模板 ----------------
    print("\n[B. 改参数保存到当前模板]")
    dialog.spin_cols.setValue(3)
    dialog.spin_rows.setValue(2)
    dialog.spin_gap_x.setValue(3.5)
    dialog.chk_rotate.setChecked(False)
    pump(80)
    check("改动后保存按钮可用", dialog.btn_save.isEnabled())
    check("改动提示出现", "参数已改动" in dialog.result_label.text(), dialog.result_label.text())
    dialog._save_current()
    pump(80)
    check("保存后有反馈", "已保存到模板" in dialog.status.text(), dialog.status.text())

    reloaded = templates.load_templates(path)
    check("文件里只剩一个模板", len(reloaded) == 1, str(len(reloaded)))
    saved = reloaded[0]
    check("列数已存盘", saved.cols == 3, str(saved.cols))
    check("行数已存盘", saved.rows == 2, str(saved.rows))
    check("横向间距已存盘", abs(saved.gap_x_mm - 3.5) < 1e-6, str(saved.gap_x_mm))
    check("自动旋转已存盘", saved.auto_rotate is False)
    check("下拉标签跟着更新", "3×2" in dialog.combo.currentText(), dialog.combo.currentText())
    check("保存后按钮又变灰（没改动）", not dialog.btn_save.isEnabled())

    # ---------------- 3. 另存为新模板 ----------------
    print("\n[C. 另存为新模板]")
    dialog.spin_cols.setValue(2)
    dialog.spin_rows.setValue(1)
    dialog.chk_rotate.setChecked(True)
    dialog._ask_new_name = lambda suggested: ("发票 2×1", True)
    dialog._save_as_new()
    pump(80)
    names = [t.name for t in templates.load_templates(path)]
    check("新模板已加入", "发票 2×1" in names, str(names))
    check("下拉里变成两个模板", dialog.combo.count() == 2, str(dialog.combo.count()))
    check("当前选中就是新模板", dialog.edited_template().name == "发票 2×1",
          dialog.edited_template().name)
    check("新模板参数正确", (dialog.edited_template().cols, dialog.edited_template().rows) == (2, 1))

    # 同名再存一次 → 自动加序号
    dialog._ask_new_name = lambda suggested: ("发票 2×1", True)
    dialog._save_as_new()
    pump(80)
    names = [t.name for t in templates.load_templates(path)]
    check("重名自动加序号", "发票 2×1 2" in names, str(names))

    # 默认名是"未命名"
    captured = {}

    def fake_ask(suggested):
        captured["suggested"] = suggested
        return ("", True)          # 直接确定，名字留空

    dialog._ask_new_name = fake_ask
    dialog._save_as_new()
    pump(80)
    check("弹窗默认名是未命名", captured.get("suggested") == "未命名", str(captured.get("suggested")))
    names = [t.name for t in templates.load_templates(path)]
    check("留空时存成未命名", "未命名" in names, str(names))

    # ---------------- 4. 还原 ----------------
    print("\n[D. 还原]")
    before = dialog.edited_template()
    dialog.spin_cols.setValue(7)
    pump(50)
    check("改动生效", dialog.edited_template().cols == 7)
    dialog._revert()
    pump(50)
    check("还原回模板保存值", dialog.edited_template().cols == before.cols,
          f"{dialog.edited_template().cols} vs {before.cols}")
    dialog.close()

    # ---------------- 5. 版本兼容 ----------------
    print("\n[E. templates.json 版本兼容]")
    v2 = fresh_path("v2.json")
    with open(v2, "w", encoding="utf-8") as handle:
        json.dump({"version": 2, "templates": [
            {"id": "inv", "name": "老发票", "paper": "A4", "orientation": "landscape",
             "cols": 2, "rows": 2, "margin_mm": 8, "gap_x_mm": 5, "gap_y_mm": 5}]}, handle)
    got = templates.load_templates(v2)
    check("v2 模板保留了下来", len(got) == 1 and got[0].name == "老发票", str([t.name for t in got]))
    check("v2 缺失的 auto_rotate 用默认 True", got[0].auto_rotate is True)
    with open(v2, encoding="utf-8") as handle:
        version_now = json.load(handle).get("version")
    check(f"读完自动升级到 v{TEMPLATE_SCHEMA}", version_now == TEMPLATE_SCHEMA, str(version_now))

    v1 = fresh_path("v1.json")
    with open(v1, "w", encoding="utf-8") as handle:
        json.dump({"version": 1, "templates": [
            {"id": "grid_2x2", "name": "旧的 2×2", "paper": "A4", "orientation": "portrait"}]}, handle)
    got = templates.load_templates(v1)
    check("v1 换成内置模板", [t.id for t in got] == ["invoice_2x2"], str([t.id for t in got]))

    # ---------------- 6. 工具栏间距 ----------------
    print("\n[F. 工具栏按钮间距]")
    win = MainWindow(Settings(os.path.join(TMP, "settings.json")))
    win._ask_on_close = False
    win.resize(1440, 400)
    win.show()
    pump(250)
    bar = win.findChildren(QToolBar)[0]
    buttons = [bar.widgetForAction(a) for a in bar.actions() if bar.widgetForAction(a) is not None]
    widths = [b.width() for b in buttons if b.width() > 20]
    check("图标按钮宽度 ≤ 48px（原来 41 但文字按钮更宽）", min(widths) <= 48, f"min={min(widths)}")
    gaps = []
    for a, b in zip(buttons, buttons[1:]):
        gaps.append(b.x() - (a.x() + a.width()))
    inner = [g for g in gaps if g >= 0]
    check("相邻按钮空隙 ≤ 10px（原来 4px spacing + 10px padding = 24px）",
          max(inner) <= 10, f"max={max(inner)}, 全部={inner}")
    win.grab().save(os.path.join(SHOTS, "V2_toolbar_offscreen.png"))
    win.close()

    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    if FAIL:
        print("失败项：" + "、".join(FAIL))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())