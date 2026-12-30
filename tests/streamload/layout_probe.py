# -*- coding: utf-8 -*-
"""Inspect internal layout of the PDF: where xref, page objects and page images live."""
from __future__ import annotations

import mmap
import re
import sys

import fitz


def main(path: str) -> None:
    size = 0
    import os
    size = os.path.getsize(path)
    doc = fitz.open(path, filetype="pdf")
    n = doc.page_count
    print(f"file size={size:,}  pages={n}  xref_length={doc.xref_length()}")
    with open(path, "rb") as f:
        mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        tail = bytes(mm[size - 2048:size])
        m = list(re.finditer(rb"startxref\s+(\d+)", tail))
        xref_off = int(m[-1].group(1)) if m else -1
        print(f"startxref offset = {xref_off:,} ({xref_off/size*100:.1f}% of file)")
        # locate all top-level 'N 0 obj'
        obj_offsets: dict[int, int] = {}
        pat = re.compile(rb"(?:^|[\r\n])(\d+)\s+0\s+obj\b")
        pos = 0
        while True:
            m2 = pat.search(mm, pos)
            if not m2:
                break
            obj_offsets[int(m2.group(1))] = m2.start(1)
            pos = m2.end()
        print(f"found {len(obj_offsets)} top-level objects; last offset={max(obj_offsets.values()):,}")

        # pages: xref, offset, streams
        page_info = []
        for i in range(n):
            p = doc[i]
            x = p.xref
            off = obj_offsets.get(x, -1)
            imgs = p.get_images(full=True)
            img_offs = [obj_offsets.get(im[0], -1) for im in imgs]
            page_info.append((i, x, off, img_offs, len(imgs)))
        first_img_offs = [min([o for o in pi[3] if o >= 0], default=-1) for pi in page_info]
        print("sample pages: page, xref, obj_offset, first_image_offset")
        for i in (0, 1, 2, 10, 50, 100, 200, 300, n - 1):
            pi = page_info[i]
            print(f"  p{i:3d} xref={pi[1]:5d} off={pi[2]:>12,} imgs={pi[4]} first_img_off={first_img_offs[i]:>12,}")
        valid_imgs = [o for o in first_img_offs if o >= 0]
        if valid_imgs:
            valid_imgs_sorted = sorted(valid_imgs)
            print(f"image offsets: min={min(valid_imgs):,}  median={valid_imgs_sorted[len(valid_imgs)//2]:,}  max={max(valid_imgs):,}")
            # correlation: page number vs image offset
            mono = sum(1 for a, b in zip(first_img_offs, first_img_offs[1:]) if a <= b and a >= 0 and b >= 0)
            print(f"image offsets non-decreasing between consecutive pages: {mono}/{n-1}")
            # how many image offsets fall in the first 8MB / first 32MB
            for mb in (8, 32, 64):
                print(f"  pages whose first image offset < {mb}MB: {sum(1 for o in valid_imgs if o < mb*1048576)}")
        # big streams distribution: sample every 25th object with stream keyword
        # find xref stream object (after startxref)
        if xref_off > 0:
            seg = bytes(mm[xref_off:xref_off + 200])
            print("bytes at startxref:", seg[:80])
    mm.close() if False else None
    doc.close()


if __name__ == "__main__":
    main(sys.argv[1])
