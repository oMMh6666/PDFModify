"""路径分隔符自检：保存/提取/另存为的路径一律用反斜杠 \\（Windows）。

QFileDialog 在 Windows 上返回正斜杠，程序在对话框出入口都换成原生分隔符，
这里逐条核对：默认值、手输值、对话框返回值、写进配置的 last_dir。

运行：.venv\\Scripts\\python.exe tests\\verify_paths_native.py
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify import mainwindow as mw  # noqa: E402
from pdfmodify.dialogs import SaveDialog  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.paths import native_path  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
TMP = tempfile.mkdtemp(prefix="pdfmodify_paths_")

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 80) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


class _FakeExtractDialog:
    """替身：绕过提取对话框，返回一个正斜杠路径的目标（整体模式）。"""

    MODE_SINGLE = "single"
    MODE_WHOLE = "whole"
    Accepted = 1
    payload: str = ""
    seen_default: str = ""

    def __init__(self, stem, page_numbers, total_pages, default_dir, parent=None) -> None:
        _FakeExtractDialog.seen_default = default_dir

    def exec(self) -> int:
        return _FakeExtractDialog.Accepted

    def mode(self) -> str:
        return self.MODE_WHOLE

    def target(self) -> str:
        return _FakeExtractDialog.payload


class _FakeSaveDlg:
    """替身：绕过模态保存对话框，直接返回一个保存请求。"""

    Accepted = 1
    target = ""
    seen_default = ""

    def __init__(self, default_path, page_count, parent=None) -> None:
        _FakeSaveDlg.seen_default = default_path

    def exec(self) -> int:
        return _FakeSaveDlg.Accepted

    def request(self):
        from pdfmodify import pdfcore
        from pdfmodify.dialogs import SaveRequest
        return SaveRequest(_FakeSaveDlg.target, pdfcore.SaveOptions())


def main() -> int:
    app = QApplication(sys.argv)
    settings = Settings(os.path.join(TMP, "settings.json"))
    apply_palette(app, "dark")

    print("\n[1. native_path 本身]")
    check("正斜杠换成反斜杠", native_path("D:/a/b/c.pdf") == "D:\\a\\b\\c.pdf",
          native_path("D:/a/b/c.pdf"))
    check("已经是反斜杠的不变", native_path("D:\\a\\b\\c.pdf") == "D:\\a\\b\\c.pdf")
    check("混合分隔符统一", native_path("D:/a\\b/c.pdf") == "D:\\a\\b\\c.pdf",
          native_path("D:/a\\b/c.pdf"))
    check("空串原样返回", native_path("") == "")

    print("\n[2. 保存对话框的路径框]")
    dialog = SaveDialog("D:/DouBao/test/x-合并.pdf", 3)
    text = dialog.path_edit.text()
    check("默认值里没有正斜杠", "/" not in text, text)
    dialog.path_edit.setText("D:/DouBao/test/y.pdf")
    req = dialog.request()
    check("手输正斜杠也会被换成反斜杠", "/" not in req.path, req.path)
    check("request().path 是反斜杠形式", req.path == "D:\\DouBao\\test\\y.pdf", req.path)
    dialog.close()

    print("\n[3. 提取：对话框返回正斜杠路径]")
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1200, 800)
    win.show()
    pump(200)
    win.open_files([os.path.join(SAMPLES, "sample_A.pdf")], -1)
    pump(200)
    win.canvas.select([win.model.pages[0].uid])

    target = os.path.join(TMP, "提取一页.pdf")
    mw.ExtractDialog = _FakeExtractDialog
    _FakeExtractDialog.payload = target.replace("\\", "/")
    win.extract_selected()
    pump(200)
    check("传给提取对话框的默认桌面目录没有正斜杠",
          "/" not in _FakeExtractDialog.seen_default and ":" in _FakeExtractDialog.seen_default,
          _FakeExtractDialog.seen_default)
    check("文件确实落在目标位置（反斜杠路径）", os.path.isfile(target), target)
    check("提取默认位置在桌面，不改写 last_dir",
          not settings.get("last_dir"), str(settings.get("last_dir")))

    print("\n[4. 另存为：路径同样为反斜杠]")
    save_target = os.path.join(TMP, "合并结果.pdf")
    # 模拟对话框返回正斜杠，同时让 SaveDialog 以默认路径（应当已是反斜杠）打开
    _FakeSaveDlg.target = save_target.replace("\\", "/")
    win._saved_path = "D:/DouBao/旧路径/旧文件.pdf"   # 用带正斜杠的记忆路径当下次默认值
    mw.SaveDialog = _FakeSaveDlg
    win.save_as()
    pump(200)
    check("传给保存对话框的默认路径没有正斜杠",
          "/" not in _FakeSaveDlg.seen_default, _FakeSaveDlg.seen_default)
    check("另存为文件已生成", os.path.isfile(native_path(save_target)))
    check("saved_path 是反斜杠形式", "/" not in win._saved_path, win._saved_path)
    check("配置里的 last_dir 仍是反斜杠",
          "/" not in str(settings.get("last_dir") or ""),
          str(settings.get("last_dir")))

    print("\n[5. 首次保存默认文件名：原文件名_修改_日期时间.pdf]")
    win._saved_path = ""
    _FakeSaveDlg.target = os.path.join(TMP, "sample_A_修改_新文件.pdf").replace("\\", "/")
    win.save_as()
    pump(200)
    default_name = os.path.basename(_FakeSaveDlg.seen_default)
    check("默认文件名是 原文件名_修改_YYYYMMDD_HHMMSS.pdf 且不含「合并」",
          re.fullmatch(r"sample_A_修改_\d{8}_\d{6}\.pdf", default_name) is not None
          and "合并" not in default_name,
          default_name)

    win.close()
    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())