"""打印功能自检：把页面走 _print_refs 输出成 PDF，核对页数、非空、旋转页不崩。

运行：.venv\\Scripts\\python.exe tests\\verify_print.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PySide6.QtPrintSupport import QPrinter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
TMP = tempfile.mkdtemp(prefix="pdfmodify_print_")

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def print_to_pdf(win: MainWindow, refs, out: str) -> tuple[int, int]:
    printer = QPrinter(QPrinter.HighResolution)
    printer.setOutputFormat(QPrinter.PdfFormat)
    printer.setOutputFileName(out)
    return win._print_refs(printer, refs)


def main() -> None:
    app = QApplication(sys.argv)
    settings = Settings(os.path.join(TMP, "settings.json"))
    apply_palette(app, "dark")
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump(200)

    win.open_files([os.path.join(SAMPLES, "sample_A.pdf"),
                    os.path.join(SAMPLES, "sample_B.pdf")], -1)
    pump(200)
    refs = list(win.model.pages)
    check("载入页面", len(refs) >= 2, f"{len(refs)} 页")

    # 1) 全部页 → PDF
    out1 = os.path.join(TMP, "all.pdf")
    total, failures = print_to_pdf(win, refs, out1)
    check("全部页打印无失败", failures == 0, f"total={total} fail={failures}")
    doc = fitz.open(out1)
    check("输出 PDF 页数 = 源页数", doc.page_count == len(refs),
          f"pdf={doc.page_count} src={len(refs)}")
    check("输出 PDF 非空", os.path.getsize(out1) > 1000,
          f"{os.path.getsize(out1)} bytes")
    # 每页应有可见内容（非全白）
    painted = 0
    for page in doc:
        pix = page.get_pixmap(dpi=36)
        if pix.samples.count(255) < pix.width * pix.height * pix.n * 0.98:
            painted += 1
    check("每页都画上了内容", painted == doc.page_count, f"{painted}/{doc.page_count}")
    doc.close()

    # 2) 只打印选中页（第一页）
    win.canvas.select([refs[0].uid])
    sel = win.canvas.selected_refs()
    out2 = os.path.join(TMP, "selected.pdf")
    total2, fail2 = print_to_pdf(win, sel, out2)
    doc2 = fitz.open(out2)
    check("选中页只打 1 页", doc2.page_count == 1 and fail2 == 0,
          f"pdf={doc2.page_count} fail={fail2}")
    doc2.close()

    # 3) 带用户旋转 90° 的页打印不崩
    refs[0].rotate = 90
    out3 = os.path.join(TMP, "rotated.pdf")
    total3, fail3 = print_to_pdf(win, [refs[0]], out3)
    doc3 = fitz.open(out3)
    check("旋转页打印成功", doc3.page_count == 1 and fail3 == 0,
          f"pdf={doc3.page_count} fail={fail3}")
    doc3.close()

    win.close()
    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
