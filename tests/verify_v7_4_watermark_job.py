"""V7.4/V7.7 水印体验自检（V7.7 已去掉后台线程/进度条/取消，改为同步一次性应用）：

1) 应用范围记住上一次（watermark_scope）；无历史时有选中页默认「仅选中页」，无选中时全部页面；
   无选中页时不会冲掉已记住的 selected；改其它参数关闭也保留 remembered scope。
2) 水印对话框不再有进度条/取消按钮/后台线程类，点「应用水印」直接关闭并同步应用。
3) 工具栏真实模态流程：确认后直接完成、4 页全部写入水印、可一步撤销/重做。
4) 大量页面（60 页）同步一次完成不崩溃，批量刷新只发一次内容信号。
5) 失败回滚：写水印中途抛异常时原文档还原、不留下半应用状态，无撤销记录。
6) 多文档水印一步撤销；空白页/异常 MediaBox·CropBox（CropBox not in MediaBox）回归。

运行：.venv\\Scripts\\python.exe tests\\verify_v7_4_watermark_job.py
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
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify import pdfcore  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_v77_wm_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 80) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.004)


def make_pdf(path: str, pages: int = 3) -> str:
    doc = fitz.open()
    for i in range(pages):
        page = doc.new_page(width=595, height=842)
        page.insert_text((60, 70), f"Watermark sync page {i + 1}", fontsize=15)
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


SPEC = {"text": "内部资料", "color": "#808080", "opacity": 0.25,
        "angle": -45.0, "density": 50, "size": 36, "bold": True}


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
    d0 = wm.WatermarkDialog(win, scope_settings, (595, 842), 1, 5)
    check("没有历史配置时，有选中页默认「仅选中页」而非全部页", d0.scope() == "selected")
    check("没有历史配置时关闭不凭空写 watermark_scope", "watermark_scope" not in json.load(
        open(scope_cfg_path, "r", encoding="utf-8")) if os.path.exists(scope_cfg_path) else True)
    d0.scope_combo.setCurrentIndex(d0.scope_combo.findData("all"))
    d0.reject(); pump(30)
    saved = json.load(open(scope_cfg_path, "r", encoding="utf-8"))
    check("把范围改成全部页面后关闭，写回 watermark_scope=all", saved.get("watermark_scope") == "all")
    d1 = wm.WatermarkDialog(win, scope_settings, (595, 842), 2, 5)
    check("重新打开恢复上次范围 all（不被当前选中页覆盖）", d1.scope() == "all", d1.scope())
    d1.scope_combo.setCurrentIndex(d1.scope_combo.findData("selected"))
    d1.reject(); pump(30)
    saved = json.load(open(scope_cfg_path, "r", encoding="utf-8"))
    check("改成仅选中页后写回 watermark_scope=selected", saved.get("watermark_scope") == "selected")
    d2 = wm.WatermarkDialog(win, scope_settings, (595, 842), 0, 5)
    check("当前无部分选中时只显示全部页面", d2.scope_combo.count() == 1 and d2.scope() == "all")
    d2.reject(); pump(30)
    saved = json.load(open(scope_cfg_path, "r", encoding="utf-8"))
    check("无选中页关闭不会冲掉已记住的 selected", saved.get("watermark_scope") == "selected")
    d3 = wm.WatermarkDialog(win, scope_settings, (595, 842), 1, 5)
    check("下次有选中页时仍恢复上次的仅选中页", d3.scope() == "selected", d3.scope())
    d3.reject(); pump(30)
    d4 = wm.WatermarkDialog(win, scope_settings, (595, 842), 0, 5)
    d4.text_edit.setPlainText("只改文字不动范围")
    d4.reject(); pump(30)
    saved = json.load(open(scope_cfg_path, "r", encoding="utf-8"))
    check("无选中页时改其它参数关闭，仍保留已记住的 selected",
          saved.get("watermark_scope") == "selected" and saved.get("watermark_text") == "只改文字不动范围")

    print("\n[2. 对话框去掉进度条/取消/后台线程]")
    dlg = wm.WatermarkDialog(win, scope_settings, (595, 842), 1, 5)
    check("模块不再包含 WatermarkWorker 后台线程类", not hasattr(wm, "WatermarkWorker"))
    check("对话框没有进度条/进度面板/取消任务按钮",
          not hasattr(dlg, "progress_bar") and not hasattr(dlg, "progress_panel")
          and not hasattr(dlg, "btn_cancel_job"))
    check("对话框没有异步 applyRequested/cancelRequested 信号",
          not hasattr(dlg, "applyRequested") and not hasattr(dlg, "cancelRequested"))
    check("「应用水印」按钮仍在且可用", dlg.btn_apply.isEnabled() and dlg.btn_apply.text() == "应用水印")
    dlg.reject(); pump(30)

    print("\n[3. 工具栏真实模态流程：同步应用 + 一步撤销/重做]")
    win.open_files([make_pdf(os.path.join(TMP, "modal.pdf"), 4)]); pump(350)
    win.canvas.select([win.model.pages[0].uid]); pump(60)
    polls = {"n": 0}

    def drive_modal():
        active = QApplication.activeModalWidget()
        if not isinstance(active, wm.WatermarkDialog):
            QTimer.singleShot(15, drive_modal)
            return
        polls["n"] += 1
        if polls["n"] == 1:
            idx = active.scope_combo.findData("all")
            if idx >= 0:
                active.scope_combo.setCurrentIndex(idx)
            active.btn_apply.click()

    QTimer.singleShot(10, drive_modal)
    win.act_watermark.trigger()
    pump(120)
    doc_modal = win.model.doc_of(win.model.pages[0])
    check("通过工具栏入口模态运行：确认后 4 页均同步写入水印",
          has_wm(doc_modal) and len(win.model.pages) == 4)
    check("主窗口不再有 _wm_job / canvas 不再有暂停渲染状态",
          not hasattr(win, "_wm_job") and not hasattr(win.canvas, "_render_paused"))
    win.undo(); pump(200)
    doc_u = win.model.doc_of(win.model.pages[0])
    check("Ctrl+Z 一步撤销 4 页水印", no_wm(doc_u))
    win.redo(); pump(200)
    doc_r = win.model.doc_of(win.model.pages[0])
    check("重做恢复 4 页水印", has_wm(doc_r))

    print("\n[4. 大量页面（60 页）同步一次完成 & 批量刷新]")
    win.close_document(ask=False); pump(150)
    big = make_pdf(os.path.join(TMP, "big.pdf"), 60)
    win.open_files([big]); pump(350)
    refs_big = list(win.model.pages)
    batch_sigs = []
    win.model.contentBatchChanged.connect(lambda changes: batch_sigs.append(len(changes)))
    t0 = time.time()
    pages_done, tiles_done = win.model.apply_watermarks(refs_big, SPEC)
    elapsed = time.time() - t0
    doc_big = win.model.doc_of(refs_big[0])
    check("60 页一次同步加水印全部成功", pages_done == 60 and tiles_done >= 240,
          f"pages={pages_done} tiles={tiles_done} {elapsed:.2f}s")
    check("60 页水印提取可见且正文保留", has_wm(doc_big)
          and "Original body text stays untouched." in doc_big.load_page(0).get_text())
    check("批量刷新只发一次信号且覆盖 60 页", batch_sigs == [60], str(batch_sigs))
    win.undo(); pump(150)
    check("60 页水印可一步撤销",
          no_wm(win.model.doc_of(refs_big[0])))

    print("\n[5. 失败回滚：中途异常不留下半应用状态]")
    win.close_document(ask=False); pump(150)
    fail_pdf = make_pdf(os.path.join(TMP, "fail.pdf"), 4)
    win.open_files([fail_pdf]); pump(350)
    refs_fail = list(win.model.pages)
    undo_before = win.model.can_undo()
    orig_page_fn = pdfcore.apply_watermark_page
    calls = {"n": 0}

    def boom_second(doc, page_no, plan):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("模拟第 2 页写水印失败")
        return orig_page_fn(doc, page_no, plan)

    pdfcore.apply_watermark_page = boom_second
    fail_ok = False
    fail_msg = ""
    try:
        try:
            win.model.apply_watermarks(refs_fail, SPEC)
        except Exception as exc:  # noqa: BLE001
            fail_msg = str(exc)
            fail_ok = "模拟第 2 页写水印失败" in str(exc)
    finally:
        pdfcore.apply_watermark_page = orig_page_fn
    doc_fail = win.model.doc_of(refs_fail[0])
    check("中途失败抛出原错误", fail_ok, fail_msg)
    check("失败后原文档 4 页全部无水印（已还原）", no_wm(doc_fail))
    check("失败后不产生新的撤销记录", win.model.can_undo() == undo_before)

    print("\n[6. 多文档一步撤销 / 仅选中页]")
    p_a = make_pdf(os.path.join(TMP, "a.pdf"), 2)
    p_b = make_pdf(os.path.join(TMP, "b.pdf"), 2)
    win.close_document(ask=False); pump(150)
    win.open_files([p_a, p_b]); pump(450)
    refs = list(win.model.pages)
    win.canvas.clear_selection()
    pages_sel, _tiles = win.model.apply_watermarks([refs[1]], SPEC)
    check("仅传入第 2 页引用时只改第 2 页", pages_sel == 1
          and has_wm(win.model.doc_of(refs[0]), []) is True
          and "内部资料" in win.model.doc_of(refs[1]).load_page(refs[1].page_no).get_text())
    win.undo(); pump(150)
    win.model.apply_watermarks(refs, SPEC)
    docs = {r.doc_id: win.model.doc_of(r) for r in refs}
    check("双文档 4 页全部加水印",
          all("内部资料" in docs[r.doc_id].load_page(r.page_no).get_text() for r in refs))
    win.undo(); pump(200)
    docs_after = {r.doc_id: win.model.doc_of(r) for r in refs}
    check("双文档水印一步撤销全部消失",
          all("内部资料" not in docs_after[r.doc_id].load_page(r.page_no).get_text() for r in refs))

    print("\n[7. 空白页 / 异常 MediaBox·CropBox 回归]")
    odd_path = os.path.join(TMP, "odd_blank_pages.pdf")
    odd_doc = fitz.open()
    p1 = odd_doc.new_page(width=842.4, height=609.853)
    odd_doc.xref_set_key(p1.xref, "MediaBox", "[0 -14.1732 842.4 595.68]")
    odd_doc.xref_set_key(p1.xref, "CropBox", "[0 -14.1732 842.4 581.507]")
    odd_doc.xref_set_key(p1.xref, "Rotate", "90")
    p2 = odd_doc.new_page(width=595.68, height=842.4)
    p2.set_rotation(270)
    p3 = odd_doc.new_page(width=842.4, height=609.853)
    odd_doc.xref_set_key(p3.xref, "MediaBox", "[0 -0.0000305176 842.4 609.853]")
    odd_doc.xref_set_key(p3.xref, "CropBox", "[0 -0.0000305176 842.4 595.68]")
    odd_doc.xref_set_key(p3.xref, "Rotate", "90")
    odd_doc.save(odd_path)
    odd_doc.close()

    odd_doc = fitz.open(odd_path)
    raw_before_odd = [{k: odd_doc.xref_get_key(odd_doc.load_page(i).xref, k)
                       for k in ("MediaBox", "CropBox", "Rotate")} for i in range(3)]
    pix_before = odd_doc.load_page(0).get_pixmap(matrix=fitz.Matrix(0.5, 0.5), alpha=False)
    try:
        odd_pages, odd_tiles = pdfcore.apply_watermark_pages(odd_doc, [0, 1, 2], SPEC)
        odd_ok = True
    except Exception:  # noqa: BLE001
        odd_pages, odd_tiles, odd_ok = 0, 0, False
    check("异常空白页整批加水印不失败", odd_ok and odd_pages == 3 and odd_tiles >= 3,
          f"pages={odd_pages} tiles={odd_tiles}")
    check("异常空白页写入并提取到水印文字",
          all("内部资料" in odd_doc.load_page(i).get_text() for i in range(3)))
    check("异常页原始 MediaBox / CropBox / Rotate 保持不变",
          all(raw_before_odd[i] == {k: odd_doc.xref_get_key(odd_doc.load_page(i).xref, k)
                                    for k in ("MediaBox", "CropBox", "Rotate")}
              for i in range(3)))
    pix_odd = odd_doc.load_page(0).get_pixmap(matrix=fitz.Matrix(0.5, 0.5), alpha=False)
    before_nonwhite = sum(1 for k in range(0, len(pix_before.samples), 3)
                          if pix_before.samples[k] < 250)
    after_nonwhite = sum(1 for k in range(0, len(pix_odd.samples), 3)
                         if pix_odd.samples[k] < 250)
    check("异常空白页原本空白、加水印后渲染出灰色水印像素",
          before_nonwhite == 0 and after_nonwhite > 1000,
          f"before={before_nonwhite} after={after_nonwhite}")
    odd_doc.close()

    print(f"\n==== 结果：{len(PASS)} 通过，{len(FAIL)} 失败 ====")
    for name in FAIL:
        print("  FAIL:", name)
    win.close()
    pump(80)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())