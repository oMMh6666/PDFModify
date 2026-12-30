# -*- coding: utf-8 -*-
"""V7.8 网络盘大 PDF 边读边加载 —— 自检脚本（离屏 Qt）。

覆盖：
  A. 本地合成 PDF（不同页面尺寸）强制走后台加载路径：
     - 打开立即返回，未取到的页用第 1 页尺寸等比占位；
     - 后台逐页回填真实尺寸后，页面图元几何更新、尺寸缓存与 PDF 实际一致；
     - ensure_all_sizes 能把未完成的尺寸同步补齐；
     - 表单检测走后台线程且完成后 fillableChecked 触发。
  B. 真实网络盘大 PDF（如果存在）：
     - 记录 open_files 返回耗时、首屏渲染耗时、后台全部尺寸完成耗时；
     - 全部页面尺寸与 doc[i].rect 一致；
     - 关闭文档时后台线程正常退出。
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

import fitz  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)

from pdfmodify.model import Model  # noqa: E402

# 真实网络盘测试文件：设置环境变量 PDFMODIFY_STREAM_TEST_PDF 指向网络路径上的大 PDF；未设置则跳过 B~F 实测
REAL = os.environ.get("PDFMODIFY_STREAM_TEST_PDF", "")
results: list[tuple[bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((ok, name))
    print(("PASS " if ok else "FAIL ") + name + (f" — {detail}" if detail else ""))


def pump(seconds: float) -> None:
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.01)


def wait_until(pred, timeout: float) -> float:
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        app.processEvents()
        if pred():
            return time.perf_counter() - t0
        time.sleep(0.005)
    return -1.0


def make_mixed_pdf(path: str) -> list[tuple[float, float]]:
    """造一个页面尺寸各不相同的小 PDF（用来验证占位→真实尺寸的更新）。"""
    doc = fitz.open()
    sizes = [(595.28, 841.89), (419.53, 595.28), (841.89, 595.28), (595.28, 841.89),
             (500.0, 700.0), (595.28, 841.89), (300.0, 400.0), (595.28, 841.89)]
    for i, (w, h) in enumerate(sizes):
        page = doc.new_page(width=w, height=h)
        page.insert_text((50, 80), f"page {i + 1} {w:.0f}x{h:.0f}")
    doc.save(path)
    doc.close()
    return sizes


def test_local_variable_sizes() -> None:
    print("\n=== A. 本地合成 PDF（强制后台加载路径）===", flush=True)
    tmp = os.path.join(tempfile.mkdtemp(prefix="pdfmodify_v78_"), "mixed.pdf")
    sizes = make_mixed_pdf(tmp)
    orig_should = Model.__dict__["_should_stream"]
    Model._should_stream = staticmethod(lambda path, n: n >= 2 and os.path.abspath(path) == os.path.abspath(tmp))
    try:
        model = Model()
        signals: list[list] = []
        model.pageSizesResolved.connect(lambda ch: signals.append(list(ch)))
        form_events: list = []
        model.fillableChecked.connect(lambda d, h: form_events.append((d, h)))
        t0 = time.perf_counter()
        info, refs = model.open_document(tmp)
        dt_open = time.perf_counter() - t0
        est = sizes[0]
        p1 = model.page_size(refs[1])
        check("打开立即返回且第 2 页先用第 1 页尺寸占位",
              abs(p1[0] - est[0]) < 0.01 and abs(p1[1] - est[1]) < 0.01,
              f"open={dt_open*1000:.1f}ms page2={p1}")
        # 等后台扫描完成
        waited = wait_until(lambda: not model.has_pending_sizes() and form_events, 5.0)
        check("后台扫描完成（尺寸+表单检测）", waited >= 0, f"waited {waited:.3f}s")
        ok_sizes = all(abs(model.page_size(r)[0] - sizes[r.page_no][0]) < 0.01
                       and abs(model.page_size(r)[1] - sizes[r.page_no][1]) < 0.01
                       for r in refs)
        check("后台回填后所有页面尺寸与 PDF 实际一致", ok_sizes)
        check("尺寸变化页通过 pageSizesResolved 通知（混合尺寸应有多页变化）",
              len(signals) > 0 and sum(len(s) for s in signals) >= 4,
              f"batches={len(signals)} pages={sum(len(s) for s in signals)}")
        check("无表单的 PDF：后台检测结果 False", form_events and form_events[-1] == (info.doc_id, False))
        model.close_all()
    finally:
        Model._should_stream = orig_should
        try:
            os.remove(tmp)
            os.rmdir(os.path.dirname(tmp))
        except OSError:
            pass


def make_form_pdf(path: str) -> None:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    widget = fitz.Widget()
    widget.field_name = "name1"
    widget.field_type = fitz.PDF_WIDGET_TYPE_TEXT
    widget.rect = fitz.Rect(60, 60, 220, 90)
    page.add_widget(widget)
    doc.save(path)
    doc.close()


def test_local_form_detection() -> None:
    print("\n=== A2. 本地带表单 PDF（强制后台加载路径）===", flush=True)
    tmp = os.path.join(tempfile.mkdtemp(prefix="pdfmodify_v78f_"), "form.pdf")
    make_form_pdf(tmp)
    # 再补一页，满足多页条件
    d = fitz.open(tmp)
    d.new_page(width=595, height=842)
    d.save(tmp + ".2")
    d.close()
    os.replace(tmp + ".2", tmp)
    orig_should = Model.__dict__["_should_stream"]
    Model._should_stream = staticmethod(lambda path, n: n >= 2 and os.path.abspath(path) == os.path.abspath(tmp))
    try:
        model = Model()
        events: list = []
        model.fillableChecked.connect(lambda d, h: events.append((d, h)))
        info, refs = model.open_document(tmp)
        # 后台还没完成时，同步调用不能阻塞也不能误判为有表单
        t0 = time.perf_counter()
        early = model.has_fillable_fields()
        check("后台扫描期间 has_fillable_fields 立即返回不阻塞",
              time.perf_counter() - t0 < 0.05, f"{early}")
        waited = wait_until(lambda: bool(events), 5.0)
        check("后台检测到可填写表单并发出 fillableChecked(True)",
              waited >= 0 and events[-1] == (info.doc_id, True), f"events={events}")
        check("检测完成后 has_fillable_fields 为 True", model.has_fillable_fields() is True)
        model.close_all()
    finally:
        Model._should_stream = orig_should
        try:
            os.remove(tmp)
            os.rmdir(os.path.dirname(tmp))
        except OSError:
            pass


def test_ensure_all_sizes() -> None:
    print("\n=== A3. ensure_all_sizes 同步补齐 ===", flush=True)
    tmp = os.path.join(tempfile.mkdtemp(prefix="pdfmodify_v78e_"), "mixed.pdf")
    sizes = make_mixed_pdf(tmp)
    orig_should = Model.__dict__["_should_stream"]
    Model._should_stream = staticmethod(lambda path, n: n >= 2 and os.path.abspath(path) == os.path.abspath(tmp))
    try:
        model = Model()
        info, refs = model.open_document(tmp)
        model.ensure_all_sizes()
        ok = all(abs(model.page_size(r)[0] - sizes[r.page_no][0]) < 0.01
                 and abs(model.page_size(r)[1] - sizes[r.page_no][1]) < 0.01 for r in refs)
        check("ensure_all_sizes 立即补齐所有精确尺寸且不再 pending", ok and not model.has_pending_sizes())
        # 后台线程还没结束就 close_all：必须能干净停掉
        t0 = time.perf_counter()
        model.close_all()
        check("后台线程运行中 close_all 正常退出", time.perf_counter() - t0 < 3.5,
              f"{(time.perf_counter()-t0)*1000:.0f}ms")
    finally:
        Model._should_stream = orig_should
        try:
            os.remove(tmp)
            os.rmdir(os.path.dirname(tmp))
        except OSError:
            pass


def test_real_network_file() -> None:
    print("\n=== B. 真实网络盘大 PDF（主窗口离屏）===", flush=True)
    if not os.path.isfile(REAL):
        print("SKIP 网络文件不存在:", REAL)
        return
    from pdfmodify.mainwindow import MainWindow
    from pdfmodify.settings import Settings

    win = MainWindow(Settings())
    win.show()
    app.processEvents()
    t0 = time.perf_counter()
    win.open_files([REAL], -1)
    t_open = time.perf_counter() - t0
    n = len(win.model.pages)
    pending_after_open = win.model.has_pending_sizes()
    print(f"  open_files 同步返回: {t_open:.3f}s  pages={n}  pending={pending_after_open}", flush=True)
    check("真实网络文件打开同步耗时 < 1.0s", t_open < 1.0, f"{t_open:.3f}s")
    # 首帧渲染：当前可见页位图全部就绪
    t_first = -1.0
    while time.perf_counter() - t0 < 10.0:
        app.processEvents()
        if win.canvas._missing_count() == 0:
            t_first = time.perf_counter() - t0
            break
        time.sleep(0.005)
    print(f"  首屏可见页渲染完成: {t_first:.3f}s", flush=True)
    check("首屏（可见页渲染完成）< 1.0s", 0 <= t_first < 1.0, f"{t_first:.3f}s")
    waited = wait_until(lambda: not win.model.has_pending_sizes(), 30.0)
    t_all = time.perf_counter() - t0
    check("后台尺寸加载完成", waited >= 0, f"total {t_all:.3f}s")
    info = win.model.docs[1]
    bad = []
    for ref in win.model.pages:
        w, h = win.model.page_size(ref)
        r = info.doc[ref.page_no].rect
        if abs(w - r.width) > 0.01 or abs(h - r.height) > 0.01:
            bad.append((ref.page_no, (w, h), (r.width, r.height)))
    check("全部页面尺寸与 PDF 实际一致", not bad, f"bad={bad[:3]}")
    item0 = win.canvas.items.get(win.model.pages[0].uid)
    check("首页图元已渲染位图", item0 is not None and item0.pm_bucket() > 0)
    check("「填写」按钮在无表单文档上保持禁用", not win.act_form.isEnabled())
    t0 = time.perf_counter()
    win.close_document(ask=False)
    check("关闭文档（含后台线程收尾）< 1.0s", time.perf_counter() - t0 < 1.0,
          f"{(time.perf_counter()-t0)*1000:.0f}ms")
    win.close()


def test_canvas_geometry_updates() -> None:
    """混合尺寸 PDF 走后台加载时，占位尺寸 → 真实尺寸要更新到画布页面图元并重排。"""
    print("\n=== A4. 画布图元几何随后台尺寸更新 ===", flush=True)
    tmp = os.path.join(tempfile.mkdtemp(prefix="pdfmodify_v78g_"), "mixed.pdf")
    sizes = make_mixed_pdf(tmp)
    orig_should = Model.__dict__["_should_stream"]
    Model._should_stream = staticmethod(lambda path, n: n >= 2 and os.path.abspath(path) == os.path.abspath(tmp))
    try:
        from pdfmodify.mainwindow import MainWindow
        from pdfmodify.settings import Settings
        win = MainWindow(Settings())
        win.show()
        app.processEvents()
        win.open_files([tmp], -1)
        app.processEvents()
        refs = win.model.pages
        item1 = win.canvas.items.get(refs[1].uid)
        placeholder_w = item1.display_width() if item1 is not None else -1
        waited = wait_until(lambda: not win.model.has_pending_sizes(), 5.0)
        ok = waited >= 0 and item1 is not None
        if ok:
            for i, ref in enumerate(refs):
                it = win.canvas.items.get(ref.uid)
                w, h = it.display_width(), it.display_height()
                if abs(w - sizes[i][0]) > 0.01 or abs(h - sizes[i][1]) > 0.01:
                    ok = False
                    break
        check("后台尺寸回填后画布所有页面图元尺寸=真实尺寸", ok,
              f"p2 占位宽 {placeholder_w:.1f} → 真实 {sizes[1][0]:.1f}")
        # 重排后各页不重叠（同排/多排布局由缩放决定，只校验两两不交叠）
        rects = []
        for ref in refs:
            it = win.canvas.items[ref.uid]
            rects.append((it.pos().x(), it.pos().y(), it.display_width(), it.display_height()))
        overlap = False
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                ax, ay, aw, ah = rects[i]
                bx, by, bw, bh = rects[j]
                if ax < bx + bw - 0.5 and bx < ax + aw - 0.5 and ay < by + bh - 0.5 and by < ay + ah - 0.5:
                    overlap = True
                    break
        check("重排后各页矩形两两不重叠", not overlap)
        win.close_document(ask=False)
        win.close()
    finally:
        Model._should_stream = orig_should
        try:
            os.remove(tmp)
            os.rmdir(os.path.dirname(tmp))
        except OSError:
            pass


def test_ui_not_blocked_by_slow_loader() -> None:
    """后台线程还在慢慢扫时，主线程必须能先把首屏画出来（不能被后台拖住）。"""
    print("\n=== C. 后台加载很慢时首屏仍立即可用 ===", flush=True)
    if not os.path.isfile(REAL):
        print("SKIP 网络文件不存在:", REAL)
        return
    from PySide6.QtCore import QThread, Signal
    import pdfmodify.model as model_mod
    from pdfmodify.mainwindow import MainWindow
    from pdfmodify.settings import Settings

    class SlowLoader(QThread):
        batchReady = Signal(int, object)
        formScanDone = Signal(int, bool)
        formsChecked = Signal(int, bool)
        scanFinished = Signal(int)

        def __init__(self, doc_id, path, password=None, start_page=1, parent=None):
            super().__init__(parent)
            self.doc_id = doc_id
            self._stop = False

        def stop(self):
            self._stop = True

        def run(self):
            for _ in range(200):
                if self._stop:
                    break
                time.sleep(0.02)
            self.formScanDone.emit(self.doc_id, False)
            self.formsChecked.emit(self.doc_id, False)
            self.scanFinished.emit(self.doc_id)

    orig_loader = model_mod.PageInfoLoader
    model_mod.PageInfoLoader = SlowLoader
    try:
        win = MainWindow(Settings())
        win.show()
        app.processEvents()
        t0 = time.perf_counter()
        win.open_files([REAL], -1)
        t_open = time.perf_counter() - t0
        t_first = -1.0
        while time.perf_counter() - t0 < 5.0:
            app.processEvents()
            if win.canvas._missing_count() == 0:
                t_first = time.perf_counter() - t0
                break
            time.sleep(0.005)
        still_pending = win.model.has_pending_sizes()
        check("后台还在加载（模拟 4 秒慢扫描）时首屏 < 1.0s 且后台仍未结束",
              0 <= t_first < 1.0 and still_pending,
              f"open={t_open:.3f}s first={t_first:.3f}s pending={still_pending}")
        win.close_document(ask=False)
        win.close()
    finally:
        model_mod.PageInfoLoader = orig_loader


def _make_base_pdf() -> tuple[str, list[tuple[float, float]]]:
    tmpdir = tempfile.mkdtemp(prefix="pdfmodify_v78base_")
    path = os.path.join(tmpdir, "base.pdf")
    sizes = make_mixed_pdf(path)[:2]   # 只留 2 页当已有文档
    d = fitz.open(path)
    d.select([0, 1])
    out = path + ".2.pdf"
    d.save(out)
    d.close()
    os.replace(out, path)
    return path, sizes


def _open_base_window():
    from pdfmodify.mainwindow import MainWindow
    from pdfmodify.settings import Settings
    win = MainWindow(Settings())
    win.show()
    app.processEvents()
    base_path, base_sizes = _make_base_pdf()
    win.open_files([base_path], -1)
    app.processEvents()
    return win, base_path, base_sizes


def test_drag_insert_into_existing() -> None:
    """已有页面时拖入网络大文件：不能在已有页面上卡住，旧页尺寸不受影响。"""
    print("\n=== D. 已有页面时拖入大文件（追加）===", flush=True)
    if not os.path.isfile(REAL):
        print("SKIP 网络文件不存在")
        return
    win, base_path, base_sizes = _open_base_window()
    try:
        n_before = len(win.model.pages)
        t0 = time.perf_counter()
        win.open_dropped_files([REAL], -1)
        dt = time.perf_counter() - t0
        app.processEvents()
        n_after = len(win.model.pages)
        pending = win.model.has_pending_sizes()
        print(f"  拖入后同步返回 {dt:.3f}s  pages {n_before}->{n_after}  pending={pending}", flush=True)
        check("拖入大文件同步返回 < 0.6s", dt < 0.6, f"{dt:.3f}s")
        check("旧页仍在前、新页追加在后", n_after == n_before + 396
              and all(abs(win.model.page_size(win.model.pages[i])[0] - base_sizes[i][0]) < 0.01
                      for i in range(n_before)))
        # 旧页图元尺寸保持
        ok_base = all(abs(win.canvas.items[win.model.pages[i].uid].display_width() - base_sizes[i][0]) < 0.01
                      for i in range(n_before))
        check("已有页面的画布图元尺寸不变", ok_base)
        # 首屏应很快（拖入后选中并滚到新页第一页）
        t_first = -1.0
        while time.perf_counter() - t0 < 5.0:
            app.processEvents()
            if win.canvas._missing_count() == 0:
                t_first = time.perf_counter() - t0
                break
            time.sleep(0.005)
        print(f"  拖入后可见页渲染完成 {t_first:.3f}s", flush=True)
        check("拖入后首屏（可见页）< 1.5s", 0 <= t_first < 1.5, f"{t_first:.3f}s")
        waited = wait_until(lambda: not win.model.has_pending_sizes(), 30.0)
        check("后台页面尺寸加载完成", waited >= 0)
        info = win.model.docs[2]
        bad = 0
        for ref in win.model.pages:
            if ref.doc_id != info.doc_id:
                continue
            w, h = win.model.page_size(ref)
            r = info.doc[ref.page_no].rect
            if abs(w - r.width) > 0.01 or abs(h - r.height) > 0.01:
                bad += 1
        check("新文档 396 页尺寸全部回填正确", bad == 0, f"bad={bad}")
        check("导入后「填写」按钮仍禁用", not win.act_form.isEnabled())
        check("后台扫描已缓存“无表单”结论（应用涂黑/标注不再同步扫全页）",
              win.model._has_forms_cache.get(info.doc_id) is False,
              str(win.model._has_forms_cache))
    finally:
        win.close_document(ask=False)
        win.close()
        try:
            os.remove(base_path)
            os.rmdir(os.path.dirname(base_path))
        except OSError:
            pass


def test_undo_redo_during_pending() -> None:
    """拖入大文件后立刻 Ctrl+Z（后台还在扫描），撤销/重做不能错乱或崩溃。"""
    print("\n=== E. 后台加载中点撤销 / 重做 ===", flush=True)
    if not os.path.isfile(REAL):
        print("SKIP 网络文件不存在")
        return
    win, base_path, base_sizes = _open_base_window()
    try:
        win.open_dropped_files([REAL], -1)
        app.processEvents()
        check("拖入后处于后台加载中", win.model.has_pending_sizes() and len(win.model.pages) == 398)
        win.undo()
        app.processEvents()
        check("立即撤销后回到 2 页", len(win.model.pages) == 2)
        # 后台仍可能继续跑完；等它结束不能报错、不能把页面加回来
        wait_until(lambda: not win.model.has_pending_sizes(), 30.0)
        app.processEvents()
        check("后台扫描结束后页面仍是 2 页（未被后台结果污染）",
              len(win.model.pages) == 2 and len(win.canvas.items) == 2)
        win.redo()
        app.processEvents()
        ok = len(win.model.pages) == 398 and len(win.canvas.items) == 398
        check("重做后 398 页恢复", ok)
        info = win.model.docs[2]
        w, h = win.model.page_size(win.model.pages[-1])
        r = info.doc[395].rect
        check("重做后新页尺寸正确", abs(w - r.width) < 0.01 and abs(h - r.height) < 0.01,
              f"{(w, h)} vs {(r.width, r.height)}")
        # 再撤销一次再重做（反复切换）
        win.undo(); app.processEvents()
        win.redo(); app.processEvents()
        check("再次撤销/重做正常", len(win.model.pages) == 398)
    finally:
        win.close_document(ask=False)
        win.close()
        try:
            os.remove(base_path)
            os.rmdir(os.path.dirname(base_path))
        except OSError:
            pass


def test_double_drag_and_close_during_pending() -> None:
    """连续拖入两个大文件（都在后台加载）以及加载中关闭文档。"""
    print("\n=== F. 连续拖入两份大文件 / 加载中关闭 ===", flush=True)
    if not os.path.isfile(REAL):
        print("SKIP 网络文件不存在")
        return
    win, base_path, base_sizes = _open_base_window()
    try:
        t0 = time.perf_counter()
        win.open_dropped_files([REAL], -1)
        win.open_dropped_files([REAL], -1)   # 第二份，第一份还在后台
        dt = time.perf_counter() - t0
        app.processEvents()
        check("连续拖入两份同步返回 < 1.2s 且共 794 页",
              dt < 1.2 and len(win.model.pages) == 794, f"{dt:.3f}s pages={len(win.model.pages)}")
        check("两份文档都已登记（后续尺寸全部正确）",
              len(win.model.docs) == 3 and len(win.model.pages) == 794)
        waited = wait_until(lambda: not win.model.has_pending_sizes(), 40.0)
        check("两份后台加载都完成", waited >= 0)
        bad = 0
        for ref in win.model.pages[2:]:
            info = win.model.docs[ref.doc_id]
            w, h = win.model.page_size(ref)
            r = info.doc[ref.page_no].rect
            if abs(w - r.width) > 0.01 or abs(h - r.height) > 0.01:
                bad += 1
        check("794 页尺寸全部正确", bad == 0, f"bad={bad}")
        # 再拖一份，加载中直接关闭文档
        win.open_dropped_files([REAL], -1)
        app.processEvents()
        t0 = time.perf_counter()
        win.close_document(ask=False)
        dt_close = time.perf_counter() - t0
        check("后台加载中关闭文档 < 1.0s 且清空",
              dt_close < 1.0 and not win.model.pages and not win.model.docs,
              f"{dt_close:.3f}s")
        pump(0.2)
    finally:
        win.close()
        try:
            os.remove(base_path)
            os.rmdir(os.path.dirname(base_path))
        except OSError:
            pass


if __name__ == "__main__":
    test_local_variable_sizes()
    test_local_form_detection()
    test_ensure_all_sizes()
    test_canvas_geometry_updates()
    test_real_network_file()
    test_ui_not_blocked_by_slow_loader()
    test_drag_insert_into_existing()
    test_undo_redo_during_pending()
    test_double_drag_and_close_during_pending()
    failed = [name for ok, name in results if not ok]
    print(f"\n合计 {len(results)} 项，失败 {len(failed)} 项")
    for name in failed:
        print("  FAILED:", name)
    sys.exit(1 if failed else 0)

