# -*- coding: utf-8 -*-
"""Standalone probe for slow PDF opening on a network share.

Measures where the time goes when reading/rendering a large scanned PDF from a
UNC / mapped network drive. Does not touch the main application.

Usage:
    python probe.py "\\\\server\\share\\file.pdf" [--local-cache-dir DIR]
"""
from __future__ import annotations

import argparse
import mmap
import os
import random
import shutil
import sys
import tempfile
import time

import fitz


def t() -> float:
    return time.perf_counter()


def fmt(sec: float) -> str:
    if sec < 0.01:
        return f"{sec * 1000:.1f} ms"
    if sec < 60:
        return f"{sec:.2f} s"
    return f"{sec:.1f} s ({sec / 60:.1f} min)"


def hr(title: str) -> None:
    print(f"\n=== {title} ===", flush=True)


def sequential_read(path: str, chunk_mb: int = 8, limit_mb: float | None = None) -> tuple[float, int]:
    """Sequential read through OS file cache (buffered), like a download."""
    size = os.path.getsize(path)
    max_bytes = size if limit_mb is None else min(size, int(limit_mb * 1024 * 1024))
    chunk = chunk_mb * 1024 * 1024
    t0 = t()
    total = 0
    with open(path, "rb", buffering=0) as f:
        while total < max_bytes:
            buf = f.read(min(chunk, max_bytes - total))
            if not buf:
                break
            total += len(buf)
    return t() - t0, total


def probe_file_basics(path: str) -> None:
    hr("File basics")
    size = os.path.getsize(path)
    print(f"path      : {path}")
    print(f"size      : {size:,} bytes ({size / 1048576:.1f} MB)")
    t0 = t()
    with open(path, "rb") as f:
        head = f.read(1024)
    print(f"header read: {fmt(t() - t0)}  %PDF- in head: {b'%PDF-' in head}")
    t0 = t()
    with open(path, "rb") as f:
        f.seek(max(0, size - 4096))
        tail = f.read(4096)
    print(f"tail read  : {fmt(t() - t0)}  has startxref: {b'startxref' in tail}  "
          f"has /Encrypt: {b'/Encrypt' in tail}  linearized hint: {b'/Linearized' in head}")


def probe_random_latency(path: str, size: int, count: int = 30) -> None:
    hr("Random read latency on network path")
    rng = random.Random(12345)
    for block_kb in (4, 64, 1024):
        lat = []
        t0_all = t()
        with open(path, "rb", buffering=0) as f:
            for _ in range(count):
                off = rng.randrange(0, max(1, size - block_kb * 1024))
                a = t()
                f.seek(off)
                data = f.read(block_kb * 1024)
                lat.append(t() - a)
                del data
        total = t() - t0_all
        lat.sort()
        print(f"  {block_kb:5d} KB x{count}: min {lat[0]*1000:7.1f} ms  median {lat[len(lat)//2]*1000:7.1f} ms  "
              f"max {lat[-1]*1000:7.1f} ms  total {fmt(total)}")


def probe_stream_read(path: str, size: int) -> None:
    hr("Sequential read (8 MB chunks)")
    for label, fn in (("buffered (C stdio default)", lambda p: open(p, "rb")),
                      ("unbuffered direct", lambda p: open(p, "rb", buffering=0))):
        t0 = t()
        total = 0
        chunk = 8 * 1024 * 1024
        with fn(path) as f:
            while True:
                b = f.read(chunk)
                if not b:
                    break
                total += len(b)
        dt = t() - t0
        print(f"  {label}: {total / 1048576:.1f} MB in {fmt(dt)}  -> {total / 1048576 / max(dt, 1e-6):.1f} MB/s")


def probe_mmap(path: str, size: int) -> None:
    hr("Memory-mapped file on network path")
    try:
        t0 = t()
        fd = os.open(path, os.O_RDONLY)
        mm = mmap.mmap(fd, 0, access=mmap.ACCESS_READ)
        print(f"  mmap create: {fmt(t() - t0)}  len={len(mm):,}")
        # touch first bytes
        a = t()
        _ = mm[0:1024]
        print(f"  mmap first 1KB: {fmt(t() - a)}")
        # sequential scan
        a = t()
        pos = 0
        chunk = 8 * 1024 * 1024
        while pos < size:
            _ = mm[pos:pos + chunk]
            pos += chunk
        dt = t() - a
        print(f"  mmap sequential scan: {fmt(dt)}  -> {size / 1048576 / max(dt, 1e-6):.1f} MB/s")
        # random 64KB
        rng = random.Random(7)
        lats = []
        for _ in range(20):
            off = rng.randrange(0, size - 65536)
            b = t()
            _ = mm[off:off + 65536]
            lats.append(t() - b)
        lats.sort()
        print(f"  mmap random 64KB x20: median {lats[10]*1000:.1f} ms  max {lats[-1]*1000:.1f} ms")
        mm.close()
        os.close(fd)
    except Exception as exc:  # noqa: BLE001
        print(f"  mmap failed: {type(exc).__name__}: {exc}")


def pdf_stage_timings(path: str, label: str, pages_to_render: list[int], widths=(416, 1200)) -> dict:
    hr(f"PyMuPDF stages: {label}")
    out: dict = {}
    t0 = t()
    doc = fitz.open(path, filetype="pdf")
    out["open"] = t() - t0
    print(f"  fitz.open          : {fmt(out['open'])}")
    lin = getattr(doc, "is_linearized", getattr(doc, "is_fast_webaccess", None))
    print(f"  needs_pass={doc.needs_pass}  linearized={lin}  "
          f"xref_length={doc.xref_length()}  metadata_format={doc.metadata.get('format')}")
    t0 = t()
    n = doc.page_count
    out["page_count"] = t() - t0
    print(f"  page_count={n}      : {fmt(out['page_count'])}")
    if n <= 0:
        doc.close()
        return out
    # Stage: read every page rect (what canvas rebuild does for all PageRefs)
    t0 = t()
    sizes = []
    per = []
    for i in range(n):
        a = t()
        r = doc[i].rect
        sizes.append((r.width, r.height))
        per.append(t() - a)
    out["all_rects"] = t() - t0
    print(f"  all page rects ({n}) : {fmt(out['all_rects'])}  "
          f"(median {sorted(per)[len(per)//2]*1000:.1f} ms/page, max {max(per)*1000:.1f} ms)")
    print(f"  first page size: {sizes[0][0]:.1f} x {sizes[0][1]:.1f} pt")
    # Stage: render pages
    out["render"] = {}
    for w in widths:
        for pno in pages_to_render:
            if not (0 <= pno < n):
                continue
            a = t()
            page = doc[pno]
            rect = page.rect
            zoom = max(0.005, float(w) / max(1.0, rect.width))
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            dim = pix.width * pix.height
            dt = t() - a
            out["render"][(w, pno)] = dt
            print(f"  render page {pno:4d} @ {w:4d}px -> {pix.width}x{pix.height}: {fmt(dt)}")
            del pix
    doc.close()
    return out


def stream_copy_to_local(path: str, dst_dir: str, chunk_mb: int = 8,
                         on_chunk=None) -> tuple[str, float]:
    size = os.path.getsize(path)
    os.makedirs(dst_dir, exist_ok=True)
    dst = os.path.join(dst_dir, "local_copy_" + os.path.basename(path))
    chunk = chunk_mb * 1024 * 1024
    t0 = t()
    done = 0
    with open(path, "rb", buffering=0) as src, open(dst, "wb") as out:
        while True:
            buf = src.read(chunk)
            if not buf:
                break
            out.write(buf)
            out.flush()
            done += len(buf)
            if on_chunk:
                on_chunk(done, size)
    dt = t() - t0
    print(f"  copy {done/1048576:.1f} MB -> {dst}\n  time {fmt(dt)}  avg {done/1048576/max(dt,1e-6):.1f} MB/s")
    return dst, dt


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("--local-dir", default=os.path.join(tempfile.gettempdir(), "pdf_stream_probe"))
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    path = args.pdf
    if not os.path.isfile(path):
        print("file not found:", path)
        return 2
    size = os.path.getsize(path)

    probe_file_basics(path)
    with open(path, "rb") as f:
        head = f.read(2048)
    # pdf stage (cold)
    cold = pdf_stage_timings(path, "COLD (right after first open)", [0, 1, 2, 50, 150, 300])
    probe_random_latency(path, size)
    probe_mmap(path, size)
    probe_stream_read(path, size)
    # pdf stage (after sequential read warmed OS cache)
    warm = pdf_stage_timings(path, "AFTER sequential full read (OS cache warm)", [0, 1, 2, 50, 150, 300])

    # copy local then open locally
    hr("Streaming copy to local disk, then open local copy")
    local, cdt = stream_copy_to_local(path, args.local_dir)
    local_stage = pdf_stage_timings(local, "LOCAL COPY", [0, 1, 2, 50, 150, 300])

    hr("Summary")
    print(f"  remote fitz.open          : {fmt(cold.get('open', 0))}")
    print(f"  remote all page rects     : {fmt(cold.get('all_rects', 0))}")
    for k, v in sorted(cold.get("render", {}).items()):
        print(f"  remote render w={k[0]:4d} p={k[1]:3d}: {fmt(v)}   (warm: {fmt(warm.get('render', {}).get(k, 0))})")
    print(f"  local copy time           : {fmt(cdt)}")
    print(f"  local fitz.open           : {fmt(local_stage.get('open', 0))}")
    print(f"  local all page rects      : {fmt(local_stage.get('all_rects', 0))}")
    for k, v in sorted(local_stage.get("render", {}).items()):
        print(f"  local render w={k[0]:4d} p={k[1]:3d}: {fmt(v)}")

    if not args.keep:
        try:
            os.remove(local)
            print("  removed local copy")
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
