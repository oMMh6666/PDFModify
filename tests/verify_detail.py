"""验证"放大后矢量文字糊"这个问题，以及局部高清层（detail）的效果。

复现对象：D:\\Users\\xy.zhang\\Desktop\\01.网络拓扑图(北京-成都-广州-上海).pdf 第 1 页
关键字：FujiXeroxApeosPort C3570IP（字号 11.89pt，整页 6458×4566pt，/Rotate=90）

做法：
1) 模拟 zoom=3 时"整页位图被档位上限封顶"的情况（base 只有 2600px 宽 → 拉伸），
   裁出文字区 → 一眼就能看到糊。
2) 用 render_region_pixmap 按"视口那么大的一块"重新渲染 → 同样放大倍数下是实的。
输出对比图，并算边缘锐度（Laplacian 方差）做量化对比。
"""

from __future__ import annotations

import sys
from pathlib import Path

import fitz
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QImage

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pdfmodify import pdfcore  # noqa: E402
from pdfmodify.render import pixmap_to_qimage  # noqa: E402

PDF = Path(r"D:\Users\xy.zhang\Desktop\01.网络拓扑图(北京-成都-广州-上海).pdf")
OUT = ROOT / "tests" / "shots"
OUT.mkdir(parents=True, exist_ok=True)

ZOOM = 3.0                  # 模拟的界面缩放倍数
VIEW_W = 1200               # 模拟视口像素宽
BASE_BUCKET = 2600          # render.BUCKETS 的上限


def crop(img: QImage, rect_pt: fitz.Rect, ppp: float) -> QImage:
    r = QRect(int(rect_pt.x0 * ppp), int(rect_pt.y0 * ppp),
              max(1, int(rect_pt.width * ppp) + 1), max(1, int(rect_pt.height * ppp) + 1))
    r = r.intersected(img.rect())
    if r.isEmpty():
        r = QRect(0, 0, min(img.width(), 8), min(img.height(), 8))
    return img.copy(r)


def sharpness(img: QImage) -> float:
    """灰度 Laplacian 方差：越大越锐（糊图会明显小）。"""
    g = img.convertToFormat(QImage.Format_Grayscale8)
    w, h = g.width(), g.height()
    if w < 3 or h < 3:
        return 0.0
    bits = bytes(g.constBits())
    stride = g.bytesPerLine()
    vals = []
    for y in range(1, h - 1):
        row = y * stride
        for x in range(1, w - 1):
            i = row + x
            vals.append(4 * bits[i] - bits[i - 1] - bits[i + 1] - bits[i - stride] - bits[i + stride])
    if not vals:
        return 0.0
    mean = sum(vals) / len(vals)
    return sum((v - mean) ** 2 for v in vals) / len(vals)


def main() -> int:
    if not PDF.exists():
        print(f"找不到复现文档：{PDF}")
        return 1
    doc = fitz.open(str(PDF))
    page = doc[0]
    rect = page.rect
    print(f"页面视觉尺寸 {rect.width:.0f}×{rect.height:.0f}pt  /Rotate={page.rotation}")

    target = None
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                if "FujiXerox" in span["text"]:
                    target = fitz.Rect(span["bbox"])
    if target is None:
        print("没找到关键字")
        return 1

    # /Rotate=90（顺时针）：未旋转 (x,y) → 视觉 (H - y, x)
    h0 = page.mediabox.height
    vis = fitz.Rect(h0 - target.y1, target.x0, h0 - target.y0, target.x1)
    print(f"文字视觉坐标 ({vis.x0:.0f},{vis.y0:.0f})-({vis.x1:.0f},{vis.y1:.0f})  宽高 {vis.width:.1f}×{vis.height:.1f}pt")

    base_img = pixmap_to_qimage(pdfcore.render_page_pixmap(doc, 0, BASE_BUCKET))
    base_ppp = base_img.width() / rect.width
    print(f"整页位图 {base_img.width()}×{base_img.height()}px（{base_ppp:.3f} px/pt）")

    pad = 32.0
    area = fitz.Rect(vis.x0 - pad, vis.y0 - pad, vis.x1 + pad, vis.y1 + pad) & rect
    reg_img = pixmap_to_qimage(pdfcore.render_region_pixmap(doc, 0, area, area.width * ZOOM))

    want_w, want_h = int(vis.width * ZOOM), int(vis.height * ZOOM)
    base_crop = crop(base_img, vis, base_ppp)
    base_up = base_crop.scaled(want_w, want_h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

    r_ppp = reg_img.width() / area.width
    reg_crop = crop(reg_img, fitz.Rect(vis.x0 - area.x0, vis.y0 - area.y0,
                                       vis.x1 - area.x0, vis.y1 - area.y0), r_ppp)

    print(f"旧效果：{base_crop.width()}×{base_crop.height()}px 拉到 {want_w}×{want_h}，锐度 {sharpness(base_up):.1f}")
    print(f"高清层：{reg_crop.width()}×{reg_crop.height()}px，锐度 {sharpness(reg_crop):.1f}")

    base_up.save(str(OUT / "detail_before_blurry.png"))
    reg_crop.save(str(OUT / "detail_after_sharp.png"))

    scale = 3
    pw, ph = want_w * scale, want_h * scale
    top = base_up.scaled(pw, ph, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    bot = reg_crop.scaled(pw, ph, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    canvas = QImage(pw, ph * 2 + 12, QImage.Format_RGB888)
    canvas.fill(180)
    from PySide6.QtGui import QPainter
    p = QPainter(canvas)
    p.drawImage(0, 0, top)
    p.drawImage(0, ph + 12, bot)
    p.end()
    canvas.save(str(OUT / "detail_compare.png"))
    print(f"对比图（上=旧效果 下=高清层）：{OUT / 'detail_compare.png'}")

    print("\n=== 任意放大倍数下的像素密度 ===")
    for z in (1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0):
        view_pt = VIEW_W / z
        a = fitz.Rect(vis.x0 - view_pt / 2, vis.y0 - 100,
                      vis.x0 + view_pt / 2, vis.y0 + 100) & rect
        pm = pdfcore.render_region_pixmap(doc, 0, a, VIEW_W)
        ok = pm.width / a.width >= z * 0.95
        print(f"zoom {z:>3}: 视口 {view_pt:6.0f}pt → 块 {pm.width}px，"
              f"{pm.width / a.width:.2f} px/pt {'OK' if ok else '不足'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())