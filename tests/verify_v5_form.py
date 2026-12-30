"""V5 表单填写自检：核心层（读取 / 中文回填 / 外观渲染 / 导出保留控件 / 撤销重做）
+ 界面层（入口 / 画布内联编辑 / 复选框点击 / 应用 / 退出 / 保存自动应用），
并回归 V5 新交互：含可填表单的 PDF 双击页面进入填写模式；普通 PDF 双击无动作；涂黑只能从工具栏/菜单进入。

运行：.venv\\Scripts\\python.exe tests\\verify_v5_form.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QGraphicsProxyWidget, QLineEdit, QMenu, QPlainTextEdit, QToolBar,
)

from pdfmodify import pdfcore  # noqa: E402
from pdfmodify.mainwindow import MainWindow, SaveDialog  # noqa: E402
from pdfmodify.model import Model  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
SHOTS = os.path.join(HERE, "shots")
TMP = tempfile.mkdtemp(prefix="pdfmodify_v5_form_")

SRC = os.path.join(SAMPLES, "差旅报销单-示例.pdf")
if not os.path.exists(SRC):
    sys.path.insert(0, HERE)
    from make_form_samples import ensure_samples
    SRC, _ = ensure_samples()

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def shot(widget, name: str) -> str:
    os.makedirs(SHOTS, exist_ok=True)
    path = os.path.join(SHOTS, name)
    widget.grab().save(path)
    print(f"    截图 -> {path}")
    return path


# --------------------------------------------------------------------------- #
# 像素工具：在 144dpi 渲染图里统计某区域的深色像素数（判断"有没有墨迹"）
# --------------------------------------------------------------------------- #
def render(page: fitz.Page, dpi: int = 144) -> fitz.Pixmap:
    z = dpi / 72.0
    return page.get_pixmap(matrix=fitz.Matrix(z, z), alpha=False)


def dark_pixels(pix: fitz.Pixmap, rect_pt, dpi: int = 144, threshold: int = 120) -> int:
    z = dpi / 72.0
    x0 = max(0, int(rect_pt[0] * z))
    y0 = max(0, int(rect_pt[1] * z))
    x1 = min(pix.width, int(rect_pt[2] * z) + 1)
    y1 = min(pix.height, int(rect_pt[3] * z) + 1)
    n = pix.n
    data = pix.samples
    count = 0
    for y in range(y0, y1):
        row = y * pix.stride
        for x in range(x0, x1):
            p = row + x * n
            if data[p] < threshold and data[p + 1] < threshold and data[p + 2] < threshold:
                count += 1
    return count


def band(rect, frac0: float, frac1: float):
    x0, y0, x1, y1 = rect
    h = y1 - y0
    return (x0, y0 + h * frac0, x1, y0 + h * frac1)


def ink_line_bands(pix: fitz.Pixmap, rect_pt, dpi: int = 144, threshold: int = 120, gap_px: int = 6) -> int:
    """统计区域里被空白隔开的“文字行”条数（每行只要有深色像素就算）。"""
    z = dpi / 72.0
    x0 = max(0, int(rect_pt[0] * z))
    y0 = max(0, int(rect_pt[1] * z))
    x1 = min(pix.width, int(rect_pt[2] * z) + 1)
    y1 = min(pix.height, int(rect_pt[3] * z) + 1)
    n = pix.n
    data = pix.samples
    rows = []
    for y in range(y0, y1):
        row = y * pix.stride
        c = 0
        for x in range(x0, x1):
            p = row + x * n
            if data[p] < threshold and data[p + 1] < threshold and data[p + 2] < threshold:
                c += 1
        rows.append(c)
    bands = 0
    last_ink = -10 ** 6
    for i, c in enumerate(rows):
        if c > 2:
            if i - last_ink >= gap_px:
                bands += 1
            last_ink = i
    return bands


def widget_rects(doc: fitz.Document, page_no: int = 0) -> dict[str, tuple[float, float, float, float]]:
    out = {}
    for f in pdfcore.page_form_fields(doc, page_no):
        out[f.name] = f.rect
    return out


def widget_map(doc: fitz.Document, page_no: int = 0):
    return {w.field_name: w for w in doc.load_page(page_no).widgets()}


# =========================================================================== #
# 一、核心层
# =========================================================================== #
def core_tests() -> None:
    print("== 核心层 ==")
    check("测试样本存在（合成样张 差旅报销单-示例.pdf）", os.path.exists(SRC), SRC)
    orig_size = os.path.getsize(SRC)
    doc = fitz.open(SRC)

    print("\n[1. 识别 AcroForm 字段]")
    check("document_has_forms = True", pdfcore.document_has_forms(doc))
    fields = pdfcore.page_form_fields(doc, 0)
    texts = [f for f in fields if f.kind == "text"]
    boxes = [f for f in fields if f.kind == "checkbox"]
    check("共 18 个控件（14 文本 + 4 复选框）", len(fields) == 18 and len(texts) == 14 and len(boxes) == 4,
          f"总 {len(fields)} / 文本 {len(texts)} / 复选 {len(boxes)}")
    by_name = {f.name: f for f in fields}
    expected = ["fill_16", "fill_17", "fill_18", "fill_19", "fill_20", "fill_21", "fill_22", "fill_23",
                "undefined", "fill_2", "fill_3", "fill_4", "fill_5", "fill_6",
                "Check Box1", "Check Box2", "Check Box3", "Check Box4"]
    check("字段名齐全", all(n in by_name for n in expected), str([n for n in expected if n not in by_name]))
    tips = {n: by_name[n].tooltip for n in expected}
    tips = {n: "".join(by_name[n].tooltip.split()) for n in expected}   # 原稿提示里有字间距，比较前归一
    check("提示文字正确（申请人/所属部门/职位/联系电话…）",
          tips["fill_16"] == "申请人" and tips["fill_17"] == "所属部门" and tips["fill_18"] == "职位"
          and tips["fill_19"] == "联系电话" and tips["fill_20"] == "出差地点" and tips["fill_21"] == "出差事由"
          and tips["fill_22"] == "计划出发日期" and tips["fill_23"] == "计划返回日期"
          and tips["fill_2"] == "交通费" and tips["fill_3"] == "住宿费" and tips["fill_4"] == "餐饮费"
          and tips["fill_5"] == "其他费用" and tips["fill_6"] == "合计",
          str(tips))
    check("复选框原稿没有提示文字 → 界面用字段名兜底",
          all(by_name[f"Check Box{i}"].label for i in range(1, 5)),
          str([by_name[f"Check Box{i}"].label for i in range(1, 5)]))
    check("fill_21 是多行域",
          by_name["fill_21"].multiline,
          f"multiline={by_name['fill_21'].multiline} maxlen={by_name['fill_21'].maxlen}")
    check("全部可编辑，fill_6 原值 '0'", all(f.editable for f in fields) and by_name["fill_6"].value == "0",
          f"fill_6={by_name['fill_6'].value!r}")
    check("4 个复选框初始都未勾选", all(f.value is False for f in boxes))
    check("undefined 空白字段也在列表里（位于交通工具行）", "undefined" in by_name)

    print("\n[2. 第一次回填：中文 / 数字 / 多行 / 复选框]")
    updates = {
        by_name["fill_16"].xref: "王小明",
        by_name["fill_17"].xref: "研发测试部",
        by_name["fill_18"].xref: "高级工程师",
        by_name["fill_19"].xref: "13800138000",
        by_name["fill_20"].xref: "上海→深圳",
        by_name["fill_21"].xref: "客户现场技术支持\n第二天：现场联调\n第三天：验收",
        by_name["fill_22"].xref: "2026-12-22",
        by_name["fill_23"].xref: "2026-12-25",
        by_name["undefined"].xref: "网约车",
        by_name["fill_2"].xref: "1280",
        by_name["fill_3"].xref: "960",
        by_name["fill_4"].xref: "320",
        by_name["fill_5"].xref: "100",
        by_name["fill_6"].xref: "2660",
        by_name["Check Box1"].xref: True,
        by_name["Check Box3"].xref: True,
    }
    res = pdfcore.apply_form_values(doc, updates)
    check("写入 16 项、无错误", res.ok == 16 and res.changed == 16 and not res.errors,
          f"ok={res.ok} changed={res.changed} errors={res.errors}")
    check("res.pages = [0]", res.pages == [0], str(res.pages))
    wm = widget_map(doc)
    check("字段值读回一致",
          wm["fill_16"].field_value == "王小明" and wm["fill_17"].field_value == "研发测试部"
          and wm["fill_19"].field_value == "13800138000" and wm["fill_20"].field_value == "上海→深圳"
          and wm["fill_21"].field_value == "客户现场技术支持\n第二天：现场联调\n第三天：验收"
          and wm["fill_6"].field_value == "2660" and wm["undefined"].field_value == "网约车",
          f"fill_16={wm['fill_16'].field_value!r} fill_6={wm['fill_6'].field_value!r}")
    check("复选框 Check Box1 / Check Box3 已勾选，2 / 4 仍未勾",
          bool(wm["Check Box1"].field_value) and bool(wm["Check Box3"].field_value)
          and not wm["Check Box2"].field_value and not wm["Check Box4"].field_value,
          str([(k, wm[k].field_value) for k in ("Check Box1", "Check Box2", "Check Box3", "Check Box4")]))

    print("\n[3. 控件底层修补：/Rect 归一、/AP 外观流、嵌入子集字体]")
    bad = []
    for f in fields:
        kind, val = doc.xref_get_key(int(f.xref), "Rect")
        nums = [float(x) for x in val.strip("[]").split()]
        if not (nums[0] < nums[2] and nums[1] < nums[3]):
            bad.append((f.name, nums))
    check("全部 18 个控件 /Rect 已归一（x0<x1 且 y0<y1，原 fill_2/4/5/6 颠倒已修）", not bad, str(bad))
    _, ap = doc.xref_get_key(int(by_name["fill_16"].xref), "AP")
    check("fill_16 有了 /AP 外观", "N" in ap, ap[:60])
    _, da = doc.xref_get_key(int(by_name["fill_16"].xref), "DA")
    check("fill_16 的 /DA 指向嵌入的 PMF_CJK 字体", pdfcore.FORM_FONT_RES in da, da)
    total_font_bytes = 0
    for row in doc.load_page(0).get_fonts(full=True):
        xref_, ext_, ftype_, basefont_, name_, enc_, refname_ = row[:7]
        if pdfcore.FORM_FONT_RES.lower() in (name_ or "").lower() or pdfcore.FORM_FONT_RES.lower() in (basefont_ or "").lower() \
                or pdfcore.FORM_FONT_RES.lower() in (refname_ or "").lower():
            buf = doc.extract_font(xref_)
            total_font_bytes = max(total_font_bytes, len(buf[3] or b""))
    check("子集字体已嵌入且很小（< 60KB）", 0 < total_font_bytes < 60 * 1024, f"{total_font_bytes} bytes")

    out1 = os.path.join(TMP, "filled1.pdf")
    doc.save(out1, garbage=3, deflate=True, encryption=fitz.PDF_ENCRYPT_NONE)
    grow = os.path.getsize(out1) - orig_size
    check("保存后文件体积只增加一点（< 200KB）", -1024 < grow < 200 * 1024, f"原 {orig_size} → {os.path.getsize(out1)}（+{grow}）")

    print("\n[4. 渲染检查：中文/多行/复选框真的看得见，页脚没坏]")
    doc0 = fitz.open(SRC)
    page0, page1 = doc0.load_page(0), doc.load_page(0)
    pix0, pix1 = render(page0), render(page1)
    rects = widget_rects(doc0)
    ink0 = dark_pixels(pix0, rects["fill_16"])
    ink1 = dark_pixels(pix1, rects["fill_16"])
    check("申请人「王小明」区域有墨迹，原空白无墨迹", ink0 <= 2 and ink1 >= 40, f"原 {ink0} px → 填后 {ink1} px")
    check("联系电话「13800138000」数字可见", dark_pixels(pix1, rects["fill_19"]) >= 40,
          f"{dark_pixels(pix1, rects['fill_19'])} px")
    check("交通费「1280」可见", dark_pixels(pix1, rects["fill_2"]) >= 20, f"{dark_pixels(pix1, rects['fill_2'])} px")
    r21 = rects["fill_21"]
    nbands = ink_line_bands(pix1, r21)
    check("多行出差事由渲染出 3 条独立的文字行", nbands == 3, f"识别到 {nbands} 行")
    cb_orig = dark_pixels(pix0, rects["Check Box1"])
    cb_new = dark_pixels(pix1, rects["Check Box1"])
    check("飞机复选框勾上后有可见的勾", cb_new > cb_orig + 8, f"原 {cb_orig} px → 勾后 {cb_new} px")
    cb2_orig = dark_pixels(pix0, rects["Check Box2"])
    cb2_new = dark_pixels(pix1, rects["Check Box2"])
    check("未勾选的高铁框保持原样", abs(cb2_new - cb2_orig) <= 2, f"原 {cb2_orig} px → {cb2_new} px")
    # 页脚（含 "Page 1 / 1"）和页面外框：必须跟原稿一模一样
    foot = (0, page0.rect.height - 42, page0.rect.width, page0.rect.height)
    same_foot = (dark_pixels(pix0, foot) == dark_pixels(pix1, foot))
    check("页脚「Page 1 / 1」等原稿文字未受影响", same_foot,
          f"原 {dark_pixels(pix0, foot)} px / 填后 {dark_pixels(pix1, foot)} px")
    check("原 PDF 的文字仍可提取（含 '差旅报销单'）", "差旅报销单" in page1.get_text(), page1.get_text()[:40].replace("\n", " "))

    print("\n[5. 第二次修改：新汉字（首次子集里没有的字）也要显示]")
    fields2 = pdfcore.page_form_fields(doc, 0)
    by_name2 = {f.name: f for f in fields2}
    res2 = pdfcore.apply_form_values(doc, {by_name2["fill_20"].xref: "乌鲁木齐·鑫诚大厦", by_name2["Check Box1"].xref: False})
    check("再改 2 项（新字 + 取消勾选）", res2.ok == 2 and not res2.errors, f"ok={res2.ok} {res2.errors}")
    out2 = os.path.join(TMP, "filled2.pdf")
    doc.save(out2, garbage=3, deflate=True, encryption=fitz.PDF_ENCRYPT_NONE)
    doc.close()
    doc2 = fitz.open(out2)
    page2 = doc2.load_page(0)
    pix2 = render(page2)
    ink_new = dark_pixels(pix2, rects["fill_20"])
    check("含新字「乌鲁木齐鑫诚」的出差地点可见", ink_new >= 60, f"{ink_new} px")
    check("体积仍只增加一点（两次保存没有把整份字体重复塞进去）",
          os.path.getsize(out2) - orig_size < 260 * 1024, f"+{os.path.getsize(out2) - orig_size} bytes")
    wm2 = widget_map(doc2)
    check("值读回：出差地点已更新、飞机已取消", wm2["fill_20"].field_value == "乌鲁木齐·鑫诚大厦"
          and not pdfcore._checkbox_checked(wm2["Check Box1"].field_value),
          f"{wm2['fill_20'].field_value!r} / {wm2['Check Box1'].field_value!r}")
    cb_after = dark_pixels(pix2, rects["Check Box1"])
    check("取消勾选后飞机框恢复空白", abs(cb_after - cb_orig) <= 2, f"{cb_orig} → {cb_after}")
    doc2.close()

    print("\n[6. 导出（全新文档）保留已填值与中文外观]")
    m = Model()
    _info, refs = m.open_document(SRC)
    m.insert_refs(refs)
    check("model.form_fields = 18 项", len(m.form_fields(refs[0])) == 18)
    check("model.has_fillable_fields = True", m.has_fillable_fields())
    exp_empty = os.path.join(TMP, "export_original.pdf")
    written, problems = pdfcore.export_pages(m.export_items(), exp_empty)
    edoc = fitz.open(exp_empty)
    ewm = widget_map(edoc)
    check("未填写直接导出：1 页、无问题、18 个控件原样保留", written == 1 and not problems and len(ewm) == 18,
          f"written={written} problems={problems} widgets={len(ewm)}")
    edoc.close()

    mf = {f.name: f for f in m.form_fields(refs[0])}
    r = m.apply_form([(refs[0], {
        mf["fill_16"].xref: "赵敏",
        mf["fill_21"].xref: "第一行\n第二行",
        mf["Check Box2"].xref: True,
    })])
    check("model.apply_form 写入 3 项", r.ok == 3 and r.changed == 3 and not r.errors, f"{r}")
    exp_filled = os.path.join(TMP, "export_filled.pdf")
    written, problems = pdfcore.export_pages(m.export_items(), exp_filled)
    edoc = fitz.open(exp_filled)
    ewm = widget_map(edoc)
    check("导出填写后的 PDF：1 页、无问题、18 控件、值正确",
          written == 1 and not problems and len(ewm) == 18 and ewm["fill_16"].field_value == "赵敏"
          and ewm["fill_21"].field_value == "第一行\n第二行" and bool(ewm["Check Box2"].field_value),
          f"problems={problems} widgets={len(ewm)} fill_16={ewm.get('fill_16') and ewm['fill_16'].field_value!r}")
    epix = render(edoc.load_page(0))
    check("导出 PDF 渲染出中文（导出页同样嵌入字体）", dark_pixels(epix, rects["fill_16"]) >= 25 and dark_pixels(epix, rects["Check Box2"]) > 8,
          f"fill_16={dark_pixels(epix, rects['fill_16'])} px")
    check("导出 PDF 保留原页面内容与页脚", "差旅报销单" in edoc.load_page(0).get_text() and dark_pixels(epix, foot) > 0)
    edoc.close()

    print("\n[7. 撤销 / 重做（整份文档快照，控件不能丢）]")
    mu = Model()
    _info, urefs = mu.open_document(SRC)
    mu.insert_refs(urefs)
    uf = {f.name: f for f in mu.form_fields(urefs[0])}
    mu.apply_form([(urefs[0], {uf["fill_16"].xref: "张三", uf["fill_21"].xref: "第一行\n第二行",
                               uf["Check Box1"].xref: True})])
    check("填写后 can_undo=True", mu.can_undo())
    label = mu.undo()
    uf_after = mu.form_fields(urefs[0])
    ubm = widget_map(mu.doc_of(urefs[0]))
    check(f"撤销（{label}）后字段回到原空白、18 控件仍在",
          len(uf_after) == 18 and ubm["fill_16"].field_value == "" and ubm["fill_21"].field_value == ""
          and not bool(ubm["Check Box1"].field_value),
          f"fill_16={ubm['fill_16'].field_value!r} fill_21={ubm['fill_21'].field_value!r}")
    mu.redo()
    ubm = widget_map(mu.doc_of(urefs[0]))
    check("重做后值恢复、中文外观仍在（渲染有墨迹）",
          ubm["fill_16"].field_value == "张三" and ubm["fill_21"].field_value == "第一行\n第二行"
          and bool(ubm["Check Box1"].field_value)
          and dark_pixels(render(mu.doc_of(urefs[0]).load_page(0)), rects["fill_16"]) >= 25)
    # 撤销后的导出也不丢控件
    mu.undo()
    exp_undo = os.path.join(TMP, "export_after_undo.pdf")
    _, pr = pdfcore.export_pages(mu.export_items(), exp_undo)
    edoc = fitz.open(exp_undo)
    check("撤销后导出仍是 18 控件", not pr and len(widget_map(edoc)) == 18, str(pr))
    edoc.close()
    mu.close_all()

    print("\n[8. 带表单文档的涂黑：撤销不能把表单撤销没了]")
    mr = Model()
    _info, rr = mr.open_document(SRC)
    mr.insert_refs(rr)
    rf = {f.name: f for f in mr.form_fields(rr[0])}
    mr.apply_form([(rr[0], {rf["fill_16"].xref: "李四"})])
    # 在页面下部空白区涂一块（不压字段、尺寸够大）
    oc = mr.apply_redactions(rr[0], [(60, 700, 220, 750)])
    check("涂黑成功", bool(oc) and oc[0].ok, str(oc))
    rm_after = widget_map(mr.doc_of(rr[0]))
    check("涂黑后 18 个控件和已填值都还在", len(rm_after) == 18 and rm_after["fill_16"].field_value == "李四",
          f"widgets={len(rm_after)} fill_16={rm_after.get('fill_16') and rm_after['fill_16'].field_value!r}")
    mr.undo()
    rm_undo = widget_map(mr.doc_of(rr[0]))
    check("撤销涂黑：控件与已填值依旧完好（走整份文档快照）",
          len(rm_undo) == 18 and rm_undo["fill_16"].field_value == "李四",
          f"widgets={len(rm_undo)} fill_16={rm_undo.get('fill_16') and rm_undo['fill_16'].field_value!r}")
    mr.undo()
    rm_undo2 = widget_map(mr.doc_of(rr[0]))
    check("再撤销表单填写：回到空白、控件仍在", len(rm_undo2) == 18 and rm_undo2["fill_16"].field_value == "")
    mr.close_all()

    print("\n[9. 边界：多次重复填写同一字段 / 只读与不支持类型 / 非表单 PDF]")
    mb = Model()
    _info, brefs = mb.open_document(SRC)
    mb.insert_refs(brefs)
    bf = {f.name: f for f in mb.form_fields(brefs[0])}
    r1 = mb.apply_form([(brefs[0], {bf["fill_17"].xref: "一部"})])
    r2 = mb.apply_form([(brefs[0], {bf["fill_17"].xref: "二部"})])
    r3 = mb.apply_form([(brefs[0], {bf["fill_17"].xref: "二部"})])
    check("连续改同一字段：两次写入成功，值没变时 0 改动",
          r1.ok == 1 and r2.ok == 1 and r3.ok == 0 and not r3.errors, f"{r1.ok}/{r2.ok}/{r3.ok}")
    check("最终值 = 二部", widget_map(mb.doc_of(brefs[0]))["fill_17"].field_value == "二部")
    mb.close_all()

    mob = Model()
    _info, orefs = mob.open_document(os.path.join(SAMPLES, "sample_A.pdf"))
    mob.insert_refs(orefs)
    check("普通 PDF：has_fillable_fields = False、form_fields 为空",
          not mob.has_fillable_fields() and mob.form_fields(orefs[0]) == [])
    mob.close_all()

    print("\n[10. 较长文本（100 个字符）也能写入并显示]")
    ms = Model()
    _info, srefs = ms.open_document(SRC)
    ms.insert_refs(srefs)
    sf = {f.name: f for f in ms.form_fields(srefs[0])}
    long_text = "很长的出差事由说明文字" * 10
    rs = ms.apply_form([(srefs[0], {sf["fill_21"].xref: long_text})])
    sv = widget_map(ms.doc_of(srefs[0]))["fill_21"].field_value
    check("长文本写入成功且不报错", rs.ok == 1 and not rs.errors and sv == long_text,
          f"ok={rs.ok} len={len(sv)} errors={rs.errors}")
    if sf["fill_21"].multiline:
        lp = render(ms.doc_of(srefs[0]).load_page(0))
        nb = ink_line_bands(lp, rects["fill_21"])
        check("长文本自动折行成多行（≥ 3 行）", nb >= 3, f"{nb} 行")
    ms.close_all()

    print("\n[11. 自动计算：合计字段随上方费用求和，导出后保留脚本与计算顺序]")
    mc = Model()
    _info, crefs = mc.open_document(SRC)
    mc.insert_refs(crefs)
    cdoc = mc.doc_of(crefs[0])
    crules = pdfcore.form_calculations(cdoc)
    check("读出原 PDF 的计算规则：fill_6 = SUM(fill_2..fill_5)",
          len(crules) == 1 and crules[0].target == "fill_6" and crules[0].kind == "SUM"
          and crules[0].sources == ["fill_2", "fill_3", "fill_4", "fill_5"], f"{crules}")
    cf = {f.name: f for f in mc.form_fields(crefs[0])}
    rcalc = mc.apply_form([(crefs[0], {cf["fill_2"].xref: "100", cf["fill_3"].xref: "200",
                                       cf["fill_4"].xref: "50", cf["fill_5"].xref: "30"})])
    cm = widget_map(mc.doc_of(crefs[0]))
    check("填写 4 项费用后 合计(fill_6) 自动 = 380",
          rcalc.ok == 5 and not rcalc.errors and str(cm["fill_6"].field_value) == "380",
          f"ok={rcalc.ok} fill_6={cm['fill_6'].field_value!r} changed={rcalc.changed}")
    mc.apply_form([(crefs[0], {cf["fill_2"].xref: "150"})])
    cm = widget_map(mc.doc_of(crefs[0]))
    check("只改一项费用：合计跟着重新计算 = 430", str(cm["fill_6"].field_value) == "430",
          f"fill_6={cm['fill_6'].field_value!r}")
    mc.apply_form([(crefs[0], {cf["fill_2"].xref: "12.5", cf["fill_3"].xref: "0.25",
                               cf["fill_4"].xref: "", cf["fill_5"].xref: ""})])
    cm = widget_map(mc.doc_of(crefs[0]))
    check("小数求和与空值处理：12.5 + 0.25 = 12.75", str(cm["fill_6"].field_value) == "12.75",
          f"fill_6={cm['fill_6'].field_value!r}")
    check("计算函数支持千分位/货币符号与非求和规则",
          pdfcore._parse_calc_number("¥ 1,200.50") == 1200.5
          and pdfcore.eval_form_calculation(pdfcore.FormCalcRule("t", "SUM", ["a", "b"]), {"a": "1,000", "b": "¥ 2"}) == "1002"
          and pdfcore.eval_form_calculation(pdfcore.FormCalcRule("t", "AVG", ["a", "b"]), {"a": "10", "b": "20"}) == "15")
    # 导出路径：全新文档也要保留 fill_6 的 /AA 计算脚本与 AcroForm /CO
    exp_calc = os.path.join(TMP, "export_calc.pdf")
    cwritten, cproblems = pdfcore.export_pages(mc.export_items(), exp_calc)
    cdoc2 = fitz.open(exp_calc)
    cwm2 = widget_map(cdoc2)
    crules2 = pdfcore.form_calculations(cdoc2)
    cat2 = cdoc2.pdf_catalog()
    co_typ, co_val = cdoc2.xref_get_key(cat2, "AcroForm/CO")
    fill6_aa = cdoc2.xref_get_key(int(cwm2["fill_6"].xref), "AA")
    check("导出 PDF：值保留、计算规则与 /CO 都在、出现 /JavaScript",
          cwritten == 1 and not cproblems and str(cwm2["fill_6"].field_value) == "12.75"
          and len(crules2) == 1 and crules2[0].target == "fill_6"
          and co_typ == "array" and f"{int(cwm2['fill_6'].xref)} 0 R" in co_val
          and fill6_aa[0] == "dict" and "/C " in fill6_aa[1],
          f"problems={cproblems} rules={crules2} CO={co_typ}:{co_val} AA={fill6_aa}")
    check("导出 PDF 的 fill_2 仍带格式化/按键脚本",
          len(pdfcore._widget_aa_scripts(cdoc2, int(cwm2["fill_2"].xref))) >= 2
          and "AFNumber_Format" in pdfcore._widget_aa_scripts(cdoc2, int(cwm2["fill_2"].xref)).get("F", ""),
          f"{pdfcore._widget_aa_scripts(cdoc2, int(cwm2['fill_2'].xref))}")
    cdoc2.close()
    mc.close_all()


# =========================================================================== #
# 二、界面层（offscreen）
# =========================================================================== #
def ui_tests() -> None:
    print("\n== 界面层（offscreen） ==")
    app = QApplication.instance() or QApplication(sys.argv)
    rects = widget_rects(fitz.open(SRC))
    win = MainWindow(Settings(os.path.join(TMP, "ui_settings.json")))
    win._ask_on_close = False
    win.resize(1440, 920)
    win.show()
    pump(200)

    print("\n[11. 入口：工具栏 / 编辑菜单 / Ctrl+T]")
    check("act_form 存在、checkable、快捷键 Ctrl+T、可勾选",
          hasattr(win, "act_form") and win.act_form.isCheckable() and win.act_form.shortcut().toString() == "Ctrl+T")
    check("act_form 只有勾选、未打开文档时禁用", not win.act_form.isEnabled())
    toolbar_actions = []
    for tb in win.findChildren(QToolBar):
        toolbar_actions += list(tb.actions())
    check("工具栏里有「填写表单」和「标记密文」", win.act_form in toolbar_actions and win.act_redact in toolbar_actions)
    tbar = win.findChild(QToolBar)
    tbtns = [tbar.widgetForAction(a) for a in tbar.actions() if not a.isSeparator()]
    tbtns = [b for b in tbtns if b is not None]
    want_labels = ("打开", "保存", "打印", "查找", "删页", "提取", "拼版", "拆页", "裁剪", "填表",
                   "涂黑", "标注", "水印", "签名", "左转", "右转", "适合")
    check("工具栏 17 个按钮均为图标上方 + 文字在下方，短文字齐全且顺序正确",
          tuple(b.text() for b in tbtns) == want_labels
          and all(b.toolButtonStyle() == Qt.ToolButtonTextUnderIcon for b in tbtns)
          and tbar.toolButtonStyle() == Qt.ToolButtonTextUnderIcon,
          f"texts={[b.text() for b in tbtns]}")
    tgroups, tcur = [], []
    for a in tbar.actions():
        if a.isSeparator():
            if tcur:
                tgroups.append(tuple(tcur)); tcur = []
        else:
            tb = tbar.widgetForAction(a)
            tcur.append(tb.text() if tb is not None else a.text())
    if tcur:
        tgroups.append(tuple(tcur))
    want_groups = (("打开", "保存", "打印"), ("查找",),
                   ("删页", "提取", "拼版", "拆页", "裁剪"),
                   ("填表", "涂黑", "标注", "水印"),
                   ("签名",), ("左转", "右转"), ("适合",))
    check("工具栏分组：查找单独一栏；删页/提取/拼版/拆页/裁剪同栏；填表/涂黑/标注/水印同栏；签名单独一栏；末尾仅保留适合",
          tuple(tgroups) == want_groups, f"groups={tgroups}")
    check("工具栏短文字不改菜单里的完整名称",
          win.act_save.text() == "保存/导出" and win.act_split.text() == "拆分页面"
          and win.act_form.text() == "填写表单" and win.act_redact.text() == "标记密文(涂黑)"
          and win.act_fit_page.text() == "适合整页",
          f"{win.act_save.text()} / {win.act_split.text()} / {win.act_form.text()} / {win.act_redact.text()} / {win.act_fit_page.text()}")
    edit_texts = []
    for menu in win.findChildren(QMenu):
        texts = [a.text() for a in menu.actions()]
        if any("标记密文" in t for t in texts):
            edit_texts = texts
            break
    check("编辑菜单含 填写表单 / 标记密文(涂黑) / 标注",
          "填写表单" in edit_texts and "标记密文(涂黑)" in edit_texts and "标注" in edit_texts,
          str(edit_texts))
    check("「标记密文」提示/状态栏文案不再提双击",
          "双击" not in (win.act_redact.toolTip() or "") and "双击" not in (win.act_redact.statusTip() or ""),
          win.act_redact.toolTip())

    win.open_files([SRC])
    pump(350)
    check("打开差旅报销单：act_form 启用、页面就绪", win.act_form.isEnabled() and len(win.model.pages) == 1)
    check("初始模式 browse、act_form 未勾选、表单条隐藏",
          win.canvas.mode == "browse" and not win.act_form.isChecked() and not win.form_bar.isVisible())
    check("表单条标签：可填 18 项 · 已改 0 项", win.form_label.text() == "可填 18 项 · 已改 0 项", win.form_label.text())

    print("\n[12. 双击页面：有表单 → 进入填写模式（不是涂黑）]")
    canvas = win.canvas
    uid = canvas.model.pages[0].uid
    item = next(iter(canvas.items.values()))
    vp_pos = canvas.mapFromScene(item.sceneBoundingRect().center())
    QTest.mouseDClick(canvas.viewport(), Qt.LeftButton, Qt.NoModifier, vp_pos)
    pump(300)
    check("双击含表单的页面 → 进入 form 模式、act_form 勾选、表单条出现",
          canvas.mode == "form" and win.act_form.isChecked() and win.form_bar.isVisible(),
          f"mode={canvas.mode} form_checked={win.act_form.isChecked()}")
    check("双击没有进入涂黑（act_redact 未勾选、涂黑条不显示）",
          not win.act_redact.isChecked() and not win.redact_bar.isVisible())
    check("双击进入后 14 个内联输入框已就位", len(canvas._form_proxies.get(uid, {})) == 14,
          str(len(canvas._form_proxies.get(uid, {}))))
    # 在输入框里双击（选词）不会退出填写模式
    first_editor = next(iter(canvas._form_proxies[uid].values())).widget()
    QTest.mouseDClick(first_editor, Qt.LeftButton, Qt.NoModifier, first_editor.rect().center())
    pump(150)
    check("输入框里双击仍是 form 模式（照常选词）", canvas.mode == "form")
    win.act_form.trigger()
    pump(200)
    check("退出填写后回到 browse", canvas.mode == "browse" and not win.act_form.isChecked())

    print("\n[13. 涂黑只能从菜单/工具栏进入]")
    win.act_redact.trigger()
    pump(200)
    check("触发「标记密文」→ redact 模式、提示条出现", canvas.mode == "redact" and win.act_redact.isChecked()
          and win.redact_bar.isVisible(), f"mode={canvas.mode}")
    # 涂黑模式下双击页面也不会切到填写模式
    QTest.mouseDClick(canvas.viewport(), Qt.LeftButton, Qt.NoModifier, vp_pos)
    pump(150)
    check("涂黑模式下双击页面仍留在 redact，不切填写", canvas.mode == "redact" and not win.act_form.isChecked(),
          f"mode={canvas.mode}")
    win.act_redact.trigger()
    pump(150)
    check("再触发一次 → 回到 browse", canvas.mode == "browse" and not win.act_redact.isChecked())
    win.act_form.trigger()
    pump(250)

    print("\n[14. 填写表单模式：内联控件覆盖 14 个文本域]")
    check("进入 form 模式、act_form 已勾选、表单条可见", canvas.mode == "form" and win.act_form.isChecked()
          and win.form_bar.isVisible(), f"mode={canvas.mode}")
    uid = canvas.model.pages[0].uid
    proxies = canvas._form_proxies.get(uid, {})
    check("14 个文本域各有一个内联编辑控件", len(proxies) == 14, str(len(proxies)))
    editors = {x: p.widget() for x, p in proxies.items()}
    check("13 个 QLineEdit + 1 个 QPlainTextEdit（多行出差事由）",
          sum(isinstance(w, QLineEdit) for w in editors.values()) == 13
          and sum(isinstance(w, QPlainTextEdit) for w in editors.values()) == 1,
          str(sorted(type(w).__name__ for w in editors.values())))
    check("4 个复选框状态已载入（全 False）", len(canvas._form_checked) == 4 and not any(canvas._form_checked.values()))
    fields = {f.name: f for f in canvas._form_fields[uid]}
    check("已填字段（合计 0）预填进编辑框", editors.get(int(fields["fill_6"].xref)) is not None
          and editors[int(fields["fill_6"].xref)].text() == "0")
    check("空字段编辑框为空、无占位符假值", editors[int(fields["fill_16"].xref)].text() == "")
    shot(win, "v5_form_mode.png")

    print("\n[15. 键入 / 中文 / Enter 跳下一项 / Tab / 多行 / 状态更新]")
    w16 = editors[int(fields["fill_16"].xref)]
    w17 = editors[int(fields["fill_17"].xref)]
    w21 = editors[int(fields["fill_21"].xref)]
    w16.setFocus()
    pump(60)
    QTest.keyClicks(w16, "abc")
    pump(60)
    check("键盘输入触发状态更新：已改 1 项", win.form_label.text() == "可填 18 项 · 已改 1 项", win.form_label.text())
    w16.setText("王小明")  # 模拟中文输入法上屏（Qt 最终也是 setText 路径）
    pump(60)
    check("中文上屏后按钮可用、字数已改仍 1 项", win.btn_form_apply.isEnabled()
          and win.form_label.text() == "可填 18 项 · 已改 1 项", win.form_label.text())
    w16.setFocus()
    pump(40)
    QTest.keyClick(w16, Qt.Key_Return)
    pump(80)
    check("Enter → 焦点跳到下一个字段（所属部门）", w17.hasFocus() and not w16.hasFocus(),
          f"w17.hasFocus={w17.hasFocus()}")
    w17.setText("研发测试部")
    pump(60)
    check("第二个字段修改 → 已改 2 项", win.form_label.text() == "可填 18 项 · 已改 2 项", win.form_label.text())
    QTest.keyClick(w17, Qt.Key_Tab)
    pump(80)
    w18 = editors[int(fields["fill_18"].xref)]
    check("Tab → 焦点跳到职位字段", w18.hasFocus() and not w17.hasFocus(),
          f"w18.hasFocus={w18.hasFocus()}")
    w21.setPlainText("第一行\n第二行")
    pump(80)
    check("多行域输入 → 已改 3 项", win.form_label.text() == "可填 18 项 · 已改 3 项", win.form_label.text())
    check("多行编辑框支持换行（是 QPlainTextEdit 且内容两行）",
          isinstance(w21, QPlainTextEdit) and w21.toPlainText() == "第一行\n第二行")

    print("\n[16. 复选框：在画布上点选（矢量方框 + 勾）]")
    box_fields = {f.name: f for f in pdfcore.page_form_fields(canvas.model.doc_of(canvas.model.pages[0]), 0)}
    cb1 = box_fields["Check Box1"]
    disp = canvas._visual_to_display_rect(canvas.model.pages[0], cb1.rect)
    cb_item = canvas.items[uid]
    vp = canvas.mapFromScene(cb_item.mapToScene(disp.center()))
    QTest.mouseClick(canvas.viewport(), Qt.LeftButton, Qt.NoModifier, vp)
    pump(120)
    check("点击飞机复选框 → 勾选且状态更新为 已改 4 项",
          bool(canvas._form_checked.get(cb1.xref)) and win.form_label.text() == "可填 18 项 · 已改 4 项",
          win.form_label.text())
    QTest.mouseMove(canvas.viewport(), vp)
    pump(40)
    check("悬停复选框 → 光标变手型", canvas.viewport().cursor().shape() == Qt.PointingHandCursor)
    # 点高铁
    cb2 = box_fields["Check Box2"]
    disp2 = canvas._visual_to_display_rect(canvas.model.pages[0], cb2.rect)
    vp2 = canvas.mapFromScene(cb_item.mapToScene(disp2.center()))
    QTest.mouseClick(canvas.viewport(), Qt.LeftButton, Qt.NoModifier, vp2)
    pump(100)
    check("点击高铁复选框 → 已改 5 项", win.form_label.text() == "可填 18 项 · 已改 5 项", win.form_label.text())
    shot(win, "v5_form_pending.png")
    pending = canvas.form_pending_values()
    vals = pending[0][1] if pending else {}
    check("待写入值汇总正确（文本 3 项 + 复选 2 项）",
          vals.get(int(fields["fill_16"].xref)) == "王小明" and vals.get(int(fields["fill_17"].xref)) == "研发测试部"
          and vals.get(int(fields["fill_21"].xref)) == "第一行\n第二行" and vals.get(cb1.xref) is True
          and vals.get(cb2.xref) is True, str(vals))

    print("\n[17. Esc 退出 / 还原修改 丢弃未应用内容]")
    w18.setFocus()
    pump(40)
    QTest.keyClick(w18, Qt.Key_Escape)
    pump(150)
    check("Esc 退出填写模式、表单条隐藏、已改归零",
          canvas.mode == "browse" and not win.act_form.isChecked() and not win.form_bar.isVisible()
          and canvas.form_pending_count() == 0, f"mode={canvas.mode}")
    wm = widget_map(canvas.model.doc_of(canvas.model.pages[0]))
    check("未应用的输入没有写进模型（字段仍为原值）",
          wm["fill_16"].field_value == "" and wm["fill_21"].field_value == "" and not bool(wm["Check Box2"].field_value))
    # 再进一次、改一项后点「还原修改」
    win.act_form.trigger()
    pump(200)
    editors = {x: p.widget() for x, p in canvas._form_proxies.get(uid, {}).items()}
    editors[int(fields["fill_16"].xref)].setText("临时内容")
    pump(80)
    win.btn_form_reset.click()
    pump(100)
    check("还原修改：编辑框恢复原值、已改归零、仍留在填写模式",
          canvas.mode == "form" and editors[int(fields["fill_16"].xref)].text() == ""
          and win.form_label.text() == "可填 18 项 · 已改 0 项", win.form_label.text())

    print("\n[18. 应用填写：写入 PDF、退出模式、页面重绘中文、可撤销重做]")
    editors[int(fields["fill_16"].xref)].setText("王小明")
    editors[int(fields["fill_17"].xref)].setText("研发测试部")
    editors[int(fields["fill_21"].xref)].setPlainText("第一行\n第二行")
    pump(80)
    # 通过画布坐标点复选框 飞机
    QTest.mouseClick(canvas.viewport(), Qt.LeftButton, Qt.NoModifier, vp)
    pump(120)
    check("待应用 4 项", win.form_label.text() == "可填 18 项 · 已改 4 项", win.form_label.text())
    QTest.mouseClick(win.btn_form_apply, Qt.LeftButton)
    pump(400)
    check("点击「应用填写」→ 退出 form 模式、表单条隐藏、act_form 取消勾选",
          canvas.mode == "browse" and not win.form_bar.isVisible() and not win.act_form.isChecked(),
          f"mode={canvas.mode}")
    wm = widget_map(canvas.model.doc_of(canvas.model.pages[0]))
    check("模型里的字段已写入（文本 + 多行 + 复选框）",
          wm["fill_16"].field_value == "王小明" and wm["fill_17"].field_value == "研发测试部"
          and wm["fill_21"].field_value == "第一行\n第二行" and bool(wm["Check Box1"].field_value)
          and not bool(wm["Check Box2"].field_value),
          f"fill_16={wm['fill_16'].field_value!r} fill_21={wm['fill_21'].field_value!r}")
    dbody = wm
    spix = render(canvas.model.doc_of(canvas.model.pages[0]).load_page(0))
    check("应用后文档渲染出中文（页面位图已刷新）", dark_pixels(spix, rects["fill_16"]) >= 30,
          f"{dark_pixels(spix, rects['fill_16'])} px")
    check("可撤销、状态栏提示已填写 4 项", win.act_undo.isEnabled() and win.canvas.form_pending_count() == 0)
    shot(win, "v5_form_applied.png")

    win.undo()
    pump(300)
    wm = widget_map(canvas.model.doc_of(canvas.model.pages[0]))
    check("Ctrl+Z 撤销填写：字段回到空白、18 控件仍在",
          wm["fill_16"].field_value == "" and wm["fill_21"].field_value == "" and len(wm) == 18)
    win.redo()
    pump(300)
    wm = widget_map(canvas.model.doc_of(canvas.model.pages[0]))
    check("重做：值恢复且画布上的中文重新出现（页面版本已刷新）",
          wm["fill_16"].field_value == "王小明"
          and dark_pixels(render(canvas.model.doc_of(canvas.model.pages[0]).load_page(0)), rects["fill_16"]) >= 30)

    print("\n[19. 填写模式下误操作保护：旋转/删除/拼版/打印等被拦截或提示]")
    win.act_form.trigger()
    pump(250)
    check("进入填写模式后 旋转/删除页 动作被禁用",
          not win.act_rot_left.isEnabled() and not win.act_rot_right.isEnabled() and not win.act_delete.isEnabled())
    pages_before = len(win.model.pages)
    win.act_delete.trigger()
    pump(150)
    check("填写模式下「删除页」不会真的删页", len(win.model.pages) == pages_before == 1)
    win.act_rot_left.trigger()
    pump(150)
    check("填写模式下旋转不生效（页面 ref.rotate 仍为 0）", win.model.pages[0].rotate == 0,
          f"rotate={win.model.pages[0].rotate}")
    check("仍在填写模式（没有被误退出）", win.canvas.mode == "form")

    print("\n[20. 填写模式中 Ctrl+S：先把待填写内容应用再进保存对话框]")
    editors = {x: p.widget() for x, p in canvas._form_proxies.get(uid, {}).items()}
    w18 = editors[int(fields["fill_18"].xref)]
    w18.setText("架构师")
    pump(80)
    check("已改 1 项（职位）", win.form_label.text() == "可填 18 项 · 已改 1 项", win.form_label.text())
    orig_dialog = SaveDialog

    class RejectDialog(orig_dialog):
        def exec(self):  # 不弹窗，直接当用户点了取消
            return 0

    import pdfmodify.mainwindow as mwmod
    mwmod.SaveDialog = RejectDialog
    try:
        win.save_as()
        pump(250)
    finally:
        mwmod.SaveDialog = orig_dialog
    wm = widget_map(canvas.model.doc_of(canvas.model.pages[0]))
    check("保存前自动应用：退出填写模式、职位已写入模型",
          canvas.mode == "browse" and wm["fill_18"].field_value == "架构师" and not win.form_bar.isVisible(),
          f"mode={canvas.mode} fill_18={wm['fill_18'].field_value!r}")
    check("取消保存对话框不产生额外脏状态（保存路径仍为空）", not getattr(win, "_saved_path", ""))

    print("\n[21. 把修改后的文档真正导出一次（界面路径）并核对渲染]")
    exp_ui = os.path.join(TMP, "ui_export_final.pdf")
    written, problems = pdfcore.export_pages(win.model.export_items(), exp_ui)
    edoc = fitz.open(exp_ui)
    ewm = widget_map(edoc)
    check("界面模型导出成功：18 控件、六项内容全在",
          written == 1 and not problems and len(ewm) == 18
          and ewm["fill_16"].field_value == "王小明" and ewm["fill_17"].field_value == "研发测试部"
          and ewm["fill_18"].field_value == "架构师" and ewm["fill_21"].field_value == "第一行\n第二行"
          and bool(ewm["Check Box1"].field_value),
          f"fill_18={ewm.get('fill_18') and ewm['fill_18'].field_value!r} problems={problems}")
    epix = render(edoc.load_page(0))
    check("界面导出 PDF 渲染：中文、多行、复选框都正确",
          dark_pixels(epix, rects["fill_16"]) >= 25 and dark_pixels(epix, rects["fill_18"]) >= 25
          and dark_pixels(epix, rects["Check Box1"]) > 8)
    edoc.close()
    app.clipboard()  # noqa: B018

    print("\n[23. 填写模式界面：输入费用时「合计」输入框实时自动重算]")
    win.act_form.trigger()
    pump(300)
    fe = {x: p.widget() for x, p in canvas._form_proxies.get(uid, {}).items()}
    check("输入框为不透明白底（不回透原 PDF 表单外观里的 ¥ 0.00）",
          "#FFFFFF" in fe[int(fields["fill_6"].xref)].styleSheet()
          and "rgba(47,123,246" not in fe[int(fields["fill_6"].xref)].styleSheet(),
          fe[int(fields["fill_6"].xref)].styleSheet()[:80])
    fe[int(fields["fill_2"].xref)].setText("100")
    pump(80)
    fe[int(fields["fill_3"].xref)].setText("200")
    pump(80)
    fe[int(fields["fill_4"].xref)].setText("50")
    pump(80)
    fe[int(fields["fill_5"].xref)].setText("30")
    pump(120)
    check("输入四项费用后，合计输入框实时显示 380",
          fe[int(fields["fill_6"].xref)].text() == "380", fe[int(fields["fill_6"].xref)].text())
    check("合计也计入待应用改动（费用 4 项 + 合计 1 项 = 已改 5 项）",
          "已改 5 项" in win.form_label.text(), win.form_label.text())
    fe[int(fields["fill_2"].xref)].setText("150")
    pump(120)
    check("改一项费用，合计实时变为 430", fe[int(fields["fill_6"].xref)].text() == "430",
          fe[int(fields["fill_6"].xref)].text())
    win.act_form.trigger()  # 退出填写模式（不应用）
    pump(250)
    win.act_form.trigger()
    pump(300)
    fe = {x: p.widget() for x, p in canvas._form_proxies.get(uid, {}).items()}
    check("放弃填写后合计回到原值 0",
          fe[int(fields["fill_6"].xref)].text() == "0" and fe[int(fields["fill_2"].xref)].text() == "",
          f"fill_6={fe[int(fields['fill_6'].xref)].text()!r}")

    print("\n[22. 非表单 PDF：填写表单入口禁用]")
    win.close_document(ask=False)
    pump(200)
    win.open_files([os.path.join(SAMPLES, "sample_A.pdf")])
    pump(350)
    check("打开普通 PDF → act_form 禁用", not win.act_form.isEnabled())
    win.act_form.trigger()
    pump(150)
    check("普通 PDF 触发不了填写模式", win.canvas.mode == "browse" and not win.form_bar.isVisible())
    # 没有表单的 PDF：双击页面既不进填写、也不进涂黑
    plain_canvas = win.canvas
    plain_item = next(iter(plain_canvas.items.values()))
    plain_vp = plain_canvas.mapFromScene(plain_item.sceneBoundingRect().center())
    QTest.mouseDClick(plain_canvas.viewport(), Qt.LeftButton, Qt.NoModifier, plain_vp)
    pump(200)
    check("普通 PDF 双击页面无动作（仍 browse，不进填写也不进涂黑）",
          plain_canvas.mode == "browse" and not win.act_form.isChecked() and not win.act_redact.isChecked()
          and not win.form_bar.isVisible() and not win.redact_bar.isVisible(),
          f"mode={plain_canvas.mode}")

    win.close_document(ask=False)
    pump(150)
    win.close()
    pump(100)


def main() -> int:
    core_tests()
    ui_tests()
    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败列表：")
        for name in FAIL:
            print("  - " + name)
    print(f"临时目录：{TMP}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())