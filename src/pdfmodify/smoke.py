"""打包后的核心层自检（只由 `PDFModify.exe --smoke` 调用）。

打包版没有控制台，所以结果写到报告文件里。这个自检跑的是真正会用的
PyMuPDF/MuPDF：渲染、真涂黑、导出、拼版、AES-256 加密。
"""

from __future__ import annotations

import math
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

        # ---- V8：文本块在位编辑（中文子集字体嵌入 + 原位替换）----
        edit_doc = fitz.open()
        edit_page = edit_doc.new_page(width=400, height=200)
        edit_page.insert_text((40, 60), "EDIT-OLD 原文", fontname="china-s", fontsize=14)
        edit_raw = edit_page.get_text("rawdict")
        edit_bi = next(i for i, b in enumerate(edit_raw["blocks"]) if b.get("type", 0) == 0)
        edit_info = pdfcore.text_block_info(edit_doc, 0, edit_bi)
        changed, _emsg = pdfcore.replace_text_block(
            edit_doc, 0, edit_bi, "EDIT-NEW 新文字", expected_text=edit_info.text)
        edit_text = edit_doc[0].get_text()
        check("文本块在位编辑：中文旧文字移除、新文字原位写回",
              changed and "EDIT-NEW" in edit_text and "新文字" in edit_text
              and "EDIT-OLD" not in edit_text and "原文" not in edit_text,
              repr(edit_text))
        edit_doc.close()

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

        # ---- V5.2：标注叠加（不改原内容、支持 4 种形状、导出保留）----
        adoc = pdfcore.open_document(plain)
        before_text = adoc[0].get_text()
        acount = pdfcore.apply_page_annotations(adoc, 0, [
            {"shape": "rect", "rect": (30, 30, 200, 90), "color": "#E53935", "width": 3.0,
             "rotation": 15, "pivot": (115, 60)},
            {"shape": "ellipse", "rect": (220, 30, 360, 90), "color": "#1E88E5", "width": 3.0,
             "rotation": 20, "pivot": (290, 60)},
            {"shape": "arrow", "p1": (30, 120), "p2": (180, 150), "color": "#43A047", "width": 3.0,
             "rotation": 20, "pivot": (105, 135)},
            {"shape": "text", "pos": (30, 190), "text": "标注测试", "color": "#E53935", "width": 3.0,
             "rotation": 30, "pivot": (54, 197.8)},
        ])
        after_text = adoc[0].get_text()
        check("标注：4 种形状叠加到页面上方", acount == 4, f"count={acount}")
        check("标注：原 PDF 文字保留", "KEEP-THIS-LINE" in after_text
              and all(line in after_text for line in before_text.splitlines() if line.strip()))
        arot_ok = False
        arot_dir = None
        for blk in adoc[0].get_text("dict").get("blocks", []):
            if blk.get("type") != 0:
                continue
            for ln in blk.get("lines", []):
                txt = "".join(sp.get("text", "") for sp in ln.get("spans", []))
                if "标注测试" in "".join(txt.split()):
                    arot_dir = ln.get("dir", (1, 0))
                    arot_ok = (abs(float(arot_dir[0]) - math.cos(math.radians(30))) < 0.03
                               and abs(float(arot_dir[1]) - math.sin(math.radians(30))) < 0.03)
        check("标注：旋转 30° 的文本导出朝向正确", arot_ok, f"dir={arot_dir}")
        apix = pdfcore.render_page_pixmap(adoc, 0, 800)
        red = 0
        for y in range(0, apix.height, 2):
            for x in range(0, apix.width, 2):
                r_, g_, b_ = apix.pixel(x, y)
                if r_ > 160 and g_ < 120 and b_ < 120:
                    red += 1
        check("标注：渲染出红色标注", red > 30, f"{red} px")
        aout = os.path.join(tmp, "annot_out.pdf")
        awritten, aproblems = pdfcore.export_pages([pdfcore.ExportItem(adoc, 0)], aout)
        aprobe = fitz.open(aout)
        check("标注：导出后保留（标注文字 + 原文字都在）",
              awritten == 1 and not aproblems
              and "标注测试" in "".join(aprobe.load_page(0).get_text().split())
              and "KEEP-THIS-LINE" in aprobe.load_page(0).get_text(),
              f"written={awritten} problems={aproblems}")
        aprobe.close()
        pdfcore.close_quietly(adoc)

        # ---- V8.1：标注逐字字体/加粗/倾斜 ----
        fdoc = pdfcore.open_document(plain)
        fstyles = ([{"font": "Arial", "bold": True, "italic": True}] * 5
                   + [{"font": "Times New Roman", "bold": True, "italic": False}] * 5)
        fcount = pdfcore.apply_page_annotations(fdoc, 0, [{
            "shape": "text", "pos": (30, 230), "text": "HelloWorld",
            "color": "#E53935", "width": 3.0, "char_styles": fstyles,
        }])
        fspans = []
        for blk in fdoc[0].get_text("dict").get("blocks", []):
            if blk.get("type") != 0:
                continue
            for ln in blk.get("lines", []):
                line_spans = ln.get("spans", [])
                line_txt = "".join(sp.get("text", "") for sp in line_spans)
                if "HelloWorld" in "".join(line_txt.split()):
                    fspans.extend(line_spans)
        ffnames = [sp.get("font", "") for sp in fspans]
        check("标注逐字字体：Arial 粗斜体 + Times New Roman 粗体分别嵌入",
              fcount == 1
              and any("Arial" in n and "Bold" in n and "Italic" in n for n in ffnames)
              and any("TimesNewRoman" in n and "Bold" in n for n in ffnames),
              f"count={fcount} fonts={ffnames}")
        pdfcore.close_quietly(fdoc)

        # ---- V6.2：签名 PNG（透明通道 + 任意角旋转，依赖随包携带的 Pillow）----
        sign_path = os.path.join(tmp, "sign.png")
        from PIL import Image

        simg = Image.new("RGBA", (100, 50), (0, 0, 0, 0))
        for sy in range(50):
            for sx in range(100):
                if sx < 50:
                    simg.putpixel((sx, sy), (230, 30, 30, 255))
                else:
                    simg.putpixel((sx, sy), (30, 60, 230, 255))
        simg.save(sign_path, format="PNG")
        from .signature import import_signature_png, list_signature_files
        sig_dir = os.path.join(tmp, "signature")
        sig_saved, sig_err = import_signature_png(sign_path, sig_dir)
        check("签名：PNG 保存到 signature 目录并可列出",
              bool(sig_saved) and not sig_err
              and os.path.dirname(sig_saved) == os.path.abspath(sig_dir)
              and list_signature_files(sig_dir) == [sig_saved],
              f"saved={os.path.basename(sig_saved)} err={sig_err!r}")
        sdoc = pdfcore.open_document(plain)
        scount = pdfcore.apply_page_annotations(sdoc, 0, [{
            "shape": "image", "image_path": sign_path,
            "rect": (160, 120, 240, 160), "pivot": (200, 140), "rotation": 30,
        }])
        simgs = sdoc[0].get_images(full=True)
        check("签名：带透明通道 PNG 图片叠加成功",
              scount == 1 and len(simgs) >= 1 and any(info[1] for info in simgs),
              f"count={scount} smask={any(info[1] for info in simgs)}")
        spix = pdfcore.render_page_pixmap(sdoc, 0, 800)   # 页面 400pt 宽 → 2 倍像素
        # 在旋转后的局部 x 轴左侧取样（原图左半为红色）
        rad = math.radians(30)
        px_s = int(round((200 - 12 * math.cos(rad)) * 2))
        py_s = int(round((140 - 12 * math.sin(rad)) * 2))
        sr, sg, sb = spix.pixel(min(max(px_s, 0), spix.width - 1),
                                min(max(py_s, 0), spix.height - 1))
        check("签名：旋转 30° 后红色半区渲染正确", sr > 170 and sg < 110 and sb < 110,
              f"pixel=({sr},{sg},{sb})")
        pdfcore.close_quietly(sdoc)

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

        # ---- V7.1：确认懒加载的界面模块已打进 exe（漏打会导致设置签名/打印预览等菜单打不开）----
        try:
            from . import dialogs as _dialogs
            from . import printpreview as _printpreview
            check("懒加载界面模块已打包（dialogs / printpreview）",
                  hasattr(_dialogs, "SignatureDialog")
                  and hasattr(_dialogs, "signature_preview_pixmap")
                  and hasattr(_printpreview, "PrintPreviewDialog"))
        except Exception as exc:  # noqa: BLE001
            check("懒加载界面模块已打包（dialogs / printpreview）", False, repr(exc))

        # ---- V7.3：水印模块懒加载打包 + 透明矢量水印叠加 ----
        try:
            from . import watermarks as _watermarks
            check("懒加载水印模块已打包（watermarks）",
                  hasattr(_watermarks, "WatermarkDialog")
                  and not hasattr(_watermarks, "WatermarkWorker")
                  and hasattr(_watermarks, "WatermarkConfig")
                  and _watermarks.WATERMARK_DEFAULT_COLOR == "#808080")
        except Exception as exc:  # noqa: BLE001
            check("懒加载水印模块已打包（watermarks）", False, repr(exc))
        try:
            wdoc = pdfcore.open_document(plain)
            wpages, wtiles = pdfcore.apply_watermark_pages(wdoc, [0], {
                "text": "内部资料", "color": "#808080", "opacity": 0.25,
                "angle": -45.0, "density": 50, "size": 36, "bold": True,
            })
            check("水印：斜向铺满矢量文字叠加成功",
                  wpages == 1 and wtiles >= 4 and "内部资料" in wdoc[0].get_text(),
                  f"pages={wpages} tiles={wtiles}")
            pdfcore.close_quietly(wdoc)
        except Exception as exc:  # noqa: BLE001
            check("水印：斜向铺满矢量文字叠加成功", False, repr(exc))

        # ---- V7.7：拖入图片（JPG/PNG/BMP/TIFF）真实格式校验与转 PDF 页 ----
        try:
            from PIL import Image
            img_ok = True
            img_detail = []
            for ext, fmt in ((".jpg", "JPEG"), (".png", "PNG"),
                             (".bmp", "BMP"), (".tiff", "TIFF")):
                img_path = os.path.join(tmp, f"smoke{ext}")
                mode = "RGBA" if fmt == "PNG" else "RGB"
                Image.new(mode, (120, 80), (30, 120, 210, 128)[:4 if mode == "RGBA" else 3]).save(
                    img_path, format=fmt)
                kind = pdfcore.inspect_import_file(img_path)
                idoc = pdfcore.open_image_document(img_path)
                wm_ok = idoc.page_count == 1 and len(idoc[0].get_images()) >= 1
                img_ok = img_ok and kind == "image" and wm_ok
                img_detail.append(f"{ext}:{idoc.page_count}p")
                pdfcore.close_quietly(idoc)
            fake_pdf = os.path.join(tmp, "fake_img.pdf")
            Image.new("RGB", (20, 20), (1, 2, 3)).save(fake_pdf, format="PNG")
            fake_rejected = False
            try:
                pdfcore.open_document(fake_pdf)
            except pdfcore.PdfError:
                fake_rejected = True
            check("图片拖入：JPG/PNG/BMP/TIFF 转 PDF 页 + 伪装 PDF 被拒",
                  img_ok and fake_rejected, " ".join(img_detail))
        except Exception as exc:  # noqa: BLE001
            check("图片拖入：JPG/PNG/BMP/TIFF 转 PDF 页 + 伪装 PDF 被拒", False, repr(exc))

        # ---- V7.6：提取对话框（单页 / 整体两种模式）已随 dialogs 打包 ----
        try:
            from . import dialogs as _dialogs_v76
            check("提取对话框已打包（ExtractDialog / 现代文件夹选择器）",
                  hasattr(_dialogs_v76, "ExtractDialog")
                  and hasattr(_dialogs_v76, "pick_folder_modern")
                  and hasattr(_dialogs_v76.ExtractDialog, "MODE_SINGLE")
                  and hasattr(_dialogs_v76.ExtractDialog, "MODE_WHOLE"))
        except Exception as exc:  # noqa: BLE001
            check("提取对话框已打包（ExtractDialog / 现代文件夹选择器）", False, repr(exc))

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