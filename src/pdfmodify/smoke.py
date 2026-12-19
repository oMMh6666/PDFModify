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