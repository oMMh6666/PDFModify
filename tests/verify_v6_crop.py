"""V6.5 裁剪功能自检：

- 工具栏「裁剪」在「拆页」后；分组：删页 提取 拼版 拆页 裁剪｜填表｜涂黑｜标注｜签名……
- 未打开页面禁用；进入裁剪模式出现裁剪条、退出/应用/Esc 都可离开
- Word 式裁剪框：四角四边 8 个手柄（带间隙绘制）、拖动边/角/框内都能改保留范围
- 应用裁剪只收窄当前页 CropBox：页面显示尺寸变化、框外内容不显示、可导出、可 Ctrl+Z 撤销/重做
- 旋转页裁剪与深浅模式绘制

运行：.venv\\Scripts\\python.exe tests\\verify_v6_crop.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

from pdfmodify import pdfcore  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_crop_")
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
    for _ in range(2):
        p = doc.new_page(width=400, height=500)
        p.insert_text((40, 70), "CROP TOP LEFT", fontsize=16)
        p.insert_text((220, 420), "CROP BOTTOM RIGHT", fontsize=16)
    doc.save(path)
    doc.close()
    return path


def send_mouse(view, kind, pos, mods=Qt.NoModifier,
               button=Qt.LeftButton, buttons=None) -> None:
    if buttons is None:
        buttons = Qt.NoButton if kind == QEvent.MouseButtonRelease else button
    ev = QMouseEvent(kind, QPointF(pos), QPointF(view.viewport().mapToGlobal(pos)),
                     button, buttons, mods)
    QApplication.sendEvent(view.viewport(), ev)


def main() -> None:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    win = MainWindow(Settings(os.path.join(TMP, "settings.json")))
    win._ask_on_close = False
    win.resize(1200, 880)
    win.show()
    pump(150)
    try:
        print("\n[1. 工具栏与入口]")
        bar = win.toolbar
        acts = [a for a in bar.actions() if not a.isSeparator()]
        labels = [bar.widgetForAction(a).text() for a in acts if bar.widgetForAction(a)]
        check("裁剪按钮紧跟拆页，工具栏顺序正确",
              labels == ["打开", "保存", "打印", "查找", "删页", "提取", "拼版", "拆页", "裁剪",
                         "填表", "涂黑", "标注", "水印", "签名", "左转", "右转", "适合"], str(labels))
        groups, cur = [], []
        for a in bar.actions():
            if a.isSeparator():
                if cur:
                    groups.append(tuple(cur))
                    cur = []
            else:
                w = bar.widgetForAction(a)
                cur.append(w.text() if w is not None else a.text())
        if cur:
            groups.append(tuple(cur))
        check("分组：删页/提取/拼版/拆页/裁剪同栏，填表/涂黑/标注/水印同栏，签名单独一栏",
              tuple(groups) == (("打开", "保存", "打印"), ("查找",),
                                ("删页", "提取", "拼版", "拆页", "裁剪"),
                                ("填表", "涂黑", "标注", "水印"), ("签名",),
                                ("左转", "右转"), ("适合",)), str(groups))
        check("裁剪动作 checkable、有图标、未打开文档时禁用",
              win.act_crop.isCheckable() and not win.act_crop.icon().isNull()
              and not win.act_crop.isEnabled())
        edit_menu = next((m for m in win.findChildren(QMenu)
                          if m.title() == "编辑"), None)
        check("编辑菜单也提供裁剪入口",
              edit_menu is not None and win.act_crop in edit_menu.actions())

        pdf = make_pdf(os.path.join(TMP, "crop_src.pdf"))
        win.open_files([pdf])
        pump(350)
        canvas = win.canvas
        refs = list(win.model.pages)
        check("打开 PDF 后裁剪可用且初始为浏览模式",
              win.act_crop.isEnabled() and canvas.mode == "browse"
              and not win.crop_bar.isVisible())

        print("\n[2. 进入裁剪模式：裁剪条、裁剪框与手柄]")
        win.act_crop.trigger()
        pump(200)
        page = canvas.items[refs[0].uid]
        bounds = page.page_rect_pt()
        check("进入 crop 模式、动作勾选、裁剪条显示",
              canvas.mode == "crop" and win.act_crop.isChecked()
              and win.crop_bar.isVisible() and canvas.crop_uid == refs[0].uid)
        check("初始裁剪框为整页", canvas._crop_rect is not None
              and abs(canvas._crop_rect.width() - bounds.width()) < 0.01
              and abs(canvas._crop_rect.height() - bounds.height()) < 0.01,
              str(canvas._crop_rect))
        handles = canvas._crop_handle_positions()
        check("有 4 角 + 4 边共 8 个手柄（外加框内移动）",
              all(k in handles for k in ("tl", "t", "tr", "r", "br", "b", "bl", "l", "move")))
        for name in ("tl", "tr", "br", "bl", "t", "r", "b", "l"):
            h = handles[name].toPoint()
            check(f"手柄 {name} 可命中", canvas.crop_hit_handle(h) == name)
        check("框中心命中「移动」", canvas.crop_hit_handle(handles["move"].toPoint()) == "move")
        check("框外不命中手柄", canvas.crop_hit_handle(
            canvas.mapFromScene(page.mapToScene(QPointF(-30, -30)))) is None)

        # 深浅模式都能绘制裁剪框（不抛异常、画布有内容）
        for theme in ("dark", "light"):
            canvas.apply_theme(theme)
            img = canvas.viewport().grab().toImage()
            check(f"{theme} 模式裁剪框绘制正常", not img.isNull() and img.width() > 0)

        print("\n[3. 拖动手柄 / 框内移动 / 重置]")
        # 鼠标拖右下角手柄到 local (300, 350)
        hr = handles["br"].toPoint()
        target = canvas.mapFromScene(page.mapToScene(QPointF(300, 350)))
        send_mouse(canvas, QEvent.MouseButtonPress, hr)
        send_mouse(canvas, QEvent.MouseMove, target, buttons=Qt.LeftButton)
        send_mouse(canvas, QEvent.MouseButtonRelease, target)
        pump(80)
        r = canvas._crop_rect
        check("拖右下角手柄：右下角跟手、左上不变",
              r is not None and abs(r.left()) < 0.01 and abs(r.top()) < 0.01
              and abs(r.width() - 300) < 1.0 and abs(r.height() - 350) < 1.0,
              str(r))

        # 拖左边中点往右 30
        hl = canvas._crop_handle_positions()["l"].toPoint()
        target_l = canvas.mapFromScene(page.mapToScene(QPointF(30, 100)))
        send_mouse(canvas, QEvent.MouseButtonPress, hl)
        send_mouse(canvas, QEvent.MouseMove, target_l, buttons=Qt.LeftButton)
        send_mouse(canvas, QEvent.MouseButtonRelease, target_l)
        pump(60)
        r = canvas._crop_rect
        check("拖左边手柄：只改左边界", abs(r.left() - 30) < 1.0 and abs(r.right() - 300) < 1.0,
              str(r))

        # 框内拖动整体移动（夹在页面内）
        mv = canvas._crop_handle_positions()["move"].toPoint()
        mv_target = canvas.mapFromScene(page.mapToScene(QPointF(200, 250)))
        send_mouse(canvas, QEvent.MouseButtonPress, mv)
        send_mouse(canvas, QEvent.MouseMove, mv_target, buttons=Qt.LeftButton)
        send_mouse(canvas, QEvent.MouseButtonRelease, mv_target)
        pump(60)
        r2 = canvas._crop_rect
        check("框内拖动可整体移动裁剪框（尺寸不变、仍在页内）",
              r2 is not None and abs(r2.width() - r.width()) < 0.01
              and abs(r2.height() - r.height()) < 0.01
              and r2.left() >= -0.01 and r2.top() >= -0.01
              and r2.right() <= bounds.right() + 0.01
              and r2.bottom() <= bounds.bottom() + 0.01,
              str(r2))

        win._reset_crop()
        pump(50)
        r = canvas._crop_rect
        check("重置范围恢复整页", abs(r.width() - bounds.width()) < 0.01
              and abs(r.height() - bounds.height()) < 0.01, str(r))

        print("\n[4. 整页/过小不生效；退出裁剪")
        ok, msg = canvas.apply_crop()
        check("框=整页时应用不生效且提示", not ok and "相同" in msg and canvas.mode == "crop", msg)
        canvas._crop_rect = QRectF(10, 10, 2, 2)
        ok, msg = canvas.apply_crop()
        check("裁剪框过小不生效、仍留在裁剪模式",
              not ok and canvas.mode == "crop" and abs(canvas._crop_rect.width() - 2) < 0.01, msg)
        canvas.set_mode("browse")
        pump(120)
        check("退出后回到浏览模式、裁剪条隐藏、动作取消勾选",
              canvas.mode == "browse" and not win.crop_bar.isVisible()
              and not win.act_crop.isChecked())

        print("\n[5. 应用裁剪：页面收窄、导出、撤销/重做]")
        win.act_crop.trigger()
        pump(150)
        canvas.set_crop_rect(QRectF(50, 60, 250, 220))
        win.btn_crop_apply.click()
        pump(250)
        new_rect = canvas.items[refs[0].uid].page_rect_pt()
        check("应用裁剪后退出裁剪模式", canvas.mode == "browse" and not win.crop_bar.isVisible()
              and not win.act_crop.isChecked())
        check("当前页显示尺寸变为 250×220，其它页不变",
              abs(new_rect.width() - 250) < 0.05 and abs(new_rect.height() - 220) < 0.05
              and abs(canvas.items[refs[1].uid].page_rect_pt().width() - 400) < 0.05,
              f"{new_rect.width():.1f}x{new_rect.height():.1f}")
        doc = win.model.doc_of(refs[0])
        pg = doc.load_page(refs[0].page_no)
        check("底层只改 CropBox（页面内容仍可继续裁剪）",
              abs(pg.rect.width - 250) < 0.05 and abs(pg.rect.height - 220) < 0.05
              and abs(pg.cropbox.width - 250) < 0.05, str(pg.cropbox))
        check("裁剪后状态可撤销", win.model.can_undo())

        out = os.path.join(TMP, "cropped_out.pdf")
        pdfcore.export_pages(win.model.export_items(), out)
        d = fitz.open(out)
        check("导出 PDF 第一页尺寸为裁剪后尺寸、第二页保持原尺寸",
              abs(d[0].rect.width - 250) < 0.05 and abs(d[0].rect.height - 220) < 0.05
              and abs(d[1].rect.width - 400) < 0.05, f"{d[0].rect} / {d[1].rect}")
        d.close()

        win.undo()
        pump(200)
        restored = canvas.items[refs[0].uid].page_rect_pt()
        check("Ctrl+Z 撤销裁剪：页面恢复 400×500",
              abs(restored.width() - 400) < 0.05 and abs(restored.height() - 500) < 0.05,
              f"{restored.width():.1f}x{restored.height():.1f}")
        win.redo()
        pump(200)
        redone = canvas.items[refs[0].uid].page_rect_pt()
        check("重做裁剪：页面回到 250×220",
              abs(redone.width() - 250) < 0.05 and abs(redone.height() - 220) < 0.05,
              f"{redone.width():.1f}x{redone.height():.1f}")

        print("\n[6. 旋转页裁剪]")
        win.undo()
        pump(150)
        canvas.select([refs[0].uid])
        win.rotate(90)
        pump(250)
        win.act_crop.trigger()
        pump(150)
        rot_bounds = canvas._crop_page().page_rect_pt()
        canvas.set_crop_rect(QRectF(20, 30, 200, 150))
        ok, msg = canvas.apply_crop()
        pump(200)
        rot_new = canvas.items[refs[0].uid].page_rect_pt()
        check("旋转 90° 的页面上裁剪后显示尺寸正确",
              ok and abs(rot_new.width() - 200) < 0.2 and abs(rot_new.height() - 150) < 0.2,
              f"before={rot_bounds.width():.0f}x{rot_bounds.height():.0f} "
              f"after={rot_new.width():.1f}x{rot_new.height():.1f} {msg}")

        print("\n[7. 非浏览模式下签名按钮禁用（含裁剪）]")
        # 没有签名时本来就禁用；这里只确认裁剪模式下签名也禁用
        win.act_crop.trigger()
        pump(120)
        check("裁剪模式下签名按钮禁用", canvas.mode == "crop" and not win.act_signature.isEnabled())
        canvas.set_mode("browse")
        pump(100)
    finally:
        win._ask_on_close = False
        win.close()

    print(f"\n===== V6.5 裁剪自检：{len(PASS)} 项通过，{len(FAIL)} 项失败 =====")
    if FAIL:
        print("失败项：")
        for name in FAIL:
            print("  - " + name)
        sys.exit(1)


if __name__ == "__main__":
    main()