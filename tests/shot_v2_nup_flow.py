"""V2 真实平台：对话框里改参数 → 拼版结果是否正确（附带截图）。

运行：.venv\\Scripts\\python.exe tests\\shot_v2_nup_flow.py
"""

from __future__ import annotations

import os
import sys
import time

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtWidgets import QApplication

from pdfmodify import pdfcore, templates
from pdfmodify.dialogs import NupDialog
from pdfmodify.mainwindow import MainWindow
from pdfmodify.settings import Settings
from pdfmodify.theme import apply_palette

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
SHOTS = os.path.join(HERE, "shots")
TMP = os.path.join(HERE, "tmp_v2")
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
    tpl_path = os.path.join(TMP, "templates.json")
    if os.path.exists(tpl_path):
        os.remove(tpl_path)

    win = MainWindow(Settings(os.path.join(TMP, "settings.json")))
    win._ask_on_close = False
    win.resize(1400, 900)
    win.show()
    pump(200)
    win.open_files([os.path.join(SAMPLES, "sample_A.pdf")], -1)
    pump(600)
    print(f"打开 {len(win.model.pages)} 页")

    # 走一遍对话框的参数编辑（不 exec，避免弹窗）
    dialog = NupDialog(templates.load_templates(tpl_path), selected=5, total=5,
                       parent=win, templates_path_override=tpl_path)
    dialog.spin_cols.setValue(2)
    dialog.spin_rows.setValue(2)
    dialog.chk_rotate.setChecked(True)
    pump(80)
    tpl = dialog.template()
    print(f"对话框给出的模板：{tpl.label()}  自动旋转={tpl.auto_rotate}")
    check("对话框参数进到模板对象", (tpl.cols, tpl.rows) == (2, 2), f"{tpl.cols}×{tpl.rows}")
    check("自动旋转跟着勾选", tpl.auto_rotate is True)
    dialog.close()

    items = win.model.export_items(list(win.model.pages))
    doc, sheets = pdfcore.build_nup_document(tpl, items, auto_rotate=tpl.auto_rotate)
    check("5 页按 2×2 拼成 2 张", sheets == 2, str(sheets))
    check("拼版页尺寸就是 A4 横向", abs(doc[0].rect.width - 841.89) < 1 and abs(doc[0].rect.height - 595.28) < 1,
          f"{doc[0].rect.width:.1f}×{doc[0].rect.height:.1f}")

    new_refs = win.model.add_generated_document(doc, "拼版 发票 2×2")
    # 主窗口里是 `with model.edit(...)` 包着的，edit 结束才会发 structureChanged 让画布重建
    with win.model.edit("拼版"):
        win.model.replace_refs([r.uid for r in win.model.pages[:5]], new_refs)
    pump(900)
    win.canvas.fit_page()
    pump(500)
    check("主窗口里换成 2 页拼版结果", len(win.model.pages) == 2, str(len(win.model.pages)))
    win.grab().save(os.path.join(SHOTS, "V2_nup_result.png"))
    print("拼版结果 -> V2_nup_result.png")

    win.close()
    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())