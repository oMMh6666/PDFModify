"""V5.5 菜单精简与标注快捷键移除自检：

「文件」菜单去掉与工具栏重复的「提取选中页 / 拼版 / 拆分页面」，
但三个 QAction 仍留在工具栏、完整名称与快捷键（Ctrl+E / Ctrl+M / Ctrl+Shift+M）不变；
「标注」去掉 Ctrl+Shift+A 快捷键，仍保留工具栏按钮与「编辑 → 标注」入口，
按 Ctrl+Shift+A 不再进入标注模式，其余控件和界面不受影响。

运行：.venv\\Scripts\\python.exe tests\\verify_v5_menu_shortcuts.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QAction  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu, QToolBar  # noqa: E402

from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
TMP = tempfile.mkdtemp(prefix="pdfmodify_v5_menu_shortcuts_")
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


def menu_by_title(win: MainWindow, title: str) -> QMenu | None:
    for menu in win.findChildren(QMenu):
        if menu.title() == title:
            return menu
    return None


def norm_shortcut(text: str) -> str:
    return text.replace(" ", "")


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    cfg = os.path.join(TMP, "settings.json")
    win = MainWindow(Settings(cfg))
    win._ask_on_close = False
    win.resize(1440, 920)
    win.show()
    pump(250)

    print("== 文件菜单精简 ==")
    file_menu = menu_by_title(win, "文件")
    check("找到「文件」菜单", file_menu is not None)
    actions = file_menu.actions() if file_menu is not None else []
    active = [a for a in actions if not a.isSeparator()]
    texts = [a.text() for a in active]
    check("文件菜单保留 打开 / 保存/导出 / 另存... / 打印 / 关闭当前文档 / 关联 PDF / 退出",
          len(active) == 7 and texts[0] == "打开" and texts[1] == "保存/导出"
          and texts[2] == "另存..." and texts[3] == "打印" and texts[4] == "关闭当前文档"
          and ("关联 PDF 打开" in texts[5] or "PDF 已关联" in texts[5])
          and texts[6] == "退出",
          str(texts))
    check("文件菜单不再包含「提取选中页」「拼版」「拆分页面」（按动作对象与文字双重确认）",
          all(a not in actions for a in (win.act_extract, win.act_nup, win.act_split))
          and not any(t in ("提取选中页", "拼版", "拆分页面") for t in texts),
          str(texts))
    sep_pos = [i for i, a in enumerate(actions) if a.isSeparator()]
    sep_ok = (all(0 < i < len(actions) - 1 for i in sep_pos)
              and all(b - a > 1 for a, b in zip(sep_pos, sep_pos[1:])))
    check("文件菜单分隔线没有开头/结尾/相邻重复", sep_ok and len(sep_pos) >= 2, str(sep_pos))

    print("\n== 三个工具仍保留在工具栏与快捷键 ==")
    toolbar = win.findChild(QToolBar)
    bar_actions = [a for a in toolbar.actions() if not a.isSeparator()]
    bar_texts = [toolbar.widgetForAction(a).text() for a in bar_actions if toolbar.widgetForAction(a)]
    check("工具栏仍按顺序包含 提取 / 拼版 / 拆页 三个按钮",
          all(a in bar_actions for a in (win.act_extract, win.act_nup, win.act_split))
          and bar_texts == ["打开", "保存", "打印", "查找", "删页", "提取", "拼版", "拆页", "裁剪",
                            "填表", "涂黑", "标注", "水印", "签名", "左转", "右转", "适合"],
          str(bar_texts))
    check("动作完整名称不变：提取选中页 / 拼版 / 拆分页面",
          (win.act_extract.text(), win.act_nup.text(), win.act_split.text())
          == ("提取选中页", "拼版", "拆分页面"),
          f"{win.act_extract.text()} / {win.act_nup.text()} / {win.act_split.text()}")
    check("快捷键仍为 Ctrl+E / Ctrl+M / Ctrl+Shift+M",
          win.act_extract.shortcut().toString() == "Ctrl+E"
          and win.act_nup.shortcut().toString() == "Ctrl+M"
          and win.act_split.shortcut().toString() == "Ctrl+Shift+M",
          f"{win.act_extract.shortcut().toString()} / "
          f"{win.act_nup.shortcut().toString()} / {win.act_split.shortcut().toString()}")
    check("未打开文档时三个动作仍按原规则禁用（无页/无选中）",
          not win.act_extract.isEnabled() and not win.act_nup.isEnabled()
          and not win.act_split.isEnabled())

    print("\n== 标注快捷键 Ctrl+Shift+A 已移除 ==")
    check("act_annot 没有快捷键（shortcut 为空）",
          win.act_annot.shortcut().isEmpty(), repr(win.act_annot.shortcut().toString()))
    occupied = [(a.text(), a.shortcut().toString())
                for a in win.findChildren(QAction)
                if not a.shortcut().isEmpty()
                and norm_shortcut(a.shortcut().toString()) == "Ctrl+Shift+A"]
    check("窗口内没有任何 QAction 占用 Ctrl+Shift+A", not occupied, str(occupied))
    check("标注 tooltip 不再提 Ctrl+Shift+A",
          "Ctrl+Shift+A" not in win.act_annot.toolTip(), win.act_annot.toolTip())
    edit_menu = menu_by_title(win, "编辑")
    edit_actions = edit_menu.actions() if edit_menu is not None else []
    check("「编辑」菜单仍保留「标注」入口",
          edit_menu is not None and win.act_annot in edit_actions
          and win.act_annot.text() == "标注",
          edit_menu.title() if edit_menu else "未找到菜单")
    check("工具栏「标注」按钮仍紧跟「涂黑」且文字为 标注",
          "标注" in bar_texts and bar_texts.index("标注") == bar_texts.index("涂黑") + 1,
          str(bar_texts))

    print("\n== 打开文档后：三个动作可用，Ctrl+Shift+A 不再进标注 ==")
    win.open_files([SAMPLE_A], -1)
    pump(450)
    check("载入 5 页样张", len(win.model.pages) == 5, f"{len(win.model.pages)} 页")
    win.canvas.select([win.model.pages[0].uid])
    pump(200)
    check("有选中页后 提取 / 拼版 / 拆分页面 三个动作都可用",
          win.act_extract.isEnabled() and win.act_nup.isEnabled()
          and win.act_split.isEnabled(),
          f"{win.act_extract.isEnabled()} / {win.act_nup.isEnabled()} / {win.act_split.isEnabled()}")
    check("打开后初始为浏览模式且标注未勾选",
          win.canvas.mode == "browse" and not win.act_annot.isChecked(),
          f"mode={win.canvas.mode}")

    win.activateWindow()
    win.setFocus()
    pump(200)
    # 正向对照：Ctrl+F 仍能弹出搜索条，证明离屏下快捷键派发有效
    QTest.keyClick(win, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    pump(250)
    ctrl_f_works = win.search_bar.isVisible()
    if ctrl_f_works:
        win.close_search()
        pump(150)
    check("正向对照：Ctrl+F 仍能打开搜索条（快捷键派发正常）", ctrl_f_works,
          f"active={win.isActiveWindow()} search_visible={win.search_bar.isVisible()}")
    QTest.keyClick(win, Qt.Key.Key_A,
                   Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
    pump(300)
    check("按 Ctrl+Shift+A 不再进入标注模式、标注按钮不勾选、标注条不显示",
          win.canvas.mode == "browse" and not win.act_annot.isChecked()
          and not win.annot_bar.isVisible(),
          f"mode={win.canvas.mode} checked={win.act_annot.isChecked()}")

    win.act_annot.trigger()
    pump(250)
    check("点工具栏/编辑菜单的「标注」仍可进入标注模式并显示标注条",
          win.canvas.mode == "annot" and win.act_annot.isChecked()
          and win.annot_bar.isVisible(),
          f"mode={win.canvas.mode}")
    check("标注条仍提供 4 种形状与颜色/粗细控件",
          win.annot_shape_combo.count() == 4 and len(win._annot_swatches) >= 8
          and win.annot_width_spin is not None)
    win.act_annot.trigger()
    pump(200)
    check("再点「标注」可退出回到浏览模式",
          win.canvas.mode == "browse" and not win.act_annot.isChecked()
          and not win.annot_bar.isVisible(),
          f"mode={win.canvas.mode}")

    win.close()
    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())