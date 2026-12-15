"""核心层自检（不启动 GUI）：涂黑是否真删除、旋转、加密、拼版、撤销。

运行：.venv\\Scripts\\python.exe tests\\selftest_core.py
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import fitz  # noqa: E402

from pdfmodify import pdfcore  # noqa: E402
from pdfmodify.templates import load_templates  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
TMP = tempfile.mkdtemp(prefix="pdfmodify_core_")

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def ink_ratio(page: fitz.Page, rect: fitz.Rect, threshold: int = 128) -> float:
    """区域里"非白"像素占比（threshold 可调，缩小后的细字要用 200）。"""
    pix = page.get_pixmap(clip=rect, dpi=100, alpha=False)
    dark = 0
    total = pix.width * pix.height
    samples = pix.samples
    for i in range(0, len(samples), 3):
        if (samples[i] < threshold or samples[i + 1] < threshold
                or samples[i + 2] < threshold):
            dark += 1
    return dark / max(1, total)


def mean_luma(page: fitz.Page, rect: fitz.Rect) -> float:
    pix = page.get_pixmap(clip=rect, dpi=72, alpha=False)
    s = pix.samples
    total = max(1, len(s))
    return sum(s) / total / 255.0


# --------------------------------------------------------------------------- #
def test_open() -> None:
    print("\n[打开 / 页数]")
    doc = pdfcore.open_document(os.path.join(SAMPLES, "sample_A.pdf"))
    check("打开 sample_A 得到 5 页", doc.page_count == 5, str(doc.page_count))
    w, h = pdfcore.page_size_pt(doc, 0)
    check("页面尺寸接近 A4", abs(w - 595) < 3 and abs(h - 842) < 3, f"{w:.1f}x{h:.1f}")
    pix = pdfcore.render_page_pixmap(doc, 0, 600)
    check("按宽渲染 600px", pix.width == 600, f"{pix.width}x{pix.height}")
    doc.close()


def test_redact_text() -> None:
    print("\n[真涂黑：文字]")
    doc = pdfcore.open_document(os.path.join(SAMPLES, "sample_A.pdf"))
    page = doc[1]
    hits = page.search_for("MARKER-A-002")
    check("涂黑前能搜到 MARKER-A-002", bool(hits), str(hits[:1]))
    rect = hits[0]
    target = fitz.Rect(rect.x0 - 2, rect.y0 - 2, rect.x1 + 2, rect.y1 + 2)

    outcome = pdfcore.redact_region(doc, 1, target)
    check("redact_region 返回 ok", outcome.ok, outcome.reason)
    check("未整页栅格化", not outcome.rasterized, outcome.reason)

    page = doc.load_page(1)
    left = page.search_for("MARKER-A-002")
    check("涂黑后搜不到 MARKER-A-002（内容已删除）", not left, str(left))
    check("同页其它文字仍在", bool(page.search_for("stays visible")))
    check("涂黑区像素是黑的", ink_ratio(page, target) > 0.85,
          f"{ink_ratio(page, target):.2f}")

    # 提取文本里也不该再有
    text = page.get_text()
    check("文本层已无该标记", "MARKER-A-002" not in text)
    doc.close()


def test_redact_scan() -> None:
    print("\n[真涂黑：扫描件（整页位图）]")
    doc = pdfcore.open_document(os.path.join(SAMPLES, "sample_C_scan.pdf"))
    page = doc[0]
    before = mean_luma(page, page.rect)
    rect = fitz.Rect(40, 55, 400, 95)
    outcome = pdfcore.redact_region(doc, 0, rect)
    check("扫描件涂黑 ok", outcome.ok, outcome.reason)
    page = doc.load_page(0)
    after = mean_luma(page, page.rect)
    check("整页没被抹白（区外仍有内容）", after > before * 0.7, f"{before:.3f} -> {after:.3f}")
    check("涂黑区是黑的", ink_ratio(page, rect) > 0.9, f"{ink_ratio(page, rect):.2f}")
    lower = fitz.Rect(40, 200, 500, 400)
    check("下方内容还在", ink_ratio(page, lower) > 0.001, f"{ink_ratio(page, lower):.4f}")
    doc.close()


def test_rotated_redact() -> None:
    print("\n[真涂黑：带 /Rotate 的页面]")
    doc = pdfcore.open_document(os.path.join(SAMPLES, "sample_B.pdf"))
    page = doc[1]
    check("第 2 页自带 /Rotate=90", page.rotation == 90, str(page.rotation))
    # 页面视觉尺寸（旋转后）
    visual = page.rect
    target = fitz.Rect(visual.x0 + 40, visual.y0 + 60, visual.x1 - 60, visual.y0 + 110)
    outcome = pdfcore.redact_region(doc, 1, target)
    check("旋转页涂黑 ok", outcome.ok, outcome.reason)
    page = doc.load_page(1)
    check("旋转页涂黑区命中（视觉坐标）", ink_ratio(page, target) > 0.85,
          f"{ink_ratio(page, target):.2f}")
    doc.close()


def test_export_rotation_and_merge() -> None:
    print("\n[导出：顺序 / 合并 / 追加旋转]")
    doc_a = pdfcore.open_document(os.path.join(SAMPLES, "sample_A.pdf"))
    doc_b = pdfcore.open_document(os.path.join(SAMPLES, "sample_B.pdf"))
    items = [
        pdfcore.ExportItem(doc_b, 0, 90),      # B 横版再右转 90
        pdfcore.ExportItem(doc_a, 2, 0),
        pdfcore.ExportItem(doc_a, 0, 180),
        pdfcore.ExportItem(doc_b, 1, 0),      # 自带 /Rotate=90
    ]
    out = os.path.join(TMP, "merge.pdf")
    written, problems = pdfcore.export_pages(items, out)
    check("写入 4 页", written == 4, str(written))
    check("无问题", not problems, str(problems))

    result = fitz.open(out)
    check("输出 4 页", result.page_count == 4, str(result.page_count))
    check("第 1 页 /Rotate=90", result[0].rotation == 90, str(result[0].rotation))
    check("第 3 页 /Rotate=180", result[2].rotation == 180, str(result[2].rotation))
    check("第 4 页保留源 90", result[3].rotation == 90, str(result[3].rotation))
    result.close()
    doc_a.close()
    doc_b.close()


def test_encryption() -> None:
    print("\n[加密：打开密钥 / 编辑密钥]")
    doc = pdfcore.open_document(os.path.join(SAMPLES, "sample_A.pdf"))
    items = [pdfcore.ExportItem(doc, 0, 0), pdfcore.ExportItem(doc, 1, 0)]

    out = os.path.join(TMP, "enc_user.pdf")
    options = pdfcore.SaveOptions(user_pw="open123", forbid_modify=True, forbid_copy=True)
    pdfcore.export_pages(items, out, options)
    enc = fitz.open(out)
    check("文件需要密码", enc.needs_pass, str(enc.needs_pass))
    code = enc.authenticate("open123")
    check("用打开密钥认证返回 user 权限(2)", code == 2, f"code={code}")
    check("禁止修改已生效", not (enc.permissions & fitz.PDF_PERM_MODIFY),
          str(enc.permissions))
    check("禁止复制已生效", not (enc.permissions & fitz.PDF_PERM_COPY))
    check("仍可打印", bool(enc.permissions & fitz.PDF_PERM_PRINT))
    enc.close()

    out2 = os.path.join(TMP, "enc_both.pdf")
    pdfcore.export_pages(items, out2, pdfcore.SaveOptions(user_pw="u1", owner_pw="o1",
                                                          forbid_print=True))
    enc = fitz.open(out2)
    code = enc.authenticate("o1")
    check("owner 密钥认证返回 owner 权限(4/6)", code in (4, 6), f"code={code}")
    enc.close()

    # 只给编辑密钥（没有打开密钥）
    out3 = os.path.join(TMP, "enc_owneronly.pdf")
    pdfcore.export_pages(items, out3, pdfcore.SaveOptions(owner_pw="o2"))
    enc = fitz.open(out3)
    check("只填编辑密钥：打开不需要密码", not enc.needs_pass)
    check("只填编辑密钥：owner 认证通过", enc.authenticate("o2") in (4, 6),
          str(enc.authenticate("o2")))
    enc.close()

    # 不填密钥：不加密
    out4 = os.path.join(TMP, "enc_none.pdf")
    opts = pdfcore.SaveOptions()
    pdfcore.export_pages(items, out4, opts)
    enc = fitz.open(out4)
    check("不填密钥：文件未加密", not enc.needs_pass)
    enc.close()
    doc.close()


def test_nup() -> None:
    print("\n[拼版 N-up]")
    tpls = load_templates()
    tpl = next(t for t in tpls if t.id == "invoice_2x2")
    doc = pdfcore.open_document(os.path.join(SAMPLES, "sample_A.pdf"))
    items = [pdfcore.ExportItem(doc, i, 0) for i in range(5)]
    sheet_doc, sheets = pdfcore.build_nup_document(tpl, items)
    check("5 页 2×2 → 2 张", sheets == 2, str(sheets))
    w, h = sheet_doc[0].rect.width, sheet_doc[0].rect.height
    check("内置模板只有发票 2×2 一个", len(tpls) == 1, f"{len(tpls)} 个")
    check("拼版页为 A4 横向", abs(w - 841.89) < 1 and abs(h - 595.28) < 1, f"{w:.1f}x{h:.1f}")
    check("模板带纸张与方向", (tpl.paper, tpl.orientation) == ("A4", "landscape"),
          f"{tpl.paper}/{tpl.orientation}")

    cw, ch = tpl.cell_size()
    m = tpl.margin_mm * 72 / 25.4
    gap_x = tpl.gap_x_mm * 72 / 25.4
    gap_y = tpl.gap_y_mm * 72 / 25.4
    cells = [(m, m), (m + cw + gap_x, m), (m, m + ch + gap_y), (m + cw + gap_x, m + ch + gap_y)]
    for i, (cx, cy) in enumerate(cells):
        cell = fitz.Rect(cx + 6, cy + 6, cx + cw - 6, cy + ch - 6)
        ratio = ink_ratio(sheet_doc[0], cell, 200)
        check(f"第 1 张 第 {i + 1} 格有内容", ratio > 0.002, f"{ratio:.4f}")
    check("第 1 张 4 格都放了页", "Page 4" in sheet_doc[0].get_text())
    check("第 2 张只有 1 页（不补空白）", "Page 5" in sheet_doc[1].get_text()
          and "Page 6" not in sheet_doc[1].get_text())
    rest = fitz.Rect(m + cw + gap_x + 6, m + ch + gap_y + 6,
                     m + cw + gap_x + cw - 6, m + ch + gap_y + ch - 6)
    check("第 2 张其余格子为空", ink_ratio(sheet_doc[1], rest, 200) < 0.001,
          f"{ink_ratio(sheet_doc[1], rest, 200):.4f}")

    out = os.path.join(TMP, "nup.pdf")
    pdfcore.save_new_document(sheet_doc, out)
    check("拼版结果可保存", os.path.getsize(out) > 1000)
    sheet_doc.close()
    doc.close()


def test_snapshot_restore() -> None:
    print("\n[标密撤销：单页快照]")
    doc = pdfcore.open_document(os.path.join(SAMPLES, "sample_A.pdf"))
    snap = os.path.join(TMP, "snap.pdf")
    pdfcore.snapshot_page(doc, 0, snap)
    page = doc[0]
    rect = page.search_for("MARKER-A-001")[0]
    pdfcore.redact_region(doc, 0, fitz.Rect(rect.x0 - 2, rect.y0 - 2, rect.x1 + 2, rect.y1 + 2))
    check("涂黑后搜不到", not doc.load_page(0).search_for("MARKER-A-001"))
    pdfcore.restore_page(doc, 0, snap)
    check("还原后又能搜到", bool(doc.load_page(0).search_for("MARKER-A-001")))
    check("页数不变", doc.page_count == 5, str(doc.page_count))
    doc.close()


def test_model_ops() -> None:
    print("\n[模型：排序 / 删除 / 撤销]")
    from pdfmodify.model import Model
    model = Model()
    info, refs = model.open_document(os.path.join(SAMPLES, "sample_A.pdf"))
    model.insert_refs(refs, 0)
    check("导入 5 页", len(model.pages) == 5)
    first_uid = model.pages[0].uid
    with model.edit("移动"):
        model.move_refs([first_uid], 4)
    check("移动后原第 1 页在第 5 位", model.pages[4].uid == first_uid)
    model.undo()
    check("撤销后回到第 1 位", model.pages[0].uid == first_uid)
    model.redo()
    check("重做后又到第 5 位", model.pages[4].uid == first_uid)
    model.undo()

    with model.edit("旋转"):
        model.rotate_refs([model.pages[0].uid], 90)
    check("旋转 90 记在模型里", model.pages[0].rotate == 90)
    check("显示尺寸已交换", model.display_size(model.pages[0])[0]
          > model.display_size(model.pages[0])[1])

    with model.edit("删除"):
        model.remove_refs([model.pages[0].uid])
    check("删除后 4 页", len(model.pages) == 4)
    model.undo()
    check("撤销删除后 5 页", len(model.pages) == 5)
    model.close_all()


def main() -> None:
    test_open()
    test_redact_text()
    test_redact_scan()
    test_rotated_redact()
    test_export_rotation_and_merge()
    test_encryption()
    test_nup()
    test_snapshot_restore()
    test_model_ops()

    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        for name in FAIL:
            print("  失败：", name)
        sys.exit(1)


if __name__ == "__main__":
    main()