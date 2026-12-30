# -*- coding: utf-8 -*-
"""Cold-cache experiments on fresh copies of the PDF (run each mode on its own copy).

Usage: python cold_experiments.py <fresh_copy.pdf> <mode>
Modes:
  base              : baseline - open, page rects for all pages, render page 0
  tail8             : sequentially read last 8MB first, then page rects
  head8             : sequentially read first 8MB first, then page rects
  prefetch_bg       : start background sequential read (8MB chunks), while main
                      thread reads page rects one by one and records timeline
  local_stream      : stream-copy whole file to local temp in 8MB chunks, time it,
                      then open local copy
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
import time

import fitz


def t() -> float:
    return time.perf_counter()


def rect_scan(doc, tag: str = "") -> list[float]:
    times = []
    t0 = t()
    for i in range(doc.page_count):
        a = t()
        _ = doc[i].rect
        times.append(t() - a)
    dt = t() - t0
    print(f"  rect scan ({doc.page_count} pages): {dt:.3f} s  "
          f"first={times[0]*1000:.1f}ms  median={sorted(times)[len(times)//2]*1000:.1f}ms  max={max(times)*1000:.1f}ms", flush=True)
    return times


def render0(doc) -> None:
    a = t()
    p = doc[0]
    r = p.rect
    zoom = 1200.0 / r.width
    pix = p.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    print(f"  render p0 @1200px ({pix.width}x{pix.height}): {(t()-a)*1000:.0f} ms", flush=True)


def seq_read(path: str, start: int, length: int, chunk: int = 8 * 1024 * 1024, stop=None) -> int:
    total = 0
    with open(path, "rb", buffering=0) as f:
        f.seek(start)
        while total < length:
            if stop is not None and stop.is_set():
                break
            b = f.read(min(chunk, length - total))
            if not b:
                break
            total += len(b)
    return total


def main() -> None:
    path, mode = sys.argv[1], sys.argv[2]
    size = os.path.getsize(path)
    print(f"mode={mode}  file={path}  size={size/1048576:.1f} MB", flush=True)

    if mode == "base":
        t0 = t()
        doc = fitz.open(path, filetype="pdf")
        print(f"  fitz.open: {t()-t0:.3f} s", flush=True)
        rect_scan(doc)
        render0(doc)
        doc.close()

    elif mode in ("tail8", "head8"):
        n = 8 * 1024 * 1024
        a = t()
        if mode == "tail8":
            got = seq_read(path, size - n, n)
        else:
            got = seq_read(path, 0, n)
        print(f"  seq read {got/1048576:.1f} MB: {t()-a:.3f} s", flush=True)
        t0 = t()
        doc = fitz.open(path, filetype="pdf")
        print(f"  fitz.open: {t()-t0:.3f} s", flush=True)
        rect_scan(doc)
        render0(doc)
        doc.close()

    elif mode == "prefetch_bg":
        t0 = t()
        doc = fitz.open(path, filetype="pdf")
        print(f"  fitz.open: {(t()-t0)*1000:.0f} ms", flush=True)
        # first page on screen right away
        render0(doc)
        stop = threading.Event()
        done = threading.Event()

        def worker():
            a = t()
            seq_read(path, 0, size, stop=stop)
            print(f"  [bg] sequential read finished: {t()-a:.3f} s", flush=True)
            done.set()

        th = threading.Thread(target=worker, daemon=True)
        ts = t()
        th.start()
        # page rects with timeline
        times = []
        stamps = []
        for i in range(doc.page_count):
            a = t()
            _ = doc[i].rect
            times.append(t() - a)
            stamps.append(t() - ts)
        print(f"  rect scan during bg prefetch: {t()-ts:.3f} s total; "
              f"p0={stamps[0]*1000:.0f}ms p50={stamps[49]*1000:.0f}ms p100={stamps[99]*1000:.0f}ms "
              f"p200={stamps[199]*1000:.0f}ms p395={stamps[-1]*1000:.0f}ms", flush=True)
        th.join(timeout=60)
        doc.close()

    elif mode == "local_stream":
        dst_dir = os.path.join(tempfile.gettempdir(), "pdf_stream_probe")
        os.makedirs(dst_dir, exist_ok=True)
        dst = os.path.join(dst_dir, "cold_" + os.path.basename(path))
        chunk = 8 * 1024 * 1024
        t0 = t()
        total = 0
        first_chunk = None
        with open(path, "rb", buffering=0) as src, open(dst, "wb") as out:
            while True:
                a = t()
                b = src.read(chunk)
                if first_chunk is None:
                    first_chunk = t() - a
                if not b:
                    break
                out.write(b)
                out.flush()
                total += len(b)
        dt = t() - t0
        print(f"  stream copy {total/1048576:.1f} MB: {dt:.3f} s ({total/1048576/dt:.1f} MB/s) first 8MB chunk: {first_chunk*1000:.0f} ms", flush=True)
        a = t()
        doc = fitz.open(dst, filetype="pdf")
        print(f"  local fitz.open: {(t()-a)*1000:.1f} ms", flush=True)
        rect_scan(doc)
        render0(doc)
        doc.close()
        try:
            os.remove(dst)
            print("  removed local copy", flush=True)
        except OSError:
            pass


if __name__ == "__main__":
    main()
