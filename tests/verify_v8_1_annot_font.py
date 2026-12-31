# -*- coding: utf-8 -*-
"""V8.1 标注文本逐字字体/加粗/倾斜 + 关于弹窗任意位置关闭 自检。

运行：.venv\\Scripts\\python.exe tests\\verify_v8_1_annot_font.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QKeyEvent, QTextCursor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from pdfmodify import __version__, pdfcore, systemfonts, textstyle  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.pageitem import Annotation, annotation_text_size  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_v81_annot_font_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def send_key(widget, code, mods=Qt.NoModifier) -> None:
    QApplication.sendEvent(widget, QKeyEvent(QEvent.KeyPress, code, mods))


def select_range(edit, a: int, b: int) -> None:
    cur = edit.textCursor()
    cur.setPosition(a)
    cur.setPosition(b, QTextCursor.KeepAnchor)
    edit.setTextCursor(cur)
    pump(30)


def line_spans_of(doc, page_no: int, needle: str) -> tuple[str, list[dict]]:
    """找出包含 needle 的导出文字行，返回（整行文字, spans）。"""
    for blk in doc[page_no].get_text("dict").get("blocks", []):
        if blk.get("type") != 0:
            continue
        for ln in blk.get("lines", []):
            spans = ln.get("spans", [])
            txt = "".join(sp.get("text", "") for sp in spans)
            if needle in "".join(txt.split()):
                return txt, spans
    return "", []


def span_fonts(spans: list[dict]) -> list[tuple[str, str]]:
    return [(sp.get("text", ""), sp.get("font", "")) for sp in spans]


def main() -> None:
    app = QApplication(sys.argv)

    # ================================================================== #
    print("[1. textstyle：逐字符样式 / 改字对齐 / 分行分段]")
    # ================================================================== #
    check("DEFAULT_ANNOT_FONT = Microsoft YaHei",
          textstyle.DEFAULT_ANNOT_FONT == "Microsoft YaHei")
    st = textstyle.normalize_style({"font": " Arial ", "bold": 1, "italic": True})
    check("normalize_style 规范化字体/粗/斜体",
          st == {"font": "Arial", "bold": True, "italic": True}, str(st))
    norm = textstyle.normalize_char_styles("ab", [{"font": "Arial"}])
    check("normalize_char_styles 补齐到与文字等长",
          len(norm) == 2 and norm[0]["font"] == "Arial" and norm[1]["font"] == "",
          str(norm))

    old_text = "HelloWorld"
    old_styles = ([{"font": "Arial", "bold": True, "italic": True}] * 5
                  + [{"font": "Times New Roman", "bold": False, "italic": True}] * 5)
    ins = textstyle.reconcile_styles(old_text, old_styles, "HelloBigWorld")
    check("中间插入字符：前后段原样式保留，新字符继承前一个字符样式",
          len(ins) == 13
          and all(s["font"] == "Arial" and s["bold"] and s["italic"] for s in ins[:8])
          and all(s["font"] == "Times New Roman" and s["italic"] and not s["bold"]
                  for s in ins[8:]), str(ins))
    dele = textstyle.reconcile_styles(old_text, old_styles, "Hello")
    check("删除后半段：保留前 5 个字符样式",
          len(dele) == 5 and all(s["font"] == "Arial" and s["bold"] for s in dele), str(dele))
    appd = textstyle.reconcile_styles(old_text, old_styles, "HelloWorld!!")
    check("末尾追加字符：新字符继承末尾字符样式",
          len(appd) == 12 and all(s["font"] == "Times New Roman" and s["italic"]
                                  for s in appd[-2:]), str(appd))
    lines = textstyle.line_spans("ab\ncd")
    check("line_spans 保留每行在原字符串中的下标",
          lines == [(0, 2, "ab"), (3, 5, "cd")], str(lines))
    runs = textstyle.line_runs("abCD\nEF", [
        {"font": "Arial", "bold": False, "italic": False},
        {"font": "Arial", "bold": False, "italic": False},
        {"font": "Arial", "bold": True, "italic": False},
        {"font": "Arial", "bold": True, "italic": False},
        {"font": "", "bold": False, "italic": False},
        {"font": "", "bold": True, "italic": False},
    ])
    check("line_runs 按字体/粗/斜体变化切成连续片段",
          len(runs) == 2 and runs[0][0][0] == "ab" and runs[0][1][0] == "CD"
          and len(runs[0]) == 2 and runs[0][1][1]["bold"]
          and len(runs[1]) == 2 and runs[1][0][0] == "E" and runs[1][0][1]["bold"]
          and runs[1][1][0] == "F" and not runs[1][1][1]["bold"]
          and runs[1][0][1]["font"] == "", str(runs))

    ann = Annotation("text", "#E53935", 3.0, 50.0, 80.0, text="HelloWorld")
    ok = ann.apply_char_style(0, 5, font="Arial", bold=True, italic=True)
    ok2 = ann.apply_char_style(5, 10, font="Times New Roman", bold=False, italic=True)
    styles = ann.normalized_char_styles()
    check("Annotation.apply_char_style 只改指定范围字符",
          ok and ok2 and len(styles) == 10
          and all(s == {"font": "Arial", "bold": True, "italic": True} for s in styles[:5])
          and all(s == {"font": "Times New Roman", "bold": False, "italic": True}
                  for s in styles[5:]), str(styles))
    check("Annotation.has_custom_text_style 识别自定义样式",
          ann.has_custom_text_style() and not Annotation("text", "#E53935", 3.0, 0, 0).has_custom_text_style())
    check("apply_char_style 空范围/非文本返回 False",
          (not ann.apply_char_style(3, 3, font="Arial"))
          and (not Annotation("rect", "#E53935", 3.0, 0, 0, 10, 10)
               .apply_char_style(0, 1, font="Arial")))
    ann.set_text("HelloBigWorld")
    check("Annotation.set_text 改字保留逐字样式",
          len(ann.normalized_char_styles()) == 13
          and ann.normalized_char_styles()[0]["font"] == "Arial"
          and ann.normalized_char_styles()[-1]["font"] == "Times New Roman")
    cloned = ann.clone()
    cloned.apply_char_style(0, 1, font="SimSun")
    check("Annotation.clone 深拷贝逐字符样式",
          ann.normalized_char_styles()[0]["font"] == "Arial"
          and cloned.normalized_char_styles()[0]["font"] == "SimSun")

    # 混合样式量宽：粗细不同时宽度应有差别
    plain_w, plain_h = annotation_text_size("iiii", 12.0)
    bold_w, bold_h = annotation_text_size("iiii", 12.0, [
        {"font": "Arial", "bold": True, "italic": False} for _ in range(4)])
    check("annotation_text_size 支持逐字样式（返回正尺寸且行高不变）",
          plain_w > 0 and bold_w > 0 and abs(bold_h - plain_h) < 0.01,
          f"plain={plain_w:.2f} bold={bold_w:.2f}")

    # ================================================================== #
    print("\n[2. systemfonts：本机字体列表与粗斜体解析]")
    # ================================================================== #
    fams = systemfonts.available_families()
    check("available_families 列出本机字体（Arial / Times New Roman / 微软雅黑 / 宋体）",
          len(fams) >= 20 and "Arial" in fams and "Times New Roman" in fams
          and any(f in fams for f in ("Microsoft YaHei", "Microsoft YaHei UI"))
          and any(f in fams for f in ("SimSun", "宋体")),
          f"count={len(fams)}")
    ar = systemfonts.resolve_font("Arial", False, False)
    arb = systemfonts.resolve_font("Arial", True, False)
    ari = systemfonts.resolve_font("Arial", False, True)
    arbi = systemfonts.resolve_font("Arial", True, True)
    check("Arial 常规/粗体/斜体/粗斜体解析到对应字体文件",
          ar is not None and arb is not None and ari is not None and arbi is not None
          and os.path.basename(ar.path).lower() == "arial.ttf"
          and os.path.basename(arb.path).lower() == "arialbd.ttf"
          and os.path.basename(ari.path).lower() == "ariali.ttf"
          and os.path.basename(arbi.path).lower() == "arialbi.ttf"
          and not ar.synthetic_bold and not ar.synthetic_italic
          and not arb.synthetic_bold and not ari.synthetic_italic
          and not arbi.synthetic_bold and not arbi.synthetic_italic,
          f"files={[os.path.basename(r.path) if r else None for r in (ar, arb, ari, arbi)]}")
    yh = systemfonts.resolve_font("Microsoft YaHei", False, False)
    yhb = systemfonts.resolve_font("Microsoft YaHei", True, False)
    yhi = systemfonts.resolve_font("Microsoft YaHei", False, True)
    check("微软雅黑：粗体命中 msyhbd.ttc，无真斜体时标记合成斜体",
          yh is not None and yhb is not None and yhi is not None
          and os.path.basename(yh.path).lower() == "msyh.ttc"
          and os.path.basename(yhb.path).lower() == "msyhbd.ttc"
          and not yhb.synthetic_bold and yhi.synthetic_italic,
          f"yh={os.path.basename(yh.path) if yh else None} "
          f"bold={os.path.basename(yhb.path) if yhb else None} "
          f"synth_i={yhi.synthetic_italic if yhi else None}")
    gs = systemfonts.glyph_set(ar.path, ar.index)
    check("glyph_set 返回 Unicode 码点集合，含拉丁字母但不含中文",
          gs is not None and ord("A") in gs and ord("中") not in gs)
    check("不存在的字体解析返回 None", systemfonts.resolve_font("No Such Font XYZ") is None)

    # ================================================================== #
    print("\n[3. PDF 导出：逐字符字体/粗体/斜体分别嵌入]")
    # ================================================================== #
    src = os.path.join(TMP, "src.pdf")
    d0 = fitz.open()
    p0 = d0.new_page(width=460, height=360)
    p0.draw_rect(fitz.Rect(20, 20, 100, 80), color=(0, 0, 1), fill=(0.9, 0.9, 1))
    p0.insert_text((40, 310), "KEEP-ORIGINAL", fontsize=12)
    d0.save(src)
    d0.close()

    doc = fitz.open(src)
    mixed_text = "Hello世界TEST"
    mixed_styles = (
        [{"font": "Arial", "bold": True, "italic": True}] * 5
        + [{"font": "SimSun", "bold": False, "italic": False}] * 2
        + [{"font": "Times New Roman", "bold": True, "italic": False}] * 4
    )
    cnt = pdfcore.apply_page_annotations(doc, 0, [{
        "shape": "text", "pos": (30, 120), "text": mixed_text,
        "color": "#E53935", "width": 3.0, "char_styles": mixed_styles,
        "rotation": 0, "pivot": (30, 120),
    }])
    line_txt, spans = line_spans_of(doc, 0, "Hello")
    fonts = span_fonts(spans)
    joined = "".join(t for t, _ in fonts)
    print("    导出 spans:", fonts)
    check("混排标注导出文字完整、顺序正确",
          cnt == 1 and "".join(line_txt.split()) == mixed_text, repr(line_txt))
    check("混排标注按字符切分为 3 个字体段",
          joined == mixed_text and len(spans) >= 3, f"joined={joined!r} spans={len(spans)}")
    check("第 1 段（Hello）嵌入 Arial 粗斜体",
          fonts[0][0] == "Hello" and "Arial" in fonts[0][1]
          and "Bold" in fonts[0][1] and "Italic" in fonts[0][1], str(fonts[0]))
    sim_sun_spans = [(t, f) for t, f in fonts if "SimSun" in f]
    check("第 2 段（世界）嵌入宋体",
          bool(sim_sun_spans) and "".join(t for t, _ in sim_sun_spans) == "世界",
          str(sim_sun_spans))
    check("第 3 段（TEST）嵌入 Times New Roman 粗体",
          fonts[-1][0] == "TEST" and "TimesNewRoman" in fonts[-1][1]
          and "Bold" in fonts[-1][1], str(fonts[-1]))
    check("标注样式颜色 #E53935、字号 12 正确",
          all(int(sp.get("color", 0)) == 0xE53935 for sp in spans)
          and all(abs(float(sp.get("size", 0)) - 12.0) < 0.2 for sp in spans),
          f"colors={[hex(int(sp.get('color', 0))) for sp in spans]} "
          f"sizes={[round(float(sp.get('size', 0)), 2) for sp in spans]}")
    page_text = doc[0].get_text()
    check("应用标注不改原 PDF 文字与矢量图形",
          "KEEP-ORIGINAL" in page_text and len(doc[0].get_drawings()) >= 1)

    # 中文用无中文字形的西文字体 → 自动回退到微软雅黑
    doc2 = fitz.open(src)
    pdfcore.apply_page_annotations(doc2, 0, [{
        "shape": "text", "pos": (30, 150), "text": "汉字ABC",
        "color": "#1E88E5", "width": 3.0,
        "char_styles": [{"font": "Arial", "bold": False, "italic": False}] * 5,
    }])
    l2, sp2 = line_spans_of(doc2, 0, "汉字")
    f2 = span_fonts(sp2)
    print("    缺字回退 spans:", f2)
    check("西文字体缺中文字形时自动回退到中文默认字体（文字不丢）",
          "".join(l2.split()) == "汉字ABC"
          and any("YaHei" in f for _, f in f2)
          and any("Arial" in f for _, f in f2), str(f2))

    # spec 直接给整段 font/bold/italic 也兼容
    doc3 = fitz.open(src)
    pdfcore.apply_page_annotations(doc3, 0, [{
        "shape": "text", "pos": (30, 180), "text": "WholeBold",
        "color": "#43A047", "width": 3.0,
        "font": "Times New Roman", "bold": True, "italic": True,
    }])
    l3, sp3 = line_spans_of(doc3, 0, "WholeBold")
    f3 = span_fonts(sp3)
    check("spec 级 font/bold/italic 整段样式可用",
          "".join(l3.split()) == "WholeBold" and len(f3) == 1
          and "TimesNewRoman" in f3[0][1] and "Bold" in f3[0][1]
          and "Italic" in f3[0][1], str(f3))

    # 混排分段落（多行）
    doc4 = fitz.open(src)
    pdfcore.apply_page_annotations(doc4, 0, [{
        "shape": "text", "pos": (30, 210), "text": "FirstLine\nSecondLine",
        "color": "#E53935", "width": 3.0,
        "char_styles": ([{"font": "Arial", "bold": True, "italic": False}] * 9
                        + [{"font": "Arial", "bold": False, "italic": False}]
                        + [{"font": "Times New Roman", "bold": False, "italic": True}] * 10),
    }])
    raw4 = doc4[0].get_text("rawdict")
    lines4 = []
    for blk in raw4.get("blocks", []):
        if blk.get("type") != 0:
            continue
        for ln in blk.get("lines", []):
            txt = "".join(c["c"] for s in ln.get("spans", []) for c in s.get("chars", []))
            fnts = [s.get("font", "") for s in ln.get("spans", [])]
            if "FirstLine" in txt or "SecondLine" in txt:
                lines4.append((txt, fnts))
    check("多行混排导出逐行保留对应样式",
          len(lines4) == 2
          and lines4[0][0] == "FirstLine" and "Arial-BoldMT" in lines4[0][1]
          and lines4[1][0] == "SecondLine"
          and any("TimesNewRomanPS-ItalicMT" in f for f in lines4[1][1]),
          str(lines4))

    # 字体没有真粗体/真斜体：合成描边加粗 + 切变倾斜
    syn_face = systemfonts.resolve_font("SimSun", True, True)
    check("宋体请求粗+斜时标记合成粗体与合成斜体",
          syn_face is not None and syn_face.synthetic_bold and syn_face.synthetic_italic,
          str(syn_face))
    doc5 = fitz.open(src)
    n5 = pdfcore.apply_page_annotations(doc5, 0, [{
        "shape": "text", "pos": (30, 250), "text": "宋体粗斜ABC",
        "color": "#E53935", "width": 3.0,
        "char_styles": [{"font": "SimSun", "bold": True, "italic": True}] * 5
                       + [{"font": "Microsoft YaHei", "bold": False, "italic": True}] * 3,
    }])
    l5, sp5 = line_spans_of(doc5, 0, "宋体")
    f5 = span_fonts(sp5)
    pix5 = pdfcore.render_page_pixmap(doc5, 0, 600)
    red5 = 0
    for yy in range(0, pix5.height, 3):
        for xx in range(0, pix5.width, 3):
            rr, gg, bb = pix5.pixel(xx, yy)
            if rr > 150 and gg < 120 and bb < 120:
                red5 += 1
    check("缺真粗/斜体字形时用描边加粗+切变倾斜导出（文字完整、有红色渲染）",
          n5 == 1 and "".join(l5.split()) == "宋体粗斜ABC"
          and any("SimSun" in f for _, f in f5) and red5 > 10,
          f"spans={f5} red={red5}")

    # 旋转 + 合成斜体不崩溃，文字仍在
    doc6 = fitz.open(src)
    n6 = pdfcore.apply_page_annotations(doc6, 0, [{
        "shape": "text", "pos": (30, 280), "text": "斜体Rot",
        "color": "#1E88E5", "width": 3.0, "rotation": 20, "pivot": (60, 290),
        "char_styles": [{"font": "Microsoft YaHei", "bold": True, "italic": True}] * 5,
    }])
    l6, _sp6 = line_spans_of(doc6, 0, "斜体")
    check("旋转 + 合成斜体导出不报错且文字完整",
          n6 == 1 and "".join(l6.split()) == "斜体Rot", repr(l6))

    doc.close()
    doc2.close()
    doc3.close()
    doc4.close()
    doc5.close()
    doc6.close()

    # ================================================================== #
    print("\n[4. 界面：属性编辑条字体下拉 / 加粗 / 倾斜（逐字）]")
    # ================================================================== #
    ui_pdf = os.path.join(TMP, "ui.pdf")
    d = fitz.open()
    pg = d.new_page(width=420, height=360)
    pg.insert_text((40, 300), "Base UI Page", fontsize=12)
    d.save(ui_pdf)
    d.close()

    settings = Settings(os.path.join(TMP, "settings.json"))
    apply_palette(app, "dark")
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump(200)
    win.open_files([ui_pdf], -1)
    pump(300)
    canvas = win.canvas
    ref = win.model.pages[0]
    page = canvas.items[ref.uid]
    canvas.ensure_visible(ref.uid)
    win._set_annot_mode(True)
    pump(120)

    base_text = "HelloWorld中文"
    ann = Annotation("text", "#E53935", 3.0, 50.0, 70.0, text=base_text)
    canvas.annotations.setdefault(ref.uid, []).append(ann)
    canvas._sync_annotations()
    pump(80)
    item = page.annotations[-1]
    canvas._select_annotation(item)
    pump(120)

    combo = win.annot_font_combo
    edit = win.annot_text_edit
    check("选中文本标注后显示字体下拉与 B / I 按钮",
          win.annot_edit_bar.isVisible() and combo.isVisible()
          and win.annot_bold_btn.isVisible() and win.annot_italic_btn.isVisible()
          and win.annot_font_tag.isVisible() and edit.isVisible(),
          f"bar={win.annot_edit_bar.isVisible()} combo={combo.isVisible()}")
    check("字体下拉列出本机字体（含 Arial / Times New Roman / 微软雅黑 / 宋体）",
          combo.count() >= 20 and combo.findText("Arial") >= 0
          and combo.findText("Times New Roman") >= 0
          and combo.findText("Microsoft YaHei") >= 0,
          f"count={combo.count()} current={combo.currentText()!r}")
    check("属性编辑条单行高度仍为 42px（未撑高）",
          win.annot_edit_bar.height() <= 42 or win.annot_edit_bar.maximumHeight() <= 42,
          str(win.annot_edit_bar.height()))

    # 选前 5 个字符 Hello → Arial + B + I
    edit.setFocus()
    pump(30)
    select_range(edit, 0, 5)
    idx_arial = combo.findText("Arial")
    combo.setCurrentIndex(idx_arial)
    pump(60)
    st = canvas.selected_annotation.annotation().normalized_char_styles()
    check("选中 0..5 字符设置 Arial：只改这 5 个字符",
          len(st) == len(base_text)
          and all(s["font"] == "Arial" for s in st[:5])
          and all(s["font"] == "" for s in st[5:]), str(st))
    win.annot_bold_btn.click()
    pump(50)
    st = canvas.selected_annotation.annotation().normalized_char_styles()
    check("选中 0..5 字符点 B：只加粗这 5 个字符",
          all(s["bold"] for s in st[:5]) and all(not s["bold"] for s in st[5:]), str(st))
    win.annot_italic_btn.click()
    pump(50)
    st = canvas.selected_annotation.annotation().normalized_char_styles()
    check("选中 0..5 字符点 I：只倾斜这 5 个字符",
          all(s["italic"] for s in st[:5]) and all(not s["italic"] for s in st[5:]), str(st))
    check("选中 0..5 字符时 B / I 按钮显示为按下",
          win.annot_bold_btn.isChecked() and win.annot_italic_btn.isChecked())

    # 选 5..10 World → Times New Roman，不影响前 5 个字符
    select_range(edit, 5, 10)
    pump(40)
    check("选中 5..10 字符时 B / I 同步为未按下（该段尚未加粗/倾斜）",
          not win.annot_bold_btn.isChecked() and not win.annot_italic_btn.isChecked())
    combo.setCurrentIndex(combo.findText("Times New Roman"))
    pump(60)
    st = canvas.selected_annotation.annotation().normalized_char_styles()
    check("逐字设置不同字体：0..5 Arial、5..10 Times New Roman、其余默认",
          all(s["font"] == "Arial" and s["bold"] and s["italic"] for s in st[:5])
          and all(s["font"] == "Times New Roman" and not s["bold"] and not s["italic"]
                  for s in st[5:10])
          and all(s["font"] == "" and not s["bold"] and not s["italic"] for s in st[10:]),
          str(st))
    win.annot_bold_btn.click()
    pump(50)
    win.annot_italic_btn.click()
    pump(50)
    st = canvas.selected_annotation.annotation().normalized_char_styles()
    check("给 5..10 字符再加粗+倾斜，前 5 个字符保持 Arial 粗斜体",
          all(s["font"] == "Arial" and s["bold"] and s["italic"] for s in st[:5])
          and all(s["font"] == "Times New Roman" and s["bold"] and s["italic"]
                  for s in st[5:10])
          and all(not s["bold"] and not s["italic"] for s in st[10:]), str(st))

    # 画布标注对象已更新，可继续选中/绘制
    check("逐字样式写入选中的标注对象（同一条，未新增）",
          canvas.annotation_count() == 1
          and canvas.selected_annotation is item
          and item.annotation().char_styles == st)

    # 双击 / F2 的内联框改字保留逐字样式
    check("start_text_edit_for_selected 打开内联编辑框（预填原文）",
          canvas.start_text_edit_for_selected() and canvas._annot_text is not None
          and canvas._annot_text["editor"].toPlainText() == base_text)
    inline = canvas._annot_text["editor"]
    inline.setPlainText(base_text + "X")
    pump(40)
    send_key(inline, Qt.Key_Return, Qt.ControlModifier)
    pump(120)
    new_ann = canvas.selected_annotation.annotation()
    st2 = new_ann.normalized_char_styles()
    check("内联改字后文本已更新且标注数量不变",
          new_ann.text == base_text + "X" and canvas.annotation_count() == 1,
          repr(new_ann.text))
    check("改字后原有逐字字体/粗斜体保留，新字符继承末尾默认样式",
          all(s == {"font": "Arial", "bold": True, "italic": True} for s in st2[:5])
          and all(s == {"font": "Times New Roman", "bold": True, "italic": True}
                  for s in st2[5:10])
          and all(s == {"font": "", "bold": False, "italic": False} for s in st2[10:]),
          str(st2))

    # 应用标注并检查导出 PDF 字体
    win._apply_annotations()
    pump(200)
    doc = win.model.docs[ref.doc_id].doc
    lt, sps = line_spans_of(doc, ref.page_no, "Hello")
    fonts = span_fonts(sps)
    print("    界面导出 spans:", fonts)
    joined = "".join(t for t, _ in fonts).replace(" ", "")
    check("应用标注后导出 PDF：逐字字体/粗体/斜体分别嵌入",
          joined == base_text + "X"
          and any("Arial-BoldItalicMT" in f and "Hello" in t for t, f in fonts)
          and any("TimesNewRomanPS-BoldItalicMT" in f and "World" in t for t, f in fonts)
          and any("YaHei" in f and ("中文" in t or "X" in t) for t, f in fonts),
          str(fonts))
    check("应用后原页面文字仍在", "Base UI Page" in doc[ref.page_no].get_text())

    # 第二段标注：未选中文字时作用于整条 + 非文本标注隐藏字体控件
    if canvas.mode != "annot":
        win._set_annot_mode(True)
        pump(80)
    ann2 = Annotation("text", "#1E88E5", 3.0, 50.0, 120.0, text="WholeText")
    canvas.annotations.setdefault(ref.uid, []).append(ann2)
    canvas._sync_annotations()
    pump(80)
    item2 = page.annotations[-1]
    canvas._select_annotation(item2)
    pump(100)
    edit = win.annot_text_edit
    edit.setFocus()
    pump(30)
    cur = edit.textCursor()
    cur.setPosition(0)
    edit.setTextCursor(cur)
    pump(40)
    combo.setCurrentIndex(combo.findText("SimHei"))
    pump(60)
    st_whole = canvas.selected_annotation.annotation().normalized_char_styles()
    check("内容框未选中文字时设置字体作用于整条标注",
          len(st_whole) == len("WholeText")
          and all(s["font"] == "SimHei" for s in st_whole), str(st_whole))

    rect_ann = Annotation("rect", "#43A047", 3.0, 200.0, 200.0, 280.0, 250.0)
    canvas.annotations.setdefault(ref.uid, []).append(rect_ann)
    canvas._sync_annotations()
    pump(80)
    canvas._select_annotation(page.annotations[-1])
    pump(80)
    check("选中非文本标注时隐藏字体下拉与 B / I",
          not combo.isVisible() and not win.annot_bold_btn.isVisible()
          and not win.annot_italic_btn.isVisible() and not win.annot_font_tag.isVisible())
    canvas._select_annotation(item2)
    pump(80)
    check("重新选中文本标注时恢复显示字体下拉与 B / I",
          combo.isVisible() and win.annot_bold_btn.isVisible()
          and win.annot_italic_btn.isVisible())

    # ================================================================== #
    print("\n[5. 关于弹窗：点任意位置直接关闭]")
    # ================================================================== #
    def click_about_label() -> None:
        box = QApplication.activeModalWidget()
        if box is None:
            return
        target = box.findChild(QLabel)
        if target is None or not target.isVisible():
            target = box
        QTest.mouseClick(target, Qt.LeftButton, Qt.NoModifier, target.rect().center())

    t0 = time.time()
    QTimer.singleShot(120, click_about_label)
    win.show_about()
    dt1 = time.time() - t0
    pump(80)
    check("关于弹窗：点文字/链接区域直接关闭（无需点确定）",
          dt1 < 2.0 and QApplication.activeModalWidget() is None, f"{dt1:.2f}s")

    def click_about_blank() -> None:
        box = QApplication.activeModalWidget()
        if box is None:
            return
        QTest.mouseClick(box, Qt.LeftButton, Qt.NoModifier, QPoint(8, 8))

    t0 = time.time()
    QTimer.singleShot(120, click_about_blank)
    win.show_about()
    dt2 = time.time() - t0
    pump(80)
    check("关于弹窗：点弹窗内空白位置也直接关闭",
          dt2 < 2.0 and QApplication.activeModalWidget() is None, f"{dt2:.2f}s")

    win.close()
    pump(100)

    # ================================================================== #
    print("\n[6. 版本号与程序描述同步]")
    # ================================================================== #
    check("版本号升至 8.1.1", __version__ == "8.1.1", __version__)
    readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
    build_src = open(os.path.join(ROOT, "build.py"), encoding="utf-8").read()
    mw_src = open(os.path.join(ROOT, "src", "pdfmodify", "mainwindow.py"),
                  encoding="utf-8").read()
    check("README 写明 V8.1 标注逐字字体/加粗/倾斜与关于弹窗关闭",
          "## V8.1 更新" in readme and "字体" in readme and "加粗" in readme
          and "倾斜" in readme and "逐字" in readme and "任意位置" in readme)
    check("README 下载版本同步 8.1.1 并列出新测试",
          "PDFModify-8.1.1-win64.zip" in readme and "PDFModify_V8.1.1" in readme
          and "verify_v8_1_annot_font.py" in readme)
    check("build.py 使用说明写入标注字体/B/I 与关于弹窗",
          "标注文字样式" in build_src and "加粗" in build_src and "倾斜" in build_src
          and "关于对话框" in build_src and "任意位置" in build_src)
    check("关于对话框简介写入逐字字体/加粗/倾斜",
          "逐字字体/加粗/倾斜" in mw_src and "文本块在位编辑" in mw_src)

    print("\n" + "=" * 60)
    print(f"V8.1 标注逐字字体自检：{len(PASS)} 项通过，{len(FAIL)} 项失败")
    if FAIL:
        for name in FAIL:
            print("  失败：", name)
    print("临时目录：", TMP)
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
