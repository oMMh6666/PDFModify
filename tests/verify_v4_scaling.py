"""V4 高 DPI 缩放 / 窄逻辑屏布局自检（真实 Windows 平台，QT_SCALE_FACTOR 1.0~2.0）。

1920x1080 屏幕上模拟常见缩放：
  100% -> 逻辑 1920x1032（可用区，下同）    125% -> 1536x826
  150% -> 1280x688                          175% -> 1097x590
  200% ->  960x516
逐个检查：主窗口不超出屏幕可用区、工具栏在 100%~200% 缩放下都显示「图标+下方短文字」
且所有按钮不被挤进 » 菜单、搜索条/标密条/状态栏控件不裁切不重叠、拼版/拆分/保存/密码对话框放得下且底部按钮始终可见。

运行：.venv\\Scripts\\python.exe tests\\verify_v4_scaling.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "src")
TMP = os.path.join(HERE, "tmp_v4_scale")
DEMO = os.path.join(HERE, "demo", "demo_验收报告.pdf")
FACTORS = ("1", "1.25", "1.5", "1.75", "2")


def _child(factor: str) -> int:
    os.environ["QT_SCALE_FACTOR"] = factor
    os.environ.pop("QT_QPA_PLATFORM", None)
    sys.path.insert(0, SRC)

    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtWidgets import (QApplication, QMenu, QScrollArea, QToolBar, QToolButton)

    from pdfmodify.dialogs import NupDialog, PasswordDialog, SaveDialog, SplitDialog
    from pdfmodify.mainwindow import MainWindow
    from pdfmodify.settings import Settings
    from pdfmodify.theme import apply_palette, system_theme

    passed, failed = [], []

    def check(name: str, ok: bool, detail: str = "") -> None:
        (passed if ok else failed).append(name)
        print(f"  [{'OK' if ok else 'FAIL'}]  {name}" + (f"  ({detail})" if detail else ""))

    def pump(ms: int = 200) -> None:
        end = time.time() + ms / 1000.0
        while time.time() < end:
            QApplication.processEvents()
            time.sleep(0.005)

    def inside(outer, inner, tol: int = 1) -> bool:
        return (inner.left() >= outer.left() - tol and inner.top() >= outer.top() - tol
                and inner.right() <= outer.right() + tol and inner.bottom() <= outer.bottom() + tol)

    f = float(factor)
    print(f"\n[{factor}x]")
    os.makedirs(TMP, exist_ok=True)
    cfg = os.path.join(TMP, f"settings_{factor}.json")
    if os.path.exists(cfg):
        os.remove(cfg)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    apply_palette(app, system_theme())
    win = MainWindow(Settings(cfg))
    win._ask_on_close = False
    win.show()
    pump(450)

    dpr = win.devicePixelRatioF()
    check("缩放系数生效", abs(dpr - f) < 0.02, f"dpr={dpr:.2f}")
    screen = win.screen()
    avail = screen.availableGeometry()
    frame = win.frameGeometry()
    check("默认窗口完整落在屏幕可用区（不压任务栏、不出右边）", inside(avail, frame),
          f"frame={frame.getRect()} avail={avail.getRect()}")
    check("主窗口不小于最小尺寸", win.width() >= win.MIN_SIZE[0] and win.height() >= win.MIN_SIZE[1],
          f"{win.width()}x{win.height()}")

    win.open_files([DEMO], -1)
    pump(600)
    win.open_search()
    pump(200)
    win.search_input.setText("文档")
    pump(600)
    toolbar = win.findChild(QToolBar)
    btn_find = toolbar.widgetForAction(win.act_find)
    ext = toolbar.findChild(QToolButton, "qt_toolbar_ext_button")
    hidden = [a.text() for a in toolbar.actions()
              if not a.isSeparator() and a.isVisible()
              and (w := toolbar.widgetForAction(a)) is not None and not w.isVisible()]
    check("工具栏所有按钮都直接可见（无内容被挤进 » 溢出）",
          not hidden and not (ext and ext.isVisible() and hidden), f"hidden={hidden}")
    expect_labels = ("打开", "保存", "打印", "查找", "删页", "提取", "拼版", "拆页", "裁剪",
                     "填表", "涂黑", "标注", "水印", "签名", "左转", "右转", "适合")
    bar_btns = [toolbar.widgetForAction(a) for a in toolbar.actions() if not a.isSeparator()]
    bar_btns = [b for b in bar_btns if b is not None]
    check("工具栏 17 个按钮都是「图标在上 + 文字在下」且短文字正确",
          not win._toolbar_compact and len(bar_btns) == 17
          and all(b.toolButtonStyle() == Qt.ToolButtonTextUnderIcon for b in bar_btns)
          and tuple(b.text() for b in bar_btns) == expect_labels,
          f"compact={win._toolbar_compact} texts={[b.text() for b in bar_btns]}")
    check("「查找」按钮始终显示且可用",
          btn_find is not None and btn_find.isVisible() and btn_find.isEnabled()
          and not btn_find.icon().isNull())
    check("工具栏按钮仍有名称提示（查找含 Ctrl+F）",
          "Ctrl+F" in btn_find.toolTip() and btn_find.text() == "查找")
    check("编辑菜单里的「查找」仍在且带快捷键/图标",
          any(m.title() == "编辑" and win.act_find in m.actions() for m in win.findChildren(QMenu))
          and win.act_find.shortcut().toString() == "Ctrl+F"
          and not win.act_find.icon().isNull())

    # 搜索条：各控件都在条内、不重叠、文字不被裁
    sb = win.search_bar
    sgeo = sb.geometry()
    check("搜索条可见且有搜索结果", sb.isVisible() and len(win.search_hits) > 0
          and win.search_label.text().startswith("1 /"), win.search_label.text())
    kids = [win.search_input, win.btn_search_prev, win.btn_search_next,
            win.search_label, win.btn_search_close]
    rects = []
    for w in kids:
        p = w.mapTo(sb, QPoint(0, 0))
        rects.append((p.x(), p.x() + w.width()))
        check(f"搜索条控件 {w.objectName() or type(w).__name__} 未超出条宽/条高",
              p.x() >= 0 and p.y() >= 0 and p.x() + w.width() <= sb.width()
              and p.y() + w.height() <= sb.height()
              and w.width() >= min(w.sizeHint().width(), w.minimumWidth() or 0),
              f"x={p.x()} y={p.y()} {w.width()}x{w.height()} bar={sb.width()}x{sb.height()}")
    check("搜索条控件从左到右不重叠",
          all(rects[i][1] <= rects[i + 1][0] + 1 for i in range(len(rects) - 1)), str(rects))
    tb = toolbar.geometry()
    check("搜索条紧贴工具栏下方（同宽、无空隙）",
          abs(sb.mapTo(win, QPoint(0, 0)).y() - (tb.y() + tb.height())) <= 1
          and abs(sgeo.width() - tb.width()) <= 1)

    # 状态栏
    status = win.statusBar()
    st = status.geometry()
    check("状态栏在窗口内且高度正常", st.height() >= 18 and st.top() + st.height() <= win.height()
          and status.isVisible(), f"y={st.y()} h={st.height()} win_h={win.height()}")
    check("状态栏页码/缩放信息未被挤出",
          win.lbl_stats.width() > 30 and win.lbl_zoom.width() > 20,
          f"stats={win.lbl_stats.width()} zoom={win.lbl_zoom.width()}")

    # 标密条
    win._set_redact_mode(True)
    pump(250)
    rb = win.redact_bar
    rw = [win.mark_label, win.btn_clear_marks, win.btn_apply, win.btn_leave_redact]
    ok_rb = rb.isVisible()
    for w in rw:
        p = w.mapTo(rb, QPoint(0, 0))
        ok_rb = ok_rb and p.x() >= 0 and p.x() + w.width() <= rb.width() \
            and w.width() >= w.sizeHint().width() - 1
    check("标密条按钮/文字在条内不裁切", ok_rb,
          f"bar_w={rb.width()} min_hint={rb.minimumSizeHint().width()}")
    win._set_redact_mode(False)
    pump(150)

    # 自适应：缩窄到 900 仍保留图标+下方文字；极窄（700）时才退回纯图标避免 » 溢出；再拉宽恢复
    win.resize(900, 560)
    pump(300)
    ext2 = toolbar.findChild(QToolButton, "qt_toolbar_ext_button")
    hidden2 = [a.text() for a in toolbar.actions()
               if not a.isSeparator() and a.isVisible()
               and (w := toolbar.widgetForAction(a)) is not None and not w.isVisible()]
    check("缩窄到 900 → 仍是图标+下方文字，无按钮被隐藏/挤进 »",
          not win._toolbar_compact and btn_find.toolButtonStyle() == Qt.ToolButtonTextUnderIcon
          and btn_find.isVisible() and not hidden2
          and not (ext2 and ext2.isVisible() and hidden2),
          f"compact={win._toolbar_compact} style={btn_find.toolButtonStyle()} hidden={hidden2}")
    win.resize(700, 560)
    pump(300)
    ext3 = toolbar.findChild(QToolButton, "qt_toolbar_ext_button")
    hidden3 = [a.text() for a in toolbar.actions()
               if not a.isSeparator() and a.isVisible()
               and (w := toolbar.widgetForAction(a)) is not None and not w.isVisible()]
    check("尽量缩窄到 700（受最小宽度限制）→ 仍保留图标+下方文字，无按钮被隐藏/挤进 »",
          btn_find.toolButtonStyle() == Qt.ToolButtonTextUnderIcon
          and btn_find.isVisible() and not hidden3
          and not (ext3 and ext3.isVisible() and hidden3),
          f"win_w={win.width()} compact={win._toolbar_compact} style={btn_find.toolButtonStyle()} hidden={hidden3}")
    if avail.width() >= 1120:
        big_w = min(1360, avail.width())
        win.resize(big_w, win.height())
        pump(300)
        check(f"再拉宽到 {big_w} → 恢复图标+下方文字",
              not win._toolbar_compact and btn_find.toolButtonStyle() == Qt.ToolButtonTextUnderIcon)
    win.close()
    pump(100)

    # 对话框：全部放得进屏幕；拼版/拆分在高度不够时内部滚动、底部按钮始终可见
    tmpl = os.path.join(TMP, f"tpl_{factor}.json")
    specs = [
        ("密码", PasswordDialog("一个名字比较长的示例文件_2026_验收报告.pdf")),
        ("保存", SaveDialog(os.path.join(TMP, "out.pdf"), 12)),
        ("拼版", NupDialog([], 0, 12, templates_path_override=tmpl)),
        ("拆分", SplitDialog([], [], [], templates_path_override=tmpl)),
    ]
    for label, dlg in specs:
        dlg.show()
        pump(250)
        fr = dlg.frameGeometry()
        check(f"{label}对话框完整落在屏幕可用区", inside(avail, fr),
              f"frame={fr.getRect()} avail={avail.getRect()}")
        if label in ("拼版", "拆分"):
            scroll = dlg.findChild(QScrollArea)
            sb2 = scroll.verticalScrollBar()
            from PySide6.QtWidgets import QDialogButtonBox
            box = dlg.findChild(QDialogButtonBox)
            ok_btn = box.button(QDialogButtonBox.Ok)
            pos = ok_btn.mapTo(dlg, QPoint(0, 0))
            check(f"{label}对话框「确定」按钮可见且在框内",
                  ok_btn.isVisible() and pos.y() >= 0 and pos.y() + ok_btn.height() <= dlg.height())
            check(f"{label}内容区有滚动条或完整显示（scroll max={sb2.maximum()}）",
                  scroll.viewport().height() > 60 and (sb2.maximum() == 0 or sb2.isVisible()))
            if dlg.height() >= dlg._preferred_height:
                check(f"{label}屏幕够高时无多余滚动条", not sb2.isVisible())
            else:
                check(f"{label}屏幕不够高时自动出现滚动条且可滚", sb2.isVisible() and sb2.maximum() > 0)
        dlg.close()
        pump(80)

    print(f"  @{factor}x 结果：{len(passed)} 通过，{len(failed)} 失败")
    if failed:
        print("  @{}x 失败项：{}".format(factor, "、".join(failed)))
    return 0 if not failed else 1


def _parent() -> int:
    # 真实 Windows 桌面（不能用 offscreen：其虚拟屏固定 800x800，与缩放无关）
    if sys.platform != "win32":
        print("仅 Windows 需要验证高 DPI 缩放")
        return 0
    env = dict(os.environ)
    env.pop("QT_QPA_PLATFORM", None)
    env.pop("QT_SCALE_FACTOR", None)
    all_ok = True
    total_pass, total_fail = 0, 0
    for factor in FACTORS:
        proc = subprocess.run([sys.executable, os.path.abspath(__file__), "--child", factor],
                              env=env, capture_output=True, text=True, encoding="utf-8",
                              errors="replace")
        out = proc.stdout
        print(out.rstrip())
        if proc.stderr.strip():
            print(proc.stderr.rstrip())
        # 解析子进程的通过/失败计数
        tail = [ln for ln in out.splitlines() if f"@{factor}x 结果：" in ln]
        if tail:
            nums = tail[-1].split("结果：")[-1]
            p = int(nums.split(" 通过")[0].strip())
            fl = int(nums.split("，")[1].split(" 失败")[0].strip())
            total_pass += p
            total_fail += fl
        ok = proc.returncode == 0 and bool(tail) and tail[-1].endswith("0 失败")
        all_ok = all_ok and ok
    print(f"\n合计：{total_pass} 通过，{total_fail} 失败；5 个缩放档位全部通过={all_ok}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--child":
        raise SystemExit(_child(sys.argv[2]))
    raise SystemExit(_parent())