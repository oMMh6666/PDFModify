"""V6.5 裁剪后的页面坐标/页面尺寸回归自检：

覆盖「裁剪后 CropBox 不在原点，且页面带固有 /Rotate」时：
- 页面视觉尺寸页立即更新为裁剪后的新尺寸；
- 在裁剪后的页面上继续添加签名图片、标注（矩形/文本）、涂黑，落点与画布视觉坐标一致；
- 操作后 CropBox 保持不变，导出 PDF 仍保持裁剪后的页面尺寸与内容；
- 裁剪后的页面再次裁剪仍然正确（CropBox 偏移不会丢）；
- 表单字段在裁剪后的旋转页面上仍能正确读取/填写/导出；
- 画布真实流程（打开 → 裁剪 → 居中置入签名 → 应用签名 → 导出）页面尺寸与签名居中正确。

运行：.venv\\Scripts\\python.exe tests\\verify_v6_crop_geometry.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PIL import Image  # noqa: E402
from PySide6.QtCore import QPointF, QRectF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify import pdfcore  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.pageitem import Annotation  # noqa: E402
from pdfmodify.pdfcore import ExportItem  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_crop_geometry_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def bbox_color(page, pred):
    pix = page.get_pixmap(alpha=False)
    pts = [(x, y) for y in range(pix.height) for x in range(pix.width)
           if pred(pix.pixel(x, y))]
    if not pts:
        return None
    return (min(x for x, y in pts), min(y for x, y in pts),
            max(x for x, y in pts), max(y for x, y in pts))


def is_red(c):
    return c[0] > 180 and c[1] < 80 and c[2] < 80


def is_green(c):
    return c[1] > 150 and c[0] < 100 and c[2] < 100


def is_yellow(c):
    return c[0] > 180 and c[1] > 180 and c[2] < 80


def is_near(actual, expected, tol=2):
    if actual is None or expected is None:
        return False
    return all(abs(a - b) <= tol for a, b in zip(actual, expected))


def pump(ms=100):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def make_page(rot=0, with_form=False):
    doc = fitz.open()
    p = doc.new_page(width=400, height=600)
    p.draw_rect(fitz.Rect(50, 50, 100, 100), color=(1, 0, 0), fill=(1, 0, 0))
    if with_form:
        w = fitz.Widget()
        w.field_name = "f_crop"
        w.field_type = fitz.PDF_WIDGET_TYPE_TEXT
        w.rect = fitz.Rect(55, 120, 155, 160)
        w.field_value = ""
        p.add_widget(w)
    if rot:
        p.set_rotation(rot)
        p = doc.reload_page(p)
    return doc, p


def crop_around_red(doc, p):
    rb = bbox_color(p, is_red)
    assert rb is not None
    vw, vh = p.rect.width, p.rect.height
    x0 = max(0, min(vw - 200, rb[0] - 60))
    y0 = max(0, min(vh - 160, rb[1] - 40))
    x1, y1 = x0 + 200, y0 + 160
    if x1 > vw:
        x1, x0 = vw, vw - 200
    if y1 > vh:
        y1, y0 = vh, vh - 160
    ok = pdfcore.crop_page(doc, 0, fitz.Rect(x0, y0, x1, y1))
    return ok, rb


def main() -> None:
    sig_path = os.path.join(TMP, "sig.png")
    Image.new("RGBA", (100, 40), (0, 200, 0, 255)).save(sig_path)

    print("\n[1. 四种页面旋转下：裁剪 → 签名/标注/涂黑 → 导出]")
    for rot in (0, 90, 180, 270):
        doc, p = make_page(rot)
        ok, _ = crop_around_red(doc, p)
        p = doc.reload_page(p)
        rb = bbox_color(p, is_red)
        check(f"rot={rot} 裁剪后页面变为新尺寸 200×160",
              ok and p.rect.width == 200 and p.rect.height == 160, str(p.rect))
        check(f"rot={rot} 裁剪后画布视觉底图显示裁剪区内容",
              rb is not None and abs(rb[0] - rb[2]) > 10, str(rb))
        crop_box = fitz.Rect(p.cropbox)

        d_sig = fitz.open("pdf", doc.tobytes())
        n = pdfcore.apply_page_annotations(d_sig, 0, [{
            "shape": "image", "image_path": sig_path,
            "rect": (20, 10, 70, 30), "pivot": (45, 20), "rotation": 0,
        }])
        sig_bbox = bbox_color(d_sig[0], is_green)
        check(f"rot={rot} 裁剪后添加签名位置正确（落在目标矩形）",
              n == 1 and is_near(sig_bbox, (20, 10, 69, 29), 2),
              f"sig={sig_bbox}")

        n = pdfcore.apply_page_annotations(d_sig, 0, [{
            "shape": "rect", "rect": (150, 110, 195, 140),
            "color": "#FFFF00", "width": 3,
        }])
        ann_bbox = bbox_color(d_sig[0], is_yellow)
        check(f"rot={rot} 裁剪后添加标注位置正确",
              n == 1 and ann_bbox is not None
              and ann_bbox[0] >= 147 and ann_bbox[1] >= 107
              and ann_bbox[2] <= 198 and ann_bbox[3] <= 143,
              f"ann={ann_bbox}")
        check(f"rot={rot} 叠加签名/标注后 CropBox 保持裁剪后的范围",
              all(abs(a - b) < 0.05 for a, b in
                  zip(tuple(d_sig[0].cropbox), tuple(crop_box))),
              f"{d_sig[0].cropbox}")

        d_red = fitz.open("pdf", doc.tobytes())
        target = (rb[0] - 2, rb[1] - 2, rb[2] + 2, rb[3] + 2)
        outcome = pdfcore.redact_region(d_red, 0, fitz.Rect(*target))
        red_after = bbox_color(d_red[0], is_red)
        check(f"rot={rot} 裁剪后涂黑清除目标内容且黑块位置正确",
              outcome.ok and red_after is None
              and abs(d_red[0].rect.width - 200) < 0.05
              and abs(d_red[0].rect.height - 160) < 0.05,
              f"ok={outcome.ok} red={red_after} reason={outcome.reason}")
        check(f"rot={rot} 涂黑后 CropBox 保持裁剪后的范围",
              all(abs(a - b) < 0.05 for a, b in
                  zip(tuple(d_red[0].cropbox), tuple(crop_box))),
              f"{d_red[0].cropbox}")

        # 导出后仍是裁剪后的页面大小、签名/标注仍在正确位置、红色内容已被清除
        d_out = fitz.open("pdf", doc.tobytes())
        pdfcore.apply_page_annotations(d_out, 0, [{
            "shape": "image", "image_path": sig_path,
            "rect": (20, 10, 70, 30), "pivot": (45, 20), "rotation": 0,
        }])
        pdfcore.redact_region(d_out, 0, fitz.Rect(*target))
        out_path = os.path.join(TMP, f"crop_rot{rot}_out.pdf")
        pdfcore.export_pages([ExportItem(d_out, 0, 0)], out_path)
        od = fitz.open(out_path)
        op = od[0]
        check(f"rot={rot} 导出后页面尺寸保持 200×160",
              abs(op.rect.width - 200) < 0.05 and abs(op.rect.height - 160) < 0.05,
              str(op.rect))
        check(f"rot={rot} 导出后签名仍位于裁剪页面的正确位置",
              is_near(bbox_color(op, is_green), (20, 10, 69, 29), 2),
              str(bbox_color(op, is_green)))
        check(f"rot={rot} 导出后被涂黑内容仍不可见",
              bbox_color(op, is_red) is None)
        od.close()
        d_out.close()
        d_sig.close()
        d_red.close()
        doc.close()

    print("\n[2. 连续第二次裁剪：保留原 CropBox 偏移]")
    for rot in (0, 90, 180, 270):
        doc, p = make_page(rot)
        ok, _ = crop_around_red(doc, p)
        p = doc.reload_page(p)
        ok2 = pdfcore.crop_page(doc, 0, fitz.Rect(20, 20, 120, 100))
        p = doc.load_page(0)
        check(f"rot={rot} 二次裁剪后页面尺寸为 100×80",
              ok and ok2 and abs(p.rect.width - 100) < 0.05
              and abs(p.rect.height - 80) < 0.05, str(p.rect))
        n = pdfcore.apply_page_annotations(doc, 0, [{
            "shape": "image", "image_path": sig_path,
            "rect": (10, 10, 40, 22), "pivot": (25, 16), "rotation": 0,
        }])
        sig_bbox = bbox_color(doc[0], is_green)
        check(f"rot={rot} 二次裁剪后添加签名仍落在目标位置",
              n == 1 and sig_bbox is not None and 7 <= sig_bbox[0] <= 12
              and 7 <= sig_bbox[1] <= 12 and 38 <= sig_bbox[2] <= 42
              and 20 <= sig_bbox[3] <= 24, str(sig_bbox))
        doc.close()

    print("\n[3. 裁剪后的旋转页面：表单读取/填写/导出]")
    doc, p = make_page(90, with_form=True)
    ok, _ = crop_around_red(doc, p)
    p = doc.reload_page(p)
    fields = pdfcore.page_form_fields(doc, 0)
    res = pdfcore.apply_form_values(doc, {fields[0].xref: "裁剪后填写"})
    out_path = os.path.join(TMP, "crop_form_out.pdf")
    pdfcore.export_pages([ExportItem(doc, 0, 0)], out_path)
    od = fitz.open(out_path)
    of = pdfcore.page_form_fields(od, 0)
    check("裁剪后表单字段仍可识别、填写并在导出后保留值",
          ok and len(fields) == 1 and res.ok == 1 and len(of) == 1
          and of[0].value == "裁剪后填写"
          and all(abs(a - b) < 0.1 for a, b in zip(of[0].rect, fields[0].rect))
          and of[0].rect[0] >= 0 and of[0].rect[1] >= 0
          and of[0].rect[2] <= 200 and of[0].rect[3] <= 160
          and abs(od[0].rect.width - 200) < 0.05
          and abs(od[0].rect.height - 160) < 0.05,
          f"in={fields[0].rect} out={[(x.value, x.rect) for x in of]} rect={od[0].rect}")
    od.close()
    doc.close()

    print("\n[4. 画布完整流程：裁剪后居中置入签名并导出]")
    app = QApplication.instance() or QApplication(sys.argv[:1])
    win = MainWindow(Settings(os.path.join(TMP, "settings.json")))
    win._ask_on_close = False
    win.resize(1200, 880)
    win.show()
    pump(120)
    try:
        src_doc, src_p = make_page(90)
        src = os.path.join(TMP, "canvas_crop_src.pdf")
        src_doc.save(src)
        src_doc.close()
        win.open_files([src])
        pump(350)
        canvas = win.canvas
        ref = win.model.pages[0]
        item = canvas.items[ref.uid]
        canvas.set_signature_paths([sig_path])
        win.act_crop.trigger()
        pump(150)
        bounds = item.page_rect_pt()
        check("画布打开带 /Rotate=90 的页面显示尺寸为 600×400",
              abs(bounds.width() - 600) < 0.1 and abs(bounds.height() - 400) < 0.1,
              f"{bounds.width()}x{bounds.height()}")
        canvas.set_crop_rect(QRectF(120, 80, 360, 240))
        ok, msg = canvas.apply_crop()
        pump(250)
        new_bounds = item.page_rect_pt()
        check("画布裁剪后页面条目立即更新为新尺寸 360×240",
              ok and abs(new_bounds.width() - 360) < 0.1
              and abs(new_bounds.height() - 240) < 0.1,
              f"{new_bounds.width()}x{new_bounds.height()} {msg}")
        canvas.place_signature_centered(sig_path, item)
        msg2 = canvas.apply_signatures()
        pump(350)
        out_path = os.path.join(TMP, "canvas_crop_out.pdf")
        pdfcore.export_pages(win.model.export_items(), out_path)
        od = fitz.open(out_path)
        op = od[0]
        gb = bbox_color(op, is_green)
        cx = None if gb is None else (gb[0] + gb[2]) / 2.0
        cy = None if gb is None else (gb[1] + gb[3]) / 2.0
        check("裁剪后居中置入签名、应用并导出：页面尺寸与签名中心正确",
              abs(op.rect.width - 360) < 0.1 and abs(op.rect.height - 240) < 0.1
              and cx is not None and abs(cx - 180) <= 3 and abs(cy - 120) <= 3,
              f"rect={op.rect} green={gb} center=({cx},{cy}) {msg2}")
        od.close()
    finally:
        win._ask_on_close = False
        win.close()

    print("\n[5. 裁剪前已放置的待应用签名/标注/涂黑框保持原位，超出裁剪区部分直接裁掉]")
    print("    （V7.1.3 起工具不穿插：界面已禁止在有待应用签名/标注时进入裁剪；")
    print("      这里直接走画布底层，验证 _crop_pending_overlays 的兜底几何逻辑仍正确）")
    win2 = MainWindow(Settings(os.path.join(TMP, "settings2.json")))
    win2._ask_on_close = False
    win2.resize(1200, 880)
    win2.show()
    pump(120)
    try:
        src_doc, _ = make_page(0)
        src = os.path.join(TMP, "pending_crop_src.pdf")
        src_doc.save(src)
        src_doc.close()
        win2.open_files([src])
        pump(350)
        canvas2 = win2.canvas
        ref2 = win2.model.pages[0]
        item2 = canvas2.items[ref2.uid]
        canvas2.set_signature_paths([sig_path])
        canvas2.place_signature_at(item2, QPointF(180, 200), sig_path)
        canvas2.place_signature_at(item2, QPointF(340, 320), sig_path)  # 完全在裁剪区外
        sig0 = canvas2.signatures[ref2.uid][0]
        c0 = sig0.bbox().center()
        canvas2.annotations[ref2.uid] = [
            Annotation("rect", "#FF0000", 2, 120, 120, 160, 150),
            Annotation("rect", "#FF0000", 2, 220, 270, 280, 330),  # 部分超出裁剪区
        ]
        canvas2.marks[ref2.uid] = [
            QRectF(220, 260, 60, 80),   # 部分超出：裁剪后保留在页面内的 30x40
            QRectF(300, 20, 40, 30),    # 完全在裁剪区外
        ]
        # 新规则：有未应用签名/标注时界面入口被禁用、强行进裁剪也会被拦
        canvas2._sync_annotations()
        check("有待应用签名/标注时「裁剪」置灰",
              not win2.act_crop.isEnabled(), f"enabled={win2.act_crop.isEnabled()}")
        win2.act_crop.trigger()      # 置灰的 QAction trigger 无动作，应仍留在浏览模式
        pump(120)
        check("有待应用签名/标注时 act_crop.trigger 不会切进裁剪",
              canvas2.mode == "browse", canvas2.mode)
        # 直接走画布底层（绕过界面互斥）验证 _crop_pending_overlays 兜底逻辑
        canvas2.set_mode("crop", ref2.uid)
        pump(150)
        canvas2.set_crop_rect(QRectF(100, 100, 250, 300))
        ok, _ = canvas2.apply_crop()
        pump(250)
        sig1 = canvas2.signatures.get(ref2.uid, [])
        ann1 = canvas2.annotations.get(ref2.uid, [])
        mark1 = canvas2.marks.get(ref2.uid, [])
        c1 = sig1[0].bbox().center() if sig1 else None
        check("裁剪后待应用签名不平移、原位置在页面内的保留，完全落在页外的丢掉",
              ok and len(sig1) == 1 and c1 is not None
              and abs(c1.x() - c0.x()) < 0.1 and abs(c1.y() - c0.y()) < 0.1,
              f"before=({c0.x():.1f},{c0.y():.1f}) after={c1} count={len(sig1)}")
        check("裁剪后待应用标注坐标保持不变，完全落在页外的丢掉",
              len(ann1) == 2
              and abs(ann1[0].x1 - 120) < 0.1 and abs(ann1[0].y1 - 120) < 0.1
              and abs(ann1[0].x2 - 160) < 0.1 and abs(ann1[0].y2 - 150) < 0.1
              and abs(ann1[1].x1 - 220) < 0.1 and abs(ann1[1].y1 - 270) < 0.1
              and abs(ann1[1].x2 - 280) < 0.1 and abs(ann1[1].y2 - 330) < 0.1,
              str([a.bbox() for a in ann1]))
        check("裁剪后待应用涂黑框不平移，只裁掉超出新页面的部分",
              len(mark1) == 1 and abs(mark1[0].left() - 220) < 0.1
              and abs(mark1[0].top() - 260) < 0.1
              and abs(mark1[0].width() - 30) < 0.1
              and abs(mark1[0].height() - 40) < 0.1,
              str(mark1[0]) if mark1 else "无")
        msg_ann = canvas2.apply_annotations()
        pump(200)
        msg = canvas2.apply_signatures()
        pump(300)
        out_path = os.path.join(TMP, "pending_crop_out.pdf")
        pdfcore.export_pages(win2.model.export_items(), out_path)
        od = fitz.open(out_path)
        gb = bbox_color(od[0], is_green)
        cx = None if gb is None else (gb[0] + gb[2]) / 2.0
        cy = None if gb is None else (gb[1] + gb[3]) / 2.0
        rb = bbox_color(od[0], is_red)
        check("裁剪前放置的签名应用并导出后仍在原坐标位置，新页面尺寸不变",
              gb is not None and abs(cx - c0.x()) <= 2
              and abs(cy - c0.y()) <= 2
              and abs(od[0].rect.width - 250) < 0.1
              and abs(od[0].rect.height - 300) < 0.1,
              f"green={gb} center=({cx},{cy}) rect={od[0].rect} {msg}")
        check("裁剪前放置的标注应用并导出后仍在原坐标位置、超出部分被裁掉",
              rb is not None and abs(rb[0] - 120) <= 3 and abs(rb[1] - 120) <= 3
              and rb[2] <= 251 and rb[3] <= 301 and rb[2] > 200 and rb[3] > 250,
              f"red={rb} {msg_ann}")
        od.close()
    finally:
        win2._ask_on_close = False
        win2.close()

    print(f"\n===== V6.5 裁剪坐标/尺寸回归自检：{len(PASS)} 项通过，{len(FAIL)} 项失败 =====")
    if FAIL:
        print("失败项：")
        for name in FAIL:
            print("  - " + name)
        sys.exit(1)


if __name__ == "__main__":
    main()