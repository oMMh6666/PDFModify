"""路径集中管理：开发态与打包态（绿色版 exe）的差异只体现在这里。"""

from __future__ import annotations

import os
import sys


def app_dir() -> str:
    """程序根目录。

    - 打包后（PyInstaller onedir / onefile）：exe 所在目录
      （onefile 的 sys.executable 指向用户看到的那个 exe，不是临时解包目录）
    - 源码运行：项目根目录（src/pdfmodify/paths.py 上溯三层）
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    here = os.path.abspath(__file__)
    return os.path.dirname(os.path.dirname(os.path.dirname(here)))


def config_dir() -> str:
    """配置目录：<程序目录>/config，不存在时创建。"""
    path = os.path.join(app_dir(), "config")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


def signature_dir() -> str:
    """签名图片目录：<程序目录>/signature，不存在时创建。

    用户通过「编辑 → 设置签名...」添加的带透明通道 PNG 都复制保存在这里；
    目录里的每一张 PNG 就是一张可用签名（右键「签名」下级菜单按文件名列出）。
    """
    path = os.path.join(app_dir(), "signature")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


def resource(*parts: str) -> str:
    """打包进程序内部的资源（PyInstaller 解包到 _MEIPASS）。"""
    base = getattr(sys, "_MEIPASS", None) or app_dir()
    return os.path.join(base, *parts)


def native_path(path: str) -> str:
    """把路径统一成当前平台的原生分隔符（Windows 下全是反斜杠 \\）。

    Qt 的 QFileDialog 在 Windows 上返回的是正斜杠（Qt 内部统一用 /），
    直接显示在输入框里、或存进配置再显示出来都很别扭，所以每个
    对话框出入口都过一道这个函数。
    """
    if not path:
        return path
    text = str(path)
    if os.name == "nt":
        text = text.replace("/", "\\")
    return os.path.normpath(text)


def unique_dir_path(parent: str, name: str) -> str:
    """parent 下不重名的子目录路径（只算路径、不创建）：name 已存在时依次试 name_2、name_3…

    另存为 JPG 时导出目录名带秒级时间戳，正常不会重名；同一秒内连续导出两次时靠这个兜底，
    避免覆盖上一次的 JPG。
    """
    candidate = os.path.join(parent, name)
    seq = 2
    while os.path.exists(candidate):
        candidate = os.path.join(parent, f"{name}_{seq}")
        seq += 1
    return candidate


def cache_dir() -> str:
    """临时快照目录（标密撤销用），退出时清空。"""
    path = os.path.join(os.environ.get("TEMP") or os.path.expanduser("~"), "PDFModify_tmp")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path