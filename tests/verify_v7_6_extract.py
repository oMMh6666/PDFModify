"""V7.6 提取功能增强自检：提取对话框（单页模式 / 整体模式）、位置自动设置、浏览与校验、主窗口端到端提取。

运行：.venv\\Scripts\\python.exe tests\\verify_v7_6_extract.py
"""
from __future__ import annotations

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
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMessageBox  # noqa: E402

from pdfmodify import dialogs as dialogs_module  # noqa: E402
from pdfmodify import mainwindow as mw_module  # noqa: E402
from pdfmodify.dialogs import ExtractDialog  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.paths import native_path  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_extract_")
PASS: list[str] = []
FAIL: list[str] = []
WARNINGS: list[tuple] = []
QUESTIONS: list[tuple] = []
ANSWER = {"question": QMessageBox.No}

fitz.TOOLS.mupdf_display_errors(False)
DESK = os.path.join(TMP, "desk")
os.makedirs(DESK, exist_ok=True)


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 150) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def patch_message_boxes() -> None:
    WARNINGS.clear()
    QUESTIONS.clear()

    def _warn(*args, **kwargs):
        WARNINGS.append(args)
        return QMessageBox.Ok

    def _question(*args, **kwargs):
        QUESTIONS.append(args)
        return ANSWER["question"]

    QMessageBox.warning = staticmethod(_warn)          # type: ignore[assignment]
    QMessageBox.information = staticmethod(_warn)      # type: ignore[assignment]
    QMessageBox.question = staticmethod(_question)     # type: ignore[assignment]


def label_texts(widget) -> list[str]:
    return [lbl.text() for lbl in widget.findChildren(QLabel)]


# --------------------------------------------------------------------------- #
# 一、对话框：默认值、模式切换、位置自动设置
# --------------------------------------------------------------------------- #
def test_dialog_defaults() -> None:
    print("\n== 对话框默认与模式切换 ==")
    d = ExtractDialog("合同", [2, 5], 12, DESK)
    check("标题显示页数", d.windowTitle() == "提取选中页" and "提取选中页（2 页）" in label_texts(d),
          d.windowTitle())
    check("默认选中单页模式、整体模式未选",
          d.radio_single.isChecked() and not d.radio_whole.isChecked() and d.mode() == "single")
    check("单页模式文案：单页模式（每页提取为单个文件）",
          d.radio_single.text() == "单页模式（每页提取为单个文件）", d.radio_single.text())
    check("整体模式文案：整体模式（选中页提取为一整个文件）",
          d.radio_whole.text() == "整体模式（选中页提取为一整个文件）", d.radio_whole.text())
    check("两个 radio 互斥（同一 QButtonGroup 独占）",
          d.mode_buttons.exclusive() and len(d.mode_buttons.buttons()) == 2
          and d.radio_single.autoExclusive())

    single_path = d.path_edit.text()
    check("单页默认位置=桌面\\合同-单页提取-YYYYMMddHHmmss",
          os.path.dirname(single_path) == native_path(DESK)
          and re.fullmatch(r"合同-单页提取-\d{14}", os.path.basename(single_path)) is not None,
          single_path)
    check("单页默认位置含打开时的时间戳",
          os.path.basename(single_path) == f"合同-单页提取-{d.stamp}")
    check("单页提示：每页一个独立 PDF、合同_002.pdf 等 2 个、补零 3 位",
          "独立 PDF" in d.info_label.text() and "合同_002.pdf 等 2 个" in d.info_label.text()
          and "补零 3 位" in d.info_label.text(), d.info_label.text())
    check("部分选中时提示只提取选中的页面",
          any("只提取选中的页面" in t for t in label_texts(d)), "")

    # 切到整体模式 → 自动设置桌面文件
    d.radio_whole.setChecked(True)
    whole_path = d.path_edit.text()
    check("切整体：自动=桌面\\合同-提取-YYYYMMddHHmmss.pdf",
          d.mode() == "whole" and os.path.dirname(whole_path) == native_path(DESK)
          and re.fullmatch(r"合同-提取-\d{14}\.pdf", os.path.basename(whole_path)) is not None,
          whole_path)
    check("整体提示：合并保存为 1 个 PDF 文件",
          "1 个 PDF 文件" in d.info_label.text(), d.info_label.text())
    check("整体默认文件名与单页用同一时间戳",
          os.path.basename(whole_path) == f"合同-提取-{d.stamp}.pdf")

    # 手动改位置后再切模式 → 仍自动恢复为新模式的桌面默认位置
    d.path_edit.setText(os.path.join(TMP, "手动改的位置"))
    check("手动改位置生效", d.path_edit.text() == native_path(os.path.join(TMP, "手动改的位置")))
    d.radio_single.setChecked(True)
    check("切回单页：自动恢复桌面单页默认位置",
          d.mode() == "single" and d.path_edit.text() == single_path, d.path_edit.text())
    d.path_edit.setText(os.path.join(TMP, "另一个位置"))
    d.radio_whole.setChecked(True)
    check("再切整体：自动恢复桌面整体默认位置",
          d.path_edit.text() == whole_path, d.path_edit.text())

    # 全部选中 → 不显示“只提取选中的页面”
    d_all = ExtractDialog("合同", [1, 2, 3], 3, DESK)
    check("全部选中时不显示部分选中提示",
          not any("只提取选中的页面" in t for t in label_texts(d_all)), "")
    d_one = ExtractDialog("合同", [1], 3, DESK)
    check("选中 1 页时提示给出单个文件名",
          "合同_001.pdf" in d_one.info_label.text(), d_one.info_label.text())

    # 4 位补零：总页数 ≥ 1000
    d4 = ExtractDialog("长文档", [1, 1000], 1200, DESK)
    check("总页数 1200 → 页码补零 4 位（长文档_0001.pdf）",
          d4.page_file_name(1) == "长文档_0001.pdf" and "长文档_0001.pdf 等 2 个" in d4.info_label.text()
          and "补零 4 位" in d4.info_label.text(),
          d4.info_label.text())

    # 整体模式：文件名缺 .pdf 自动补
    d.radio_whole.setChecked(True)
    d.path_edit.setText(os.path.join(TMP, "自定义名"))
    check("整体模式目标自动补 .pdf", d.target() == os.path.join(TMP, "自定义名.pdf"),
          d.target())
    d.path_edit.setText(os.path.join(TMP, "已带后缀.PDF"))
    check("已带 .PDF 不重复追加", d.target() == os.path.join(TMP, "已带后缀.PDF"), d.target())
    d.radio_single.setChecked(True)
    check("单页模式目标为目录、不追加 .pdf", d.target() == single_path, d.target())

    # 默认目录为空时退回用户主目录
    d_home = ExtractDialog("合同", [1], 2, "")
    check("桌面目录取不到时退回用户主目录",
          os.path.dirname(d_home.path_edit.text()) == native_path(os.path.expanduser("~")),
          d_home.path_edit.text())
    d.close()
    d_all.close()
    d_one.close()
    d4.close()
    d_home.close()


# --------------------------------------------------------------------------- #
# 二、浏览按钮（单页=现代文件夹选择器，整体=另存为对话框）与校验
# --------------------------------------------------------------------------- #
def test_dialog_browse_and_validate() -> None:
    print("\n== 浏览与校验 ==")
    patch_message_boxes()
    d = ExtractDialog("合同", [2, 5], 12, DESK)

    # ---- 单页模式浏览：现代文件夹选择器（pick_folder_modern），选上级目录后仍按规则新建子目录 ----
    seen = {}
    original_picker = dialogs_module.pick_folder_modern
    chosen_dir = os.path.join(TMP, "自选目录")
    os.makedirs(chosen_dir, exist_ok=True)

    def fake_picker(parent, title, start_dir=""):
        seen["title"] = title
        seen["start"] = start_dir
        return chosen_dir

    dialogs_module.pick_folder_modern = fake_picker  # type: ignore[assignment]
    try:
        d._browse()
        check("单页浏览用现代文件夹选择器 pick_folder_modern", bool(seen) and "选择" in seen["title"],
              seen.get("title", ""))
        expect = native_path(os.path.join(chosen_dir, f"合同-单页提取-{d.stamp}"))
        check("单页浏览后=所选目录\\合同-单页提取-YYYYMMddHHmmss", d.path_edit.text() == expect,
              d.path_edit.text())
        check("单页浏览起始目录=当前默认位置的上级（桌面）", seen["start"] == native_path(DESK),
              seen["start"])
        # 取消选择不改位置
        dialogs_module.pick_folder_modern = lambda parent, title, start_dir="": ""
        before = d.path_edit.text()
        d._browse()
        check("取消文件夹选择不改位置", d.path_edit.text() == before)

        # ---- 整体模式浏览：QFileDialog.getSaveFileName 返回正斜杠、未带 .pdf ----
        d.radio_whole.setChecked(True)
        seen_fd = {}
        original_fd = dialogs_module.QFileDialog

        class _FakeFD:
            @staticmethod
            def getSaveFileName(parent, title, start, filt):  # noqa: N802
                seen_fd.update(title=title, start=start, filt=filt)
                return os.path.join(chosen_dir, "我的提取").replace("\\", "/"), ""

        dialogs_module.QFileDialog = _FakeFD  # type: ignore[assignment]
        try:
            d._browse()
            check("整体浏览调用另存为对话框并带默认桌面文件",
                  "PDF" in seen_fd.get("filt", "") and seen_fd.get("start") == d.default_location("whole"),
                  str(seen_fd))
            check("整体浏览返回的正斜杠转原生分隔符并补 .pdf",
                  d.path_edit.text() == native_path(os.path.join(chosen_dir, "我的提取.pdf")),
                  d.path_edit.text())
        finally:
            dialogs_module.QFileDialog = original_fd  # type: ignore[assignment]
    finally:
        dialogs_module.pick_folder_modern = original_picker  # type: ignore[assignment]
    d.close()

    # ---- 校验 ----
    WARNINGS.clear()
    QUESTIONS.clear()
    bad = ExtractDialog("合同", [1], 3, DESK)
    bad.path_edit.setText("")
    bad.accept()
    check("空位置拒绝提取", bad.result() != QDialog.Accepted and len(WARNINGS) == 1, str(WARNINGS))

    bad.path_edit.setText(os.path.join(TMP, "不存在的上级", "合同-单页提取-1"))
    bad.accept()
    check("单页模式上级目录不存在拒绝", bad.result() != QDialog.Accepted and len(WARNINGS) == 2,
          str(WARNINGS[-1][:2]))

    occupied_file = os.path.join(DESK, "同名文件占位")
    with open(occupied_file, "w", encoding="utf-8") as f:
        f.write("x")
    bad.path_edit.setText(occupied_file)
    bad.accept()
    check("单页模式目标已有同名文件拒绝", bad.result() != QDialog.Accepted and len(WARNINGS) == 3,
          str(WARNINGS[-1][:2]))

    non_empty = os.path.join(DESK, "已有内容目录")
    os.makedirs(non_empty, exist_ok=True)
    with open(os.path.join(non_empty, "旧文件.txt"), "w", encoding="utf-8") as f:
        f.write("x")
    bad.path_edit.setText(non_empty)
    ANSWER["question"] = QMessageBox.No
    bad.accept()
    check("单页模式目录非空 → 询问，选否不关闭",
          bad.result() != QDialog.Accepted and len(QUESTIONS) == 1 and "覆盖" in QUESTIONS[-1][2],
          str(QUESTIONS[-1][1] if QUESTIONS else ""))
    ANSWER["question"] = QMessageBox.Yes
    bad.accept()
    check("单页模式目录非空 → 选是则接受", bad.result() == QDialog.Accepted and len(QUESTIONS) == 2)

    # 整体模式校验
    whole = ExtractDialog("合同", [1], 3, DESK)
    whole.radio_whole.setChecked(True)
    WARNINGS.clear()
    dir_named_pdf = os.path.join(DESK, "其实是个目录.pdf")
    os.makedirs(dir_named_pdf, exist_ok=True)
    whole.path_edit.setText(dir_named_pdf)
    whole.accept()
    check("整体模式位置是目录拒绝", whole.result() != QDialog.Accepted and len(WARNINGS) == 1,
          str(WARNINGS[-1][:2]) if WARNINGS else "无警告")
    whole.path_edit.setText(os.path.join(TMP, "不存在的上级", "a.pdf"))
    whole.accept()
    check("整体模式目标目录不存在拒绝", whole.result() != QDialog.Accepted and len(WARNINGS) == 2,
          str(WARNINGS[-1][:2]))
    existing_pdf = os.path.join(DESK, "已存在.pdf")
    with open(existing_pdf, "w", encoding="utf-8") as f:
        f.write("x")
    whole.path_edit.setText(existing_pdf)
    QUESTIONS.clear()
    ANSWER["question"] = QMessageBox.No
    whole.accept()
    check("整体模式文件已存在 → 询问，选否不关闭",
          whole.result() != QDialog.Accepted and len(QUESTIONS) == 1 and "是否覆盖" in QUESTIONS[-1][2])
    ANSWER["question"] = QMessageBox.Yes
    whole.accept()
    check("整体模式文件已存在 → 选是则接受", whole.result() == QDialog.Accepted)

    # 手输正斜杠：接受时统一成原生分隔符并补 .pdf
    whole2 = ExtractDialog("合同", [1], 3, DESK)
    whole2.radio_whole.setChecked(True)
    forward = os.path.join(DESK, "手输名").replace("\\", "/")
    whole2.path_edit.setText(forward)
    whole2.accept()
    check("手输正斜杠路径：接受后统一反斜杠并补 .pdf",
          whole2.result() == QDialog.Accepted and "/" not in whole2.path_edit.text()
          and whole2.target() == native_path(os.path.join(DESK, "手输名.pdf")),
          whole2.path_edit.text())
    # 单页模式全新目录：不弹询问直接接受
    fresh = ExtractDialog("合同", [1], 3, DESK)
    QUESTIONS.clear()
    fresh.accept()
    check("单页模式全新目录直接接受", fresh.result() == QDialog.Accepted and not QUESTIONS)
    for w in (bad, whole, whole2, fresh):
        w.close()


# --------------------------------------------------------------------------- #
# 三、主窗口端到端：单页 / 整体 / 取消 / 自选位置 / 旋转页
# --------------------------------------------------------------------------- #
class AutoExtractDialog(ExtractDialog):
    """自动选好选项并点「提取」的替身：先记录默认状态，再模拟用户操作。"""

    options: dict = {}
    seen: list = []

    def exec(self) -> int:  # noqa: D102
        AutoExtractDialog.seen.append({
            "stem": self._stem, "numbers": list(self._numbers), "total": self._total_pages,
            "desktop": self._desktop, "mode": self.mode(),
            "location": self.path_edit.text(),
        })
        opts = AutoExtractDialog.options
        if opts.get("reject"):
            return QDialog.Rejected
        if opts.get("mode") == "whole":
            self.radio_whole.setChecked(True)
        if opts.get("location"):
            self.path_edit.setText(opts["location"])
        self.accept()
        return self.result()


def make_source_pdf(path: str) -> None:
    """3 页测试 PDF：每页有唯一英文标记，第 3 页横向。"""
    doc = fitz.open()
    for n in range(1, 4):
        if n == 3:
            page = doc.new_page(width=841.89, height=595.28)
        else:
            page = doc.new_page(width=595.28, height=841.89)
        page.insert_text((72, 120), f"PAGE-{n}-TEXT", fontsize=28, color=(0, 0, 0))
    doc.save(path)
    doc.close()


def test_window(app: QApplication) -> None:
    print("\n== 主窗口接入 ==")
    from PySide6.QtCore import QStandardPaths
    real_desktop = MainWindow._desktop_dir()
    sys_desktop = native_path(QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.DesktopLocation))
    check("默认桌面目录=系统桌面", real_desktop == sys_desktop and os.path.isdir(real_desktop),
          real_desktop)
    MainWindow._desktop_dir = staticmethod(lambda: native_path(DESK))  # type: ignore[assignment]

    settings_path = os.path.join(TMP, "settings.json")
    win = MainWindow(Settings(settings_path))
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump(200)

    src = os.path.join(TMP, "合同.pdf")
    make_source_pdf(src)
    win.open_files([src], -1)
    pump(300)
    patch_message_boxes()
    mw_module.ExtractDialog = AutoExtractDialog  # type: ignore[assignment]

    # ---- 单页模式（默认）：选中第 1、3 页 ----
    win.canvas.select([win.model.pages[0].uid, win.model.pages[2].uid])
    AutoExtractDialog.options = {}
    AutoExtractDialog.seen.clear()
    win.extract_selected()
    pump(200)
    seen = AutoExtractDialog.seen[-1] if AutoExtractDialog.seen else {}
    check("主窗口传入 原文件名/页码[1,3]/总页数 3/桌面目录",
          seen.get("stem") == "合同" and seen.get("numbers") == [1, 3]
          and seen.get("total") == 3 and seen.get("desktop") == native_path(DESK), str(seen))
    check("对话框默认打开在单页模式、位置为桌面默认目录",
          seen.get("mode") == "single"
          and os.path.dirname(seen.get("location", "")) == native_path(DESK)
          and re.fullmatch(r"合同-单页提取-\d{14}", os.path.basename(seen.get("location", ""))) is not None,
          str(seen.get("location")))
    dirs = sorted(n for n in os.listdir(DESK) if n.startswith("合同-单页提取-"))
    check("桌面创建了 合同-单页提取-YYYYMMddHHmmss 目录",
          len(dirs) == 1 and re.fullmatch(r"合同-单页提取-\d{14}", dirs[0]) is not None, str(dirs))
    out_dir = os.path.join(DESK, dirs[0])
    files = sorted(os.listdir(out_dir))
    check("目录内每页一个 PDF：合同_001.pdf、合同_003.pdf",
          files == ["合同_001.pdf", "合同_003.pdf"], str(files))
    with fitz.open(os.path.join(out_dir, "合同_001.pdf")) as d1:
        check("合同_001.pdf 是第 1 页单页 PDF（1 页、内容对、A4）",
              d1.page_count == 1 and "PAGE-1-TEXT" in d1[0].get_text()
              and abs(d1[0].rect.width - 595.28) < 0.5 and abs(d1[0].rect.height - 841.89) < 0.5,
              f"{d1.page_count} / {d1[0].get_text().strip()!r}")
    with fitz.open(os.path.join(out_dir, "合同_003.pdf")) as d3:
        check("合同_003.pdf 是第 3 页单页 PDF（1 页、内容对、横向）",
              d3.page_count == 1 and "PAGE-3-TEXT" in d3[0].get_text()
              and abs(d3[0].rect.width - 841.89) < 0.5 and abs(d3[0].rect.height - 595.28) < 0.5,
              f"{d3.page_count} / {d3[0].get_text().strip()!r}")
    check("状态栏提示已分别提取 2 页与目录名",
          "已将 2 页分别提取为独立 PDF" in win.lbl_hint.text() and dirs[0] in win.lbl_hint.text(),
          win.lbl_hint.text())
    check("单页提取全程无报错弹窗", not WARNINGS, str(WARNINGS[:1]))
    saved_settings = Settings(settings_path)
    check("提取不写 last_dir（默认始终桌面）", not saved_settings.get("last_dir"),
          str(saved_settings.get("last_dir")))

    # ---- 取消对话框：不建目录 ----
    before = sorted(os.listdir(DESK))
    AutoExtractDialog.options = {"reject": True}
    win.extract_selected()
    pump(60)
    check("对话框取消不创建目录、不产生文件", sorted(os.listdir(DESK)) == before)

    # ---- 整体模式：只选第 2 页 ----
    win.canvas.select([win.model.pages[1].uid])
    AutoExtractDialog.options = {"mode": "whole"}
    AutoExtractDialog.seen.clear()
    win.extract_selected()
    pump(200)
    whole_files = sorted(n for n in os.listdir(DESK) if n.startswith("合同-提取-"))
    check("桌面生成 合同-提取-YYYYMMddHHmmss.pdf",
          len(whole_files) == 1
          and re.fullmatch(r"合同-提取-\d{14}\.pdf", whole_files[0]) is not None, str(whole_files))
    whole_path = os.path.join(DESK, whole_files[0])
    with fitz.open(whole_path) as dw:
        check("整体模式文件为 1 页且内容为第 2 页",
              dw.page_count == 1 and "PAGE-2-TEXT" in dw[0].get_text(),
              f"{dw.page_count} / {dw[0].get_text().strip()!r}")
    check("状态栏提示已提取 1 页与文件名",
          f"已提取 1 页 → {whole_files[0]}" in win.lbl_hint.text(), win.lbl_hint.text())
    check("整体模式无报错弹窗", not WARNINGS, str(WARNINGS[:1]))

    # ---- 整体模式：选中第 1、2 页合并为一个文件 ----
    win.canvas.select([win.model.pages[0].uid, win.model.pages[1].uid])
    AutoExtractDialog.options = {"mode": "whole"}
    win.extract_selected()
    pump(200)
    whole_files = sorted(n for n in os.listdir(DESK) if n.startswith("合同-提取-"))
    newest = os.path.join(DESK, whole_files[-1])
    with fitz.open(newest) as dm:
        texts = [dm[i].get_text().strip() for i in range(dm.page_count)]
        check("整体模式合并 2 页：按选中顺序、各页内容正确",
              dm.page_count == 2 and "PAGE-1-TEXT" in texts[0] and "PAGE-2-TEXT" in texts[1],
              str(texts))

    # ---- 单页模式 + 自选位置（目标目录不存在时由提取自动新建）----
    os.makedirs(os.path.join(TMP, "自选位置"), exist_ok=True)
    custom_dir = os.path.join(TMP, "自选位置", "单页输出")
    AutoExtractDialog.options = {"location": custom_dir}
    win.extract_selected()
    pump(200)
    custom_files = sorted(os.listdir(custom_dir)) if os.path.isdir(custom_dir) else []
    check("单页模式自选位置：目录不存在时自动新建并写入",
          custom_files == ["合同_001.pdf", "合同_002.pdf"], str(custom_files))

    # ---- 单页模式：旋转页跟随画布旋转 ----
    win.rotate(90)
    pump(80)
    rot_dir = os.path.join(TMP, "旋转输出")
    AutoExtractDialog.options = {"location": rot_dir}
    win.extract_selected()
    pump(200)
    with fitz.open(os.path.join(rot_dir, "合同_001.pdf")) as dr:
        check("旋转 90° 的页单页提取后方向保留（rotation=90）",
              dr.page_count == 1 and dr[0].rotation == 90 and "PAGE-1-TEXT" in dr[0].get_text(),
              f"rotation={dr[0].rotation}")
    win.undo()
    pump(80)

    # ---- 提取位置有同名 PDF 已存在（单页覆盖写入）----
    AutoExtractDialog.options = {"location": custom_dir}
    win.extract_selected()
    pump(200)
    check("重复提取到同一目录：同名文件覆盖、目录内仍只有 2 个文件",
          sorted(os.listdir(custom_dir)) == ["合同_001.pdf", "合同_002.pdf"],
          str(sorted(os.listdir(custom_dir))))

    win._ask_on_close = False
    win.close()
    pump(60)


def main() -> int:
    app = QApplication(sys.argv)
    apply_palette(app, "dark")
    try:
        test_dialog_defaults()
        test_dialog_browse_and_validate()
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
    raise SystemExit(main())