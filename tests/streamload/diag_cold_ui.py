# -*- coding: utf-8 -*-
"""Offscreen timeline: open PDF via real MainWindow, print first-paint and background-finish times."""
from __future__ import annotations

import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "src"))
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)
from pdfmodify import canvas as cmod  # noqa: E402
from pdfmodify import render as rmod  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

orig_render = rmod.render_ref
renders: list[tuple[int, float]] = []


def wrapped(doc, page_no, bucket):
    a = time.perf_counter()
    res = orig_render(doc, page_no, bucket)
    renders.append((page_no, time.perf_counter() - a))
    return res


rmod.render_ref = wrapped
cmod.render_ref = wrapped

win = MainWindow(Settings())
win.show()
app.processEvents()
path = sys.argv[1]
t0 = time.perf_counter()
win.open_files([path], -1)
print(f"open_files returned: {time.perf_counter()-t0:.3f}s pending={win.model.has_pending_sizes()}", flush=True)
first = None
while time.perf_counter() - t0 < 12:
    app.processEvents()
    el = time.perf_counter() - t0
    if first is None and win.canvas._missing_count() == 0:
        first = el
        print(f"first screen ready: {el:.3f}s renders={[(p, round(d,3)) for p,d in renders]}", flush=True)
    if first is not None and not win.model.has_pending_sizes():
        print(f"background sizes done: {el:.3f}s total renders={[(p, round(d,3)) for p,d in renders]}", flush=True)
        break
    time.sleep(0.004)
win.close_document(ask=False)
win.close()
