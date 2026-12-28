"""V6.6 另存为 JPG 自检：核心栅格化、DPI/质量、旋转方向、目录与命名规则、对话框、主窗口接入。

运行：.venv\\Scripts\\python.exe tests\\verify_v6_6_jpg_export.py
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PIL import Image  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from pdfmodify import mainwindow as mw_module  # noqa: E402
from pdfmodify import pdfcore  # noqa: E402
from pdfmodify.dialogs import JpegExportDialog  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.paths import native_path  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_jpg_")
PASS: list[str] = []
FAIL: list[str] = []
WARNINGS: list[tuple] = []

fitz.TOOLS.mupdf_display_errors(False)
os.makedirs(os.path.join(TMP, "desk"), exist_ok=True)


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 150) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def color_close(pixel, target, tol: int = 55) -> bool:
    return all(abs(int(a) - int(b)) <= tol for a, b in zip(pixel[:3], target))


def patch_message_boxes() -> None:
    WARNINGS.clear()

    def _warn(*args, **kwargs):
        WARNINGS.append(args)
        return QMessageBox.Ok

    QMessageBox.warning = staticmethod(_warn)          # type: ignore[assignment]
    QMessageBox.information = staticmethod(_warn)      # type: ignore[assignment]


def make_source_pdf(path: str) -> None:
    """3 页测试 PDF：第 1 页四角有红/蓝/绿纯色块（验旋转方向），第 2 页横向，第 3 页彩色条。"""
    doc = fitz.open()
    page = doc.new_page(width=595.28, height=841.89)   # A4
    page.draw_rect(fitz.Rect(0, 0, 180, 180), color=None, fill=(1, 0, 0))            # 左上 红
    page.draw_rect(fitz.Rect(415.28, 0, 595.28, 180), color=None, fill=(0, 0, 1))   # 右上 蓝
    page.draw_rect(fitz.Rect(0, 661.89, 180, 841.89), color=None, fill=(0, 1, 0))   # 左下 绿
    page.insert_text((40, 330), "PDFModify JPG export test", fontsize=24, color=(0, 0, 0))
    page.insert_text((40, 380), "另存为 JPG 自检页面", fontsize=20, color=(0.1, 0.1, 0.1))

    p2 = doc.new_page(width=841.89, height=595.28)     # 横向 A4
    p2.insert_text((60, 160), "Page 2 landscape", fontsize=30, color=(0, 0, 0))

    p3 = doc.new_page(width=595.28, height=841.89)
    for i in range(12):
        p3.draw_rect(fitz.Rect(50, 50 + i * 55, 450, 50 + i * 55 + 35),
                     color=None, fill=(0.2 + 0.05 * i, 0.3, 0.8 - 0.05 * i))
    doc.save(path)
    doc.close()


# --------------------------------------------------------------------------- #
# 一、核心：pdfcore.export_page_jpeg
# --------------------------------------------------------------------------- #
def test_core() -> None:
    print("\n== 核心导出 ==")
    src = os.path.join(TMP, "caseA.pdf")
    make_source_pdf(src)
    doc = fitz.open(src)

    # 像素尺寸：A4 595.28×841.89pt @300dpi → 2481×3508（MuPDF 向上取整）
    out = os.path.join(TMP, "p1_300_q90.jpg")
    size = pdfcore.export_page_jpeg(doc, 0, out, dpi=300, quality=90)
    check("300 DPI 输出 2481×3508", size == (2481, 3508), str(size))
    with Image.open(out) as im:
        check("输出为 RGB JPEG", im.format == "JPEG" and im.mode == "RGB", im.mode)
        meta_dpi = tuple(round(float(v)) for v in im.info.get("dpi", (0, 0)))
        check("JPEG 头写入 300 DPI", meta_dpi == (300, 300), str(im.info.get("dpi")))
        check("jpeg_page_size 与实际尺寸一致", pdfcore.jpeg_page_size(doc, 0, 300) == im.size,
              f"{im.size} vs {pdfcore.jpeg_page_size(doc, 0, 300)}")
    b300 = os.path.getsize(out)
    check("300 DPI 文本页体积正常（<600KB）", b300 < 600 * 1024, f"{b300 / 1024:.0f}KB")

    # DPI 翻倍 → 宽高各翻倍、体积明显变大
    out150 = os.path.join(TMP, "p1_150_q90.jpg")
    out600 = os.path.join(TMP, "p1_600_q90.jpg")
    s150 = pdfcore.export_page_jpeg(doc, 0, out150, dpi=150, quality=90)
    s600 = pdfcore.export_page_jpeg(doc, 0, out600, dpi=600, quality=90)
    check("150 DPI 像素尺寸=1241×1754", s150 == (1241, 1754), str(s150))
    check("600 DPI 像素尺寸=4961×7016", s600 == (4961, 7016), str(s600))
    b150, b600 = os.path.getsize(out150), os.path.getsize(out600)
    check("DPI 越高文件越大", b150 < b300 < b600, f"{b150//1024}KB < {b300//1024}KB < {b600//1024}KB")

    # 质量档：75 < 90 <= 100（第 3 页彩色条 + 文字，差别更明显）
    q_sizes = {}
    for q in (75, 90, 100):
        path = os.path.join(TMP, f"p3_300_q{q}.jpg")
        pdfcore.export_page_jpeg(doc, 2, path, dpi=300, quality=q)
        q_sizes[q] = os.path.getsize(path)
    check("质量 75 < 90 < 100 体积递增",
          q_sizes[75] < q_sizes[90] < q_sizes[100],
          f"{q_sizes[75]//1024}KB / {q_sizes[90]//1024}KB / {q_sizes[100]//1024}KB")

    # 旋转方向（顺时针 90°）：原左上红 → 右上，原左下绿 → 左上
    def corners(rot: int) -> tuple[tuple[int, int], tuple]:
        path = os.path.join(TMP, f"rot{rot}.jpg")
        dims = pdfcore.export_page_jpeg(doc, 0, path, dpi=72, quality=100, rotate=rot)
        with Image.open(path) as im:
            w, h = im.size
            tl = im.getpixel((int(w * 0.10), int(h * 0.10)))
            tr = im.getpixel((int(w * 0.90), int(h * 0.10)))
            bl = im.getpixel((int(w * 0.10), int(h * 0.90)))
            br = im.getpixel((int(w * 0.90), int(h * 0.90)))
        return dims, (tl, tr, bl, br)

    RED, BLUE, GREEN, WHITE = (255, 0, 0), (0, 0, 255), (0, 255, 0), (255, 255, 255)
    dims0, c0 = corners(0)
    check("旋转 0° 尺寸不变", dims0 == (596, 842), str(dims0))
    check("旋转 0° 方位：左上红 / 右上蓝 / 左下绿",
          color_close(c0[0], RED) and color_close(c0[1], BLUE) and color_close(c0[2], GREEN),
          str(c0))
    dims90, c90 = corners(90)
    check("旋转 90° 宽高互换", dims90 == (842, 596), str(dims90))
    check("旋转 90° 顺时针：原左上红→右上，原左下绿→左上",
          color_close(c90[0], GREEN) and color_close(c90[1], RED), f"TL={c90[0]} TR={c90[1]}")
    dims180, c180 = corners(180)
    check("旋转 180°：右上绿 / 右下红",
          dims180 == (596, 842) and color_close(c180[1], GREEN) and color_close(c180[3], RED),
          f"{dims180} TR={c180[1]} BR={c180[3]}")
    dims270, c270 = corners(270)
    check("旋转 270°：宽高互换，左上蓝 / 左下红",
          dims270 == (842, 596) and color_close(c270[0], BLUE) and color_close(c270[2], RED),
          f"{dims270} TL={c270[0]} BL={c270[2]}")

    # 白底、不透明（alpha=False → 空白处为纯白）
    with Image.open(os.path.join(TMP, "rot0.jpg")) as im:
        center_right = im.getpixel((int(im.size[0] * 0.9), int(im.size[1] * 0.5)))
    check("空白处为白色不透明背景", color_close(center_right, WHITE, tol=12), str(center_right))

    # jpeg_page_size 与旋转
    check("jpeg_page_size 含旋转（90° 宽高互换）",
          pdfcore.jpeg_page_size(doc, 0, 72, rotate=90) == (842, 596),
          str(pdfcore.jpeg_page_size(doc, 0, 72, rotate=90)))

    # 超大像素保护：5000×5000pt @1200dpi ≈ 69 亿像素 → 直接报错提示降 DPI
    big = fitz.open()
    big.new_page(width=5000, height=5000)
    big_path = os.path.join(TMP, "should_not_exist.jpg")
    err = ""
    try:
        pdfcore.export_page_jpeg(big, 0, big_path, dpi=1200)
    except pdfcore.PdfError as exc:
        err = str(exc)
    check("超大像素页提示降低 DPI", "降低 DPI" in err, err)
    check("超大像素页不留下文件", not os.path.exists(big_path))
    big.close()

    # 页号越界
    err = ""
    try:
        pdfcore.export_page_jpeg(doc, 99, os.path.join(TMP, "oob.jpg"), dpi=72)
    except pdfcore.PdfError as exc:
        err = str(exc)
    check("页号越界抛 PdfError", "越界" in err, err)

    doc.close()


# --------------------------------------------------------------------------- #
# 二、对话框：JpegExportDialog
# --------------------------------------------------------------------------- #
def test_dialog(app: QApplication) -> None:
    print("\n== 导出对话框 ==")
    desk = os.path.join(TMP, "desk")
    d = JpegExportDialog("合同", [2, 5], 12, (595.28, 841.89), desk,
                         dpi=200, quality=75)
    check("默认目录是传入的桌面目录", d.dir_edit.text() == native_path(desk), d.dir_edit.text())
    from PySide6.QtWidgets import QLabel
    d_texts = [lbl.text() for lbl in d.findChildren(QLabel)]
    check("标题显示导出页数", "另存为 JPG（2 页）" in d_texts, d.windowTitle())
    check("DPI 下拉含 72/96/150/300/600/1200",
          [d.dpi_combo.itemText(i) for i in range(d.dpi_combo.count())]
          == ["72", "96", "150", "300", "600", "1200"])
    check("记住的 DPI 回填（200）", d.dpi_combo.currentText() == "200", d.dpi_combo.currentText())
    check("质量下拉 100/90/75 并回填 75",
          [d.quality_combo.itemText(i) for i in range(d.quality_combo.count())]
          == ["100 最高", "90 标准", "75 小体积"] and d.quality() == 75,
          f"q={d.quality()}")

    # 选中页少于总页数 → 有「只导出选中页」提示
    check("有选中页时提示只导出选中页",
          any("只导出选中页" in t for t in d_texts), "")
    d_all = JpegExportDialog("合同", [1, 2, 3], 3, (595.28, 841.89), desk)
    d_all_texts = [lbl.text() for lbl in d_all.findChildren(QLabel)]
    check("导出全部页时不显示选中页提示",
          not any("只导出选中页" in t for t in d_all_texts), "")

    # 动态尺寸
    d.dpi_combo.setEditText("300")
    check("300 DPI 预览像素 2481 × 3508", "2481 × 3508" in d.size_label.text(), d.size_label.text())
    check("300 DPI 不弹过高的警告",
          d.warn_label.isHidden() and not d.warn_label.text(), d.warn_label.text())
    d.dpi_combo.setEditText("600")
    check("600 DPI 仍不弹警告",
          d.warn_label.isHidden() and not d.warn_label.text(), d.warn_label.text())
    d.dpi_combo.setEditText("1200")
    check("1200 DPI 弹「非常大」警告",
          (not d.warn_label.isHidden()) and "非常大" in d.warn_label.text(),
          d.warn_label.text())
    d.dpi_combo.setEditText("96")
    check("96 DPI 像素 794 × 1123", "794 × 1123" in d.size_label.text(), d.size_label.text())
    d.dpi_combo.setEditText("abc")
    check("DPI 非数字提示输入范围", "整数 DPI" in d.size_label.text(), d.size_label.text())
    d.dpi_combo.setEditText("200")

    # 目录预览 + 文件名预览
    target = d.target_dir()
    folder = os.path.basename(target)
    check("子目录名 <原文件名>_导出_YYYYMMDDHHmmss",
          re.fullmatch(r"合同_导出_\d{14}", folder) is not None, folder)
    check("子目录在所选目录下", os.path.dirname(target) == native_path(desk),
          os.path.dirname(target))
    check("文件名预览 合同_002.jpg（补零 3 位）并显示总数",
          "合同_002.jpg 等 2 张" in d.target_label.text() and "补零 3 位" in d.target_label.text(),
          d.target_label.text().replace("\n", " / "))

    # 同名目录 → 自动加 _2
    os.makedirs(target)
    d2 = JpegExportDialog("合同", [2, 5], 12, (595.28, 841.89), desk, dpi=300, quality=90)
    d2.stamp = d.stamp
    dup = os.path.basename(d2.target_dir())
    check("同名目录自动加 _2", dup == folder + "_2", dup)
    os.makedirs(d2.target_dir())
    check("再撞名自动加 _3", os.path.basename(d2.target_dir()) == folder + "_3",
          os.path.basename(d2.target_dir()))
    shutil.rmtree(target)
    shutil.rmtree(os.path.join(desk, folder + "_2"))

    # 4 位补零：总页数 ≥ 1000
    d3 = JpegExportDialog("长文档", [1], 1200, (595.28, 841.89), desk)
    check("总页数 1200 → 页码补零 4 位", d3._first_jpeg_name() == "长文档_0001.jpg",
          d3._first_jpeg_name())
    check("默认 DPI 300 / 质量 90", d3.dpi() == 300 and d3.quality() == 90,
          f"{d3.dpi()} / {d3.quality()}")

    # 校验：目录不存在 / DPI 越界 → 不关闭
    patch_message_boxes()
    bad = JpegExportDialog("合同", [1], 3, (595.28, 841.89), desk)
    bad.dir_edit.setText(os.path.join(TMP, "不存在的目录"))
    bad.accept()
    check("目录不存在拒绝导出", bad.result() != QDialog.Accepted and len(WARNINGS) == 1,
          str(WARNINGS[-1][:2]) if WARNINGS else "")
    bad.dir_edit.setText(desk)
    bad.dpi_combo.setEditText("5000")
    bad.accept()
    check("DPI 超出范围拒绝导出", bad.result() != QDialog.Accepted and len(WARNINGS) == 2,
          str(WARNINGS[-1][:2]) if WARNINGS else "")
    bad.dpi_combo.setEditText("150")
    bad.accept()
    check("合法参数可确认（150 DPI）", bad.result() == QDialog.Accepted and bad.dpi() == 150,
          f"result={bad.result()} dpi={bad.dpi()}")


# --------------------------------------------------------------------------- #
# 三、主窗口：菜单、全量/选中导出、目录与命名、设置记忆
# --------------------------------------------------------------------------- #
class AutoJpegDialog(JpegExportDialog):
    """自动填好选项并点确定的替身：检查默认值后模拟用户操作。"""

    options: dict = {}
    seen: list = []

    def exec(self) -> int:  # noqa: D102
        AutoJpegDialog.seen.append({
            "stem": self._stem, "numbers": list(self._numbers),
            "dpi": self.dpi(), "quality": self.quality(), "base": self.base_dir(),
        })
        opts = AutoJpegDialog.options
        if opts.get("reject"):
            return QDialog.Rejected
        if opts.get("dir"):
            self.dir_edit.setText(opts["dir"])
        if opts.get("dpi") is not None:
            self.dpi_combo.setEditText(str(opts["dpi"]))
        if opts.get("quality") is not None:
            idx = self.quality_combo.findData(int(opts["quality"]))
            if idx >= 0:
                self.quality_combo.setCurrentIndex(idx)
        if opts.get("stamp"):
            self.stamp = str(opts["stamp"])
        self._refresh_summary()
        self.accept()
        return self.result()


def find_export_dirs(desk: str, stem: str) -> list[str]:
    prefix = f"{stem}_导出_"
    return sorted(n for n in os.listdir(desk) if n.startswith(prefix))


def test_window(app: QApplication) -> None:
    print("\n== 主窗口接入 ==")
    desk = os.path.join(TMP, "desk")
    # 默认起始目录：真实环境应指向系统桌面（只在测试里把它改到临时目录，避免往用户桌面写文件）
    from PySide6.QtCore import QStandardPaths
    real_desktop = MainWindow._desktop_dir()
    sys_desktop = native_path(QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.DesktopLocation))
    check("默认起始目录=系统桌面", real_desktop == sys_desktop and os.path.isdir(real_desktop),
          real_desktop)
    MainWindow._desktop_dir = staticmethod(lambda: native_path(desk))  # type: ignore[assignment]
    settings_path = os.path.join(TMP, "settings.json")
    win = MainWindow(Settings(settings_path))
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump(200)

    # 菜单：另存... 在保存和打印之间；不进工具栏
    from PySide6.QtWidgets import QMenu
    file_menu = next(m for m in win.menuBar().findChildren(QMenu) if m.title() == "文件")
    texts = [a.text() for a in file_menu.actions() if not a.isSeparator()]
    check("文件菜单位置：打开 / 保存/导出 / 另存... / 打印",
          texts[:4] == ["打开", "保存/导出", "另存...", "打印"], str(texts[:5]))
    tip = win.act_export_jpg.toolTip()
    check("另存菜单项带说明提示", "JPG" in tip and "选中页" in tip, tip)
    check("工具栏没有另存按钮", win.act_export_jpg not in win.toolbar.actions())
    check("没有打开文档时另存置灰", not win.act_export_jpg.isEnabled())

    src = os.path.join(TMP, "caseA.pdf")
    win.open_files([src], -1)
    pump(300)
    check("打开文档后另存可用", win.act_export_jpg.isEnabled())
    check("打开后默认选中第 1 页", len(win.canvas.selected_refs()) == 1
          and win.canvas.selected_refs()[0] is win.model.pages[0])

    patch_message_boxes()
    mw_module.JpegExportDialog = AutoJpegDialog   # type: ignore[assignment]

    # ---- 未选中 → 导出全部 3 页 ----
    win.canvas.clear_selection()
    AutoJpegDialog.options = {"dir": desk, "dpi": 150, "quality": 100}
    AutoJpegDialog.seen.clear()
    win.export_jpg_as()
    pump(100)
    check("对话框默认目录=桌面、默认 DPI/质量=300/90",
          AutoJpegDialog.seen and AutoJpegDialog.seen[-1]["base"] == native_path(desk)
          and AutoJpegDialog.seen[-1]["dpi"] == 300 and AutoJpegDialog.seen[-1]["quality"] == 90,
          str(AutoJpegDialog.seen[-1]) if AutoJpegDialog.seen else "未调用")
    dirs = find_export_dirs(desk, "caseA")
    check("创建了 caseA_导出_YYYYMMDDHHmmss 目录", len(dirs) == 1
          and re.fullmatch(r"caseA_导出_\d{14}", dirs[0]) is not None, str(dirs))
    out_dir = os.path.join(desk, dirs[0])
    files = sorted(os.listdir(out_dir))
    check("全部页导出 caseA_001.jpg ~ caseA_003.jpg",
          files == ["caseA_001.jpg", "caseA_002.jpg", "caseA_003.jpg"], str(files))
    expected_sizes = [(1241, 1754), (1754, 1241), (1241, 1754)]
    actual_sizes = []
    for name in files:
        with Image.open(os.path.join(out_dir, name)) as im:
            actual_sizes.append(im.size)
    check("各页 150 DPI 像素尺寸正确（第 2 页横向）", actual_sizes == expected_sizes,
          str(actual_sizes))
    check("状态栏提示导出页数与目录",
          "已导出 3 页 JPG" in win.lbl_hint.text() and dirs[0] in win.lbl_hint.text(),
          win.lbl_hint.text())
    saved = json.loads(open(settings_path, "r", encoding="utf-8").read())
    check("settings.json 记住 DPI=150 质量=100",
          saved.get("jpg_export_dpi") == 150 and saved.get("jpg_export_quality") == 100,
          f"{saved.get('jpg_export_dpi')} / {saved.get('jpg_export_quality')}")
    check("导出全程没有报错弹窗", not WARNINGS, str(WARNINGS[:1]))

    # ---- 取消对话框 → 不建目录、不改设置 ----
    before = sorted(os.listdir(desk))
    AutoJpegDialog.options = {"reject": True}
    win.export_jpg_as()
    pump(60)
    check("对话框取消不创建目录", sorted(os.listdir(desk)) == before)

    # ---- 新窗口沿用记住的 DPI / 质量 ----
    win2 = MainWindow(Settings(settings_path))
    win2._ask_on_close = False
    check("重开后记住 150 DPI / 质量 100",
          win2._jpg_dpi == 150 and win2._jpg_quality == 100,
          f"{win2._jpg_dpi} / {win2._jpg_quality}")
    win2.close()

    # ---- 选中部分页 → 只导出选中页，保留原页码 ----
    target_uid = win.model.pages[1].uid       # 第 2 页
    win.canvas.select([target_uid])
    AutoJpegDialog.options = {"dir": desk, "dpi": 96, "quality": 90}
    AutoJpegDialog.seen.clear()
    win.export_jpg_as()
    pump(100)
    dirs = find_export_dirs(desk, "caseA")
    newest = os.path.join(desk, dirs[-1])
    files = sorted(os.listdir(newest))
    check("只选中第 2 页 → 只导出 caseA_002.jpg", files == ["caseA_002.jpg"], str(files))
    with Image.open(os.path.join(newest, "caseA_002.jpg")) as im:
        check("第 2 页 96 DPI 尺寸 1123×794", im.size == (1123, 794), str(im.size))
        check("96 DPI 写入 JPEG 头",
              tuple(round(float(v)) for v in im.info.get("dpi", (0, 0))) == (96, 96),
              str(im.info.get("dpi")))
    check("对话框传入的是第 2 页页码", AutoJpegDialog.seen[-1]["numbers"] == [2],
          str(AutoJpegDialog.seen[-1]["numbers"]))
    saved = json.loads(open(settings_path, "r", encoding="utf-8").read())
    check("再次导出更新记忆为 96 DPI / 90",
          saved.get("jpg_export_dpi") == 96 and saved.get("jpg_export_quality") == 90,
          f"{saved.get('jpg_export_dpi')} / {saved.get('jpg_export_quality')}")
    win.canvas.clear_selection()

    # ---- 旋转页：导出方向跟随画布旋转 ----
    first = win.model.pages[0]
    win.canvas.select([first.uid])
    win.rotate(90)
    pump(80)
    check("页面旋转 90° 生效", first.rotate == 90, str(first.rotate))
    AutoJpegDialog.options = {"dir": desk, "dpi": 72, "quality": 100}
    win.export_jpg_as()
    pump(100)
    dirs = find_export_dirs(desk, "caseA")
    newest = os.path.join(desk, dirs[-1])
    files = sorted(os.listdir(newest))
    with Image.open(os.path.join(newest, files[0])) as im:
        check("旋转 90° 页导出宽高互换（842×596）", im.size == (842, 596), str(im.size))
        w, h = im.size
        tl = im.getpixel((int(w * 0.10), int(h * 0.10)))
        tr = im.getpixel((int(w * 0.90), int(h * 0.10)))
        check("旋转 90° 页方位顺时针（左上绿 / 右上红）",
              color_close(tl, (0, 255, 0)) and color_close(tr, (255, 0, 0)),
              f"TL={tl} TR={tr}")
    win.undo()
    win.canvas.clear_selection()

    # ---- 同秒重名：目录自动加 _2 ----
    fixed_stamp = "20261228120000"
    AutoJpegDialog.options = {"dir": desk, "dpi": 72, "quality": 75, "stamp": fixed_stamp}
    win.export_jpg_as()
    pump(100)
    win.export_jpg_as()
    pump(100)
    names = sorted(n for n in os.listdir(desk) if n.startswith("caseA_导出_20261228120000"))
    check("同一时间戳连续导出 → 目录加 _2 不覆盖",
          names == ["caseA_导出_20261228120000", "caseA_导出_20261228120000_2"], str(names))
    with Image.open(os.path.join(desk, names[0], "caseA_001.jpg")) as im:
        check("质量 75 导出成功", im.format == "JPEG", im.mode)
    win._ask_on_close = False
    win.close()
    pump(60)

    # ---- 总页数 ≥ 1000：4 位补零（端到端）----
    big_path = os.path.join(TMP, "big1000.pdf")
    big = fitz.open()
    for _ in range(1000):
        big.new_page(width=72, height=72)
    big.save(big_path)
    big.close()
    desk2 = os.path.join(TMP, "desk2")
    os.makedirs(desk2, exist_ok=True)
    win3 = MainWindow(Settings(os.path.join(TMP, "settings3.json")))
    win3._ask_on_close = False
    win3.show()
    pump(120)
    win3.open_files([big_path], -1)     # 打开后自动选中第 1 页
    pump(200)
    AutoJpegDialog.options = {"dir": desk2, "dpi": 72, "quality": 90}
    win3.export_jpg_as()
    pump(100)
    dirs = find_export_dirs(desk2, "big1000")
    files = sorted(os.listdir(os.path.join(desk2, dirs[0]))) if dirs else []
    check("1000 页文档第 1 页导出为 big1000_0001.jpg（4 位补零）",
          files == ["big1000_0001.jpg"], str(files))
    win3.close()
    pump(60)


def main() -> int:
    app = QApplication(sys.argv)
    apply_palette(app, "dark")
    try:
        test_core()
        test_dialog(app)
        test_window(app)
    finally:
        pass
    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    if FAIL:
        print("失败项：")
        for name in FAIL:
            print("  -", name)
    try:
        shutil.rmtree(TMP, ignore_errors=True)
    except OSError:
        pass
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())