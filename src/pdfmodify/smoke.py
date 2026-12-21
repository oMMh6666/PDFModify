"""打包后的核心层自检（只由 `PDFModify.exe --smoke` 调用）。

打包版没有控制台，所以结果写到报告文件里。这个自检跑的是真正会用的
PyMuPDF/MuPDF：渲染、真涂黑、导出、拼版、AES-256 加密。
"""

from __future__ import annotations

import os
import tempfile
import time
import traceback

import fitz

from . import pdfcore
from .templates import default_templates


def run(report_path: str) -> int:
    started = time.time()
    lines: list[str] = []
    failures = 0

    def check(name: str, ok: bool, extra: str = "") -> None:
        nonlocal failures
        if not ok:
            failures += 1
        lines.append(f"[{'OK' if ok else 'FAIL'}] {name}" + (f"  {extra}" if extra else ""))

    def note(text: str) -> None:
        lines.append(f"      {text}")

    tmp = tempfile.mkdtemp(prefix="pdfmodify_smoke_")
    try:
        check("PyMuPDF 可用", bool(fitz.__doc__), fitz.VersionBind)
        note(f"python {os.sys.version.split()[0]}  冻结={getattr(os.sys, 'frozen', False)}")

        # 造一份带敏感文字的样张
        src_path = os.path.join(tmp, "src.pdf")
        maker = fitz.open()
        page = maker.new_page(width=400, height=300)
        page.insert_text((40, 60), "SMOKE-MARKER-9001 SECRET 13800000000", fontsize=11)
        page.insert_text((40, 90), "KEEP-THIS-LINE stays", fontsize=11)
        page.draw_rect(fitz.Rect(30, 200, 200, 240), color=(0.2, 0.3, 0.8), fill=(0.9, 0.95, 1))
        maker.save(src_path)
        maker.close()

        doc = pdfcore.open_document(src_path)
        check("打开 PDF", doc.page_count == 1, f"{doc.page_count} 页")

        pix = pdfcore.render_page_pixmap(doc, 0, 600)
        check("渲染成位图", pix.width == 600 and pix.height > 0, f"{pix.width}x{pix.height}")

        region = pdfcore.render_region_pixmap(doc, 0, fitz.Rect(20, 30, 220, 130), 400)
        check("局部高清渲染（放大不糊的底层）", region.width >= 390 and region.height > 0,
              f"{region.width}x{region.height}")

        check("文本检测：文字页", pdfcore.page_has_text(doc, 0) is True)
        check("搜索：不区分大小写命中 1 处",
              len(pdfcore.search_page(doc, 0, "smoke-marker-9001")) == 1)

        outcome = pdfcore.redact_region(doc, 0, fitz.Rect(35, 45, 330, 70))
        text = doc[0].get_text()
        check("真涂黑：敏感文字已删", "SMOKE-MARKER-9001" not in text)
        check("真涂黑：无关文字保留", "KEEP-THIS-LINE" in text)
        check("真涂黑：返回成功", outcome.ok, f"rasterized={outcome.rasterized}")
        check("搜索：涂黑后原文搜不到",
              pdfcore.search_page(doc, 0, "SMOKE-MARKER-9001") == [])
        check("搜索：无关文字仍可搜到",
              len(pdfcore.search_page(doc, 0, "KEEP-THIS-LINE")) == 1)

        plain = os.path.join(tmp, "plain.pdf")
        written, problems = pdfcore.export_pages([pdfcore.ExportItem(doc, 0)], plain)
        check("导出普通 PDF", written == 1 and os.path.isfile(plain) and not problems)

        # ---- V5：AcroForm 表单读取 + 中文回填 + 导出保留控件（需要 fontTools 子集字体）----
        form_path = os.path.join(tmp, "form.pdf")
        maker = fitz.open()
        fpage = maker.new_page(width=420, height=300)
        fpage.insert_text((30, 30), "FORM SMOKE", fontsize=12)
        tw = fitz.Widget()
        tw.field_type = fitz.PDF_WIDGET_TYPE_TEXT
        tw.field_name = "name"
        tw.field_label = "姓名"
        tw.rect = fitz.Rect(40, 60, 320, 84)
        tw.field_value = ""
        tw.text_fontsize = 11
        fpage.add_widget(tw)
        cw = fitz.Widget()
        cw.field_type = fitz.PDF_WIDGET_TYPE_CHECKBOX
        cw.field_name = "agree"
        cw.rect = fitz.Rect(40, 100, 58, 118)
        cw.field_value = False
        fpage.add_widget(cw)
        maker.save(form_path)
        maker.close()

        fdoc = pdfcore.open_document(form_path)
        fields = pdfcore.page_form_fields(fdoc, 0)
        by_name = {f.name: f for f in fields}
        check("表单识别：文本域 + 复选框", len(fields) == 2 and "name" in by_name and "agree" in by_name,
              str([f.name for f in fields]))
        fres = pdfcore.apply_form_values(fdoc, {by_name["name"].xref: "张三丰", by_name["agree"].xref: True})
        check("表单回填：中文文本 + 复选框", fres.ok == 2 and not fres.errors, f"ok={fres.ok} {fres.errors}")
        fpix = pdfcore.render_page_pixmap(fdoc, 0, 840)   # 420pt 宽 → 2 倍像素
        ink = 0
        for y in range(int(60 * 2), min(fpix.height, int(84 * 2))):
            for x in range(int(40 * 2), min(fpix.width, int(320 * 2))):
                r, g, b = fpix.pixel(x, y)
                if r < 120 and g < 120 and b < 120:
                    ink += 1
        check("表单回填：中文外观真的渲染出墨迹", ink > 40, f"{ink} px")
        check("表单回填：文字可提取（读到已填中文）", "张三丰" in fdoc[0].get_text())
        fplain = os.path.join(tmp, "form_out.pdf")
        fwritten, fproblems = pdfcore.export_pages([pdfcore.ExportItem(fdoc, 0)], fplain)
        fprobe = fitz.open(fplain)
        fw = {w.field_name: w for w in fprobe.load_page(0).widgets()}
        check("表单导出：控件与已填值保留",
              fwritten == 1 and not fproblems and len(fw) == 2
              and fw["name"].field_value == "张三丰" and pdfcore._checkbox_checked(fw["agree"].field_value),
              f"widgets={len(fw)} problems={fproblems}")
        fprobe.close()
        pdfcore.close_quietly(fdoc)

        # ---- V5：自动计算（/AA /C 的 AFSimple_Calculate）与导出保留脚本 ----
        calc_path = os.path.join(tmp, "calc.pdf")
        cmaker = fitz.open()
        cpage = cmaker.new_page(width=360, height=240)
        for i, nm in enumerate(("a", "b", "total")):
            cw = fitz.Widget()
            cw.field_type = fitz.PDF_WIDGET_TYPE_TEXT
            cw.field_name = nm
            cw.rect = fitz.Rect(30, 30 + i * 40, 150, 58 + i * 40)
            cw.field_value = "0" if nm == "total" else ""
            cw.text_fontsize = 10
            cpage.add_widget(cw)
        cmaker.save(calc_path)
        cmaker.close()
        cdoc = pdfcore.open_document(calc_path)
        cby = {f.name: f for f in pdfcore.page_form_fields(cdoc, 0)}
        cax = cdoc.get_new_xref()
        cdoc.update_object(cax, "<<>>")
        cdoc.xref_set_key(cax, "S", "/JavaScript")
        cdoc.xref_set_key(cax, "JS", r'(AFSimple_Calculate\("SUM", new Array \("a", "b"\)\);)')
        cdoc.xref_set_key(int(cby["total"].xref), "AA", f"<</C {cax} 0 R>>")
        cdoc.xref_set_key(cdoc.pdf_catalog(), "AcroForm/CO", f"[{int(cby['total'].xref)} 0 R]")
        cr = pdfcore.apply_form_values(cdoc, {cby["a"].xref: "1.5", cby["b"].xref: "2.5"})
        cvals = {f.name: f.value for f in pdfcore.page_form_fields(cdoc, 0)}
        check("自动计算：a=1.5 + b=2.5 → total=4", cr.ok == 3 and cvals.get("total") == "4",
              f"ok={cr.ok} total={cvals.get('total')!r}")
        cout = os.path.join(tmp, "calc_out.pdf")
        cwritten, cproblems = pdfcore.export_pages([pdfcore.ExportItem(cdoc, 0)], cout)
        cprobe = fitz.open(cout)
        crules = pdfcore.form_calculations(cprobe)
        check("自动计算：导出保留 /AA 脚本与 AcroForm /CO",
              cwritten == 1 and not cproblems and len(crules) == 1
              and crules[0].target == "total" and crules[0].sources == ["a", "b"]
              and cprobe.xref_get_key(cprobe.pdf_catalog(), "AcroForm/CO")[0] == "array",
              f"rules={crules} problems={cproblems}")
        cprobe.close()
        pdfcore.close_quietly(cdoc)

        tpls = default_templates()
        nup_path = os.path.join(tmp, "nup.pdf")
        nup_doc, sheets = pdfcore.build_nup_document(
            tpls[0], [pdfcore.ExportItem(doc, 0), pdfcore.ExportItem(doc, 0)])
        check("拼版 2 页 → 1 张", sheets == 1, f"{tpls[0].name}")
        pdfcore.save_new_document(nup_doc, nup_path)
        pdfcore.close_quietly(nup_doc)
        check("拼版结果落盘", os.path.isfile(nup_path))

        locked = os.path.join(tmp, "locked.pdf")
        opts = pdfcore.SaveOptions(user_pw="open123", owner_pw="owner456", forbid_copy=True)
        pdfcore.export_pages([pdfcore.ExportItem(doc, 0)], locked, opts)
        probe = fitz.open(locked)
        check("加密：需要打开密钥", probe.needs_pass)
        auth = probe.authenticate("open123")
        check("加密：用户密钥可用", auth > 0, f"auth={auth}")
        can_copy = bool(probe.permissions & fitz.PDF_PERM_COPY)
        check("加密：禁止复制已生效", not can_copy, f"permissions={probe.permissions}")
        probe.close()

        pdfcore.close_quietly(doc)
        lines.append(f"耗时 {time.time() - started:.2f}s")
    except Exception:  # noqa: BLE001
        failures += 1
        lines.append("[FAIL] 自检过程抛异常")
        lines.extend(traceback.format_exc().splitlines())
    finally:
        lines.append("")
        lines.append("结论：" + ("全部通过" if failures == 0 else f"{failures} 项失败"))
        try:
            with open(report_path, "w", encoding="utf-8") as handle:
                handle.write("\n".join(lines))
        except OSError:
            pass
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)
    return 0 if failures == 0 else 1