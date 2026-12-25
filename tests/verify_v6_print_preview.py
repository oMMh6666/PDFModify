"""V6 打印预览自检：页码范围解析 / 排版计算 / 预览对话框交互 / 输出 PDF 几何与持久化。

运行：.venv\\Scripts\\python.exe tests\\verify_v6_print_preview.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PySide6.QtPrintSupport import QPrinter  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

import pdfmodify.mainwindow as mainwindow_mod  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.printpreview import (MM_TO_PT, PAPER_CHOICES, PrintPreviewDialog,  # noqa: E402
                                    PrintSetup, fit_rect, paper_size_pt, parse_page_range,
                                    print_refs)
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_v6_print_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 80) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.004)


def make_bleed_pdf(path: str) -> None:
    """3 页整页铺色（红 A4 竖 / 蓝 A5 竖 / 绿 A4 横），用来核对输出几何与页序。"""
    doc = fitz.open()
    page = doc.new_page(width=595.28, height=841.89)
    page.draw_rect(page.rect, color=None, fill=(1, 0, 0))
    page = doc.new_page(width=419.53, height=595.28)
    page.draw_rect(page.rect, color=None, fill=(0, 0, 1))
    page = doc.new_page(width=841.89, height=595.28)
    page.draw_rect(page.rect, color=None, fill=(0, 1, 0))
    doc.save(path)
    doc.close()


def ink_bbox(pdf_path: str, page_index: int = 0):
    """把 PDF 页按 72dpi 渲染（1px = 1pt），返回非白像素的 (x0, y0, x1, y1) 边界。"""
    doc = fitz.open(pdf_path)
    pix = doc[page_index].get_pixmap(dpi=72)
    doc.close()
    w, h, n, stride = pix.width, pix.height, pix.n, pix.stride
    samples = pix.samples
    xs0, ys0, xs1, ys1 = w, h, -1, -1
    for y in range(h):
        base = y * stride
        for x in range(w):
            off = base + x * n
            if samples[off] < 240 or samples[off + 1] < 240 or samples[off + 2] < 240:
                if x < xs0:
                    xs0 = x
                if x > xs1:
                    xs1 = x
                if y < ys0:
                    ys0 = y
                if y > ys1:
                    ys1 = y
    return (xs0, ys0, xs1 + 1, ys1 + 1, w, h)


def center_rgb(pdf_path: str, page_index: int = 0):
    doc = fitz.open(pdf_path)
    pix = doc[page_index].get_pixmap(dpi=36)
    doc.close()
    off = (pix.height // 2) * pix.stride + (pix.width // 2) * pix.n
    return tuple(pix.samples[off:off + 3])


def near(value: float, expected: float, tol: float = 2.5) -> bool:
    return abs(float(value) - float(expected)) <= tol


def pdf_printer_factory(out_path: str):
    def factory() -> QPrinter:
        printer = QPrinter(QPrinter.HighResolution)
        printer.setOutputFormat(QPrinter.PdfFormat)
        printer.setOutputFileName(out_path)
        return printer
    return factory


def main() -> None:
    print("== 纯函数：纸张 / 页码范围 / 排版 ==")
    w, h = paper_size_pt("A4", "portrait")
    check("A4 纵向尺寸（pt）", abs(w - 595.28) < 0.01 and abs(h - 841.89) < 0.01, f"{w:.2f}x{h:.2f}")
    lw, lh = paper_size_pt("A4", "landscape")
    check("A4 横向宽高对调", abs(lw - 841.89) < 0.01 and abs(lh - 595.28) < 0.01)
    check("纸张选项含 A4/A3/A5/B5/Letter", PAPER_CHOICES == ("A4", "A3", "A5", "B5", "Letter"))

    check("页码范围 1-3,5", parse_page_range("1-3,5", 7) == [0, 1, 2, 4])
    check("页码范围保留输入顺序", parse_page_range(" 3 ，1-2 ", 7) == [2, 0, 1])
    check("页码范围去重", parse_page_range("2,2,1", 7) == [1, 0])
    check("页码范围单页 + 空格分隔", parse_page_range("4 6", 7) == [3, 5])
    invalid = {
        "": "空输入",
        "0": "页码 0",
        "8": "超出总页数",
        "5-3": "起止倒置",
        "abc": "非数字",
        "1-": "缺结束页",
        "1-2-3": "多连字符",
        "2-9": "范围越界",
    }
    for text, label in invalid.items():
        try:
            parse_page_range(text, 7)
            check(f"非法页码范围报错：{label}", False, f"{text!r} 未报错")
        except ValueError as exc:
            check(f"非法页码范围报错：{label}", bool(str(exc)), str(exc))

    # fit_rect：竖纸 595.28x841.89，可打印区 539x777（已扣边距）
    x, y, rw, rh = fit_rect(595.28, 841.89, 539.0, 777.0, "fit")
    check("fit：A4 竖页等比放进竖区", near(x + rw / 2, 269.5, 0.01) and near(y + rh / 2, 388.5, 0.01)
          and near(rw / rh, 595.28 / 841.89, 1e-3) and rw <= 539.01 and rh <= 777.01,
          f"{x:.1f},{y:.1f},{rw:.1f},{rh:.1f}")
    x, y, rw, rh = fit_rect(842.0, 595.0, 539.0, 777.0, "fit")
    check("fit：横向页在竖区按宽适配并垂直居中", near(rw, 539.0) and near(x, 0.0)
          and near(y, (777.0 - 539.0 * 595.0 / 842.0) / 2.0, 0.02),
          f"{x:.1f},{y:.1f},{rw:.1f},{rh:.1f}")
    x, y, rw, rh = fit_rect(300.0, 400.0, 539.0, 777.0, "fit")
    check("fit：小页会放大到适合可打印区", near(rw, 539.0) and near(rh, 539.0 * 400.0 / 300.0, 0.01),
          f"{rw:.1f}x{rh:.1f}")
    x, y, rw, rh = fit_rect(419.53, 595.28, 538.58, 785.2, "actual")
    check("actual：1:1 居中", near(rw, 419.53, 0.01) and near(rh, 595.28, 0.01)
          and near(x, (538.58 - 419.53) / 2, 0.01) and near(y, (785.2 - 595.28) / 2, 0.01),
          f"{x:.1f},{y:.1f},{rw:.1f},{rh:.1f}")
    x, y, rw, rh = fit_rect(595.28, 841.89, 538.58, 785.2, "actual")
    check("actual：页面比可打印区大时居中并负偏移（由裁剪裁掉）", rw == 595.28 and x < 0 and y < 0,
          f"{x:.2f},{y:.2f}")
    x, y, rw, rh = fit_rect(100, 100, 0, 0, "fit")
    check("空可打印区不崩", rw == 100 and rh == 100)

    print("\n== 主窗口 + 打印预览对话框 ==")
    app = QApplication.instance() or QApplication(sys.argv)
    apply_palette(app, "dark")
    pdf_path = os.path.join(TMP, "bleed.pdf")
    make_bleed_pdf(pdf_path)
    settings_path = os.path.join(TMP, "settings.json")
    settings = Settings(settings_path)
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump(120)
    win.open_files([pdf_path], -1)
    pump(160)
    refs = list(win.model.pages)
    check("示例载入 3 页", len(refs) == 3 and [round(r) for r in win.model.display_size(refs[0])] == [595, 842],
          f"{len(refs)} 页")

    # 1) 无选中：默认全部页
    win.canvas.clear_selection() if hasattr(win.canvas, "clear_selection") else win.canvas.select([])
    pump(40)
    dlg = PrintPreviewDialog(win.model, refs, win.canvas.selected_refs(), settings, win)
    dlg.show()
    pump(100)
    check("无选中：默认全部页", dlg.radio_all.isChecked() and not dlg.radio_selected.isChecked())
    check("无选中：选中页选项不可用", not dlg.radio_selected.isEnabled()
          and "选中的页（0 页）" == dlg.radio_selected.text(), dlg.radio_selected.text())
    check("全部页：待打印 3 页", [r.uid for r in dlg._print_refs] == [r.uid for r in refs])
    check("全部页：导航第 1 / 3 张", dlg.lbl_nav.text() == "第 1 / 3 张", dlg.lbl_nav.text())
    check("全部页：摘要", dlg.lbl_summary.text() == "共 3 页 · A4 纵向 · 页边距 10 mm", dlg.lbl_summary.text())
    pm = dlg.preview._pm
    check("预览已渲染位图", pm is not None and not pm.isNull() and pm.width() > 800,
          f"{pm.width()}x{pm.height()}" if pm is not None else "None")
    rect0 = dlg.preview._page_rect
    check("预览页在 A4 竖纸边距内居中适配", rect0 is not None and near(rect0[0], 10 * MM_TO_PT, 1.0)
          and near(rect0[2], 595.28 - 20 * MM_TO_PT, 1.0) and rect0[3] < 841.89 - 20 * MM_TO_PT,
          str(rect0))
    check("打印按钮可用（有打印机）或按环境禁用", dlg.btn_print.isEnabled() == bool(dlg._printers))
    dlg.close()
    pump(20)

    # 2) 有选中：默认选中页，顺序按文档页序
    win.canvas.select([refs[2].uid, refs[0].uid])
    pump(40)
    dlg = PrintPreviewDialog(win.model, refs, win.canvas.selected_refs(), settings, win)
    dlg.show()
    pump(80)
    check("有选中：默认选中页", dlg.radio_selected.isChecked() and dlg.radio_selected.isEnabled())
    check("有选中：文案显示页数", dlg.radio_selected.text() == "选中的页（2 页）", dlg.radio_selected.text())
    check("选中页按文档页序输出", [r.uid for r in dlg._print_refs] == [refs[0].uid, refs[2].uid])
    check("选中页：导航第 1 / 2 张", dlg.lbl_nav.text() == "第 1 / 2 张", dlg.lbl_nav.text())

    # 切到全部页
    dlg.radio_all.setChecked(True)
    pump(40)
    check("切换全部页：3 页 / 第 1 / 3 张", len(dlg._print_refs) == 3 and dlg.lbl_nav.text() == "第 1 / 3 张")

    # 3) 自定义页码范围
    dlg.radio_range.setChecked(True)
    pump(30)
    check("选自定义：输入框启用并聚焦", dlg.edit_range.isEnabled())
    dlg.edit_range.setText("1,3")
    pump(60)
    check("自定义 1,3：打 2 页", [r.uid for r in dlg._print_refs] == [refs[0].uid, refs[2].uid])
    check("自定义 1,3：导航第 1 / 2 张", dlg.lbl_nav.text() == "第 1 / 2 张")
    dlg._step_preview(1)
    check("下一张 → 第 2 / 2 张", dlg.lbl_nav.text() == "第 2 / 2 张")
    dlg._step_preview(1)
    check("末张再下一张循环到第 1 / 2 张", dlg.lbl_nav.text() == "第 1 / 2 张")
    dlg._step_preview(-1)
    check("首张上一张循环到第 2 / 2 张", dlg.lbl_nav.text() == "第 2 / 2 张")
    check("导航按钮可用", dlg.btn_prev.isEnabled() and dlg.btn_next.isEnabled())

    # 非法范围
    dlg.edit_range.setText("9-12")
    pump(60)
    check("非法范围：提示超出范围", dlg.lbl_range_error.isVisible()
          and "超出" in dlg.lbl_range_error.text(), dlg.lbl_range_error.text())
    check("非法范围：没有待打印页 / 导航 0 / 0", not dlg._print_refs and dlg.lbl_nav.text() == "第 0 / 0 张")
    check("非法范围：打印按钮禁用", not dlg.btn_print.isEnabled())
    check("非法范围：预览显示提示文字", bool(dlg.preview._message) and dlg.preview._pm is None,
          dlg.preview._message)
    dlg.edit_range.setText("2-1")
    pump(40)
    check("非法范围：起止倒置提示", "起始页大于结束页" in dlg.lbl_range_error.text(),
          dlg.lbl_range_error.text())
    dlg.edit_range.setText("abc")
    pump(40)
    check("非法范围：非数字提示", "不是有效的页码" in dlg.lbl_range_error.text(),
          dlg.lbl_range_error.text())
    dlg.edit_range.setText("2")
    pump(60)
    check("范围改合法：恢复为 1 页且错误隐藏", len(dlg._print_refs) == 1
          and not dlg.lbl_range_error.isVisible() and dlg.lbl_nav.text() == "第 1 / 1 张")
    check("范围改合法：打印按钮恢复", dlg.btn_print.isEnabled() == bool(dlg._printers))
    check("单页时翻页按钮禁用", not dlg.btn_prev.isEnabled() and not dlg.btn_next.isEnabled())

    # 取消自定义回到全部页
    dlg.radio_all.setChecked(True)
    pump(30)
    check("切回全部页：输入框禁用", not dlg.edit_range.isEnabled() and len(dlg._print_refs) == 3)

    # 4) 纸张 / 方向 / 页边距 / 缩放
    dlg.cmb_paper.setCurrentIndex(dlg.cmb_paper.findData("A3"))
    pump(60)
    check("纸张改 A3：预览纸张变 A3", near(dlg.preview._paper[0], 841.89, 0.01)
          and near(dlg.preview._paper[1], 1190.55, 0.01))
    dlg.cmb_orientation.setCurrentIndex(dlg.cmb_orientation.findData("landscape"))
    pump(60)
    check("方向改横向：预览纸张宽高对调", near(dlg.preview._paper[0], 1190.55, 0.01)
          and near(dlg.preview._paper[1], 841.89, 0.01))
    dlg.cmb_paper.setCurrentIndex(dlg.cmb_paper.findData("A4"))
    dlg.cmb_orientation.setCurrentIndex(dlg.cmb_orientation.findData("portrait"))
    pump(40)
    dlg.spin_margin.setValue(10.0)
    pump(40)
    x10 = dlg.preview._page_rect[0]
    dlg.spin_margin.setValue(20.0)
    pump(60)
    x20 = dlg.preview._page_rect[0]
    check("页边距 10→20mm：页在纸上向右缩进", near(x20 - x10, 10 * MM_TO_PT, 0.5),
          f"{x10:.2f}→{x20:.2f}")
    check("摘要同步页边距", "页边距 20 mm" in dlg.lbl_summary.text(), dlg.lbl_summary.text())
    dlg.spin_margin.setValue(10.0)
    dlg.cmb_scale.setCurrentIndex(dlg.cmb_scale.findData("actual"))
    pump(60)
    check("实际大小 100%：页面按 1:1 显示（大于可打印区）",
          near(dlg.preview._page_rect[2], 595.28, 0.05) and near(dlg.preview._page_rect[3], 841.89, 0.05),
          str(dlg.preview._page_rect))
    dlg.cmb_scale.setCurrentIndex(dlg.cmb_scale.findData("fit"))
    pump(60)

    # 5) 份数
    dlg.spin_copies.setValue(3)
    pump(30)
    check("份数 3：摘要显示每页 3 份", "每页 3 份" in dlg.lbl_summary.text(), dlg.lbl_summary.text())
    check("current_setup 反映界面", dlg.current_setup() == PrintSetup("A4", "portrait", 10.0, "fit", 3))
    dlg.spin_copies.setValue(1)
    pump(20)

    # 6) 旋转页预览
    refs[0].rotate = 90
    dlg2 = PrintPreviewDialog(win.model, refs, [], settings, win)
    dlg2.show()
    pump(100)
    r90 = dlg2.preview._page_rect
    check("旋转 90°：预览页按横向排进竖纸", near(r90[2], 538.58, 0.6) and near(r90[3], 380.8, 0.6),
          str(r90))
    pm90 = dlg2.preview._pm
    check("旋转 90°：预览位图宽高互换", pm90 is not None and pm90.width() > pm90.height(),
          f"{pm90.width()}x{pm90.height()}" if pm90 is not None else "None")
    refs[0].rotate = 0
    dlg2.close()

    # 7) 无打印机时禁用打印
    saved_printers = list(dlg._printers)
    dlg._printers = []
    dlg._update_footer(len(dlg._print_refs))
    check("没有打印机：打印按钮禁用并给出提示", not dlg.btn_print.isEnabled() and bool(dlg.btn_print.toolTip()))
    dlg._printers = saved_printers
    dlg._update_footer(len(dlg._print_refs))

    # 8) 点「打印」→ 注入 PDF 打印机，核对输出
    #    范围 1,3；A4 纵向；页边距 15mm；适合纸张；份数 2
    dlg.radio_range.setChecked(True)
    dlg.edit_range.setText("1,3")
    pump(40)
    dlg.cmb_paper.setCurrentIndex(dlg.cmb_paper.findData("A4"))
    dlg.cmb_orientation.setCurrentIndex(dlg.cmb_orientation.findData("portrait"))
    dlg.spin_margin.setValue(15.0)
    dlg.cmb_scale.setCurrentIndex(dlg.cmb_scale.findData("fit"))
    dlg.spin_copies.setValue(2)
    pump(60)
    if not dlg._printers:
        dlg._printers = ["测试打印机"]   # 无打印机的机器上也能走通注入打印
    out1 = os.path.join(TMP, "out_dialog.pdf")
    dlg._printer_factory = pdf_printer_factory(out1)
    dlg.start_print()
    pump(40)
    check("点打印：对话框以 Accepted 关闭", dlg.result() == QDialog.Accepted and dlg.total_printed == 2,
          f"result={dlg.result()} total={dlg.total_printed}")
    doc = fitz.open(out1)
    check("输出 PDF 页数 = 范围页数", doc.page_count == 2, f"{doc.page_count}")
    size0 = (round(doc[0].rect.width), round(doc[0].rect.height))
    check("输出纸张 A4 纵向", size0 == (595, 842), str(size0))
    doc.close()
    rgb0 = center_rgb(out1, 0)
    rgb1 = center_rgb(out1, 1)
    check("第 1 页来自原第 1 页（红）", rgb0[0] > 200 and rgb0[1] < 60, str(rgb0))
    check("第 2 页来自原第 3 页（绿）", rgb1[1] > 200 and rgb1[0] < 60, str(rgb1))
    # 红页整页铺色，按 15mm 边距适配后的实际占用范围
    ax, ay, aw, ah = fit_rect(595.28, 841.89, 595.28 - 30 * MM_TO_PT,
                              841.89 - 30 * MM_TO_PT, "fit")
    ex0 = 15 * MM_TO_PT + ax
    ey0 = 15 * MM_TO_PT + ay
    bbox = ink_bbox(out1, 0)
    check("打印页边距 15mm：四边留白且内容居中适配",
          near(bbox[0], ex0, 2.5) and near(bbox[1], ey0, 2.5)
          and near(bbox[2], ex0 + aw, 2.5) and near(bbox[3], ey0 + ah, 2.5),
          f"bbox={bbox[:4]} 期望≈({ex0:.1f},{ey0:.1f},{ex0 + aw:.1f},{ey0 + ah:.1f})")

    # 设置已持久化
    check("打印后设置写回内存", settings.get("print_paper") == "A4"
          and settings.get("print_orientation") == "portrait"
          and float(settings.get("print_margin_mm")) == 15.0
          and settings.get("print_scale") == "fit" and int(settings.get("print_copies")) == 2)
    raw = json.load(open(settings_path, "r", encoding="utf-8"))
    check("打印后设置落盘 config/settings.json", raw.get("print_paper") == "A4"
          and raw.get("print_orientation") == "portrait" and raw.get("print_margin_mm") == 15.0
          and raw.get("print_scale") == "fit" and raw.get("print_copies") == 2)

    # 再次打开：回填上次设置
    dlg3 = PrintPreviewDialog(win.model, refs, [], Settings(settings_path), win)
    dlg3.show()
    pump(80)
    s3 = dlg3.current_setup()
    check("再次打开沿用上次打印设置", s3 == PrintSetup("A4", "portrait", 15.0, "fit", 2), str(s3))
    check("再次打开：无选中时回到全部页", dlg3.radio_all.isChecked() and len(dlg3._print_refs) == 3)
    dlg3.close()

    # 9) 输出几何：实际大小 / 横向纸张 / 旋转页（直接用 print_refs + PDF 打印机）
    def run_pdf(refs_use, setup: PrintSetup, name: str) -> str:
        out = os.path.join(TMP, name)
        printer = QPrinter(QPrinter.HighResolution)
        printer.setOutputFormat(QPrinter.PdfFormat)
        printer.setOutputFileName(out)
        total, failures = print_refs(printer, win.model, refs_use, setup)
        check(f"输出 {name}：无失败", total == len(refs_use) and failures == 0,
              f"total={total} fail={failures}")
        return out

    # 9a 实际大小：A5 蓝页 1:1 打在 A4 竖纸中间
    out_actual = run_pdf([refs[1]], PrintSetup("A4", "portrait", 10.0, "actual", 1), "actual.pdf")
    bbox = ink_bbox(out_actual, 0)
    ax, ay, aw, ah = fit_rect(419.53, 595.28, 595.28 - 20 * MM_TO_PT, 841.89 - 20 * MM_TO_PT, "actual")
    ex0, ey0 = 10 * MM_TO_PT + ax, 10 * MM_TO_PT + ay
    check("实际大小：A5 页 1:1 居中输出", near(bbox[0], ex0, 2.5) and near(bbox[1], ey0, 2.5)
          and near(bbox[2], ex0 + aw, 2.5) and near(bbox[3], ey0 + ah, 2.5),
          f"bbox={bbox[:4]} 期望≈({ex0:.1f},{ey0:.1f},{ex0 + aw:.1f},{ey0 + ah:.1f})")
    rgb = center_rgb(out_actual, 0)
    check("实际大小：中心是原页颜色（蓝）", rgb[2] > 200 and rgb[0] < 60, str(rgb))

    # 9b 横向纸张：A4 竖页排进 A4 横向纸，等比按高适配
    out_land = run_pdf([refs[0]], PrintSetup("A4", "landscape", 10.0, "fit", 1), "landscape.pdf")
    doc = fitz.open(out_land)
    check("横向纸张：输出页面 842×595", (round(doc[0].rect.width), round(doc[0].rect.height)) == (842, 595),
          f"{doc[0].rect.width:.0f}x{doc[0].rect.height:.0f}")
    doc.close()
    bbox = ink_bbox(out_land, 0)
    ax, ay, aw, ah = fit_rect(595.28, 841.89, 841.89 - 20 * MM_TO_PT, 595.28 - 20 * MM_TO_PT, "fit")
    ex0, ey0 = 10 * MM_TO_PT + ax, 10 * MM_TO_PT + ay
    check("横向纸张：竖页居中适配不裁切", near(bbox[0], ex0, 2.5) and near(bbox[1], ey0, 2.5)
          and near(bbox[2], ex0 + aw, 2.5) and near(bbox[3], ey0 + ah, 2.5),
          f"bbox={bbox[:4]} 期望≈({ex0:.1f},{ey0:.1f},{ex0 + aw:.1f},{ey0 + ah:.1f})")

    # 9c 旋转 90° 页打印，与预览一致
    refs[0].rotate = 90
    out_rot = run_pdf([refs[0]], PrintSetup("A4", "portrait", 10.0, "fit", 1), "rotated.pdf")
    bbox = ink_bbox(out_rot, 0)
    ax, ay, aw, ah = fit_rect(841.89, 595.28, 595.28 - 20 * MM_TO_PT, 841.89 - 20 * MM_TO_PT, "fit")
    ex0, ey0 = 10 * MM_TO_PT + ax, 10 * MM_TO_PT + ay
    check("旋转 90° 页：按横向页面尺寸居中输出", near(bbox[0], ex0, 2.5) and near(bbox[1], ey0, 2.5)
          and near(bbox[2], ex0 + aw, 2.5) and near(bbox[3], ey0 + ah, 2.5),
          f"bbox={bbox[:4]} 期望≈({ex0:.1f},{ey0:.1f},{ex0 + aw:.1f},{ey0 + ah:.1f})")
    refs[0].rotate = 0

    # 10) 主窗口 Ctrl+P 入口：先走打印预览，再按结果 flash
    class StubDialog:
        result_ok = True
        total_printed = 2
        instances: list = []

        def __init__(self, model, all_refs, selected_refs, settings_arg, parent=None):
            self.model = model
            self.all_refs = list(all_refs)
            self.selected_refs = list(selected_refs)
            self.settings_arg = settings_arg
            StubDialog.instances.append(self)

        def exec(self):
            return QDialog.Accepted if StubDialog.result_ok else QDialog.Rejected

    original = mainwindow_mod.PrintPreviewDialog
    mainwindow_mod.PrintPreviewDialog = StubDialog
    try:
        win.canvas.select([refs[1].uid])
        pump(40)
        win._flash("等待打印")
        win.print_pages()
        inst = StubDialog.instances[-1]
        check("Ctrl+P 入口：打开打印预览（全部页 + 当前选中页）",
              len(inst.all_refs) == 3 and [r.uid for r in inst.selected_refs] == [refs[1].uid]
              and inst.settings_arg is settings)
        check("打印接受后：状态栏提示已发送页数", win.lbl_hint.text() == "已发送到打印机：2 页",
              win.lbl_hint.text())
        StubDialog.result_ok = False
        win._flash("原状态")
        win.print_pages()
        check("取消预览：不改状态栏提示", win.lbl_hint.text() == "原状态", win.lbl_hint.text())
        StubDialog.result_ok = True
    finally:
        mainwindow_mod.PrintPreviewDialog = original

    # 11) 动作文案 / 工具提示
    check("工具栏打印动作仍是「打印」+ Ctrl+P",
          win.act_print.text() == "打印" and win.act_print.shortcut().toString() == "Ctrl+P")
    check("打印工具提示提到预览", "预览" in win.act_print.toolTip(), win.act_print.toolTip())

    win.close()
    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())