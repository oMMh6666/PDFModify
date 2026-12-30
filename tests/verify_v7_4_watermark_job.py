"""V7.4 水印体验修复自检：

1) 应用范围记住上一次（写入 settings.json 的 watermark_scope）；没有历史时，有选中页默认「仅选中页」，
   未选中/全选时默认「全部页面」；无选中页时临时显示全部但不会冲掉已记住的「selected」。
2) 点「应用水印」后对话框不关闭，显示进度「已处理 / 总页数」和取消按钮；参数控件禁用；
   任务在后台线程逐页处理，主线程保持响应；完成后自动关闭并可一步撤销/重做。
3) 取消：停止后台线程、原文档不变、对话框回到可重试状态（不关闭），快照临时文件清理；
   点窗口关闭时若正在处理，先取消再关闭。
4) 失败：后台异常时原文档不变、对话框显示失败原因并可重新应用。
5) 多文档异步水印一步撤销；大量页面（60 页）后台处理进度到总数、不崩溃。
6) 空白页 / 异常 MediaBox·CropBox（如 MediaBox 带极小负偏移，set_cropbox 报
   CropBox not in MediaBox）整批加水印不失败，页面框保持不变且水印实际渲染出来。

运行：.venv\\Scripts\\python.exe tests\\verify_v7_4_watermark_job.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from pdfmodify import paths, pdfcore  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_v74_wm_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 80) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.004)


def pump_until(pred, timeout: float = 8.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        QApplication.processEvents()
        if pred():
            return True
        time.sleep(0.004)
    QApplication.processEvents()
    return bool(pred())


def make_pdf(path: str, pages: int = 3) -> str:
    doc = fitz.open()
    for i in range(pages):
        page = doc.new_page(width=595, height=842)
        page.insert_text((60, 70), f"Watermark job page {i + 1}", fontsize=15)
        for y in range(130, 760, 40):
            page.insert_text((60, y), "Original body text stays untouched.", fontsize=10)
    doc.save(path)
    doc.close()
    return path


def has_wm(doc, pages=None) -> bool:
    if pages is None:
        pages = range(doc.page_count)
    return all("内部资料" in doc.load_page(i).get_text() for i in pages)


def no_wm(doc, pages=None) -> bool:
    if pages is None:
        pages = range(doc.page_count)
    return all("内部资料" not in doc.load_page(i).get_text() for i in pages)


def cache_files() -> set[str]:
    try:
        return set(os.listdir(paths.cache_dir()))
    except OSError:
        return set()


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    cfg_path = os.path.join(TMP, "settings.json")
    settings = Settings(cfg_path)
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 900)
    win.show()
    pump(150)

    from pdfmodify import watermarks as wm

    print("\n[1. 应用范围记忆 / 默认值]")
    scope_cfg_path = os.path.join(TMP, "scope_settings.json")
    scope_settings = Settings(scope_cfg_path)
    # 没有历史记录：有选中页默认「仅选中页」
    d0 = wm.WatermarkDialog(win, scope_settings, (595, 842), 1, 5)
    check("没有历史配置时，有选中页默认「仅选中页」而非全部页", d0.scope() == "selected")
    check("没有历史配置时关闭不凭空写 watermark_scope", "watermark_scope" not in json.load(
        open(scope_cfg_path, "r", encoding="utf-8")) if os.path.exists(scope_cfg_path) else True)
    # 改选全部页面后关闭：记住 all
    d0.scope_combo.setCurrentIndex(d0.scope_combo.findData("all"))
    d0.reject(); pump(30)
    saved = json.load(open(scope_cfg_path, "r", encoding="utf-8"))
    check("把范围改成全部页面后关闭，写回 watermark_scope=all", saved.get("watermark_scope") == "all")
    # 重开：即使当前有选中页，也恢复上次的 all
    d1 = wm.WatermarkDialog(win, scope_settings, (595, 842), 2, 5)
    check("重新打开恢复上次范围 all（不被当前选中页覆盖）", d1.scope() == "all", d1.scope())
    d1.scope_combo.setCurrentIndex(d1.scope_combo.findData("selected"))
    d1.reject(); pump(30)
    saved = json.load(open(scope_cfg_path, "r", encoding="utf-8"))
    check("改成仅选中页后写回 watermark_scope=selected", saved.get("watermark_scope") == "selected")
    # 当前没有部分选中：临时只能选全部页面，但关闭不冲掉 remembered selected
    d2 = wm.WatermarkDialog(win, scope_settings, (595, 842), 0, 5)
    check("当前无部分选中时只显示全部页面", d2.scope_combo.count() == 1 and d2.scope() == "all")
    d2.reject(); pump(30)
    saved = json.load(open(scope_cfg_path, "r", encoding="utf-8"))
    check("无选中页关闭不会冲掉已记住的 selected",
          saved.get("watermark_scope") == "selected", str(saved.get("watermark_scope")))
    d3 = wm.WatermarkDialog(win, scope_settings, (595, 842), 1, 5)
    check("下次有选中页时仍恢复上次的仅选中页", d3.scope() == "selected", d3.scope())
    d3.reject(); pump(30)
    # 无部分选中时即使改了其它参数再关闭，也不该把记住的 selected 覆盖成 all
    d4 = wm.WatermarkDialog(win, scope_settings, (595, 842), 0, 5)
    d4.text_edit.setPlainText("只改文字不动范围")
    d4.reject(); pump(30)
    saved = json.load(open(scope_cfg_path, "r", encoding="utf-8"))
    check("无选中页时改其它参数关闭，仍保留已记住的 selected",
          saved.get("watermark_scope") == "selected" and saved.get("watermark_text") == "只改文字不动范围",
          f"{saved.get('watermark_scope')} {saved.get('watermark_text')}")

    print("\n[2. 后台逐页处理：确认后不关闭 / 进度 N/总 / 取消按钮 / 界面可响应]")
    pdf8 = make_pdf(os.path.join(TMP, "p8.pdf"), 8)
    win.open_files([pdf8]); pump(400)
    win.canvas.select([win.model.pages[0].uid]); pump(80)
    # 8 页全部加水印（显式选全部页面）
    dlg = wm.WatermarkDialog(win, win.settings, win.model.page_size(win.model.pages[0]),
                             len(win.canvas.selection), len(win.model.pages))
    dlg.applyRequested.connect(lambda: win._start_watermark_job(dlg))
    dlg.cancelRequested.connect(win._cancel_watermark_job)
    dlg.show(); pump(60)
    dlg.scope_combo.setCurrentIndex(dlg.scope_combo.findData("all"))
    orig_apply = pdfcore.apply_watermark_page
    thread_ids: list[int] = []
    calls: list[int] = []

    def slow_page(doc, pno, plan):
        thread_ids.append(threading.get_ident())
        calls.append(int(pno))
        time.sleep(0.03)
        return orig_apply(doc, pno, plan)

    pdfcore.apply_watermark_page = slow_page
    main_tid = threading.get_ident()
    try:
        files_before = cache_files()
        dlg.btn_apply.click()
        # 同一调用返回后应处于后台处理状态，对话框仍可见
        check("点应用水印后对话框不消失（仍可见）", dlg.isVisible())
        check("处理中显示进度条、「N / 总」标签与取消按钮",
              dlg.progress_panel.isVisible() and dlg.progress_bar.isVisible()
              and dlg.btn_cancel_job.isVisible() and dlg.btn_cancel_job.isEnabled())
        check("处理中标签为「正在添加水印：0 / 8 页」", "0 / 8" in dlg.progress_label.text(),
              dlg.progress_label.text())
        check("处理中参数控件与「应用水印」禁用，防止重复提交",
              dlg._busy and not dlg.btn_apply.isEnabled() and not dlg._settings_group.isEnabled()
              and not dlg.text_edit.isEnabled())
        check("水印任务在后台线程逐页执行（非主线程）",
              pump_until(lambda: len(calls) >= 2, 3.0) and all(t != main_tid for t in thread_ids),
              f"main={main_tid} workers={set(thread_ids)}")
        mid_done = dlg.progress_bar.value()
        mid_label = dlg.progress_label.text()
        check("后台处理期间主线程可响应、进度实时刷新到中间值",
              dlg.isVisible() and dlg._busy and 0 < mid_done < 8 and f"{mid_done} / 8" in mid_label,
              f"{mid_done} {mid_label}")
        check("进度条最大值等于总页数 8", dlg.progress_bar.maximum() == 8)
        ok_done = pump_until(lambda: win._wm_job is None and not dlg.isVisible(), 8.0)
        check("后台处理完成后自动关闭对话框且结果为 Accepted",
              ok_done and dlg.result() == QDialog.Accepted and dlg.applied_pages == 8,
              f"done={ok_done} result={dlg.result()} pages={dlg.applied_pages}")
        check("处理进度最终到达 8 / 8", dlg.progress_bar.value() == 8)
        check("后台线程实际逐页调用了 8 次", len(calls) == 8 and sorted(calls) == list(range(8)),
              str(calls))
        doc8 = win.model.doc_of(win.model.pages[0])
        check("8 页全部写入水印且原正文保留",
              has_wm(doc8) and "Original body text stays untouched." in doc8.load_page(0).get_text())
        check("完成后恢复画布渲染（未处于暂停状态）", not win.canvas._render_paused)
        check("完成后标记已修改", win.is_dirty())
        new_files = cache_files() - files_before
        left = [n for n in new_files if n.startswith("watermark_")]
        check("快照文件作为撤销数据保留（成功路径）", len(left) == 1, str(left))
        win.undo(); pump(200)
        doc_u = win.model.doc_of(win.model.pages[0])
        check("异步应用后 Ctrl+Z 一步撤销：8 页水印一起消失",
              no_wm(doc_u) and "Original body text stays untouched." in doc_u.load_page(0).get_text())
        win.redo(); pump(200)
        doc_r = win.model.doc_of(win.model.pages[0])
        check("重做恢复 8 页水印", has_wm(doc_r))
    finally:
        pdfcore.apply_watermark_page = orig_apply

    print("\n[3. 取消：原文档不变、对话框可重试、清理快照]")
    win.close_document(ask=False); pump(150)
    pdf12 = make_pdf(os.path.join(TMP, "p12.pdf"), 12)
    win.open_files([pdf12]); pump(350)
    win.canvas.select([win.model.pages[0].uid]); pump(60)
    dlg_c = wm.WatermarkDialog(win, win.settings, win.model.page_size(win.model.pages[0]),
                               len(win.canvas.selection), len(win.model.pages))
    dlg_c.applyRequested.connect(lambda: win._start_watermark_job(dlg_c))
    dlg_c.cancelRequested.connect(win._cancel_watermark_job)
    dlg_c.show(); pump(50)
    dlg_c.scope_combo.setCurrentIndex(dlg_c.scope_combo.findData("all"))
    pdfcore.apply_watermark_page = slow_page
    try:
        files_before = cache_files()
        dlg_c.btn_apply.click()
        got_progress = pump_until(lambda: dlg_c.progress_bar.value() >= 2 and win._wm_job is not None, 3.0)
        check("取消前已在后台逐页处理到第 2 页以上", got_progress, str(dlg_c.progress_bar.value()))
        dlg_c.btn_cancel_job.click()
        check("点取消后立即显示「正在取消…」并禁用取消按钮",
              dlg_c._cancelling and "正在取消" in dlg_c.progress_label.text()
              and not dlg_c.btn_cancel_job.isEnabled(), dlg_c.progress_label.text())
        ok_cancel = pump_until(lambda: win._wm_job is None and not dlg_c._busy, 5.0)
        check("取消完成：对话框仍保持打开（不关闭），回到可编辑状态",
              ok_cancel and dlg_c.isVisible() and dlg_c.result() != QDialog.Accepted
              and dlg_c._settings_group.isEnabled() and dlg_c.btn_apply.isEnabled(),
              f"visible={dlg_c.isVisible()} result={dlg_c.result()}")
        check("取消后提示「已取消，文档未修改」并隐藏进度条",
              "已取消，文档未修改" in dlg_c.progress_label.text() and not dlg_c.progress_bar.isVisible(),
              dlg_c.progress_label.text())
        doc12 = win.model.doc_of(win.model.pages[0])
        check("取消后原文档完全没有水印内容（处理过的页也不写入）", no_wm(doc12))
        check("取消后不产生修改标记/撤销步骤", not win.is_dirty() and not win.model.can_undo())
        check("取消后恢复画布渲染", not win.canvas._render_paused)
        left = [n for n in (cache_files() - files_before) if n.startswith("watermark_")]
        check("取消后临时快照清理干净", not left, str(left))
        # 取消后可以直接重试，成功完成
        dlg_c.btn_apply.click()
        ok_retry = pump_until(lambda: win._wm_job is None and not dlg_c.isVisible(), 8.0)
        check("取消后可在同一对话框重试并成功应用 12 页",
              ok_retry and dlg_c.result() == QDialog.Accepted and has_wm(win.model.doc_of(win.model.pages[0])),
              f"done={ok_retry} result={dlg_c.result()}")
    finally:
        pdfcore.apply_watermark_page = orig_apply

    print("\n[4. 处理中关闭窗口：先取消线程再关闭，原文档不变]")
    win.close_document(ask=False); pump(150)
    win.open_files([pdf12]); pump(350)
    win.canvas.select([win.model.pages[0].uid]); pump(60)
    dlg_x = wm.WatermarkDialog(win, win.settings, win.model.page_size(win.model.pages[0]),
                               len(win.canvas.selection), len(win.model.pages))
    dlg_x.applyRequested.connect(lambda: win._start_watermark_job(dlg_x))
    dlg_x.cancelRequested.connect(win._cancel_watermark_job)
    dlg_x.show(); pump(50)
    dlg_x.scope_combo.setCurrentIndex(dlg_x.scope_combo.findData("all"))
    pdfcore.apply_watermark_page = slow_page
    try:
        dlg_x.btn_apply.click()
        pump_until(lambda: dlg_x.progress_bar.value() >= 1 and win._wm_job is not None, 3.0)
        dlg_x.reject()   # 模拟按 Esc / 点窗口关闭
        ok_x = pump_until(lambda: win._wm_job is None and not dlg_x.isVisible(), 6.0)
        check("处理中关闭窗口：后台取消后窗口关闭、未接受",
              ok_x and dlg_x.result() == QDialog.Rejected, f"ok={ok_x} result={dlg_x.result()}")
        check("处理中关闭窗口后原文档不变、画布恢复渲染",
              no_wm(win.model.doc_of(win.model.pages[0])) and not win.canvas._render_paused)
    finally:
        pdfcore.apply_watermark_page = orig_apply

    print("\n[5. 后台失败：原文档不变、显示失败原因、可重试]")
    win.close_document(ask=False); pump(150)
    win.open_files([make_pdf(os.path.join(TMP, "p5.pdf"), 5)]); pump(350)
    win.canvas.select([win.model.pages[0].uid]); pump(60)
    dlg_f = wm.WatermarkDialog(win, win.settings, win.model.page_size(win.model.pages[0]),
                               len(win.canvas.selection), len(win.model.pages))
    dlg_f.applyRequested.connect(lambda: win._start_watermark_job(dlg_f))
    dlg_f.cancelRequested.connect(win._cancel_watermark_job)
    dlg_f.show(); pump(50)
    dlg_f.scope_combo.setCurrentIndex(dlg_f.scope_combo.findData("all"))
    fail_calls = {"n": 0}

    def failing_page(doc, pno, plan):
        fail_calls["n"] += 1
        if fail_calls["n"] == 2:
            raise pdfcore.PdfError("模拟磁盘写入失败")
        return orig_apply(doc, pno, plan)

    pdfcore.apply_watermark_page = failing_page
    try:
        files_before = cache_files()
        dlg_f.btn_apply.click()
        ok_fail = pump_until(lambda: win._wm_job is None and not dlg_f._busy, 5.0)
        check("后台失败后不关闭对话框，回到可编辑状态",
              ok_fail and dlg_f.isVisible() and dlg_f._settings_group.isEnabled()
              and dlg_f.btn_apply.isEnabled())
        check("失败原因显示在进度标签中",
              "添加水印失败" in dlg_f.progress_label.text() and "模拟磁盘写入失败" in dlg_f.progress_label.text(),
              dlg_f.progress_label.text())
        check("失败时原文档保持原样（已处理的第 1 页也不落盘）",
              no_wm(win.model.doc_of(win.model.pages[0])) and not win.is_dirty())
        left = [n for n in (cache_files() - files_before) if n.startswith("watermark_")]
        check("失败后临时快照清理干净", not left, str(left))
        # 重试成功
        pdfcore.apply_watermark_page = orig_apply
        dlg_f.btn_apply.click()
        ok_fix = pump_until(lambda: win._wm_job is None and not dlg_f.isVisible(), 6.0)
        check("失败后重试成功应用 5 页",
              ok_fix and dlg_f.result() == QDialog.Accepted and has_wm(win.model.doc_of(win.model.pages[0])),
              f"done={ok_fix} result={dlg_f.result()}")
    finally:
        pdfcore.apply_watermark_page = orig_apply

    print("\n[6. 多文档异步一步撤销 / 大量页面后台处理]")
    pa = make_pdf(os.path.join(TMP, "a.pdf"), 2)
    pb = make_pdf(os.path.join(TMP, "b.pdf"), 2)
    win.close_document(ask=False); pump(150)
    win.open_files([pa, pb]); pump(400)
    win.canvas.select([win.model.pages[0].uid]); pump(60)
    dlg_m = wm.WatermarkDialog(win, win.settings, win.model.page_size(win.model.pages[0]),
                               len(win.canvas.selection), len(win.model.pages))
    dlg_m.applyRequested.connect(lambda: win._start_watermark_job(dlg_m))
    dlg_m.cancelRequested.connect(win._cancel_watermark_job)
    dlg_m.show(); pump(50)
    dlg_m.scope_combo.setCurrentIndex(dlg_m.scope_combo.findData("all"))
    dlg_m.btn_apply.click()
    ok_m = pump_until(lambda: win._wm_job is None and not dlg_m.isVisible(), 6.0)
    refs = list(win.model.pages)
    docs = {r.doc_id: win.model.doc_of(r) for r in refs}
    check("双文档异步水印成功（4 页）",
          ok_m and dlg_m.applied_pages == 4 and all(has_wm(docs[r.doc_id]) for r in refs),
          f"done={ok_m} pages={dlg_m.applied_pages}")
    win.undo(); pump(200)
    docs_u = {r.doc_id: win.model.doc_of(r) for r in refs}
    check("双文档 4 页水印一步撤销全部消失",
          all(no_wm(docs_u[r.doc_id]) for r in refs))
    win.redo(); pump(200)
    docs_r = {r.doc_id: win.model.doc_of(r) for r in refs}
    check("双文档上一步重做全部恢复", all(has_wm(docs_r[r.doc_id]) for r in refs))

    big = make_pdf(os.path.join(TMP, "big60.pdf"), 60)
    win.close_document(ask=False); pump(150)
    win.open_files([big]); pump(500)
    win.canvas.select([win.model.pages[0].uid]); pump(60)
    dlg_b = wm.WatermarkDialog(win, win.settings, win.model.page_size(win.model.pages[0]),
                               len(win.canvas.selection), len(win.model.pages))
    dlg_b.applyRequested.connect(lambda: win._start_watermark_job(dlg_b))
    dlg_b.cancelRequested.connect(win._cancel_watermark_job)
    dlg_b.show(); pump(50)
    dlg_b.scope_combo.setCurrentIndex(dlg_b.scope_combo.findData("all"))
    dlg_b.btn_apply.click()
    check("60 页任务总进度为 60", dlg_b.progress_bar.maximum() == 60, str(dlg_b.progress_bar.maximum()))
    ok_b = pump_until(lambda: win._wm_job is None and not dlg_b.isVisible(), 15.0)
    doc_b = win.model.doc_of(win.model.pages[0])
    sample_ok = all("内部资料" in doc_b.load_page(i).get_text() for i in (0, 29, 59))
    check("60 页大量页面后台处理完成，进度 60/60 且样页均有水印、不崩溃",
          ok_b and dlg_b.applied_pages == 60 and dlg_b.progress_bar.value() == 60
          and sample_ok and not win.canvas._render_paused,
          f"done={ok_b} pages={dlg_b.applied_pages} value={dlg_b.progress_bar.value()}")

    print("\n[7. 工具栏入口真实模态流程（QTimer 驱动对话框）]")
    win.close_document(ask=False); pump(150)
    win.open_files([make_pdf(os.path.join(TMP, "modal.pdf"), 4)]); pump(350)
    win.canvas.select([win.model.pages[0].uid]); pump(60)
    seen = {"busy": False, "progress_visible": False, "dialog_stayed": False}
    polls = {"n": 0}

    def poll_modal():
        active = QApplication.activeModalWidget()
        if not isinstance(active, wm.WatermarkDialog):
            QTimer.singleShot(15, poll_modal)
            return
        polls["n"] += 1
        if getattr(active, "_busy", False):
            seen["busy"] = True
            seen["dialog_stayed"] = active.isVisible()
            seen["progress_visible"] = active.progress_panel.isVisible()
            QTimer.singleShot(10, poll_modal)
            return
        if polls["n"] <= 3:
            idx = active.scope_combo.findData("all")
            if idx >= 0:
                active.scope_combo.setCurrentIndex(idx)
            active.btn_apply.click()
            QTimer.singleShot(5, poll_modal)

    # 放慢一点让轮询能观察到处理中的状态
    pdfcore.apply_watermark_page = slow_page
    try:
        QTimer.singleShot(10, poll_modal)
        win.act_watermark.trigger()
    finally:
        pdfcore.apply_watermark_page = orig_apply
    pump(150)
    doc_modal = win.model.doc_of(win.model.pages[0])
    check("通过工具栏入口模态运行：处理中对话框保持可见且有进度/取消",
          seen["busy"] and seen["dialog_stayed"] and seen["progress_visible"], str(seen))
    check("模态流程完成后 4 页均写入水印并自动关闭",
          win._wm_job is None and has_wm(doc_modal) and not win.canvas._render_paused)

    print("\n[8. 空白页 / 异常 MediaBox·CropBox（CropBox not in MediaBox 回归）]")
    odd_path = os.path.join(TMP, "odd_blank_pages.pdf")
    odd_doc = fitz.open()
    # 第 1 页：与用户反馈文件第 4 页相同的空白页（MediaBox/CropBox 同起点 -14.1732，
    # fitz 读取的 CropBox 会超出 MediaBox，set_cropbox(mediabox) 直接报错）
    p1 = odd_doc.new_page(width=842.4, height=609.853)
    odd_doc.xref_set_key(p1.xref, "MediaBox", "[0 -14.1732 842.4 595.68]")
    odd_doc.xref_set_key(p1.xref, "CropBox", "[0 -14.1732 842.4 581.507]")
    odd_doc.xref_set_key(p1.xref, "Rotate", "90")
    # 第 2 页：普通无内容空白页（无 Contents / 图片 / 绘制，旋转 270）
    p2 = odd_doc.new_page(width=595.68, height=842.4)
    p2.set_rotation(270)
    # 第 3 页：末尾几页那种 MediaBox 带极小负偏移、CropBox 仅差 0.00006pt 的页面
    p3 = odd_doc.new_page(width=842.4, height=609.853)
    odd_doc.xref_set_key(p3.xref, "MediaBox", "[0 -0.0000305176 842.4 609.853]")
    odd_doc.xref_set_key(p3.xref, "CropBox", "[0 -0.0000305176 842.4 595.68]")
    odd_doc.xref_set_key(p3.xref, "Rotate", "90")
    odd_doc.save(odd_path)
    odd_doc.close()

    odd_doc = fitz.open(odd_path)
    raw_before_odd = [{k: odd_doc.xref_get_key(odd_doc.load_page(i).xref, k)
                       for k in ("MediaBox", "CropBox", "Rotate")} for i in range(3)]
    rects_before_odd = [tuple(round(v, 2) for v in odd_doc.load_page(i).rect) for i in range(3)]
    pix_before = odd_doc.load_page(0).get_pixmap(matrix=fitz.Matrix(0.5, 0.5), alpha=False)
    odd_spec = {"text": "内部资料", "color": "#808080", "opacity": 0.25,
                "angle": -45.0, "density": 50, "size": 36, "bold": True}
    try:
        wm_pages_done, wm_tiles_done = pdfcore.apply_watermark_pages(odd_doc, [0, 1, 2], odd_spec)
        odd_ok = True
        odd_err = ""
    except Exception as exc:  # noqa: BLE001
        wm_pages_done, wm_tiles_done, odd_ok, odd_err = 0, 0, False, repr(exc)
    check("异常空白页整批加水印不再因 CropBox not in MediaBox 失败",
          odd_ok and wm_pages_done == 3 and wm_tiles_done >= 3,
          f"ok={odd_ok} pages={wm_pages_done} tiles={wm_tiles_done} {odd_err}")
    check("异常空白页与普通空白页都实际写入并提取到水印文字",
          all("内部资料" in odd_doc.load_page(i).get_text() for i in range(3)))
    check("异常页面原始 MediaBox / CropBox / Rotate 保持不变",
          all(raw_before_odd[i] == {k: odd_doc.xref_get_key(odd_doc.load_page(i).xref, k)
                                    for k in ("MediaBox", "CropBox", "Rotate")}
              for i in range(3)))
    check("异常空白页页面尺寸（rect）保持不变",
          rects_before_odd == [tuple(round(v, 2) for v in odd_doc.load_page(i).rect)
                               for i in range(3)])
    pix_odd = odd_doc.load_page(0).get_pixmap(matrix=fitz.Matrix(0.5, 0.5), alpha=False)
    before_nonwhite = sum(1 for k in range(0, len(pix_before.samples), 3)
                          if pix_before.samples[k] < 250)
    after_nonwhite = sum(1 for k in range(0, len(pix_odd.samples), 3)
                         if pix_odd.samples[k] < 250)
    check("异常空白页原本为空白，加水印后实际渲染出灰色水印像素",
          before_nonwhite == 0 and after_nonwhite > 1000,
          f"before={before_nonwhite} after={after_nonwhite}")
    # 正常裁剪页仍走展开 CropBox 的路径，并保持裁剪框不被破坏
    crop_path = os.path.join(TMP, "crop_rot.pdf")
    crop_doc = fitz.open()
    cp = crop_doc.new_page(width=595, height=842)
    cp.insert_text((80, 100), "Crop base text", fontsize=14)
    cp.set_rotation(90)
    crop_doc.save(crop_path)
    crop_doc.close()
    crop_doc = fitz.open(crop_path)
    cp = crop_doc.load_page(0)
    cp.set_cropbox(fitz.Rect(40, 60, 500, 700))
    raw_crop_before = crop_doc.xref_get_key(crop_doc.load_page(0).xref, "CropBox")
    plan_crop = pdfcore.prepare_watermark(odd_spec)
    try:
        t_crop = pdfcore.apply_watermark_page(crop_doc, 0, plan_crop)
        crop_ok = t_crop > 0 and "内部资料" in crop_doc.load_page(0).get_text()
        crop_err = ""
    except Exception as exc:  # noqa: BLE001
        crop_ok, crop_err = False, repr(exc)
    finally:
        plan_crop.close()
    raw_crop_after = crop_doc.xref_get_key(crop_doc.load_page(0).xref, "CropBox")
    check("普通裁剪页水印仍正常应用", crop_ok, f"ok={crop_ok} {crop_err}")
    check("普通裁剪页水印后 CropBox 原样恢复",
          raw_crop_before == raw_crop_after,
          f"{raw_crop_before} -> {raw_crop_after}")
    odd_doc.close()
    crop_doc.close()

    print(f"\n==== 结果：{len(PASS)} 通过，{len(FAIL)} 失败 ====")
    if FAIL:
        for name in FAIL:
            print("  FAIL:", name)
    win.close()
    pump(80)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())