# -*- coding: utf-8 -*-
"""Raw (cache-bypassing) I/O benchmark + app-like open sequence timing.

Part 1: FILE_FLAG_NO_BUFFERING reads (bypass Windows client cache) to measure
        the real network speed: sequential 8MB, random 4KB/64KB/1MB.
Part 2: mirror what PDFModify does at open time (page rects for all pages,
        document_has_forms, per-page widget scan) and time each stage.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import random
import sys
import time

import fitz

GENERIC_READ = 0x80000000
FILE_SHARE_READ = 0x1
FILE_SHARE_WRITE = 0x2
OPEN_EXISTING = 3
FILE_FLAG_NO_BUFFERING = 0x20000000
FILE_FLAG_SEQUENTIAL_SCAN = 0x08000000
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateFileW.restype = wt.HANDLE
k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE]
k32.ReadFile.argtypes = [wt.HANDLE, wt.LPVOID, wt.DWORD, ctypes.POINTER(wt.DWORD), wt.LPVOID]
k32.ReadFile.restype = wt.BOOL
k32.CloseHandle.argtypes = [wt.HANDLE]
k32.SetFilePointerEx.argtypes = [wt.HANDLE, ctypes.c_longlong, ctypes.POINTER(ctypes.c_longlong), wt.DWORD]


def t() -> float:
    return time.perf_counter()


def open_raw(path: str, flags: int = FILE_FLAG_NO_BUFFERING):
    h = k32.CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, None,
                        OPEN_EXISTING, flags, None)
    if h in (None, 0, INVALID_HANDLE_VALUE):
        raise OSError(ctypes.get_last_error(), "CreateFileW failed")
    return h


def raw_read(h, buf, addr: int, length: int) -> int:
    pos = ctypes.c_longlong(0)
    if not k32.SetFilePointerEx(h, addr, ctypes.byref(pos), 0):
        raise OSError(ctypes.get_last_error(), "seek failed")
    got = wt.DWORD(0)
    if not k32.ReadFile(h, ctypes.cast(buf, wt.LPVOID), length, ctypes.byref(got), None):
        raise OSError(ctypes.get_last_error(), "ReadFile failed")
    return got.value


def bench_raw(path: str, size: int) -> None:
    print("\n=== Raw unbuffered I/O (bypasses client cache) ===", flush=True)
    try:
        h = open_raw(path)
    except OSError as exc:
        print("  cannot open raw:", exc)
        return
    try:
        # sequential 8MB aligned
        chunk = 8 * 1024 * 1024
        buf = ctypes.create_string_buffer(chunk)
        limit = min(size, 128 * 1024 * 1024)
        t0 = t()
        pos = 0
        while pos < limit:
            n = min(chunk, size - pos)
            n_aligned = (n // 4096) * 4096
            got = raw_read(h, buf, pos, n_aligned)
            pos += got
            if got == 0:
                break
        dt = t() - t0
        print(f"  seq 8MB read : {pos/1048576:.1f} MB in {dt:.2f} s -> {pos/1048576/max(dt,1e-6):.1f} MB/s", flush=True)

        # random reads at various sizes
        rng = random.Random(42)
        for kb in (4, 64, 1024):
            nbytes = kb * 1024
            b = ctypes.create_string_buffer(nbytes)
            lats = []
            for _ in range(30):
                off = rng.randrange(0, max(1, (size - nbytes) // 4096)) * 4096
                a = t()
                raw_read(h, b, off, nbytes)
                lats.append(t() - a)
            lats.sort()
            print(f"  rand {kb:5d}KB x30: min {lats[0]*1000:6.1f} ms median {lats[15]*1000:6.1f} ms "
                  f"max {lats[-1]*1000:6.1f} ms", flush=True)

        # sequential with normal (cached) flags but sequential hint
        h2 = open_raw(path, FILE_FLAG_SEQUENTIAL_SCAN)
        buf2 = ctypes.create_string_buffer(chunk)
        t0 = t()
        pos = 0
        while pos < limit:
            got = raw_read(h2, buf2, pos, min(chunk, size - pos))
            pos += got
            if got == 0:
                break
        dt = t() - t0
        k32.CloseHandle(h2)
        print(f"  seq 8MB sequential-hint (cached flag): {pos/1048576:.1f} MB in {dt:.2f} s -> {pos/1048576/max(dt,1e-6):.1f} MB/s", flush=True)
    finally:
        k32.CloseHandle(h)


def app_sequence(path: str) -> None:
    print("\n=== App-like open sequence (current cache state) ===", flush=True)
    t0 = t()
    with open(path, "rb") as f:
        f.read(1024)
    print(f"  header probe            : {t()-t0:.3f} s", flush=True)
    t0 = t()
    doc = fitz.open(path, filetype="pdf")
    print(f"  fitz.open               : {t()-t0:.3f} s  pages={doc.page_count}", flush=True)
    t0 = t()
    for i in range(doc.page_count):
        _ = doc[i].rect
    print(f"  all rects ({doc.page_count})       : {t()-t0:.3f} s", flush=True)
    t0 = t()
    n = 0
    for i in range(doc.page_count):
        for _w in doc[i].widgets():
            n += 1
    print(f"  all widgets scan        : {t()-t0:.3f} s  (widgets={n})", flush=True)
    # form calc rules scan (page widgets again)
    t0 = t()
    for i in range(doc.page_count):
        _ = doc[i].get_text("words", clip=fitz.Rect(0, 0, 1, 1)) if False else None
    print(f"  (text scan skipped)     : {t()-t0:.3f} s", flush=True)
    doc.close()


if __name__ == "__main__":
    p = sys.argv[1]
    sz = os.path.getsize(p)
    app_sequence(p)
    bench_raw(p, sz)
