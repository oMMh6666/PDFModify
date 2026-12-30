# -*- coding: utf-8 -*-
"""Time the REAL PDFModify UI opening a PDF headlessly (offscreen Qt).

Monkeypatches (in this process only) pdfcore.page_size_pt / render_page_pixmap /
page_form_fields to accumulate time, so we see which stage costs what.
"""
from __future__ import annotations

import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "src")
sys.path.insert(0, SRC)

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from pdfmodify import pdfcore  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

STATS: dict[str, list[float]] = {}


def wrap(mod, name, label):
    orig = getattr(mod, name)

    def wrapped(*a, **kw):
        t0 = time.perf_counter()
        try:
            return orig(*a, **kw)
        finally:
            STATS.setdefault(label, []).append(time.perf_counter() - t0)

    setattr(mod, name, wrapped)


wrap(pdfcore, "page_size_pt", "page_size_pt")
wrap(pdfcore, "render_page_pixmap", "render_page_pixmap")
wrap(pdfcore, "page_form_fields", "page_form_fields")
wrap(pdfcore, "open_document", "open_document")
wrap(pdfcore, "looks_like_pdf_file", "looks_like_pdf_file")

win = MainWindow(Settings())
win.show()
app.processEvents()

pdf = sys.argv[1]
t0 = time.perf_counter()
win.open_files([pdf], -1)
t_open = time.perf_counter() - t0
# let render timer ticks run
for _ in range(100):
    app.processEvents()
    time.sleep(0.005)
t_all = time.perf_counter() - t0
print(f"open_files() returned after : {t_open:.3f} s")
print(f"after event loop drained    : {t_all:.3f} s   pages={len(win.model.pages)}")
for k, v in STATS.items():
    print(f"  {k:22s}: calls={len(v):4d}  total={sum(v):8.3f} s  max={max(v)*1000:8.1f} ms  avg={sum(v)/len(v)*1000:7.2f} ms")
