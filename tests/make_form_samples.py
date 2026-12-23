"""生成示例表单 PDF 样张，供测试与 README 截图使用。

公司名、Logo、地址、电话、邮箱、人名均为示例占位。
输出到 tests/samples/：
  - 差旅报销单-示例.pdf：18 个控件（单行文本、多行文本、4 个复选框）+ 合计自动计算
  - 访客登记表-示例.pdf：5 个文本域 + 3 个复选框的简版示例

运行：
  .venv\\Scripts\\python.exe tests\\make_form_samples.py
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
TRAVEL_PDF = os.path.join(SAMPLES, "差旅报销单-示例.pdf")
VISITOR_PDF = os.path.join(SAMPLES, "访客登记表-示例.pdf")

FONT = "china-s"
INK = (0.09, 0.16, 0.24)       # #17324D 深蓝
MUTED = (0.39, 0.45, 0.55)     # #64748B 灰蓝
ACCENT = (0.06, 0.46, 0.43)    # #0F766E 青绿
LINE = (0.64, 0.69, 0.76)      # #A3B0C2 表格线
SOFT = (0.93, 0.95, 0.97)


def _rgb(t) -> tuple[float, float, float]:
    return tuple(float(x) for x in t)


def _text(page, x, y, text, size=10.5, color=INK, align="left", width_scale=True):
    if align != "left":
        w = 0.0
        for ch in text:
            w += (1.0 if ord(ch) > 127 else 0.55) * size * (width_scale and 1.0 or 1.0)
        if align == "center":
            x -= w / 2.0
        elif align == "right":
            x -= w
    fontname = "helv" if all(ord(ch) < 128 for ch in text) else FONT
    page.insert_text((x, y), text, fontname=fontname, fontsize=size, color=_rgb(color))


def _line(page, x0, y0, x1, y1, color=LINE, width=0.6):
    page.draw_line((x0, y0), (x1, y1), color=_rgb(color), width=width)


def _rect(page, x0, y0, x1, y1, color=LINE, width=0.6, fill=None):
    page.draw_rect((x0, y0, x1, y1), color=None if color is None else _rgb(color), width=width,
                   fill=None if fill is None else _rgb(fill))


def _add_text_widget(page, name, rect, tooltip, multiline=False, value=""):
    import fitz

    w = fitz.Widget()
    w.field_type = fitz.PDF_WIDGET_TYPE_TEXT
    w.field_name = name
    w.field_label = tooltip
    w.rect = fitz.Rect(*rect)
    w.field_value = value
    w.text_fontsize = 10
    if multiline:
        w.field_flags = 4096
    page.add_widget(w)
    return w


def _add_check(page, name, rect, checked=False):
    import fitz

    w = fitz.Widget()
    w.field_type = fitz.PDF_WIDGET_TYPE_CHECKBOX
    w.field_name = name
    w.rect = fitz.Rect(*rect)
    w.field_value = checked
    page.add_widget(w)
    return w


def _pdf_string(s: str) -> str:
    return "(" + s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ")"


def _attach_finance_js(doc, widgets):
    """给费用字段挂上 Acrobat 常见 F/K 脚本，给合计字段挂 SUM 计算脚本与 /CO。"""
    def js_ref(code):
        xref = doc.get_new_xref()
        doc.update_object(xref, "<<>>")
        doc.xref_set_key(xref, "S", "/JavaScript")
        doc.xref_set_key(xref, "JS", _pdf_string(code))
        return xref

    for nm in ("fill_2", "fill_3", "fill_4", "fill_5"):
        x = int(widgets[nm].xref)
        f_xref = js_ref('AFNumber_Format(2, 0, 0, 0, "¥ ", true);')
        k_xref = js_ref('AFNumber_Keystroke(2, 0, 0, 0, "¥ ", true);')
        doc.xref_set_key(x, "AA", f"<</F {f_xref} 0 R/K {k_xref} 0 R>>")

    x6 = int(widgets["fill_6"].xref)
    c_xref = js_ref(
        'AFSimple_Calculate("SUM", new Array ("fill_2", "fill_3", "fill_4", "fill_5"));')
    f_xref = js_ref('AFNumber_Format(2, 0, 0, 0, "¥ ", true);')
    k_xref = js_ref('AFNumber_Keystroke(2, 0, 0, 0, "¥ ", true);')
    doc.xref_set_key(x6, "AA", f"<</C {c_xref} 0 R/F {f_xref} 0 R/K {k_xref} 0 R>>")
    doc.xref_set_key(doc.pdf_catalog(), "AcroForm/CO", f"[{x6} 0 R]")


def make_travel_form(path: str = TRAVEL_PDF) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    import fitz

    doc = fitz.open()
    page = doc.new_page(width=595.32, height=841.92)
    page.draw_rect(page.rect, color=None, fill=(1, 1, 1))

    # ---- 示例页眉：Logo / 公司名 / 示例徽标（全部为脚本绘制）----
    _rect(page, 42, 38, 84, 80, color=None, width=0, fill=ACCENT)
    _text(page, 63, 66, "XH", size=18, color=(1, 1, 1), align="center")
    _text(page, 94, 56, "星海科技有限公司", size=15.5, color=INK)
    _text(page, 94, 71, "星海科技 · 差旅与费用管理（示例）", size=7.2, color=MUTED)
    _rect(page, 447, 42, 553, 78, color=LINE, width=0.8, fill=SOFT)
    _text(page, 500, 58, "示例样张", size=8.2, color=ACCENT, align="center")
    _text(page, 500, 71, "仅供功能演示", size=6.8, color=MUTED, align="center")
    _line(page, 42, 94, 553, 94, color=LINE, width=0.8)

    _text(page, 297.6, 128, "差旅报销单", size=20.0, color=INK, align="center")
    _text(page, 297.6, 146, "表单功能演示样张 · 仅供界面演示",
          size=7.6, color=MUTED, align="center")

    # ---- 表格线与标签（为输入框留空，避免压到字段矩形）----
    top, bottom = 158.0, 514.4
    _line(page, 42, top, 553, top)
    for y in (185.6, 208.8, 232.4, 317.0, 360.6, 389.5, 421.0, 452.4, 484.0, bottom):
        _line(page, 42, y, 553, y)
    # 「其他」输入框横跨 340.8~357.0，该行横线在输入框处断开
    _line(page, 42, 341.0, 348.0, 341.0)
    _line(page, 412.0, 341.0, 553, 341.0)

    _line(page, 42, top, 42, bottom)
    _line(page, 553, top, 553, bottom)
    _line(page, 127.5, top, 127.5, 360.6)   # 左侧标签列
    _line(page, 301.5, top, 301.5, 208.8)   # 前两行中缝
    _line(page, 381.0, top, 381.0, 208.8)
    _line(page, 301.5, 317.0, 301.5, 341.0)  # 日期行中缝
    _line(page, 381.0, 317.0, 381.0, 341.0)
    _line(page, 127.5, 360.6, 127.5, bottom)  # 费用区左列

    _text(page, 48, 178, "申请人", 10.5)
    _text(page, 305, 178, "所属部门", 10.5)
    _text(page, 48, 201, "职位", 10.5)
    _text(page, 305, 201, "联系电话", 10.5)
    _text(page, 48, 224, "出差地点", 10.5)
    _text(page, 48, 274, "出差事由", 10.5)
    _text(page, 48, 334, "计划出发日期", 10.5)
    _text(page, 305, 334, "计划返回日期", 10.5)
    _text(page, 48, 355, "交通工具", 10.5)

    _text(page, 154.5, 355, "飞机", 10.0)
    _text(page, 211.5, 355, "高铁", 10.0)
    _text(page, 269.5, 355, "自驾", 10.0)
    _text(page, 305.0, 355, "其他", 10.0)

    _text(page, 48, 444, "费用预算", 10.5)
    _text(page, 133.2, 378.5, "交通费：", 10.0)
    _text(page, 133.2, 409.8, "住宿费：", 10.0)
    _text(page, 133.2, 441.2, "餐饮费：", 10.0)
    _text(page, 133.2, 472.6, "其他费用：", 10.0)
    _text(page, 133.2, 504.0, "合计：", 10.5, color=INK)

    # 底部说明与签字区（保持 700~750 为空白，供测试做涂黑）
    _text(page, 48, 540, "备注：本样张仅用于演示表单填写、多行输入与合计自动计算。", 8.2, color=MUTED)
    _line(page, 48, 560, 260, 560)
    _text(page, 48, 574, "申请人签字（示例）", 8.4, color=MUTED)
    _line(page, 310, 560, 553, 560)
    _text(page, 310, 574, "审批人签字（示例）", 8.4, color=MUTED)
    _text(page, 48, 610, "提示：上面两个签字处只是静态文字，本样张仅为界面演示。",
          7.6, color=MUTED)

    _line(page, 42, 772, 553, 772, color=LINE, width=0.5)
    _text(page, 42, 787, "示例样张 · 星海科技有限公司 · 地址/电话/邮箱为示例占位", 7.0, color=MUTED)
    _text(page, 42, 799, "由测试脚本自动生成 · 仅供界面与功能演示", 7.0, color=MUTED)
    _text(page, 553, 830.5, "Page 1 / 1", 8.5, color=INK, align="right")

    # ---- 18 个控件：名称/提示与旧测试保持兼容，坐标与原版式对齐 ----
    widgets = {}
    specs = [
        ("fill_16", (128.9, 163.1, 297.1, 184.9), "申请人", False, ""),
        ("fill_17", (384.0, 163.3, 552.4, 185.1), "所属部门", False, ""),
        ("fill_18", (128.9, 186.2, 297.1, 208.2), "职位", False, ""),
        ("fill_19", (384.0, 186.2, 552.4, 208.2), "联系电话", False, ""),
        ("fill_20", (128.9, 209.5, 552.4, 231.4), "出差地点", False, ""),
        ("fill_21", (129.4, 233.2, 551.9, 316.9), "出差事由", True, ""),
        ("fill_22", (128.9, 318.2, 297.1, 340.1), "计划出发日期", False, ""),
        ("fill_23", (384.0, 318.2, 552.4, 340.1), "计划返回日期", False, ""),
        ("undefined", (348.6, 340.8, 411.2, 357.0), "其他交通工具", False, ""),
        ("fill_2", (183.9, 364.1, 264.1, 384.5), "交通费", False, ""),
        ("fill_3", (183.9, 395.9, 264.1, 416.3), "住宿费", False, ""),
        ("fill_4", (183.4, 427.1, 263.6, 447.5), "餐饮费", False, ""),
        ("fill_5", (183.7, 458.3, 263.9, 478.7), "其他费用", False, ""),
        ("fill_6", (183.9, 489.5, 264.1, 509.9), "合计", False, "0"),
    ]
    for nm, rect, tip, multi, val in specs:
        widgets[nm] = _add_text_widget(page, nm, rect, tip, multi, val)

    for i, x in enumerate((140.2, 196.2, 254.8, 311.9), start=1):
        widgets[f"Check Box{i}"] = _add_check(page, f"Check Box{i}", (x, 346.4, x + 12.1, 358.5))

    raw = path + ".raw.tmp"
    doc.save(raw, garbage=3, deflate=True, encryption=fitz.PDF_ENCRYPT_NONE)
    doc.close()

    # 重新打开后再挂 JS 动作：这时 page.widgets() 的 xref 才是有效对象号
    doc = fitz.open(raw)
    page = doc.load_page(0)
    widgets = {w.field_name: w for w in page.widgets()}
    for nm, w in widgets.items():
        if w.field_type_string == "Text" and nm != "fill_6":
            doc.xref_set_key(int(w.xref), "AP", "null")
        elif w.field_type_string == "CheckBox":
            # 与 AcroForm 原始表单一致：未勾选时不写 /V，只保留 /AS /Off
            doc.xref_set_key(int(w.xref), "V", "null")
    _attach_finance_js(doc, widgets)
    doc.save(path, garbage=3, deflate=True, encryption=fitz.PDF_ENCRYPT_NONE)
    doc.close()
    try:
        os.remove(raw)
    except OSError:
        pass
    return path


def make_visitor_form(path: str = VISITOR_PDF) -> str:
    """第二份示例样张：简版访客登记表（5 文本 + 3 复选框）。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    import fitz

    doc = fitz.open()
    page = doc.new_page(width=595.32, height=841.92)
    page.draw_rect(page.rect, color=None, fill=(1, 1, 1))

    _rect(page, 42, 42, 76, 76, color=None, width=0, fill=ACCENT)
    _text(page, 59, 67, "XH", size=14, color=(1, 1, 1), align="center")
    _text(page, 86, 58, "星海科技有限公司", size=14, color=INK)
    _text(page, 86, 72, "访客与出入管理（示例）", size=7.5, color=MUTED)
    _text(page, 297.6, 122, "访客登记表", size=19, color=INK, align="center")
    _text(page, 297.6, 139, "功能演示样张 · 仅供界面演示", size=7.5, color=MUTED, align="center")

    _rect(page, 42, 156, 553, 506, color=LINE, width=0.8, fill=None)
    rows = [
        ("来访人", "来访人", 170, 194),
        ("工作单位", "工作单位", 208, 232),
        ("联系电话", "联系电话", 246, 270),
        ("被访人", "被访人", 284, 308),
        ("来访事由", "来访事由", 322, 398),
    ]
    widgets = {}
    for label, tip, y0, y1 in rows:
        _text(page, 52, (y0 + y1) / 2 + 4, label, 10.2)
        multi = label == "来访事由"
        widgets[label] = _add_text_widget(page, label, (170, y0, 535, y1), tip, multi, "")
    _text(page, 52, 434, "随行人员", 10.2)
    for i, (x, lab) in enumerate(((184, "无"), (254, "1 人"), (324, "2 人及以上")), start=1):
        widgets[f"同行{i}"] = _add_check(page, f"同行{i}", (x, 423, x + 12, 435))
        _text(page, x + 16, 433, lab, 9.8)
    _text(page, 52, 474, "健康与安全承诺", 10.2)
    widgets["已阅"] = _add_check(page, "已阅", (170, 463, 182, 475))
    _text(page, 186, 473, "我已了解并遵守厂区安全须知（示例勾选项）", 9.3)

    _text(page, 48, 540, "说明：本文件由脚本生成，用于演示 PDF 表单识别与填写。",
          7.8, color=MUTED)
    _text(page, 553, 830.5, "Page 1 / 1", 8.5, color=INK, align="right")

    for nm, w in widgets.items():
        if w.field_type_string == "Text":
            doc.xref_set_key(int(w.xref), "AP", "null")

    doc.save(path, garbage=3, deflate=True, encryption=fitz.PDF_ENCRYPT_NONE)
    doc.close()
    return path


def ensure_samples(force: bool = False) -> tuple[str, str]:
    if force or not os.path.exists(TRAVEL_PDF):
        make_travel_form(TRAVEL_PDF)
    if force or not os.path.exists(VISITOR_PDF):
        make_visitor_form(VISITOR_PDF)
    return TRAVEL_PDF, VISITOR_PDF


if __name__ == "__main__":
    if "--force" in sys.argv:
        ensure_samples(force=True)
    else:
        ensure_samples()
    print("generated:", TRAVEL_PDF)
    print("generated:", VISITOR_PDF)