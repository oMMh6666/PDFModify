# -*- coding: utf-8 -*-
"""Create a fresh copy on the share with FILE_FLAG_NO_BUFFERING + WRITE_THROUGH,
so the new copy is NOT in the client cache (simulates first-time cold open).

Usage: python make_cold_copy.py <src> <dst>
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import sys

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x1
FILE_SHARE_WRITE = 0x2
CREATE_ALWAYS = 2
OPEN_EXISTING = 3
FILE_FLAG_NO_BUFFERING = 0x20000000
FILE_FLAG_WRITE_THROUGH = 0x80000000
MEM_COMMIT_RESERVE = 0x3000
PAGE_READWRITE = 0x04
CHUNK = 8 * 1024 * 1024

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateFileW.restype = wt.HANDLE
k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE]
k32.ReadFile.argtypes = [wt.HANDLE, wt.LPVOID, wt.DWORD, ctypes.POINTER(wt.DWORD), wt.LPVOID]
k32.ReadFile.restype = wt.BOOL
k32.WriteFile.argtypes = [wt.HANDLE, wt.LPVOID, wt.DWORD, ctypes.POINTER(wt.DWORD), wt.LPVOID]
k32.WriteFile.restype = wt.BOOL
k32.CloseHandle.argtypes = [wt.HANDLE]
k32.VirtualAlloc.restype = ctypes.c_void_p
k32.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wt.DWORD, wt.DWORD]
k32.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wt.DWORD]


def main(src: str, dst: str) -> int:
    size = os.path.getsize(src)
    hs = k32.CreateFileW(src, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, None,
                         OPEN_EXISTING, FILE_FLAG_NO_BUFFERING, None)
    hd = k32.CreateFileW(dst, GENERIC_WRITE, 0, None, CREATE_ALWAYS,
                         FILE_FLAG_NO_BUFFERING | FILE_FLAG_WRITE_THROUGH, None)
    if hs in (0, None) or hd in (0, None):
        print("CreateFile failed", ctypes.get_last_error())
        return 1
    buf = k32.VirtualAlloc(None, CHUNK, MEM_COMMIT_RESERVE, PAGE_READWRITE)
    done = 0
    try:
        while done < size:
            to_read = min(CHUNK, size - done) & ~4095
            if to_read == 0:
                to_read = size - done
            got = wt.DWORD(0)
            if not k32.ReadFile(hs, ctypes.c_void_p(buf), to_read, ctypes.byref(got), None):
                print("ReadFile failed", ctypes.get_last_error()); return 1
            if got.value == 0:
                break
            wrote = wt.DWORD(0)
            if not k32.WriteFile(hd, ctypes.c_void_p(buf), got.value, ctypes.byref(wrote), None):
                print("WriteFile failed", ctypes.get_last_error()); return 1
            done += got.value
        print(f"copied {done} bytes")
    finally:
        k32.VirtualFree(ctypes.c_void_p(buf), 0, 0x8000)
        k32.CloseHandle(hs)
        k32.CloseHandle(hd)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
