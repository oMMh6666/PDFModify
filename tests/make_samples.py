"""生成自检用的样例 PDF（不入交付，仅供 tests 使用）。"""

from __future__ import annotations

import os

import fitz

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples")


def text_page(doc: fitz.Document, title: str, lines: list[str], size=(595, 842),
              landscape: bool = False) -> None:
    if landscape:
        size = (size[1], size[0])
    page = doc.new_page(width=size[0], height=size[1])
    page.insert_text((60, 80), title, fontsize=22, fontname="hebo")
    y = 130
    for line in lines:
        page.insert_text((60, y), line, fontsize=12, fontname="helv")
        y += 22
        if y > size[1] - 60:
            break
    page.draw_rect(fitz.Rect(50, 60, size[0] - 50, size[1] - 60), color=(0.75, 0.75, 0.75), width=0.8)


def main() -> None:
    os.makedirs(OUT, exist_ok=True)

    # A：普通文字 PDF，5 页，含可检索的唯一标记
    doc = fitz.open()
    for i in range(1, 6):
        text_page(doc, f"Document A - Page {i}", [
            f"Plain paragraph for page {i}.",
            f"MARKER-A-{i:03d} appears here and must be removable.",
            "Tax ID: 91310000MA1FL0XXXX",
            "Amount: 12,345.67 CNY",
            "This text stays visible after redaction tests.",
        ])
    doc.save(os.path.join(OUT, "sample_A.pdf"))
    doc.close()

    # B：带 /Rotate 与横向页，测旋转/导出
    doc = fitz.open()
    text_page(doc, "Document B - Landscape", [
        "Landscape page with MARKER-B-001.",
        "Second line.", "Third line.",
    ], landscape=True)
    text_page(doc, "Document B - Portrait", [
        "Portrait page with MARKER-B-002.", "Another line.",
    ])
    page = doc[1]
    page.set_rotation(90)
    doc.save(os.path.join(OUT, "sample_B.pdf"))
    doc.close()

    # C："扫描件"：整页一张位图，测涂黑不能把整页抹白
    src = fitz.open()
    text_page(src, "Scanned Invoice", [
        "SCAN-MARKER-001 in image body.",
        "Invoice No. 2026-0001",
        "Total: 8,888.00",
        "Bank: ABC Bank Shanghai Branch",
        "Account: 6222 0000 1111 2222",
    ])
    pix = src[0].get_pixmap(dpi=150)
    doc = fitz.open()
    page = doc.new_page(width=pix.width * 72 / 150, height=pix.height * 72 / 150)
    page.insert_image(page.rect, pixmap=pix)
    doc.save(os.path.join(OUT, "sample_C_scan.pdf"))
    doc.close()
    src.close()

    print("samples ->", OUT)
    for name in sorted(os.listdir(OUT)):
        print(" ", name, os.path.getsize(os.path.join(OUT, name)))


if __name__ == "__main__":
    main()