"""PDF 读写核心层：项目里**只有这一层**直接使用 PyMuPDF(fitz)。

UI 层完全不碰 fitz，这样：
1) 任何 PDF 异常都在这里统一转成中文错误，不会穿透到 Qt 事件循环；
2) 旋转烘焙、涂黑顺序、加密参数这些实测结论集中在一处。

关键实测结论（别改）：
1. 导入时**不**做 remove_rotation：它会把 CropBox 重置成 MediaBox，改变可见范围。
2. 导出用 `insert_pdf` 不传 rotate，再对输出页 `set_rotation((rot+角度)%360)`——"追加"；
   `insert_pdf(rotate=)` 是"覆盖"，会丢掉源页自带 /Rotate。
3. 涂黑时 `page.rect` 是视觉坐标（含 /Rotate），而 add_redact_annot 作用在未旋转内容坐标，
   必须 `* page.derotation_matrix` 反变换，否则带旋转页面会涂错位置。
4. N-up 必须在**临时副本**上 remove_rotation() 再 show_pdf_page，否则等比缩放算错。
5. `authenticate()` 返回 0=失败，2=user 权限，6=owner 权限（不要用 ==1 判成功）。
"""

from __future__ import annotations

import io
import logging
import math
import os
import re
import secrets
from dataclasses import dataclass, field
from typing import NamedTuple, Sequence

from . import paths, systemfonts
from ._lazy import lazy_module
from .settings import ANNOT_WIDTH_MAX, JPG_DPI_MAX, JPG_DPI_MIN
from .templates import NupTemplate, SplitTemplate
from .textstyle import (DEFAULT_ANNOT_FONT, line_runs, normalize_char_styles,
                        runs_to_char_styles)

_LOG = logging.getLogger(__name__)

# V7 启动提速：PyMuPDF 改成延迟导入（第一次真正用到时 ~300ms，换启动时立刻出窗口）
fitz = lazy_module("fitz")

# 涂黑擦除策略（原来的模块级常量改为用的时候再取 fitz 的枚举，避免 import 本模块就加载 fitz）

# 小于这个尺寸（pt）的框选视为误触（1pt 宽的框会真画出一条黑线）
MIN_REDACT_PT = 2.0

# 拖入图片支持（V7.7）：仅限这几种常见图片格式，真实格式由 Pillow 内容识别，
# 不靠扩展名。图片只允许从拖入入口导入，打开对话框/命令行仍只接受 PDF。
DRAG_IMAGE_FORMATS = frozenset({"JPEG", "PNG", "BMP", "TIFF"})
DRAG_IMAGE_DEFAULT_DPI = 96.0
DRAG_IMAGE_MAX_PIXELS = 150_000_000
PDF_MAX_PAGE_PT = 14400.0
PDF_HEADER_PROBE_BYTES = 1024

# 深度栅格化兜底的 dpi
FALLBACK_RASTER_DPI = 200


class PdfError(Exception):
    """PDF 层统一异常基类（UI 只需捕获它）。"""


class PasswordRequired(PdfError):
    pass


class WrongPassword(PdfError):
    pass


class ExportItem(NamedTuple):
    """导出/拼版的一页来源：文档 + 页号 + 用户追加旋转。"""

    src: fitz.Document
    page_no: int
    rotate: int = 0


@dataclass
class RedactOutcome:
    ok: bool = False
    rasterized: bool = False
    residual: bool = False
    too_small: bool = False
    reason: str = ""
    text_left: int = 0


@dataclass
class SaveOptions:
    user_pw: str = ""    # 打开密钥
    owner_pw: str = ""   # 编辑（权限）密钥
    forbid_modify: bool = False
    forbid_copy: bool = False
    forbid_print: bool = False
    extra: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# 打开 / 关闭
# --------------------------------------------------------------------------- #
def doc_is_open(doc: "fitz.Document | None") -> bool:
    if doc is None:
        return False
    try:
        if getattr(doc, "is_closed", False):
            return False
        return doc.page_count >= 0
    except Exception:  # noqa: BLE001
        return False


def is_network_path(path: str) -> bool:
    """路径是否位于网络共享（UNC 路径或映射的网络驱动器）。"""
    try:
        p = os.path.abspath(path)
    except Exception:  # noqa: BLE001
        return False
    if p.startswith("\\\\"):
        return True
    if len(p) >= 2 and p[1] == ":":
        import sys
        if sys.platform == "win32":
            try:
                import ctypes
                # DRIVE_REMOTE = 4（映射的网络驱动器）
                return int(ctypes.windll.kernel32.GetDriveTypeW(p[:3])) == 4
            except Exception:  # noqa: BLE001
                return False
    return False


def looks_like_pdf_file(path: str) -> bool:
    """按内容判断是不是 PDF（规范允许 %PDF- 前有少量字节，检查前 1024 字节）。"""
    try:
        with open(path, "rb") as f:
            head = f.read(PDF_HEADER_PROBE_BYTES)
    except OSError:
        return False
    return b"%PDF-" in head


def inspect_import_file(path: str) -> str:
    """校验并识别拖入文件的真实格式：返回 "pdf" 或 "image"；非法/不支持抛 PdfError。

    - PDF：检查文件头存在 %PDF-（后续仍由 open_document 做完整打开校验）
    - 图片：Pillow 按内容识别格式，仅接受 JPG / PNG / BMP / TIFF
    - 其他格式（包括伪装成受支持扩展名的文本、GIF、WebP）一律拒绝
    """
    if not os.path.isfile(path):
        raise PdfError(f"文件不存在：{path}")
    if looks_like_pdf_file(path):
        return "pdf"
    try:
        from PIL import Image, UnidentifiedImageError
    except Exception as exc:  # noqa: BLE001
        raise PdfError(f"图片解析组件不可用：{exc}") from exc
    try:
        with Image.open(path) as im:
            fmt = str(im.format or "").upper()
    except (UnidentifiedImageError, OSError) as exc:
        raise PdfError("不是有效的 PDF 或图片文件（仅支持 PDF、JPG、PNG、BMP、TIFF）") from exc
    except Exception as exc:  # noqa: BLE001
        raise PdfError(f"无法识别文件格式：{exc}") from exc
    if fmt not in DRAG_IMAGE_FORMATS:
        raise PdfError(f"不支持的图片格式：{fmt or '未知'}（仅支持 JPG、PNG、BMP、TIFF）")
    return "image"


def _image_dpi(info) -> float:
    """读取图片 DPI 元数据，非法/缺失回退 96 DPI。"""
    raw = info.get("dpi") if hasattr(info, "get") else None
    try:
        if isinstance(raw, (tuple, list)):
            vals = [float(v) for v in raw if v is not None]
            vals = [v for v in vals if v > 0]
            dpi = sum(vals) / len(vals) if vals else DRAG_IMAGE_DEFAULT_DPI
        elif raw is not None:
            dpi = float(raw)
        else:
            dpi = DRAG_IMAGE_DEFAULT_DPI
    except (TypeError, ValueError):
        dpi = DRAG_IMAGE_DEFAULT_DPI
    # TIFF 等格式缺省元数据常被写成 1 DPI，按 1 DPI 换算会把页面撑到 14400pt 上限，
    # 因此过低/过高的 DPI 都按缺失处理，回退 96 DPI。
    if not (24.0 <= dpi <= 2400.0):
        dpi = DRAG_IMAGE_DEFAULT_DPI
    return dpi


def _image_frame_stream(frame) -> bytes:
    """把规范化后的图片帧编码成可嵌入 PDF 的字节流（带透明通道用 PNG）。"""
    from PIL import Image

    has_alpha = (frame.mode in ("RGBA", "LA", "PA")
                 or (frame.mode == "P" and "transparency" in frame.info))
    buf = io.BytesIO()
    if has_alpha:
        frame.convert("RGBA").save(buf, format="PNG")
    elif frame.mode == "CMYK":
        frame.convert("RGB").save(buf, format="JPEG", quality=95)
    else:
        rgb = frame.convert("RGB")
        rgb.save(buf, format="PNG")
    return buf.getvalue()


def open_image_document(path: str) -> fitz.Document:
    """把拖入的图片（JPG/PNG/BMP/TIFF）转成内存中的单/多页 PDF 文档。

    - 真实格式与完整性由 Pillow 校验（verify + 实际取帧），不信任扩展名
    - 按 EXIF 方向摆正；页面尺寸按图片 DPI 换算 pt（缺失按 96 DPI），
      超过 PDF 最大页面边长时等比缩小
    - 多帧 TIFF 每一帧生成一页
    """
    if not os.path.isfile(path):
        raise PdfError(f"文件不存在：{path}")
    try:
        from PIL import Image, ImageOps, UnidentifiedImageError
    except Exception as exc:  # noqa: BLE001
        raise PdfError(f"图片解析组件不可用：{exc}") from exc

    name = os.path.basename(path)
    try:
        with Image.open(path) as probe:
            fmt = str(probe.format or "").upper()
            if fmt not in DRAG_IMAGE_FORMATS:
                raise PdfError(f"{name}：不支持的图片格式：{fmt or '未知'}（仅支持 JPG、PNG、BMP、TIFF）")
            probe.verify()
    except PdfError:
        raise
    except UnidentifiedImageError as exc:
        raise PdfError(f"{name}：不是有效的图片文件") from exc
    except Exception as exc:  # noqa: BLE001
        raise PdfError(f"{name}：图片已损坏或无法读取（{exc}）") from exc

    doc = fitz.open()
    try:
        with Image.open(path) as im:
            dpi = _image_dpi(im.info)
            n_frames = max(1, int(getattr(im, "n_frames", 1) or 1))
            for frame_idx in range(n_frames):
                if frame_idx > 0:
                    im.seek(frame_idx)
                frame = im.copy()
                try:
                    frame = ImageOps.exif_transpose(frame)
                except Exception:  # noqa: BLE001
                    pass
                w, h = frame.size
                if w <= 0 or h <= 0:
                    raise PdfError(f"{name}：图片尺寸非法")
                if w * h > DRAG_IMAGE_MAX_PIXELS:
                    raise PdfError(f"{name}：图片尺寸过大（{w}×{h}，超过 {DRAG_IMAGE_MAX_PIXELS // 1_000_000} 百万像素限制）")
                pw = float(w) * 72.0 / dpi
                ph = float(h) * 72.0 / dpi
                scale = min(1.0, PDF_MAX_PAGE_PT / max(pw, ph)) if max(pw, ph) > 0 else 1.0
                pw = max(1.0, pw * scale)
                ph = max(1.0, ph * scale)
                stream = _image_frame_stream(frame)
                page = doc.new_page(width=pw, height=ph)
                page.insert_image(fitz.Rect(0.0, 0.0, pw, ph), stream=stream,
                                  keep_proportion=False, overlay=True)
        if doc.page_count <= 0:
            raise PdfError(f"{name}：图片没有可用画面")
        return doc
    except PdfError:
        close_quietly(doc)
        raise
    except Exception as exc:  # noqa: BLE001
        close_quietly(doc)
        raise PdfError(f"{name}：无法导入图片（{exc}）") from exc


def open_document(path: str, password: str | None = None) -> fitz.Document:
    """打开 PDF，必要时认证密码。

    V7.7：按真实内容校验（必须存在 %PDF- 文件头，并用 filetype="pdf" 严格打开），
    避免把伪装成 .pdf 的图片/其他格式当 PDF 打开。

    Raises:
        PasswordRequired / WrongPassword / PdfError
    """
    if not os.path.isfile(path):
        raise PdfError(f"文件不存在：{path}")
    if not looks_like_pdf_file(path):
        raise PdfError(f"不是有效的 PDF 文件（文件内容不是 PDF）：{os.path.basename(path)}")
    try:
        doc = fitz.open(path, filetype="pdf")
    except Exception as exc:  # noqa: BLE001
        raise PdfError(
            f"无法打开 PDF（可能已损坏或加密）：{os.path.basename(path)}\n{exc}"
        ) from exc

    if not doc.needs_pass:
        if doc.page_count <= 0:
            close_quietly(doc)
            raise PdfError(f"PDF 没有可显示的页面：{os.path.basename(path)}")
        return doc

    if not password:
        doc.close()
        raise PasswordRequired(os.path.basename(path))

    try:
        ok = doc.authenticate(password)
    except Exception as exc:  # noqa: BLE001
        doc.close()
        raise WrongPassword(f"密码校验异常：{exc}") from exc
    if not ok:
        doc.close()
        raise WrongPassword("密码错误")
    if doc.page_count <= 0:
        close_quietly(doc)
        raise PdfError(f"PDF 没有可显示的页面：{os.path.basename(path)}")
    return doc


def close_quietly(doc: "fitz.Document | None") -> None:
    if doc is None:
        return
    try:
        doc.close()
    except Exception:  # noqa: BLE001
        pass


# --------------------------------------------------------------------------- #
# 页面尺寸 / 渲染
# --------------------------------------------------------------------------- #
def page_size_pt(doc: fitz.Document, page_no: int) -> tuple[float, float]:
    """页面可见区域尺寸（pt）：CropBox 若比 MediaBox 小则取 CropBox。"""
    if not doc_is_open(doc):
        raise PdfError("文档已关闭")
    if not (0 <= page_no < doc.page_count):
        raise PdfError(f"页号越界：{page_no}")
    rect = doc[page_no].rect
    return float(rect.width), float(rect.height)


def render_page_pixmap(doc: fitz.Document, page_no: int, target_width_px: float) -> fitz.Pixmap:
    """按目标像素宽渲染一页（RGB，无 alpha，省 1/4 内存）。

    zoom 用 page.rect 宽（CropBox），而不是 mediabox。
    """
    if not doc_is_open(doc):
        raise PdfError("文档已关闭")
    if not (0 <= page_no < doc.page_count):
        raise PdfError(f"页号越界：{page_no}")
    page = doc[page_no]
    rect = page.rect
    if rect.width <= 0 or rect.height <= 0:
        raise PdfError("页面尺寸非法")
    zoom = max(0.005, float(target_width_px) / float(rect.width))
    zoom = min(zoom, 40.0)  # 防止恶意/异常尺寸把内存打爆
    return page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)


def render_region_pixmap(doc: fitz.Document, page_no: int, clip,
                         target_width_px: float) -> fitz.Pixmap:
    """只渲染页面的一块（视觉坐标，page.rect 空间），用于放大时的局部高清层。

    clip 用 **视觉坐标**：即用户看到的页面坐标，已含文档 /Rotate。
    （实测：同一 clip 与整页渲染后同区域裁剪逐像素一致。）
    """
    if not doc_is_open(doc):
        raise PdfError("文档已关闭")
    if not (0 <= page_no < doc.page_count):
        raise PdfError(f"页号越界：{page_no}")
    page = doc[page_no]
    pr = page.rect
    area = fitz.Rect(clip) & pr
    if area.is_empty or area.width <= 0 or area.height <= 0:
        raise PdfError("局部区域非法")
    zoom = max(0.01, float(target_width_px) / float(area.width))
    zoom = min(zoom, 60.0)
    return page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=area, alpha=False)


# --------------------------------------------------------------------------- #
# 文本检测与搜索（Ctrl+F）
# --------------------------------------------------------------------------- #
def page_has_text(doc: fitz.Document, page_no: int) -> bool:
    """这一页有没有可提取的文字（只有空白不算）。纯图片/扫描页返回 False。"""
    if not doc_is_open(doc):
        return False
    if not (0 <= page_no < doc.page_count):
        return False
    try:
        return bool(doc[page_no].get_text("text").strip())
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("文本检测失败 page=%s: %s", page_no, exc)
        return False


def search_page(doc: fitz.Document, page_no: int, query: str,
                *, limit: int | None = None) -> list[tuple[float, float, float, float]]:
    """在一页里查找 query（不区分大小写，沿用 MuPDF 匹配规则，支持跨行/多词）。

    返回**视觉坐标**（page.rect 空间，已含文档自身 /Rotate）的矩形列表 (x0, y0, x1, y1)，
    按阅读顺序排列。实测：search_for 返回的是未旋转的内容坐标，必须乘
    page.rotation_matrix 才是用户看到的位置（/Rotate=90 时 x/y 会互换）。
    """
    if not query or not doc_is_open(doc):
        return []
    if not (0 <= page_no < doc.page_count):
        return []
    try:
        page = doc[page_no]
        raw = page.search_for(query)
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("搜索失败 page=%s: %s", page_no, exc)
        return []

    page_rect = fitz.Rect(page.rect)
    rotated = page.rotation % 360 != 0
    hits: list[tuple[float, float, float, float]] = []
    for item in raw:
        rect = fitz.Rect(item)
        if rotated:
            mapped = rect * page.rotation_matrix
            rect = fitz.Rect(mapped) if not isinstance(mapped, fitz.Rect) else mapped
        rect = _normalized(rect) & page_rect
        if rect.is_empty or rect.width <= 0 or rect.height <= 0:
            continue
        hits.append((float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)))
        if limit is not None and len(hits) >= limit:
            break
    return hits


# --------------------------------------------------------------------------- #
# 加密与合并导出
# --------------------------------------------------------------------------- #
def build_permissions(options: SaveOptions) -> int:
    perm = (
        fitz.PDF_PERM_PRINT
        | fitz.PDF_PERM_PRINT_HQ
        | fitz.PDF_PERM_COPY
        | fitz.PDF_PERM_ACCESSIBILITY
    )
    if not options.forbid_modify:
        perm |= fitz.PDF_PERM_MODIFY | fitz.PDF_PERM_ANNOTATE | fitz.PDF_PERM_FORM
    if options.forbid_copy:
        perm &= ~fitz.PDF_PERM_COPY
    if options.forbid_print:
        perm &= ~(fitz.PDF_PERM_PRINT | fitz.PDF_PERM_PRINT_HQ)
    return perm


def export_pages(
    items: Sequence[ExportItem],
    out_path: str,
    options: SaveOptions | None = None,
    *,
    garbage: int = 3,
) -> tuple[int, list[str]]:
    """按 items 顺序重建全新 PDF 并保存，返回 (写入页数, 问题列表)。"""
    opts = options or SaveOptions()
    problems: list[str] = []
    out = fitz.open()
    copied_forms: list[tuple[fitz.Document, int, fitz.Page]] = []
    written = 0
    try:
        for index, item in enumerate(items):
            if not doc_is_open(item.src):
                problems.append(f"第 {index + 1} 页来源文档已关闭，已跳过")
                continue
            if not (0 <= item.page_no < item.src.page_count):
                problems.append(f"第 {index + 1} 页页号越界（{item.page_no}），已跳过")
                continue
            rotate = (int(item.rotate) % 360 // 90) * 90
            try:
                out.insert_pdf(item.src, from_page=item.page_no, to_page=item.page_no)
                new_page = out[len(out) - 1]
                if rotate:
                    new_page.set_rotation((new_page.rotation + rotate) % 360)
                copied_forms.append((item.src, item.page_no, new_page))
                written += 1
            except Exception as exc:  # noqa: BLE001
                problems.append(f"第 {index + 1} 页复制失败：{exc}")
        if written == 0:
            raise PdfError("没有可导出的页面（全部被跳过）")
        # insert_pdf 不复制表单控件：把源页上的文本域/复选框在输出页上重建（V5）
        _rebuild_forms_in_export(out, copied_forms, problems)
        _save_with_encryption(out, out_path, opts, garbage=garbage)
    finally:
        close_quietly(out)
    _LOG.info("导出 %d 页 -> %s（跳过 %d 页）", written, out_path, len(problems))
    return written, problems


def _save_with_encryption(doc: fitz.Document, out_path: str, options: SaveOptions,
                          *, garbage: int = 3) -> None:
    """按"两个密码都可能为空"的规则保存。

    实测结论：
      1) 没有任何密码时 PyMuPDF 会静默忽略 permissions —— 文件根本不加密；
         所以"没填密钥"一律不加密，并由 UI 明确告知"权限不会生效"。
      2) 只给 user_pw 而 owner_pw 与它相同 → authenticate() 返回 6=owner，
         勾了"禁止修改"也能随便改。因此 owner 口令必须与 user 不同：
         用户没填编辑密钥 → 生成随机串（不显示），并在 extra 里如实回报。
    """
    user_pw = options.user_pw or ""
    owner_pw = options.owner_pw or ""
    restricted = options.forbid_modify or options.forbid_copy or options.forbid_print
    kwargs: dict = {"garbage": garbage, "deflate": True}

    if user_pw or owner_pw:
        if not owner_pw:
            owner_pw = secrets.token_urlsafe(12)
            options.extra["owner_generated"] = True
        kwargs.update(
            encryption=fitz.PDF_ENCRYPT_AES_256,
            owner_pw=owner_pw,
            user_pw=user_pw,
            permissions=build_permissions(options),
        )
        options.extra["encrypted"] = True
        options.extra["owner_generated_restricted"] = restricted
    else:
        options.extra["encrypted"] = False
        if restricted:
            options.extra["restriction_ignored"] = True

    target_dir = os.path.dirname(os.path.abspath(out_path))
    if target_dir and not os.path.isdir(target_dir):
        os.makedirs(target_dir, exist_ok=True)
    try:
        doc.save(out_path, **kwargs)
    except Exception as exc:  # noqa: BLE001
        raise PdfError(f"保存失败：{out_path}\n{exc}") from exc


def save_new_document(doc: fitz.Document, out_path: str,
                     options: SaveOptions | None = None) -> None:
    _save_with_encryption(doc, out_path, options or SaveOptions())


# --------------------------------------------------------------------------- #
# 另存为 JPG（V6.6）：按 DPI 把每页栅格化成 JPEG
# --------------------------------------------------------------------------- #
# 单页像素上限：约 4 亿像素（RGB 缓冲 ~1.2GB）。1200 DPI 的 A4 是 1.39 亿像素，正常放行；
# 再大（比如 1200 DPI 的 A0）会先把内存吃光，直接按「请降低 DPI」报错跳过。
JPEG_MAX_PIXELS = 400_000_000


def jpeg_page_size(doc: fitz.Document, page_no: int, dpi: int,
                   rotate: int = 0) -> tuple[int, int]:
    """按 DPI 渲染后这一页 JPG 的像素尺寸（含用户追加旋转）。只算尺寸，不真正渲染。"""
    if not doc_is_open(doc):
        raise PdfError("文档已关闭")
    if not (0 <= page_no < doc.page_count):
        raise PdfError(f"页号越界（{page_no}）")
    page = doc[page_no]
    zoom = max(1, int(dpi)) / 72.0
    # 实测 MuPDF 栅格化尺寸是向上取整（A4 595.28pt @300dpi → 2481 而不是 2480），这里保持一致
    width = max(1, int(math.ceil(page.rect.width * zoom - 1e-6)))
    height = max(1, int(math.ceil(page.rect.height * zoom - 1e-6)))
    if int(rotate) % 180 == 90:
        return height, width
    return width, height


def export_page_jpeg(doc: fitz.Document, page_no: int, out_path: str, *,
                     dpi: int = 300, quality: int = 90, rotate: int = 0) -> tuple[int, int]:
    """把一页按 DPI 渲染成白底 RGB 的 JPEG 文件，返回输出像素 (宽, 高)。

    像素尺寸 = 页面尺寸(pt) / 72 × DPI（和 Adobe「导出为 JPEG」同一个算法；
    DPI 翻倍，像素数就是 4 倍，文件体积也大致 4 倍）。
    编码走 Pillow：4:2:0 色度降采样（subsampling=2）+ optimize，质量由 quality 控制，
    避免质量 100 时体积爆炸；JPEG 头里写入 dpi，看图软件显示的分辨率与所选 DPI 一致。
    rotate 是用户追加旋转（PageRef.rotate，顺时针为正），90°/270° 输出时把位图转向。
    """
    from PIL import Image  # Pillow 已是项目依赖（requirements.txt / build.py）

    if not doc_is_open(doc):
        raise PdfError("文档已关闭")
    if not (0 <= page_no < doc.page_count):
        raise PdfError(f"页号越界（{page_no}）")
    dpi = max(JPG_DPI_MIN, min(JPG_DPI_MAX, int(dpi)))
    quality = max(1, min(100, int(quality)))
    try:
        page = doc[page_no]
        zoom = dpi / 72.0
        est_w = page.rect.width * zoom
        est_h = page.rect.height * zoom
        if est_w * est_h > JPEG_MAX_PIXELS:
            raise PdfError(f"页面像素过大（约 {int(est_w)}×{int(est_h)}），请降低 DPI 再导出")
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    except PdfError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise PdfError(f"第 {page_no + 1} 页渲染失败：{exc}") from exc

    pix_w, pix_h, pix_n = pix.width, pix.height, pix.n
    raw = None
    try:
        # samples_mv 是零拷贝内存视图（老版 PyMuPDF 没有就退回 bytes 拷贝）
        raw = getattr(pix, "samples_mv", None)
        if raw is None:
            raw = pix.samples
        if pix_n == 1:
            image = Image.frombytes("L", (pix_w, pix_h), raw)
        elif pix_n >= 4:
            image = Image.frombytes("RGBA", (pix_w, pix_h), raw).convert("RGB")
        else:
            image = Image.frombytes("RGB", (pix_w, pix_h), raw)
    finally:
        # 及时释放位图缓冲（1200 DPI 单页可达几百 MB），别让它和编码缓冲同时占内存
        pix = None
        raw = None

    rot = int(rotate) % 360
    if rot:
        # 画布旋转是顺时针为正；Pillow 的 transpose 常量按逆时针命名（ROTATE_270 = 顺时针 90°）
        method = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180,
                  270: Image.Transpose.ROTATE_90}.get((rot // 90) * 90)
        if method is not None:
            image = image.transpose(method)

    try:
        image.save(out_path, "JPEG", quality=quality, subsampling=2, optimize=True,
                   dpi=(dpi, dpi))
    except Exception as exc:  # noqa: BLE001
        raise PdfError(f"写入 JPG 失败：{out_path}\n{exc}") from exc
    return image.size


# --------------------------------------------------------------------------- #
# 真涂黑
# --------------------------------------------------------------------------- #
def _normalized(rect: "fitz.Rect") -> fitz.Rect:
    return fitz.Rect(min(rect.x0, rect.x1), min(rect.y0, rect.y1),
                     max(rect.x0, rect.x1), max(rect.y0, rect.y1))


def _rect_mul(rect: "fitz.Rect", matrix: "fitz.Matrix") -> fitz.Rect:
    """矩形四角经矩阵变换后的轴对齐包围盒（不依赖 Rect * Matrix 的实现细节）。"""
    r = _normalized(fitz.Rect(rect))
    pts = [fitz.Point(x, y) * matrix
           for x, y in ((r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1))]
    xs = [float(p.x) for p in pts]
    ys = [float(p.y) for p in pts]
    return fitz.Rect(min(xs), min(ys), max(xs), max(ys))


def _page_cropbox_abs(page: "fitz.Page") -> fitz.Rect:
    """当前 CropBox 在未旋转内容坐标里的绝对矩形（相对 MediaBox 左上角）。"""
    mb = _normalized(fitz.Rect(page.mediabox))
    cb = _normalized(fitz.Rect(page.cropbox))
    dx, dy = cb.x0 - mb.x0, cb.y0 - mb.y0
    return fitz.Rect(dx, dy, dx + cb.width, dy + cb.height)


def _page_is_cropped(page: "fitz.Page") -> bool:
    """这一页的可见范围是否已被 CropBox 收窄（与 MediaBox 不一致）。"""
    mb = _normalized(fitz.Rect(page.mediabox))
    cb = _normalized(fitz.Rect(page.cropbox))
    return any(abs(a - b) > 0.05 for a, b in
               ((cb.x0, mb.x0), (cb.y0, mb.y0), (cb.x1, mb.x1), (cb.y1, mb.y1)))


def _visual_rect_to_full_visual(page: "fitz.Page", rect: "fitz.Rect") -> fitz.Rect:
    """当前可见页的视觉坐标（page.rect 空间）→ 未裁剪整页的视觉坐标。"""
    mb = _normalized(fitz.Rect(page.mediabox))
    cb = _normalized(fitz.Rect(page.cropbox))
    r = _normalized(fitz.Rect(rect))
    rot = int(page.rotation) % 360
    if rot == 90:
        ox, oy = mb.y1 - cb.y1, cb.x0 - mb.x0
    elif rot == 180:
        ox, oy = mb.x1 - cb.x1, mb.y1 - cb.y1
    elif rot == 270:
        ox, oy = cb.y0 - mb.y0, mb.x1 - cb.x1
    else:
        ox, oy = cb.x0 - mb.x0, cb.y0 - mb.y0
    return fitz.Rect(ox + r.x0, oy + r.y0, ox + r.x1, oy + r.y1)


def _visual_rect_to_content_abs(page: "fitz.Page", rect: "fitz.Rect") -> fitz.Rect:
    """当前可见页的视觉坐标（page.rect 空间）→ 未旋转内容绝对坐标（相对 MediaBox 左上角）。

    PyMuPDF 的 rotation/derotation_matrix 在页面裁过 CropBox 后给的是「相对 CropBox
    左上角」的内容坐标，而 set_cropbox / add_redact_annot / draw_rect 等写操作最终
    需要未旋转内容绝对坐标；这里统一把 CropBox 偏移补回去。
    """
    local = _rect_mul(fitz.Rect(rect), page.derotation_matrix)
    cb = _page_cropbox_abs(page)
    return _normalized(fitz.Rect(cb.x0 + local.x0, cb.y0 + local.y0,
                                 cb.x0 + local.x1, cb.y0 + local.y1))


def visual_to_content_rect(page: "fitz.Page", rect: "fitz.Rect") -> fitz.Rect:
    """视觉矩形（含 /Rotate 与 CropBox）→ 未旋转内容绝对坐标。"""
    try:
        return _visual_rect_to_content_abs(page, fitz.Rect(rect))
    except Exception:  # noqa: BLE001
        return _normalized(fitz.Rect(rect))


def redact_region(doc: fitz.Document, page_no: int, rect: "fitz.Rect", *,
                  rasterize_on_residual: bool = False) -> RedactOutcome:
    """把视觉矩形 rect 区域内的内容彻底抹除，然后画黑块。

    入参 rect 用**视觉坐标**（page.rect 空间），本函数负责换算。

    顺序是硬性的：
      1) 尺寸门槛（< 2pt 直接拒绝）
      2) 视觉 → 内容坐标（derotation）
      3) add_redact_annot(rect)，不传 fill（否则黑块本身会进 get_drawings）
      4) apply_redactions(images=PIXELS, graphics=COVERED, text=REMOVE)
         PIXELS 而不是 REMOVE：扫描件整页就是一张位图，REMOVE 会把整页删空
      5) 自检（字符中心点口径）
      6) 干净 → draw_rect 纯黑块；有残留 → 按设置栅格化或如实回报风险
    """
    outcome = RedactOutcome()
    if not doc_is_open(doc):
        outcome.reason = "文档已关闭"
        return outcome
    if not (0 <= page_no < doc.page_count):
        outcome.reason = f"页号越界：{page_no}"
        return outcome

    page = doc[page_no]
    visual_page_rect = fitz.Rect(page.rect)
    target_visual = fitz.Rect(rect) & visual_page_rect
    if (target_visual.is_empty or target_visual.width < MIN_REDACT_PT
            or target_visual.height < MIN_REDACT_PT):
        outcome.too_small = True
        return outcome

    target = visual_to_content_rect(page, target_visual)
    # 实测：PyMuPDF 1.24 在「带 /Rotate 且 CropBox 非零偏移」的页面上，
    # add_redact_annot / draw_rect 会忽略 CropBox 偏移 → 涂黑落到别处。
    # 擦除期间临时把 CropBox 展开到 MediaBox（整页坐标没有偏移），做完再恢复 CropBox。
    saved_crop = _normalized(fitz.Rect(page.cropbox)) if _page_is_cropped(page) else None
    try:
        if saved_crop is not None:
            page.set_cropbox(page.mediabox)
            page = doc.load_page(page_no)
        try:
            page.add_redact_annot(target)
            page.apply_redactions(
                images=fitz.PDF_REDACT_IMAGE_PIXELS,
                graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                text=fitz.PDF_REDACT_TEXT_REMOVE,
            )
        except Exception as exc:  # noqa: BLE001
            outcome.reason = f"擦除失败：{exc}"
            _LOG.exception("apply_redactions 失败")
            return outcome

        # apply_redactions 后旧 Page 失效，必须重新取页
        page = doc.load_page(page_no)
        dirty = _region_dirty(page, target)

        if dirty is None:
            try:
                page.draw_rect(target, color=None, fill=(0, 0, 0), width=0)
            except Exception as exc:  # noqa: BLE001
                outcome.reason = f"绘制黑块失败：{exc}"
                return outcome
            outcome.ok = True
            outcome.reason = "已彻底抹除并涂黑"
            return outcome

        outcome.text_left = dirty[1]
        if not rasterize_on_residual:
            try:
                page.draw_rect(target, color=None, fill=(0, 0, 0), width=0)
            except Exception as exc:  # noqa: BLE001
                outcome.reason = f"绘制黑块失败：{exc}"
                return outcome
            outcome.ok = True
            outcome.residual = True
            outcome.reason = f"区域内有不可单独删除的{_DIRTY_LABEL.get(dirty[0], '内容')}，已黑块覆盖（可被还原）"
            return outcome

        # 深度栅格化：先恢复可见范围，再按「当前可见画面」整页栅格化替换（会把裁剪扁平成新页尺寸）
        if saved_crop is not None:
            page = doc.load_page(page_no)
            page.set_cropbox(saved_crop)
            saved_crop = None
        try:
            _rasterize_replace(doc, page_no, [target_visual])
        except Exception as exc:  # noqa: BLE001
            outcome.reason = f"深度栅格化失败：{exc}"
            return outcome
        outcome.ok = True
        outcome.rasterized = True
        outcome.reason = "区域含无法单独删除的图案，已整页栅格化（本页文字将不可搜索）"
        return outcome
    finally:
        if saved_crop is not None:
            try:
                restore_page_obj = doc.load_page(page_no)
                restore_page_obj.set_cropbox(saved_crop)
            except Exception as exc:  # noqa: BLE001
                _LOG.warning("恢复 CropBox 失败 page=%s: %s", page_no, exc)


_DIRTY_LABEL = {"text": "残留文字", "image": "残留位图", "vector": "残留矢量图形"}


def _region_dirty(page: "fitz.Page", rect: "fitz.Rect") -> tuple[str, int] | None:
    """自检：矩形内是否还有"应当删掉却仍在"的内容。

    口径：**字符中心点是否落在框内**。MuPDF 对边界字形是保留的，
    用 get_text("words", clip=) 会把"只是压到边"的字符算成残留 → 每次都误判。
    矢量只认完全落在框内的（REMOVE_IF_COVERED 已删掉该删的）。
    图像完全不检查：images=PIXELS 是就地抹像素，图对象必然还在。
    """
    residual = 0
    try:
        for block in page.get_text("rawdict")["blocks"]:
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    for char in span.get("chars", []):
                        box = fitz.Rect(char["bbox"])
                        center = fitz.Point((box.x0 + box.x1) / 2.0, (box.y0 + box.y1) / 2.0)
                        if rect.contains(center):
                            residual += 1
    except Exception:  # noqa: BLE001
        pass
    if residual:
        return ("text", residual)

    region_area = max(rect.get_area(), 1.0)
    try:
        for drawing in page.get_drawings():
            dr = fitz.Rect(drawing.get("rect", fitz.Rect()))
            if not rect.contains(dr):
                continue
            if dr.get_area() > region_area * 8:
                continue
            return ("vector", 1)
    except Exception:  # noqa: BLE001
        pass
    return None


def _rasterize_replace(doc: fitz.Document, page_no: int,
                       black_rects: Sequence["fitz.Rect"]) -> None:
    """整页栅格化后替换原页（页数、页序不变）。"""
    page = doc[page_no]
    rect = fitz.Rect(page.rect)
    pix = page.get_pixmap(dpi=FALLBACK_RASTER_DPI, alpha=False)

    temp = fitz.open()
    try:
        new_page = temp.new_page(width=rect.width, height=rect.height)
        new_page.insert_image(fitz.Rect(0, 0, rect.width, rect.height), pixmap=pix)
        for black in black_rects:
            clipped = fitz.Rect(black) & rect
            if not clipped.is_empty:
                new_page.draw_rect(clipped, color=None, fill=(0, 0, 0), width=0)
        doc.delete_page(page_no)
        start_at = page_no if page_no < doc.page_count else -1
        doc.insert_pdf(temp, from_page=0, to_page=0, start_at=start_at)
    finally:
        close_quietly(temp)


def crop_page(doc: fitz.Document, page_no: int, rect: "fitz.Rect") -> bool:
    """按视觉矩形 rect（page.rect 空间，已含 /Rotate）设置页面 CropBox（裁剪页面）。

    - 只收窄可见范围，不删除页面内容；导出/打印/旋转与现有坐标体系一致。
    - 画面以外被隐藏的内容以后仍可继续裁剪保留区域（只改 CropBox）。
    - 矩形已与当前页面一致，或过小/非法时返回 False（不做修改）。
    """
    if not doc_is_open(doc) or not (0 <= page_no < doc.page_count):
        return False
    page = doc.load_page(page_no)
    current = fitz.Rect(page.rect)
    target = _normalized(fitz.Rect(rect)) & current
    if target.is_empty or target.width < 4.0 or target.height < 4.0:
        return False
    if (abs(target.x0 - current.x0) < 0.05 and abs(target.y0 - current.y0) < 0.05
            and abs(target.x1 - current.x1) < 0.05 and abs(target.y1 - current.y1) < 0.05):
        return False
    # 视觉坐标 → 未旋转内容绝对坐标（含当前 CropBox 偏移；支持连续多次裁剪），
    # 再夹回当前可见范围（不能借裁剪把已裁掉的内容再扩出来）。
    try:
        content = _visual_rect_to_content_abs(page, target)
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("裁剪坐标换算失败 page=%s: %s", page_no, exc)
        return False
    content = _normalized(content) & _page_cropbox_abs(page)
    if content.is_empty or content.width < 4.0 or content.height < 4.0:
        return False
    try:
        page.set_cropbox(content)
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("设置 CropBox 失败 page=%s: %s", page_no, exc)
        return False
    return True


def snapshot_page(doc: fitz.Document, page_no: int, out_path: str) -> str:
    """把单页导出成临时 PDF（标密撤销快照）。"""
    temp = fitz.open()
    try:
        temp.insert_pdf(doc, from_page=page_no, to_page=page_no)
        if temp.page_count != 1:
            raise PdfError("快照失败：页数不为 1")
        temp.save(out_path, garbage=1, deflate=True)
    finally:
        close_quietly(temp)
    return out_path


def restore_page(doc: fitz.Document, page_no: int, snapshot_path: str) -> None:
    snap = fitz.open(snapshot_path)
    try:
        if snap.page_count != 1:
            raise PdfError("快照文件损坏")
        if not (0 <= page_no < doc.page_count):
            raise PdfError(f"页号越界：{page_no}")
        doc.delete_page(page_no)
        start_at = page_no if page_no < doc.page_count else -1
        doc.insert_pdf(snap, from_page=0, to_page=0, start_at=start_at)
    finally:
        close_quietly(snap)


# --------------------------------------------------------------------------- #
# 拼版（N-up）
# --------------------------------------------------------------------------- #
def build_nup_document(template: NupTemplate, items: Sequence[ExportItem],
                       *, auto_rotate: bool = True) -> tuple[fitz.Document, int]:
    """按模板把 items 拼成新文档，返回 (新文档, 拼版页数)。

    做法：新建空白大页 → 每格 show_pdf_page(cell, tmp, 0, keep_proportion=True, rotate)。
    源页先在临时副本上 remove_rotation() 把 /Rotate 烘掉再放（否则等比缩放算错）。
    keep_proportion=True 本身已是"等比 + 居中"。最后一格不满直接少放，不补空白页。
    """
    tpl = template.sanitized()
    sheet_w, sheet_h = tpl.sheet_size()
    capacity = tpl.capacity
    cell_w, cell_h = tpl.cell_size()

    out = fitz.open()
    if not items:
        return out, 0

    sheets = 0
    for start in range(0, len(items), capacity):
        chunk = list(items[start:start + capacity])
        page = out.new_page(width=sheet_w, height=sheet_h)
        for slot, item in enumerate(chunk):
            if not doc_is_open(item.src) or not (0 <= item.page_no < item.src.page_count):
                continue
            col, row = tpl.cell_at(slot)
            x0, y0, x1, y1 = tpl.cell_rect(col, row)
            cell = fitz.Rect(x0, y0, x1, y1)
            rotate = (int(item.rotate) % 360 // 90) * 90

            temp = fitz.open()
            try:
                temp.insert_pdf(item.src, from_page=item.page_no, to_page=item.page_no)
                tpage = temp[0]
                if tpage.rotation:
                    tpage.remove_rotation()
                if auto_rotate and _needs_rotation(tpage.rect, cell, tpl.fit):
                    rotate = (rotate + 90) % 360
                page.show_pdf_page(cell, temp, 0, keep_proportion=True, rotate=rotate)
            except Exception as exc:  # noqa: BLE001
                _LOG.warning("拼版放页失败 page=%d slot=%d: %s", item.page_no, slot, exc)
            finally:
                close_quietly(temp)
            if tpl.draw_border:
                try:
                    page.draw_rect(cell, color=(0.62, 0.62, 0.62), width=0.5)
                except Exception:  # noqa: BLE001
                    pass
        sheets += 1
    return out, sheets


# --------------------------------------------------------------------------- #
# 拆分（拼版的反向操作）：一页按模板的行列切成多张页
# --------------------------------------------------------------------------- #
def build_split_document(template: SplitTemplate, items: Sequence[ExportItem],
                         *, auto_rotate: bool = True) -> tuple[fitz.Document, list[int]]:
    """把 items 里每一页按模板切成多张页，返回 (新文档, 每页拆出的张数列表)。

    做法：源页先在临时副本上把 /Rotate 和用户旋转烘焙掉（remove_rotation），
    此时 temp 页的坐标系 == 用户看到的视觉坐标；再在页面范围内按行列取块 clip，
    每块开一张同尺寸的新页，show_pdf_page(clip=...) 把该区域原样搬过去——
    矢量文字仍然是文字（可搜索/可复制），不是截图。

    某页放不下（边距/间距太大，tile_rects 返回空）时该页拆出 0 张，由调用方提示。
    """
    tpl = template.sanitized()
    out = fitz.open()
    counts: list[int] = []
    for item in items:
        if not doc_is_open(item.src) or not (0 <= item.page_no < item.src.page_count):
            counts.append(0)
            continue
        temp = fitz.open()
        made = 0
        try:
            temp.insert_pdf(item.src, from_page=item.page_no, to_page=item.page_no)
            tpage = temp[0]
            rot = (int(item.rotate) % 360 // 90) * 90
            if rot:
                tpage.set_rotation((tpage.rotation + rot) % 360)
            if tpage.rotation:
                tpage.remove_rotation()
                tpage = temp.reload_page(tpage)      # remove_rotation 后必须重取页对象
            rect = tpage.rect
            for (x0, y0, x1, y1) in tpl.tile_rects(rect.width, rect.height):
                w, h = x1 - x0, y1 - y0
                if w <= 1.0 or h <= 1.0:
                    continue
                page = out.new_page(width=w, height=h)
                page.show_pdf_page(fitz.Rect(0, 0, w, h), temp, 0,
                                   clip=fitz.Rect(x0, y0, x1, y1), keep_proportion=False)
                made += 1
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("拆页失败 page=%d: %s", item.page_no, exc)
        finally:
            close_quietly(temp)
        counts.append(made)
    return out, counts


def _needs_rotation(src_rect: "fitz.Rect", cell: "fitz.Rect", fit: str) -> bool:
    """源页横竖与格子横竖不一致时转 90°，让内容尽量占满格子。返回是否需要追加旋转。"""
    s_landscape = src_rect.width > src_rect.height
    c_landscape = cell.width > cell.height
    if s_landscape == c_landscape:
        return False
    # 只有"转了之后明显更大"才转：比较 contain 缩放比
    s_w, s_h = src_rect.width, src_rect.height
    contain = min(cell.width / s_w, cell.height / s_h)
    contain_rot = min(cell.width / s_h, cell.height / s_w)
    return contain_rot > contain * 1.02


def iter_pdf_paths(args) -> list[str]:
    """命令行/拖放参数 → PDF 路径列表（过滤不存在与非 PDF）。"""
    result: list[str] = []
    for raw in args:
        path = os.path.abspath(str(raw))
        if os.path.isfile(path) and path.lower().endswith(".pdf"):
            result.append(path)
    return result


def _parse_hex_color(value: object, fallback: tuple[float, float, float] = (0.898, 0.224, 0.208)
                     ) -> tuple[float, float, float]:
    text = str(value or "").strip().lstrip("#")
    if len(text) == 6:
        try:
            return (int(text[0:2], 16) / 255.0, int(text[2:4], 16) / 255.0,
                    int(text[4:6], 16) / 255.0)
        except ValueError:
            pass
    return fallback


def _rotate_xy_deg(x: float, y: float, cx: float, cy: float, deg: float) -> tuple[float, float]:
    """绕 (cx, cy) 顺时针旋转 deg 度（y 向下的页面坐标）。"""
    if abs(deg) < 1e-9:
        return x, y
    rad = math.radians(deg)
    c, s = math.cos(rad), math.sin(rad)
    dx, dy = x - cx, y - cy
    return cx + dx * c - dy * s, cy + dx * s + dy * c


def _spec_pivot(spec: dict, default: tuple[float, float]) -> tuple[float, float]:
    raw = spec.get("pivot")
    if isinstance(raw, (list, tuple)) and len(raw) >= 2:
        try:
            return float(raw[0]), float(raw[1])
        except (TypeError, ValueError):
            pass
    return default


def _insert_signature_image(op: "fitz.Page", image_path: str, rect: "fitz.Rect",
                            rotation: float, pivot: tuple[float, float]) -> None:
    """把带透明通道的 PNG 签名图插入叠加页；任意角度旋转先在 RGBA 像素上转好再嵌入。"""
    from PIL import Image  # Pillow 已是项目依赖（requirements.txt / build.py）

    with Image.open(image_path) as source:
        image = source.convert("RGBA")
        if abs(rotation) >= 0.01:
            # 屏幕/PDF 角度是顺时针为正；Pillow rotate() 正角是逆时针，所以取 -rotation。
            image = image.rotate(-rotation, resample=Image.Resampling.BICUBIC, expand=True)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
    data = buffer.getvalue()
    if abs(rotation) >= 0.01:
        w, h = rect.width, rect.height
        rad = math.radians(rotation)
        cos_a, sin_a = abs(math.cos(rad)), abs(math.sin(rad))
        bw = w * cos_a + h * sin_a
        bh = w * sin_a + h * cos_a
        cx, cy = pivot
        target = fitz.Rect(cx - bw / 2.0, cy - bh / 2.0, cx + bw / 2.0, cy + bh / 2.0)
    else:
        target = rect
    # stream=PNG 字节流：PyMuPDF 会把 alpha 通道写成 /SMask，透明背景保持透明
    op.insert_image(target, stream=data, overlay=True, keep_proportion=False)


def _annot_spec_char_styles(raw_text: str, spec: dict) -> list[dict]:
    """解析标注文本 spec 的逐字符样式（兼容 char_styles / styles / runs / font 整体字段）。"""
    if not raw_text:
        return []
    runs = spec.get("runs")
    if isinstance(runs, (list, tuple)) and runs:
        return runs_to_char_styles(raw_text, runs)
    styles = spec.get("char_styles")
    if styles is None:
        styles = spec.get("styles")
    if isinstance(styles, (list, tuple)) and styles:
        return normalize_char_styles(raw_text, styles)
    base = {
        "font": str(spec.get("font") or spec.get("family") or "").strip(),
        "bold": bool(spec.get("bold", False)),
        "italic": bool(spec.get("italic", False)),
    }
    return [dict(base) for _ in raw_text]


def _resolve_annot_face(family: str, bold: bool, italic: bool):
    """解析标注文本字体（本机字体）；找不到选中字体时退回默认微软雅黑。"""
    name = str(family or "").strip() or DEFAULT_ANNOT_FONT
    face = systemfonts.resolve_font(name, bool(bold), bool(italic))
    if face is not None:
        return face
    if name.casefold() != DEFAULT_ANNOT_FONT.casefold():
        face = systemfonts.resolve_font(DEFAULT_ANNOT_FONT, bool(bold), bool(italic))
        if face is not None:
            return face
    for candidate in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyh.ttf",
                      r"C:\Windows\Fonts\simsun.ttc", r"C:\Windows\Fonts\simhei.ttf"):
        if os.path.isfile(candidate):
            return systemfonts.ResolvedFont(candidate, 0, False, bool(italic))
    return None


def _annot_face_key(face) -> tuple:
    if face is None:
        return ("", 0, False, False)
    return (str(face.path), int(face.index), bool(face.synthetic_bold),
            bool(face.synthetic_italic))


def _prepare_annot_text_layout(text_records: list[dict]):
    """按逐字符样式拆分字体、准备字体子集并生成逐行绘制片段。

    返回 (layout_records, prepared, temp_files)：
      prepared[font_key] = {fontname, fontfile, measure, synth_bold, synth_italic}
    """
    resolve_cache: dict[tuple[str, bool, bool], object] = {}
    glyphs_cache: dict[tuple[str, int], frozenset[int] | None] = {}

    def resolve(family: str, bold: bool, italic: bool):
        key = (str(family or "").strip() or DEFAULT_ANNOT_FONT, bool(bold), bool(italic))
        if key not in resolve_cache:
            resolve_cache[key] = _resolve_annot_face(*key)
        return resolve_cache[key]

    def glyphs_for(face):
        if face is None or not getattr(face, "path", ""):
            return None
        k = (str(face.path), int(face.index))
        if k not in glyphs_cache:
            glyphs_cache[k] = systemfonts.glyph_set(face.path, face.index)
        return glyphs_cache[k]

    def split_by_coverage(segment: str, style: dict):
        family = style.get("font") or DEFAULT_ANNOT_FONT
        bold = bool(style.get("bold"))
        italic = bool(style.get("italic"))
        face = resolve(family, bold, italic)
        if face is None:
            face = resolve(DEFAULT_ANNOT_FONT, bold, italic)
        fallback = None
        main_glyphs = glyphs_for(face)
        pieces: list[tuple[str, object]] = []
        cur_text = ""
        cur_face = None
        for ch in segment:
            chosen = face
            code = ord(ch)
            if (face is not None and main_glyphs is not None and code >= 32
                    and code not in main_glyphs):
                if fallback is None:
                    fallback = resolve(DEFAULT_ANNOT_FONT, bold, italic) or face
                fb_glyphs = glyphs_for(fallback)
                if fallback is not face or fb_glyphs is None or code in fb_glyphs:
                    chosen = fallback
            if chosen is not cur_face and cur_text:
                pieces.append((cur_text, cur_face))
                cur_text = ""
            cur_face = chosen
            cur_text += ch
        if cur_text:
            pieces.append((cur_text, cur_face))
        return pieces

    chars_by_key: dict[tuple, set[int]] = {}
    face_by_key: dict[tuple, object] = {}
    layout_records: list[dict] = []
    for rec in text_records:
        lines_layout: list[list[tuple[str, tuple]]] = []
        for runs in line_runs(rec["text"], rec["styles"]):
            line_segments: list[tuple[str, tuple]] = []
            for seg, style in runs:
                if not seg:
                    continue
                for sub, face in split_by_coverage(seg, style):
                    if not sub:
                        continue
                    key = _annot_face_key(face)
                    face_by_key[key] = face
                    bucket = chars_by_key.setdefault(key, set())
                    for ch in sub:
                        if ord(ch) >= 32:
                            bucket.add(ord(ch))
                    line_segments.append((sub, key))
            lines_layout.append(line_segments)
        item = dict(rec)
        item["lines"] = lines_layout
        layout_records.append(item)

    prepared: dict[tuple, dict] = {}
    temp_files: list[str] = []
    for idx, (key, chars) in enumerate(chars_by_key.items()):
        face = face_by_key.get(key)
        res_name = "PMF_ANNOT" if idx == 0 else f"PMF_AN{idx}"
        tmp_path = ""
        measure = None
        unicodes = set(chars)
        unicodes.add(ord("?"))

        def try_subset(src_path: str, font_number: int = 0) -> bool:
            nonlocal tmp_path, measure
            if not src_path or not os.path.isfile(src_path):
                return False
            candidate_tmp = os.path.join(
                paths.cache_dir(), f"annotfont_{os.getpid()}_{secrets.token_hex(4)}.ttf")
            try:
                if _subset_font_file(src_path, unicodes, candidate_tmp, font_number):
                    font = fitz.Font(fontfile=candidate_tmp)
                    tmp_path = candidate_tmp
                    measure = font
                    temp_files.append(candidate_tmp)
                    return True
            except Exception as exc:  # noqa: BLE001
                _LOG.warning("标注字体加载失败 %s: %s", src_path, exc)
            try:
                if os.path.isfile(candidate_tmp):
                    os.remove(candidate_tmp)
            except OSError:
                pass
            return False

        ok = False
        if face is not None and getattr(face, "path", ""):
            ok = try_subset(face.path, int(face.index))
        if not ok:
            for candidate in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyh.ttf"):
                if try_subset(candidate, 0):
                    ok = True
                    break
        if not ok:
            # 兜底：PyMuPDF 自带 CJK 字体写成临时文件
            try:
                fallback = fitz.Font("cjk")
                candidate_tmp = os.path.join(
                    paths.cache_dir(), f"annotfont_{os.getpid()}_{secrets.token_hex(4)}.ttf")
                with open(candidate_tmp, "wb") as fh:
                    fh.write(fallback.buffer)
                measure = fitz.Font(fontfile=candidate_tmp)
                tmp_path = candidate_tmp
                temp_files.append(candidate_tmp)
                ok = True
            except Exception as exc:  # noqa: BLE001
                _LOG.warning("标注字体兜底 CJK 失败: %s", exc)
        if not ok:
            res_name = "china-s"
            try:
                measure = fitz.Font("cjk")
            except Exception:  # noqa: BLE001
                measure = None
        prepared[key] = {
            "fontname": res_name,
            "fontfile": tmp_path,
            "measure": measure,
            "synth_bold": bool(key[2]),
            "synth_italic": bool(key[3]),
        }
    return layout_records, prepared, temp_files


def apply_page_annotations(doc: fitz.Document, page_no: int,
                           annotations: Sequence[dict]) -> int:
    """把一批标注（视觉坐标 pt）叠加到页面最上方，不修改原 PDF 内容。

    做法：新建一张同尺寸的透明叠加页，用矢量图形画矩形 / 椭圆 / 箭头 / 文本，
    再用 show_pdf_page(overlay=True) 挂到原页内容流最后——原页的文字、图片、
    矢量图形和表单控件都原样保留，只是视觉上多了一层标注。
    每个字典：
      {"shape": "rect"|"ellipse", "rect": (x0,y0,x1,y1), "color": "#RRGGBB", "width": 3,
       "rotation": 0, "pivot": (cx,cy)}
      {"shape": "arrow", "p1": (x,y), "p2": (x,y), "color": ..., "width": ..., "rotation": 0}
      {"shape": "text", "pos": (x,y), "text": "...", "color": ..., "width": ..., "rotation": 0}
      {"shape": "image", "image_path": "...png", "rect": (x0,y0,x1,y1),
       "pivot": (cx,cy), "rotation": 0}（签名图片，保留 alpha 透明通道）
    rotation 为绕 pivot（默认图形中心/文本近似框中心）顺时针角度（度）。
    """
    if not annotations or not doc_is_open(doc) or not (0 <= page_no < doc.page_count):
        return 0
    page = doc.load_page(page_no)
    page_rect = fitz.Rect(page.rect)
    width_pt, height_pt = page_rect.width, page_rect.height
    if width_pt <= 0 or height_pt <= 0:
        return 0

    overlay = fitz.open()
    applied = 0
    annot_tmp_files: list[str] = []
    try:
        op = overlay.new_page(width=width_pt, height=height_pt)
        shape = op.new_shape()
        # 文本记录：位置 / 文字 / 逐字符样式 / 字号 / 颜色 / 旋转角 / 旋转中心
        texts: list[dict] = []
        # (图片路径, 未旋转矩形, 旋转角, 旋转中心)
        images: list[tuple[str, "fitz.Rect", float, tuple[float, float]]] = []
        for spec in annotations:
            try:
                kind = str(spec.get("shape") or "")
                color = _parse_hex_color(spec.get("color"))
                width = max(0.2, min(ANNOT_WIDTH_MAX, float(spec.get("width") or 3.0)))
                try:
                    rotation = float(spec.get("rotation") or 0.0) % 360.0
                except (TypeError, ValueError):
                    rotation = 0.0
                rotated = abs(rotation) >= 0.01 and abs(rotation - 360.0) >= 0.01
                if kind in ("rect", "ellipse"):
                    rect = fitz.Rect(spec.get("rect") or (0, 0, 0, 0)) & page_rect
                    if rect.is_empty or rect.width < 0.5 or rect.height < 0.5:
                        continue
                    if not rotated:
                        if kind == "rect":
                            shape.draw_rect(rect)
                        else:
                            shape.draw_oval(rect)
                    else:
                        cx0, cy0 = rect.x0 + rect.width / 2.0, rect.y0 + rect.height / 2.0
                        cx, cy = _spec_pivot(spec, (cx0, cy0))
                        if kind == "rect":
                            corners = [(rect.x0, rect.y0), (rect.x1, rect.y0),
                                       (rect.x1, rect.y1), (rect.x0, rect.y1)]
                            pts = [fitz.Point(*_rotate_xy_deg(x, y, cx, cy, rotation))
                                   for x, y in corners]
                            shape.draw_polyline(pts + [pts[0]])
                        else:
                            # 旋转椭圆：4 段三次贝塞尔（仿射变换保持贝塞尔不变）
                            rx, ry = rect.width / 2.0, rect.height / 2.0
                            k = 0.5522847498307936
                            segs = [
                                ((cx0 + rx, cy0), (cx0 + rx, cy0 + ry * k),
                                 (cx0 + rx * k, cy0 + ry), (cx0, cy0 + ry)),
                                ((cx0, cy0 + ry), (cx0 - rx * k, cy0 + ry),
                                 (cx0 - rx, cy0 + ry * k), (cx0 - rx, cy0)),
                                ((cx0 - rx, cy0), (cx0 - rx, cy0 - ry * k),
                                 (cx0 - rx * k, cy0 - ry), (cx0, cy0 - ry)),
                                ((cx0, cy0 - ry), (cx0 + rx * k, cy0 - ry),
                                 (cx0 + rx, cy0 - ry * k), (cx0 + rx, cy0)),
                            ]
                            for seg in segs:
                                pts = [fitz.Point(*_rotate_xy_deg(px, py, cx, cy, rotation))
                                       for px, py in seg]
                                shape.draw_bezier(pts[0], pts[1], pts[2], pts[3])
                    shape.finish(color=color, width=width, closePath=True, lineCap=1, lineJoin=1)
                    applied += 1
                elif kind == "arrow":
                    raw1 = spec.get("p1") or (0, 0)
                    raw2 = spec.get("p2") or (0, 0)
                    p1 = fitz.Point(max(page_rect.x0, min(float(raw1[0]), page_rect.x1)),
                                    max(page_rect.y0, min(float(raw1[1]), page_rect.y1)))
                    p2 = fitz.Point(max(page_rect.x0, min(float(raw2[0]), page_rect.x1)),
                                    max(page_rect.y0, min(float(raw2[1]), page_rect.y1)))
                    if rotated:
                        cx, cy = _spec_pivot(spec, ((p1.x + p2.x) / 2.0, (p1.y + p2.y) / 2.0))
                        x1, y1 = _rotate_xy_deg(p1.x, p1.y, cx, cy, rotation)
                        x2, y2 = _rotate_xy_deg(p2.x, p2.y, cx, cy, rotation)
                        p1, p2 = fitz.Point(x1, y1), fitz.Point(x2, y2)
                    dx, dy = p2.x - p1.x, p2.y - p1.y
                    length = math.hypot(dx, dy)
                    if length < 0.5:
                        continue
                    ux, uy = dx / length, dy / length
                    px, py = -uy, ux
                    head = min(max(8.0, width * 3.5), length * 0.85)
                    bx, by = p2.x - ux * head, p2.y - uy * head
                    half = head * 0.42
                    shape.draw_line(p1, fitz.Point(bx, by))
                    shape.finish(color=color, width=width, closePath=False, lineCap=1, lineJoin=1)
                    shape.draw_polyline([p2, fitz.Point(bx + px * half, by + py * half),
                                         fitz.Point(bx - px * half, by - py * half)])
                    shape.finish(color=color, fill=color, width=0.2, closePath=True,
                                 lineJoin=1)
                    applied += 1
                elif kind == "text":
                    raw_text = str(spec.get("text") or "")
                    text = raw_text.strip()
                    if not text:
                        continue
                    lead = len(raw_text) - len(raw_text.lstrip())
                    raw_styles = _annot_spec_char_styles(raw_text, spec)
                    styles = raw_styles[lead:lead + len(text)]
                    if len(styles) < len(text):
                        styles = styles + [{"font": "", "bold": False, "italic": False}
                                           for _ in range(len(text) - len(styles))]
                    raw = spec.get("pos") or (0, 0)
                    px = max(page_rect.x0, min(float(raw[0]), page_rect.x1))
                    py = max(page_rect.y0, min(float(raw[1]), page_rect.y1))
                    pos = fitz.Point(px, py)
                    fontsize = max(6.0, width * 4.0)
                    lines_txt = text.splitlines() or [text]
                    tw = max(len(line) for line in lines_txt) * fontsize
                    th = len(lines_txt) * fontsize * 1.3
                    pivot = _spec_pivot(spec, (px + tw / 2.0, py + th / 2.0))
                    texts.append({
                        "pos": (pos.x, pos.y),
                        "text": text,
                        "styles": styles,
                        "fontsize": fontsize,
                        "color": color,
                        "rotation": rotation,
                        "pivot": pivot,
                    })
                    applied += 1
                elif kind == "image":
                    image_path = str(spec.get("image_path") or "")
                    if not image_path or not os.path.isfile(image_path):
                        continue
                    rect = fitz.Rect(spec.get("rect") or (0, 0, 0, 0))
                    if rect.is_empty or rect.width < 0.5 or rect.height < 0.5:
                        continue
                    default_pivot = (rect.x0 + rect.width / 2.0, rect.y0 + rect.height / 2.0)
                    pivot = _spec_pivot(spec, default_pivot)
                    images.append((image_path, rect, rotation, pivot))
                    applied += 1
            except Exception as exc:  # noqa: BLE001
                _LOG.warning("跳过无法绘制的标注 %r: %s", spec, exc)
                continue
        shape.commit()

        if images:
            for image_path, rect, rotation, pivot in images:
                try:
                    _insert_signature_image(op, image_path, rect, rotation, pivot)
                except Exception as exc:  # noqa: BLE001
                    _LOG.warning("跳过无法绘制的签名图片 %r: %s", image_path, exc)
                    applied -= 1

        if texts:
            layout_records, prepared, annot_tmp_files = _prepare_annot_text_layout(texts)
            for rec in layout_records:
                x, y = rec["pos"]
                fontsize = rec["fontsize"]
                color = rec["color"]
                rotation = rec["rotation"]
                pivot = rec["pivot"]
                morph = None
                if abs(rotation) >= 0.01:
                    rad = math.radians(rotation)
                    c, s = math.cos(rad), math.sin(rad)
                    # PyMuPDF morph 矩阵的旋转方向与屏幕 y 向下坐标相反，这里取 (-sin, +sin)
                    morph = (fitz.Point(pivot[0], pivot[1]),
                             fitz.Matrix(c, -s, s, c, 0, 0))
                # 画布 annotation_font() 用 setPixelSize(round(fontsize)) 画字，
                # 基线间距却按未取整的 fontsize 计算；导出端保持完全相同口径，
                # 字符大小与行距/原点才能和画布逐像素对齐。
                glyph_size = float(max(1, int(round(float(fontsize)))))
                for index, segments in enumerate(rec["lines"]):
                    if not segments:
                        continue
                    baseline = y + fontsize * (0.88 + index * 1.22)
                    if morph is None and (baseline <= page_rect.y0 + 1 or baseline > page_rect.y1):
                        continue
                    x_cur = max(page_rect.x0 + 1, x)
                    for seg, key in segments:
                        if not seg:
                            continue
                        info = prepared.get(key)
                        if info is None or info.get("measure") is None:
                            continue
                        kwargs = {"fontsize": glyph_size, "color": color}
                        if info["fontfile"]:
                            kwargs["fontname"] = info["fontname"]
                            kwargs["fontfile"] = info["fontfile"]
                        else:
                            kwargs["fontname"] = info["fontname"]
                        # 字体本身没有粗体字形时：填充 + 描边模拟加粗
                        if info["synth_bold"]:
                            kwargs["render_mode"] = 2
                            kwargs["border_width"] = max(0.25, glyph_size * 0.035)
                            kwargs["fill"] = color
                        seg_morph = morph
                        # 字体本身没有斜体字形时：水平切变模拟倾斜
                        if info["synth_italic"]:
                            shear = fitz.Matrix(1, 0, 0.25, 1, 0, 0)
                            if morph is not None:
                                seg_morph = (morph[0], morph[1] * shear)
                            else:
                                seg_morph = (fitz.Point(pivot[0], pivot[1]), shear)
                        if seg_morph is not None:
                            kwargs["morph"] = seg_morph
                        op.insert_text((x_cur, baseline), seg, **kwargs)
                        try:
                            advance = float(info["measure"].text_length(seg, fontsize=glyph_size))
                        except Exception:  # noqa: BLE001
                            advance = len(seg) * glyph_size
                        x_cur += max(0.0, advance)

        if applied:
            # 目标页可能带固有 /Rotate（扫描件常见 90/270/180）。show_pdf_page 的 rect
            # 在未旋转页面坐标里生效，之后整页 /Rotate 会再转一次；如果直接传 page.rect
            # 并把视觉坐标的叠加页贴上去，标注会被多转一次 → 全部错位。
            # 正确做法：贴到「反旋转后的页面矩形」，同时用 rotate=page.rotation 把
            # 叠加页（视觉坐标）先转回未旋转内容坐标，再由页面 /Rotate 转回视觉，
            # 这样矩形/椭圆/箭头/文本的落点都与画布完全一致。
            #
            # 但 PyMuPDF 1.24 在「带 /Rotate 且 CropBox 有非零偏移（裁剪过）」的页面上，
            # show_pdf_page 会漏掉 CropBox 偏移，叠加页被贴到原 MediaBox 坐标 → 签名/标注
            # 错位甚至跑出可见区域。这里在裁剪页上临时把 CropBox 展开到 MediaBox，
            # 用「整页视觉坐标」换算贴图位置，贴完恢复 CropBox；未裁剪页走原路径。
            saved_crop = _normalized(fitz.Rect(page.cropbox)) if _page_is_cropped(page) else None
            try:
                if saved_crop is not None:
                    full_visual = _visual_rect_to_full_visual(page, page_rect)
                    page.set_cropbox(page.mediabox)
                    page = doc.load_page(page_no)
                    target_rect = _rect_mul(full_visual, page.derotation_matrix)
                else:
                    target_rect = _rect_mul(page_rect, page.derotation_matrix)
                target_rect.normalize()
                page.show_pdf_page(target_rect, overlay, 0, overlay=True,
                                   keep_proportion=False, rotate=int(page.rotation) % 360)
            finally:
                if saved_crop is not None:
                    try:
                        restore_page = doc.load_page(page_no)
                        restore_page.set_cropbox(saved_crop)
                    except Exception as exc:  # noqa: BLE001
                        _LOG.warning("叠加标注后恢复 CropBox 失败 page=%s: %s", page_no, exc)
    except Exception as exc:  # noqa: BLE001
        raise PdfError(f"叠加标注失败：{exc}") from exc
    finally:
        close_quietly(overlay)
        for tmp_font in annot_tmp_files:
            try:
                if tmp_font and os.path.isfile(tmp_font):
                    os.remove(tmp_font)
            except OSError:
                pass
    return applied


# --------------------------------------------------------------------------- #
# 文字水印（V7.3）：矢量文字 + 透明度，按倾斜角度/密度铺满整页，叠加在原内容上方
# --------------------------------------------------------------------------- #
WATERMARK_FONT_RES = "PMF_WATERMARK"
_WATERMARK_FONT_BOLD = (
    r"C:\Windows\Fonts\msyhbd.ttc",   # 微软雅黑 Bold（水印常用）
    r"C:\Windows\Fonts\msyhbd.ttf",
    r"C:\Windows\Fonts\simhei.ttf",   # 黑体
    r"C:\Windows\Fonts\Deng.ttf",     # 等线 Bold
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simsun.ttc",
)
_WATERMARK_FONT_REGULAR = (
    r"C:\Windows\Fonts\msyh.ttc",     # 微软雅黑
    r"C:\Windows\Fonts\msyh.ttf",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\Deng.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
)


def watermark_tile_centers(page_w: float, page_h: float, block_w: float, block_h: float,
                           font_size: float, density: float, angle: float
                           ) -> list[tuple[float, float]]:
    """算出整页平铺水印时每一块文字中心的页面视觉坐标 (pt)。

    density 10~100：50 为常规密度，越大越密（行列间距按 50/density 缩放）。
    angle 为顺时针角度（度，屏幕/PDF 视觉坐标 y 向下）；-45 即常见的左下→右上倾斜。
    预览（Qt）和写入 PDF（PyMuPDF）共用这一套排版，保证所见即所得。
    """
    try:
        page_w, page_h = float(page_w), float(page_h)
        block_w, block_h = max(0.0, float(block_w)), max(0.0, float(block_h))
        font_size = max(1.0, float(font_size))
        density = max(10.0, min(100.0, float(density)))
        angle = float(angle)
    except (TypeError, ValueError):
        return []
    if page_w <= 0.5 or page_h <= 0.5 or block_w <= 0.01 or block_h <= 0.01:
        return []

    k = 50.0 / density
    step_x = max(block_w + max(block_w * 1.15, font_size * 2.8), font_size * 2.5) * k
    step_y = max(block_h + max(block_h * 1.8, font_size * 3.0), font_size * 2.0) * k
    if step_x <= 0.01 or step_y <= 0.01:
        return []

    rad = math.radians(angle)
    c, s = math.cos(rad), math.sin(rad)
    cx0, cy0 = page_w / 2.0, page_h / 2.0
    us: list[float] = []
    vs: list[float] = []
    for x, y in ((0.0, 0.0), (page_w, 0.0), (page_w, page_h), (0.0, page_h)):
        dx, dy = x - cx0, y - cy0
        us.append(dx * c + dy * s)
        vs.append(-dx * s + dy * c)
    min_u, max_u = min(us), max(us)
    min_v, max_v = min(vs), max(vs)

    hw, hh = block_w / 2.0, block_h / 2.0
    centers: list[tuple[float, float]] = []
    i0 = int(math.floor(min_u / step_x)) - 1
    i1 = int(math.ceil(max_u / step_x)) + 1
    j0 = int(math.floor(min_v / step_y)) - 1
    j1 = int(math.ceil(max_v / step_y)) + 1
    for j in range(j0, j1 + 1):
        v = j * step_y
        for i in range(i0, i1 + 1):
            u = i * step_x
            px = cx0 + u * c - v * s
            py = cy0 + u * s + v * c
            # 旋转后的文字块外接框与页面有交集才保留，页面外的整块不写入
            xs: list[float] = []
            ys: list[float] = []
            for du, dv in ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)):
                xs.append(px + du * c - dv * s)
                ys.append(py + du * s + dv * c)
            if max(xs) <= 0.0 or min(xs) >= page_w or max(ys) <= 0.0 or min(ys) >= page_h:
                continue
            centers.append((px, py))
    return centers


@dataclass
class WatermarkPlan:
    """一次水印任务预计算好的参数/字体/叠加页缓存（可在后台线程逐页复用）。"""
    lines: list[str]
    line_ws: list[float]
    block_w: float
    block_h: float
    line_h: float
    size: float
    density: float
    angle: float
    color: tuple[float, float, float]
    opacity: float
    font_file: str
    measure_font: object
    tmp_font: str
    cos: float
    sin: float
    rotated: bool
    # (页宽, 页高) -> (透明叠加页 doc, 每页水印块数)；同尺寸页面共用一个叠加页，
    # 避免大量页面时每页都重新建叠加文档/嵌入字体导致耗时和内存暴涨
    overlays: dict = field(default_factory=dict)

    def close(self) -> None:
        for key in list(self.overlays):
            overlay, _tiles = self.overlays.pop(key)
            close_quietly(overlay)
        if self.tmp_font:
            try:
                os.remove(self.tmp_font)
            except OSError:
                pass
            self.tmp_font = ""


def _prepare_watermark_font(text: str, bold: bool) -> tuple[str, "fitz.Font", str]:
    """给水印文字准备一套带中文字形的字体子集。

    返回 (fontfile, measure_font, tmp_path)：fontfile 为空表示退回 PyMuPDF 内置 china-s；
    tmp_path 非空时需要调用方在用完后删除。
    """
    candidates = _WATERMARK_FONT_BOLD if bold else _WATERMARK_FONT_REGULAR
    src = ""
    for path in candidates:
        if os.path.isfile(path):
            src = path
            break
    if src and text:
        unicodes = {ord(ch) for ch in text if ord(ch) >= 32}
        tmp_path = os.path.join(
            paths.cache_dir(), f"wmfont_{os.getpid()}_{secrets.token_hex(4)}.ttf")
        if _subset_font_file(src, unicodes, tmp_path):
            try:
                font = fitz.Font(fontfile=tmp_path)
                return tmp_path, font, tmp_path
            except Exception as exc:  # noqa: BLE001
                _LOG.warning("水印字体加载失败 %s: %s", tmp_path, exc)
        try:
            os.remove(tmp_path)
        except OSError:
            pass
    try:
        font = fitz.Font("cjk")
    except Exception:  # noqa: BLE001
        font = fitz.Font("helv")
    return "", font, ""


def _stamp_overlay_page(doc: fitz.Document, page_no: int, page_rect: "fitz.Rect",
                        overlay: fitz.Document) -> None:
    """把同尺寸透明叠加页贴到目标页最上方（兼容 /Rotate 与已被裁剪的 CropBox）。

    普通裁剪页临时把 CropBox 展开到 MediaBox 再贴图（绕开 PyMuPDF 的偏移问题）；
    少数页面（常见于扫描/排版软件生成的空白页）MediaBox 与 CropBox 的原始坐标
    不规范，PyMuPDF 会报「CropBox not in MediaBox」而无法展开。这时不改 page box，
    直接按当前可见页贴图，保证空白页/异常页也能加水印、不中断整批处理。
    """
    page = doc.load_page(page_no)
    saved_crop = None
    expanded = False
    target_rect = None
    if _page_is_cropped(page):
        saved_crop = _normalized(fitz.Rect(page.cropbox))
        try:
            full_visual = _visual_rect_to_full_visual(page, page_rect)
            page.set_cropbox(page.mediabox)
            expanded = True
            page = doc.load_page(page_no)
            target_rect = _rect_mul(full_visual, page.derotation_matrix)
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("水印页无法展开 CropBox，改为按当前可见页贴图 page=%s: %s", page_no, exc)
            page = doc.load_page(page_no)
            target_rect = None
    if target_rect is None:
        target_rect = _rect_mul(page_rect, page.derotation_matrix)
    target_rect.normalize()
    try:
        page.show_pdf_page(target_rect, overlay, 0, overlay=True,
                           keep_proportion=False, rotate=int(page.rotation) % 360)
    finally:
        if expanded and saved_crop is not None:
            try:
                restore = doc.load_page(page_no)
                restore.set_cropbox(saved_crop)
            except Exception as exc:  # noqa: BLE001
                _LOG.warning("叠加水印后恢复 CropBox 失败 page=%s: %s", page_no, exc)


def prepare_watermark(spec: dict) -> WatermarkPlan:
    """预解析水印参数并准备字体子集；返回的 plan 需要调用方在用完后 close()。"""
    raw_text = str(spec.get("text") or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in raw_text.split("\n") if line.strip()]
    if not lines:
        return WatermarkPlan([], [], 0.0, 0.0, 0.0, 0.0, 50.0, -45.0,
                             (0.502, 0.502, 0.502), 0.25, "", None, "", 1.0, 0.0, False)
    text = "\n".join(lines)
    color = _parse_hex_color(spec.get("color"), fallback=(0.502, 0.502, 0.502))
    try:
        opacity = float(spec.get("opacity", 0.25))
    except (TypeError, ValueError):
        opacity = 0.25
    if opacity > 1.0:
        opacity = opacity / 100.0
    opacity = max(0.01, min(1.0, opacity))
    try:
        angle = float(spec.get("angle", -45.0))
    except (TypeError, ValueError):
        angle = -45.0
    try:
        size = float(spec.get("size", 36.0))
    except (TypeError, ValueError):
        size = 36.0
    size = max(6.0, min(300.0, size))
    try:
        density = float(spec.get("density", 50.0))
    except (TypeError, ValueError):
        density = 50.0
    bold = bool(spec.get("bold", True))

    font_file, measure_font, tmp_font = _prepare_watermark_font(text, bold)
    line_h = size * 1.25
    block_h = line_h * len(lines)
    try:
        line_ws: list[float] = []
        for line in lines:
            try:
                w = float(measure_font.text_length(line, fontsize=size))
            except Exception:  # noqa: BLE001
                w = len(line) * size
            line_ws.append(max(w, size * 0.5))
        block_w = max(line_ws)
        rad = math.radians(angle)
        c, s = math.cos(rad), math.sin(rad)
        return WatermarkPlan(
            lines=lines, line_ws=line_ws, block_w=block_w, block_h=block_h, line_h=line_h,
            size=size, density=density, angle=angle, color=color, opacity=opacity,
            font_file=font_file, measure_font=measure_font, tmp_font=tmp_font,
            cos=c, sin=s, rotated=abs(angle) >= 0.01)
    except Exception as exc:  # noqa: BLE001
        if tmp_font:
            try:
                os.remove(tmp_font)
            except OSError:
                pass
        raise PdfError(f"准备水印字体失败：{exc}") from exc


def _watermark_overlay_for(plan: WatermarkPlan, page_w: float, page_h: float):
    """取得（或按页面尺寸创建）这一尺寸用的透明水印叠加页，返回 (doc|None, 水印块数)。"""
    key = (round(float(page_w), 3), round(float(page_h), 3))
    if key in plan.overlays:
        return plan.overlays[key]
    centers = watermark_tile_centers(page_w, page_h, plan.block_w, plan.block_h,
                                     plan.size, plan.density, plan.angle)
    if not centers:
        plan.overlays[key] = (None, 0)
        return None, 0
    overlay = fitz.open()
    try:
        op = overlay.new_page(width=page_w, height=page_h)
        for cx, cy in centers:
            morph = None
            if plan.rotated:
                morph = (fitz.Point(cx, cy), fitz.Matrix(plan.cos, -plan.sin, plan.sin, plan.cos, 0, 0))
            for index, line in enumerate(plan.lines):
                line_top = cy - plan.block_h / 2.0 + index * plan.line_h
                baseline = line_top + (plan.line_h - plan.size) / 2.0 + plan.size * 0.88
                kwargs: dict = {"fontsize": plan.size, "color": plan.color,
                                "fill_opacity": plan.opacity}
                if plan.font_file:
                    kwargs.update(fontname=WATERMARK_FONT_RES, fontfile=plan.font_file)
                else:
                    kwargs.update(fontname="china-s")
                if morph is not None:
                    kwargs["morph"] = morph
                try:
                    op.insert_text((cx - plan.line_ws[index] / 2.0, baseline), line, **kwargs)
                except Exception as exc:  # noqa: BLE001
                    _LOG.warning("跳过无法绘制的水印文字 %r: %s", line, exc)
    except Exception as exc:  # noqa: BLE001
        close_quietly(overlay)
        raise PdfError(f"生成水印叠加页失败：{exc}") from exc
    # 同尺寸页共用一份叠加页；尺寸种类很多时最多保留 8 份，避免反而占用过多内存
    while len(plan.overlays) >= 8:
        old_key = next(iter(plan.overlays))
        old_doc, _old_tiles = plan.overlays.pop(old_key)
        close_quietly(old_doc)
    plan.overlays[key] = (overlay, len(centers))
    return overlay, len(centers)


def apply_watermark_page(doc: fitz.Document, page_no: int, plan: WatermarkPlan) -> int:
    """把水印叠加到一页最上方（不改原内容），返回该页水印块数（0 表示跳过该页）。"""
    if not doc_is_open(doc) or not plan.lines:
        return 0
    try:
        pno = int(page_no)
    except (TypeError, ValueError):
        return 0
    if not (0 <= pno < doc.page_count):
        return 0
    try:
        page = doc.load_page(pno)
        page_rect = fitz.Rect(page.rect)
        if page_rect.width <= 0.5 or page_rect.height <= 0.5:
            return 0
        overlay, tiles = _watermark_overlay_for(plan, page_rect.width, page_rect.height)
        if overlay is None or tiles <= 0:
            return 0
        _stamp_overlay_page(doc, pno, page_rect, overlay)
        return tiles
    except PdfError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise PdfError(f"第 {pno + 1} 页叠加水印失败：{exc}") from exc


def apply_watermark_pages(doc: fitz.Document, page_nos: Sequence[int], spec: dict
                          ) -> tuple[int, int]:
    """把文字水印叠加到若干页最上方（不改原内容），返回 (成功页数, 水印块数)。

    spec: {"text": 多行文本, "color": "#808080", "opacity": 0~1,
           "angle": 顺时针角度（默认 -45）, "size": 字号 pt, "density": 10~100,
           "bold": 是否粗体}
    透明度用 ExtGState(/ca) 写进叠加页，原 PDF 的文字/图片/表单控件全部保留，
    之后可整步撤销。字体按实际用到的字裁成小子集嵌入，中文在其它阅读器也正常显示。
    同尺寸页面共用一份透明叠加页（不逐页重复嵌字体），大量页面时更快更省内存。
    """
    if not doc_is_open(doc) or not page_nos:
        return 0, 0
    plan = prepare_watermark(spec)
    try:
        if not plan.lines:
            return 0, 0
        pages_done = 0
        tiles_done = 0
        for page_no in page_nos:
            tiles = apply_watermark_page(doc, page_no, plan)
            if tiles > 0:
                pages_done += 1
                tiles_done += tiles
        return pages_done, tiles_done
    finally:
        plan.close()


# --------------------------------------------------------------------------- #
# 文本块在位编辑（V8）：删掉原文本块的文字，再按原位/原样式写回新文字
# --------------------------------------------------------------------------- #
# 实测结论（配合现有坐标体系）：
# 1. get_text("rawdict") 的坐标是「未旋转内容坐标」，原点在**当前 CropBox 左上角**；
#    页面 /Rotate 不影响它。add_redact_annot / insert_text 在展开 CropBox 到 MediaBox 后
#    需要的是「未旋转内容绝对坐标」（相对 MediaBox 左上角），即 raw + CropBox 偏移，
#    与 redact_region 的 visual_to_content_rect 口径一致。
# 2. apply_redactions 用 images=NONE、graphics=NONE、text=REMOVE 时只移除文字，
#    页面里的图片、矢量图形原样保留；fill=False 不会画白底块。
# 3. 每个 span 一个擦除矩形（不是整块外接框）：同一条基线上的相邻分栏/不同块不会被误删。
# 4. 自带中文字形的新文字用 fontTools 裁子集后作为新字体资源嵌入；纯拉丁文字且原字体是
#    Helvetica / Times / Courier 等标准字体时直接用内置 base-14 别名，外观一致且不增大文件。

_TEXT_EDIT_FONT_SANS = (
    r"C:\Windows\Fonts\msyh.ttc",     # 微软雅黑
    r"C:\Windows\Fonts\simhei.ttf",   # 黑体
    r"C:\Windows\Fonts\Deng.ttf",     # 等线
    r"C:\Windows\Fonts\simsun.ttc",
)
_TEXT_EDIT_FONT_SERIF = (
    r"C:\Windows\Fonts\simsun.ttc",   # 宋体
    r"C:\Windows\Fonts\simfang.ttf",  # 仿宋
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
)
_TEXT_EDIT_FONT_BOLD = (
    r"C:\Windows\Fonts\msyhbd.ttc",   # 微软雅黑 Bold
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\Dengb.ttf",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simsun.ttc",
)
_TEXT_EDIT_FONT_MONO = (
    r"C:\Windows\Fonts\consola.ttf",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
)
# 原字体名里出现这些关键词时，认为它的拉丁字形接近对应 base-14 标准字体，可直接用内置字体
_TEXT_EDIT_BASE14_HINTS = (
    "helvetica", "helv", "arial", "times", "courier", "calibri", "segoe", "carlito",
    "caladea", "verdana", "tahoma", "trebuchet", "georgia", "liberationsans",
    "liberationserif", "nimbus", "freesans", "freeserif",
)


@dataclass
class TextBlockInfo:
    """一个可编辑文本块（MuPDF 文本对象）的原样信息，坐标均为未旋转内容坐标（当前 CropBox 原点）。"""
    block_index: int
    text: str                       # 按行拼接的原文（行间 \\n）
    bbox: "fitz.Rect"
    lines: list                     # [{text, bbox, origin:(x,y), width}]
    redact_rects: list              # 每段文字一个擦除矩形（span bbox）
    font_name: str
    font_size: float
    color: tuple
    color_int: int
    flags: int
    horizontal: bool


def _squash_text(text: str) -> str:
    """比较文本块是否还是原来那块时用：忽略空白差异。"""
    return "".join(str(text).split())


def _read_text_block_info(page: "fitz.Page", block_index: int) -> TextBlockInfo | None:
    """读取指定 rawdict 文本块的原始信息；块不存在/不是文字块返回 None。"""
    try:
        block_index = int(block_index)
    except (TypeError, ValueError):
        return None
    try:
        raw = page.get_text("rawdict")
    except Exception:  # noqa: BLE001
        return None
    blocks = raw.get("blocks", [])
    if not (0 <= block_index < len(blocks)):
        return None
    block = blocks[block_index]
    if block.get("type", 0) != 0:
        return None
    lines: list[dict] = []
    redact_rects: list = []
    style_weight: dict[tuple, int] = {}
    text_lines: list[str] = []
    horizontal = True
    min_x = min_y = 1e30
    max_x = max_y = -1e30
    for line in block.get("lines", []):
        direction = line.get("dir", (1.0, 0.0)) or (1.0, 0.0)
        # 只支持从左到右的横排；竖排 / 反向文字拒绝编辑（保持原样不动）
        if float(direction[0]) < 0.9:
            horizontal = False
        spans = line.get("spans", []) or []
        span_texts: list[str] = []
        for span in spans:
            chars = span.get("chars", []) or []
            if not chars:
                continue
            span_text = "".join(str(c.get("c", "")) for c in chars)
            for c in chars:
                if c.get("c", "") in ("\n", "\r", "\x00"):
                    continue
            span_texts.append(span_text)
            bbox = span.get("bbox")
            r = None
            if bbox and len(bbox) == 4:
                r = fitz.Rect(float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
                if r.x1 > r.x0 and r.y1 > r.y0:
                    redact_rects.append(r)
            if r is not None:
                min_x = min(min_x, r.x0); max_x = max(max_x, r.x1)
                min_y = min(min_y, r.y0); max_y = max(max_y, r.y1)
            key = (str(span.get("font", "")), float(span.get("size", 0.0) or 0.0),
                   int(span.get("color", 0) or 0), int(span.get("flags", 0) or 0))
            weight = sum(1 for c in chars if not str(c.get("c", "")).isspace())
            style_weight[key] = style_weight.get(key, 0) + max(1, weight)
        line_text = "".join(span_texts)
        text_lines.append(line_text)
        if not spans:
            continue
        first = spans[0]
        origin = first.get("origin")
        if origin and len(origin) == 2:
            ox, oy = float(origin[0]), float(origin[1])
        else:
            lb = line.get("bbox") or (0.0, 0.0, 0.0, 0.0)
            ox, oy = float(lb[0]), float(lb[3])
        lb = line.get("bbox")
        if lb and len(lb) == 4:
            line_bbox = fitz.Rect(float(lb[0]), float(lb[1]), float(lb[2]), float(lb[3]))
        else:
            line_bbox = fitz.Rect(min_x, min_y, max_x, max_y)
        lines.append({"text": line_text, "bbox": line_bbox, "origin": (ox, oy),
                      "width": max(0.0, line_bbox.width)})
    if not lines or not style_weight:
        return None
    if max_x <= min_x or max_y <= min_y:
        return None
    best_key = max(style_weight, key=lambda k: style_weight[k])
    font_name, font_size, color_int, flags = best_key
    if font_size <= 0.0:
        font_size = 10.0
    color = (
        ((color_int >> 16) & 255) / 255.0,
        ((color_int >> 8) & 255) / 255.0,
        (color_int & 255) / 255.0,
    )
    return TextBlockInfo(
        block_index=block_index,
        text="\n".join(text_lines),
        bbox=fitz.Rect(min_x, min_y, max_x, max_y),
        lines=lines,
        redact_rects=redact_rects,
        font_name=font_name,
        font_size=float(font_size),
        color=color,
        color_int=int(color_int),
        flags=int(flags),
        horizontal=horizontal,
    )


def text_block_info(doc: fitz.Document, page_no: int, block_index: int) -> TextBlockInfo:
    """取一个文本块的原样信息（给界面显示编辑框样式 / 校验用），失败抛 PdfError。"""
    if not doc_is_open(doc):
        raise PdfError("文档已关闭")
    if not (0 <= page_no < doc.page_count):
        raise PdfError(f"页号越界：{page_no}")
    info = _read_text_block_info(doc.load_page(page_no), block_index)
    if info is None:
        raise PdfError("找不到对应的文本块，请重新选择文字")
    if not info.horizontal:
        raise PdfError("只支持编辑横排文字块（竖排或反向文字不能在位编辑）")
    return info


def _base14_alias_for_edit(font_name: str, flags: int) -> str:
    """按原字体名与样式标志选一个内置 base-14 字体别名。"""
    name = (font_name or "").strip().lower()
    if "+" in name:
        name = name.split("+", 1)[1]
    mono = bool(flags & 8) or any(k in name for k in ("courier", "consol", "mono", "menlo"))
    serif = bool(flags & 4) or any(k in name for k in ("times", "serif", "georgia", "cambria", "roman"))
    italic = bool(flags & 2) or any(k in name for k in ("italic", "oblique"))
    bold = bool(flags & 16) or any(k in name for k in ("bold", "black", "heavy", "demi"))
    if mono:
        return {(False, False): "cour", (True, False): "cobo",
                (False, True): "coit", (True, True): "cobi"}[(bold, italic)]
    if serif:
        return {(False, False): "tiro", (True, False): "tibo",
                (False, True): "tiit", (True, True): "tibi"}[(bold, italic)]
    return {(False, False): "helv", (True, False): "hebo",
            (False, True): "heit", (True, True): "hebi"}[(bold, italic)]


def _edit_font_candidates(font_name: str, flags: int) -> tuple:
    name = (font_name or "").strip().lower()
    if "+" in name:
        name = name.split("+", 1)[1]
    if (flags & 8) or any(k in name for k in ("courier", "consol", "mono", "menlo")):
        return _TEXT_EDIT_FONT_MONO
    if (flags & 4) or any(k in name for k in ("simsun", "song", "serif", "ming", "fang", "kai",
                                               "times", "georgia", "cambria")):
        return _TEXT_EDIT_FONT_SERIF
    if "heiti" in name or "simhei" in name:
        return (r"C:\Windows\Fonts\simhei.ttf",) + _TEXT_EDIT_FONT_SANS
    if (flags & 16) or any(k in name for k in ("bold", "black", "heavy", "demi")):
        return _TEXT_EDIT_FONT_BOLD
    return _TEXT_EDIT_FONT_SANS


def _prepare_edit_font(font_name: str, flags: int, text: str
                       ) -> tuple[str, str, str, "fitz.Font", str]:
    """为新文字准备字体，返回 (kind, alias, fontfile, measure_font, tmp_path)。

    kind="base14" 时 alias 是内置字体别名（helv/tiro/cour…），fontfile 为空；
    kind="file" 时 fontfile 是裁好的字体子集临时文件，由调用方在用完后删除 tmp_path。
    纯拉丁（Latin-1）文字且原字体是标准西文字体时直接用 base-14，外观一致、不增大文件。
    """
    clean_name = (font_name or "").strip().lower()
    if "+" in clean_name:
        clean_name = clean_name.split("+", 1)[1]
    is_latin1 = all(ord(ch) <= 0xFF for ch in text)
    if is_latin1 and any(h in clean_name for h in _TEXT_EDIT_BASE14_HINTS):
        alias = _base14_alias_for_edit(font_name, flags)
        try:
            measure = fitz.Font(alias)
            return "base14", alias, "", measure, ""
        except Exception:  # noqa: BLE001
            pass

    need = {ord(ch) for ch in text if ch not in "\n\r\t" and ord(ch) >= 32}
    need.add(ord("?"))
    best: tuple[int, str] | None = None
    for path in _edit_font_candidates(font_name, flags):
        if not os.path.isfile(path):
            continue
        try:
            probe = fitz.Font(fontfile=path)
            missing = sum(1 for u in need if not probe.has_glyph(u))
        except Exception:  # noqa: BLE001
            continue
        if best is None or missing < best[0]:
            best = (missing, path)
        if missing == 0:
            break
    if best is not None:
        tmp_path = os.path.join(
            paths.cache_dir(), f"txtfont_{os.getpid()}_{secrets.token_hex(4)}.ttf")
        try:
            if _subset_font_file(best[1], need, tmp_path):
                measure = fitz.Font(fontfile=tmp_path)
                return "file", "", tmp_path, measure, tmp_path
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("文本编辑字体子集加载失败：%s", exc)
        try:
            if os.path.isfile(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
    # 兜底：PyMuPDF 自带 CJK 字体（整字库），写成临时字体文件再用
    try:
        fallback = fitz.Font("cjk")
        tmp_path = os.path.join(
            paths.cache_dir(), f"txtfont_{os.getpid()}_{secrets.token_hex(4)}.ttf")
        with open(tmp_path, "wb") as fh:
            fh.write(fallback.buffer)
        if os.path.getsize(tmp_path) > 0:
            return "file", "", tmp_path, fallback, tmp_path
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("文本编辑兜底 CJK 字体准备失败：%s", exc)
    alias = "helv"
    try:
        measure = fitz.Font(alias)
    except Exception as exc:  # noqa: BLE001
        raise PdfError(f"找不到可用的编辑字体：{exc}") from exc
    return "base14", alias, "", measure, ""


def _wrap_edit_line(text: str, font: "fitz.Font", fontsize: float, max_width: float) -> list[str]:
    """把一行文字按最大宽度折成多行（英文尽量整词换行，超长词/中文逐字折）。"""
    def measure(s: str) -> float:
        try:
            return float(font.text_length(s, fontsize=fontsize))
        except Exception:  # noqa: BLE001
            return len(s) * fontsize

    if not text:
        return [""]
    if max_width <= 0.0 or measure(text) <= max_width:
        return [text]
    tokens = re.findall(
        r"[A-Za-z0-9_\-'\".,;:!?/()\[\]{}@#%&+=<>]+|\s+|.", text)
    out: list[str] = []
    cur = ""
    for tok in tokens:
        if tok.isspace():
            if cur:
                cur += tok
            continue
        if measure(cur + tok) <= max_width:
            cur += tok
            continue
        if cur.strip():
            # 折行处保留词后的空格，避免重新提取文字时两个词黏在一起
            out.append(cur)
        cur = ""
        if measure(tok) <= max_width:
            cur = tok
        else:
            for ch in tok:
                if cur and measure(cur + ch) > max_width:
                    out.append(cur)
                    cur = ch
                else:
                    cur += ch
    if cur.strip() or not out:
        out.append(cur.rstrip())
    return out


def _unique_edit_font_res(page: "fitz.Page") -> str:
    used = set()
    try:
        for font in page.get_fonts(full=True):
            if len(font) > 4:
                used.add(str(font[4]))
    except Exception:  # noqa: BLE001
        pass
    for i in range(1000):
        name = f"PMFTE{i}"
        if name not in used:
            return name
    return "PMFTE999"


def replace_text_block(doc: fitz.Document, page_no: int, block_index: int, new_text: str,
                       *, expected_text: str | None = None) -> tuple[bool, str]:
    """把一页里指定的文本块替换成 new_text（原位、原字号、原颜色、原字体风格）。

    - new_text 为空字符串：删掉整个文本块的文字，不写回任何内容。
    - expected_text（原块文字）给出时先核对，页面内容变了就拒绝，避免块序号错位改错块。
    - 只移除这个文本块自己的文字，页面里的图片/矢量图形/其它文字/表单控件原样保留。
    返回 (是否改动, 给用户看的说明)；无法编辑时抛 PdfError。
    """
    if not doc_is_open(doc):
        raise PdfError("文档已关闭")
    if not (0 <= page_no < doc.page_count):
        raise PdfError(f"页号越界：{page_no}")
    page = doc.load_page(page_no)
    info = _read_text_block_info(page, block_index)
    if info is None:
        raise PdfError("找不到对应的文本块，请重新选择文字")
    if not info.horizontal:
        raise PdfError("只支持编辑横排文字块（竖排或反向文字不能在位编辑）")
    if expected_text is not None and _squash_text(expected_text) != _squash_text(info.text):
        raise PdfError("页面文字已经发生变化，请重新选择文本块")

    new_text = "" if new_text is None else str(new_text)
    new_text = new_text.replace("\r\n", "\n").replace("\r", "\n")
    if new_text == info.text:
        return False, "文本没有变化"

    crop = _page_cropbox_abs(page)
    ox, oy = float(crop.x0), float(crop.y0)
    size = max(1.0, float(info.font_size))
    orig = info.lines
    orig_x = [float(ln["origin"][0]) for ln in orig]
    orig_y = [float(ln["origin"][1]) for ln in orig]
    orig_x1 = [float(ln["bbox"].x1) for ln in orig]
    orig_w = [max(0.0, float(ln["bbox"].width)) for ln in orig]

    # ---- 对齐方式：多行共享左边缘=左对齐；右边缘齐=右对齐；中线齐=居中 ----
    def spread(vals: list[float]) -> float:
        return (max(vals) - min(vals)) if vals else 0.0

    tol = max(1.0, size * 0.3)
    align = "left"
    anchor_x = orig_x[0] if orig_x else 0.0
    if len(orig) >= 2 and spread(orig_x) > tol:
        if spread(orig_x1) <= tol:
            align = "right"
            anchor_x = sorted(orig_x1)[len(orig_x1) // 2]
        else:
            centers = [(float(ln["bbox"].x0) + float(ln["bbox"].x1)) / 2.0 for ln in orig]
            if spread(centers) <= tol:
                align = "center"
                anchor_x = sorted(centers)[len(centers) // 2]

    # ---- 行距：优先用原块相邻基线间距的均值；单行按字号的 1.2 倍 ----
    deltas = [orig_y[i + 1] - orig_y[i] for i in range(len(orig_y) - 1)
              if orig_y[i + 1] - orig_y[i] > 0.5]
    line_h = (sum(deltas) / len(deltas)) if deltas else size * 1.2
    if line_h < size * 0.75:
        line_h = size * 1.2
    first_baseline = orig_y[0] if orig_y else oy + size

    # ---- 折行宽度：多行块按原块宽度折；单行块可向右延伸到可见页右边界 ----
    if len(orig) >= 2:
        wrap_width = max(orig_w) if orig_w else 0.0
    else:
        # orig_x[0] 是相对当前 CropBox 的内容坐标，可延伸到可见页右边界（raw 坐标下宽度=crop.width）
        right_limit = float(crop.width) - orig_x[0] - 10.0 if orig_x else float(crop.width) - 10.0
        wrap_width = max(size * 2.0, right_limit)
    if wrap_width <= 0.0:
        wrap_width = 1e9

    input_lines = new_text.split("\n") if new_text else []
    has_visible_text = any(line.strip() for line in input_lines)

    tmp_path = ""
    kind = "base14"
    alias = "helv"
    fontfile = ""
    measure_font = None
    placements: list[tuple[str, float, float]] = []  # (文字, x_raw, 基线 y_raw)
    try:
        if has_visible_text:
            kind, alias, fontfile, measure_font, tmp_path = _prepare_edit_font(
                info.font_name, info.flags, new_text)
            rendered_lines: list[str] = []
            for logical in input_lines:
                rendered_lines.extend(
                    _wrap_edit_line(logical, measure_font, size, wrap_width))
            for index, piece in enumerate(rendered_lines):
                y = first_baseline + index * line_h
                if not piece:
                    placements.append(("", anchor_x, y))
                    continue
                try:
                    w = float(measure_font.text_length(piece, fontsize=size))
                except Exception:  # noqa: BLE001
                    w = len(piece) * size
                if align == "right":
                    x = anchor_x - w
                elif align == "center":
                    x = anchor_x - w / 2.0
                else:
                    x = anchor_x
                placements.append((piece, x, y))

        # ---- 展开 CropBox（和 redact_region 同样的绕行），只在未旋转内容绝对坐标里操作 ----
        # 页面自带 /Rotate 时，add_redact_annot / insert_text 仍按未旋转内容坐标写入，
        # /Rotate 会在显示和导出时自动应用，不需要额外旋转。
        saved_crop = _normalized(fitz.Rect(page.cropbox)) if _page_is_cropped(page) else None
        try:
            if saved_crop is not None:
                page.set_cropbox(page.mediabox)
                page = doc.load_page(page_no)

            # 1) 只擦除这个文本块的文字：每个 span 一个矩形（避免整块外接框误伤同排其它块）
            annot_rects = []
            for rect in info.redact_rects:
                r = fitz.Rect(rect.x0 + ox, rect.y0 + oy, rect.x1 + ox, rect.y1 + oy)
                if r.is_empty or r.width <= 0.05 or r.height <= 0.05:
                    continue
                page.add_redact_annot(r, fill=False)
                annot_rects.append(r)
            if not annot_rects:
                # 没有可用的 span 矩形：退回到每个行框
                for ln in info.lines:
                    r = fitz.Rect(ln["bbox"]) 
                    r = fitz.Rect(r.x0 + ox, r.y0 + oy, r.x1 + ox, r.y1 + oy)
                    if r.width > 0.05 and r.height > 0.05:
                        page.add_redact_annot(r, fill=False)
                        annot_rects.append(r)
            page.apply_redactions(
                images=fitz.PDF_REDACT_IMAGE_NONE,
                graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                text=fitz.PDF_REDACT_TEXT_REMOVE,
            )
            page = doc.load_page(page_no)

            # 2) 核对原文字确实已擦掉（字符中心仍在任一擦除矩形内 → 失败）
            try:
                residual = 0
                raw_after = page.get_text("rawdict")
                for blk in raw_after.get("blocks", []):
                    if blk.get("type", 0) != 0:
                        continue
                    for line in blk.get("lines", []):
                        for span in line.get("spans", []):
                            for ch in span.get("chars", []):
                                bb = ch.get("bbox")
                                if not bb or len(bb) != 4:
                                    continue
                                cx = (float(bb[0]) + float(bb[2])) / 2.0
                                cy = (float(bb[1]) + float(bb[3])) / 2.0
                                for r in annot_rects:
                                    if r.contains(fitz.Point(cx, cy)):
                                        residual += 1
                                        break
                if residual:
                    raise PdfError(f"原文本块仍有 {residual} 个字符未能移除，已放弃本次编辑")
            except PdfError:
                raise
            except Exception as exc:  # noqa: BLE001
                _LOG.warning("文本块擦除自检异常（忽略）: %s", exc)

            # 3) 写回新文字
            if placements and has_visible_text:
                res_name = alias if kind == "base14" else _unique_edit_font_res(page)
                for piece, x, y in placements:
                    if not piece.strip():
                        continue
                    kwargs: dict = {
                        "fontsize": size,
                        "color": info.color,
                        "fontname": res_name,
                        "overlay": True,
                    }
                    if kind == "file":
                        kwargs["fontfile"] = fontfile
                    page.insert_text(fitz.Point(x + ox, y + oy), piece, **kwargs)
        finally:
            if saved_crop is not None:
                try:
                    doc.load_page(page_no).set_cropbox(saved_crop)
                except Exception as exc:  # noqa: BLE001
                    _LOG.warning("文本块编辑后恢复 CropBox 失败 page=%s: %s", page_no, exc)
    except PdfError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise PdfError(f"编辑文本块失败：{exc}") from exc
    finally:
        if tmp_path:
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    if not has_visible_text:
        return True, "已删除该文本块的文字（Ctrl+Z 可撤销）"
    return True, "已更新文本块（Ctrl+Z 可撤销）"


# --------------------------------------------------------------------------- #
# 表单（AcroForm）：读取 + 填写 + 用嵌入中文字体生成外观流（V5）
# --------------------------------------------------------------------------- #
# 实测结论（别改）：
# 1. 很多表单字段（比如"差旅报销单"）的默认字体是没嵌入的日文/泰文字体，且外观流是空的、
#    AcroForm 也没有 /NeedAppearances —— 阅读器里点进去打字看不到字（中文更是直接消失）。
#    所以回填时不能只写 /V，必须自己生成外观流 /AP，并嵌入带中文字形的字体子集。
# 2. PyMuPDF 自带的 widget.update() 只会用 Base-14 字体（Helv 等），不认中文字形，
#    "张三" 会被它画成 "三"。所以文本域走我们自己写的 /AP 生成；复选框仍用它的 update()。
# 3. doc.subset_fonts()（MuPDF 的整文档子集化）会把这份 PDF 原有字体搞坏（页脚 "Page 1 / 1"
#    缺字），所以绝不对整份文档调 subset_fonts；改为用 fontTools 只把要嵌入的系统中文
#    （黑体等）按用到的字符切成几 KB 的子集再 insert_font。
# 4. page.insert_pdf() 不复制表单控件：导出时要按源页控件在输出页上重建（_rebuild_forms_in_export）。

FORM_FONT_RES = "PMF_CJK"      # 外观流 / 控件 /DR 里的字体资源名
FORM_FONT_SIZE = 10.0          # 文本域默认字号（pt）
FORM_MIN_FONT_SIZE = 5.5       # 单行字段放不下时自动缩小的下限
_CJK_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\simhei.ttf",     # 黑体：无衬线，表单里最常见
    r"C:\Windows\Fonts\Deng.ttf",       # 等线
    r"C:\Windows\Fonts\msyh.ttc",       # 微软雅黑
    r"C:\Windows\Fonts\simsun.ttc",     # 宋体
    r"C:\Windows\Fonts\simkai.ttf",     # 楷体
    r"C:\Windows\Fonts\simfang.ttf",    # 仿宋
)


@dataclass
class FormField:
    """一个可交互的表单控件（文本域 / 复选框）。坐标是视觉坐标（page.rect 空间）。"""

    xref: int
    name: str
    kind: str                    # "text" | "checkbox" | "radio" | "combo" | "list" | "signature" | "button" | "other"
    page_no: int
    rect: tuple[float, float, float, float]
    value: object                # 文本域 str；复选框 bool
    editable: bool = False
    readonly: bool = False
    multiline: bool = False
    maxlen: int = 0
    tooltip: str = ""
    on_state: str = ""

    @property
    def label(self) -> str:
        """给用户看的名字：优先 /TU 提示（如"申请人"），没有就用字段名。"""
        tip = (self.tooltip or "").strip()
        if tip and tip.lower() != "undefined":
            return tip
        name = (self.name or "").strip()
        if name and name.lower() != "undefined":
            return name
        return f"字段 {self.xref}"


@dataclass
class FormApplyResult:
    ok: int = 0
    changed: int = 0
    pages: list[int] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _widget_kind(w) -> str:
    t = int(getattr(w, "field_type", 0) or 0)
    if t == fitz.PDF_WIDGET_TYPE_TEXT:
        return "text"
    if t == fitz.PDF_WIDGET_TYPE_CHECKBOX:
        return "checkbox"
    if t == fitz.PDF_WIDGET_TYPE_RADIOBUTTON:
        return "radio"
    if t == fitz.PDF_WIDGET_TYPE_COMBOBOX:
        return "combo"
    if t == fitz.PDF_WIDGET_TYPE_LISTBOX:
        return "list"
    if t == fitz.PDF_WIDGET_TYPE_SIGNATURE:
        return "signature"
    if t == fitz.PDF_WIDGET_TYPE_BUTTON:
        return "button"
    return "other"


def _checkbox_checked(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    s = str(value or "").strip().lower()
    return s not in ("", "off", "false", "no", "none", "null")


def _field_flags(w) -> int:
    try:
        return int(w.field_flags or 0)
    except Exception:  # noqa: BLE001
        return 0


def _visual_widget_rect(page: "fitz.Page", w) -> "fitz.Rect":
    rect = _normalized(fitz.Rect(w.rect))
    if page.rotation % 360:
        try:
            mapped = rect * page.rotation_matrix
            rect = mapped if isinstance(mapped, fitz.Rect) else fitz.Rect(mapped)
            rect = _normalized(fitz.Rect(rect))
        except Exception:  # noqa: BLE001
            pass
    return rect


def _field_from_widget(page: "fitz.Page", page_no: int, w) -> FormField:
    kind = _widget_kind(w)
    flags = _field_flags(w)
    readonly = bool(flags & fitz.PDF_FIELD_IS_READ_ONLY)
    multiline = False
    maxlen = 0
    on_state = ""
    if kind == "text":
        multiline = bool(flags & fitz.PDF_TX_FIELD_IS_MULTILINE)
        try:
            maxlen = int(w.text_maxlen or 0)
        except Exception:  # noqa: BLE001
            maxlen = 0
        value: object = str(w.field_value or "")
        editable = not readonly and not (flags & (fitz.PDF_TX_FIELD_IS_PASSWORD | fitz.PDF_TX_FIELD_IS_COMB))
    elif kind == "checkbox":
        value = _checkbox_checked(w.field_value)
        editable = not readonly
        try:
            on_state = str(w.on_state() or "")
        except Exception:  # noqa: BLE001
            on_state = ""
    else:
        value = ""
        editable = False
    try:
        tooltip = str(w.field_label or "").strip()
    except Exception:  # noqa: BLE001
        tooltip = ""
    rect = _visual_widget_rect(page, w)
    return FormField(
        xref=int(w.xref),
        name=str(w.field_name or ""),
        kind=kind,
        page_no=int(page_no),
        rect=(float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)),
        value=value,
        editable=editable,
        readonly=readonly,
        multiline=multiline,
        maxlen=maxlen,
        tooltip=tooltip,
        on_state=on_state,
    )


@dataclass
class FormCalcRule:
    """从 PDF 表单的 /AA /C JavaScript 里读出的自动计算规则（Acrobat 的 AFSimple_Calculate）。"""

    target: str                    # 计算结果写入的字段名（如 fill_6 合计）
    kind: str                      # SUM / AVG / PRD / MIN / MAX
    sources: list[str] = field(default_factory=list)


def _widget_aa_scripts(doc: fitz.Document, wxref: int) -> dict[str, str]:
    """读一个控件的 /AA（额外动作）里的 JavaScript → {事件: 脚本文本}。

    事件：K=Keystroke、F=Format、V=Validate、C=Calculate。只支持 /S /JavaScript 动作，
    动作对象可以是间接引用（/<</C 335 0 R>>），靠 _action_js 取脚本。
    """
    out: dict[str, str] = {}
    try:
        typ, val = doc.xref_get_key(int(wxref), "AA")
    except Exception:  # noqa: BLE001
        return out
    if typ != "dict":
        return out
    for m in re.finditer(r"/([A-Za-z]+)\s+(\d+)\s+0\s+R", val):
        event, axref = m.group(1), int(m.group(2))
        js = _action_js(doc, axref)
        if js:
            out[event] = js
    return out


def _decode_pdf_js_value(val: str) -> str:
    """xref_get_key 返回的 JS 字符串值解码：兼容被当成字面量返回的 UTF-16 十六进制串。"""
    s = str(val)
    if s.startswith("<") and s.endswith(">"):
        try:
            raw = bytes.fromhex(s[1:-1].strip())
        except ValueError:
            return s
        if raw.startswith(b"\xfe\xff"):
            return raw[2:].decode("utf-16-be", "replace")
        return raw.decode("utf-8", "replace")
    return s


def _action_js(doc: fitz.Document, act_xref: int) -> str:
    """取 /S /JavaScript 动作对象的脚本字符串；不是 JavaScript 或取不到返回空串。"""
    try:
        styp, sval = doc.xref_get_key(int(act_xref), "S")
        if styp == "name" and sval.lstrip("/") != "JavaScript":
            return ""
    except Exception:  # noqa: BLE001
        return ""
    # 动作对象本身是流（/JS 内容就是流）的情况
    try:
        stream = doc.xref_stream(int(act_xref))
        if stream:
            return stream.decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        pass
    try:
        jtyp, jval = doc.xref_get_key(int(act_xref), "JS")
    except Exception:  # noqa: BLE001
        return ""
    if jtyp == "string":
        return _decode_pdf_js_value(jval)
    if jtyp == "xref":
        try:
            ref = int(jval.split()[0])
        except Exception:  # noqa: BLE001
            return ""
        try:
            stream = doc.xref_stream(ref)
            if stream:
                return stream.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            pass
        try:
            t2, v2 = doc.xref_get_key(ref, "JS")
            if t2 == "string":
                return _decode_pdf_js_value(v2)
        except Exception:  # noqa: BLE001
            pass
    return ""


_AF_SIMPLE_RE = re.compile(
    r'AFSimple_Calculate\s*\(\s*"([A-Za-z]+)"\s*,\s*(?:new\s+Array\s*\(|\[)(.*?)(?:\)\s*|\]\s*)',
    re.S | re.I)
_CALC_KINDS = ("SUM", "AVG", "PRD", "MIN", "MAX")


def form_calculations(doc: fitz.Document) -> list[FormCalcRule]:
    """读出文档表单里的自动计算规则（/AA /C 里的 AFSimple_Calculate）。

    目前识别 Acrobat 常见的 AFSimple_Calculate("SUM", new Array("fill_2",...))
    写法，支持 SUM / AVG / PRD / MIN / MAX；其它自定义 JS 不执行，返回空列表。
    """
    rules: list[FormCalcRule] = []
    if not doc_is_open(doc):
        return rules
    for pno in range(doc.page_count):
        try:
            widgets = list(doc.load_page(pno).widgets())
        except Exception:  # noqa: BLE001
            continue
        for w in widgets:
            try:
                wxref = int(w.xref)
            except Exception:  # noqa: BLE001
                continue
            scripts = _widget_aa_scripts(doc, wxref)
            js = scripts.get("C", "")
            if not js:
                continue
            target = str(w.field_name or "")
            if not target or any(r.target == target for r in rules):
                continue
            for m in _AF_SIMPLE_RE.finditer(js):
                kind = m.group(1).upper()
                if kind not in _CALC_KINDS:
                    continue
                names = [n.strip() for n in re.findall(r'"([^"]+)"', m.group(2)) if n.strip()]
                if not names:
                    continue
                rules.append(FormCalcRule(target=target, kind=kind, sources=names))
                break
    return rules


def _parse_calc_number(value: object) -> float:
    """表单值 → 数字：空/非数字当 0；容忍千分位逗号、空格、¥ ￥ $ 等符号。"""
    if value is None:
        return 0.0
    s = str(value).strip()
    if not s:
        return 0.0
    s = s.replace(",", "").replace("，", "").replace(" ", "")
    for ch in ("¥", "￥", "$", "RMB", "元"):
        s = s.replace(ch, "")
    try:
        return float(s)
    except ValueError:
        m = re.search(r"[-+]?\d+(?:\.\d+)?", s)
        return float(m.group(0)) if m else 0.0


def _format_calc_number(v: float) -> str:
    """计算结果显示：整数不带小数点，有小数保留最多 2 位；-0 归 0。"""
    if abs(v) < 1e-9:
        return "0"
    r = round(v, 2)
    if abs(r - round(r)) < 1e-9:
        return str(int(round(r)))
    text = f"{r:.2f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-0") else "0"


def eval_form_calculation(rule: FormCalcRule, values: dict[str, str]) -> str:
    """按规则用当前各字段文本算目标字段的显示值。"""
    nums = [_parse_calc_number(values.get(name, "")) for name in rule.sources]
    if not nums:
        return "0"
    kind = rule.kind.upper()
    if kind == "AVG":
        out = sum(nums) / len(nums)
    elif kind == "PRD":
        out = 1.0
        for n in nums:
            out *= n
    elif kind == "MIN":
        out = min(nums)
    elif kind == "MAX":
        out = max(nums)
    else:
        out = sum(nums)
    return _format_calc_number(out)


def page_form_fields(doc: fitz.Document, page_no: int) -> list[FormField]:
    """读取一页上的所有表单控件（按文档里的先后顺序）。"""
    if not doc_is_open(doc) or not (0 <= page_no < doc.page_count):
        return []
    out: list[FormField] = []
    try:
        page = doc.load_page(page_no)
        for w in page.widgets():
            try:
                out.append(_field_from_widget(page, page_no, w))
            except Exception as exc:  # noqa: BLE001
                _LOG.warning("读取控件失败 page=%s xref=%s: %s", page_no, getattr(w, "xref", "?"), exc)
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("读取表单失败 page=%s: %s", page_no, exc)
    return out


def document_has_forms(doc: fitz.Document) -> bool:
    """文档里有没有任何表单控件（含不支持编辑的类型——决定撤销要不要整份快照）。"""
    if not doc_is_open(doc):
        return False
    for pno in range(doc.page_count):
        try:
            for _w in doc.load_page(pno).widgets():
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


# ---- 中文字体子集 ---- #
def _subset_font_file(src_path: str, unicodes: set[int], out_path: str,
                      font_number: int = 0) -> bool:
    """用 fontTools 把系统字体裁成只含 unicodes 的子集文件。失败返回 False。"""
    try:
        from fontTools import subset
        from fontTools.ttLib import TTFont
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("fontTools 不可用，无法做字体子集: %s", exc)
        return False
    try:
        tt = TTFont(src_path, fontNumber=int(font_number))
        opts = subset.Options()
        opts.name_IDs = ["*"]
        opts.name_legacy = True
        opts.name_languages = ["*"]
        opts.notdef_outline = True
        opts.recalc_bounds = True
        if "FFTM" not in opts.drop_tables:
            opts.drop_tables.append("FFTM")
        sub = subset.Subsetter(options=opts)
        sub.populate(unicodes={u for u in unicodes if 32 <= u <= 0x10FFFF})
        # fontTools 会对被丢弃的表打 warning（如 meta），这里静音，别污染控制台
        ft_log = logging.getLogger("fontTools")
        old_level = ft_log.level
        ft_log.setLevel(logging.ERROR)
        try:
            sub.subset(tt)
            tt.save(out_path)
        finally:
            ft_log.setLevel(old_level)
        return os.path.isfile(out_path) and os.path.getsize(out_path) > 0
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("字体子集化失败 %s: %s", src_path, exc)
        return False


def _ensure_form_font(doc: fitz.Document, page: "fitz.Page",
                      unicodes: set[int]) -> tuple[int, "fitz.Font"]:
    """给文档准备一套带中文字形的字体（子集化后嵌入），返回 (字体 xref, Font 对象)。"""
    need = {u for u in unicodes if u >= 32}
    need.add(ord("?"))
    best: tuple[int, str] | None = None
    for path in _CJK_FONT_CANDIDATES:
        if not os.path.isfile(path):
            continue
        try:
            probe = fitz.Font(fontfile=path)
            missing = sum(1 for u in need if not probe.has_glyph(u))
        except Exception:  # noqa: BLE001
            continue
        if best is None or missing < best[0]:
            best = (missing, path)
        if missing == 0:
            break

    if best is not None:
        tmp_path = os.path.join(paths.cache_dir(), f"formfont_{os.getpid()}_{secrets.token_hex(4)}.ttf")
        try:
            if _subset_font_file(best[1], need, tmp_path):
                font = fitz.Font(fontfile=tmp_path)
                font_xref = page.insert_font(fontname=FORM_FONT_RES, fontfile=tmp_path)
                if int(font_xref) > 0:
                    return int(font_xref), font
        finally:
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    # 兜底：PyMuPDF 自带 CJK 字体（整字库，体积大一些，但任何 Windows 上都能用）
    fallback = fitz.Font("cjk")
    font_xref = page.insert_font(fontname=FORM_FONT_RES, fontbuffer=fallback.buffer)
    return int(font_xref), fallback


def _encode_glyphs(text: str, font: "fitz.Font") -> str:
    """把字符串编码成 Identity-H 外观流里的字形号串（每字 4 位十六进制）。"""
    out: list[str] = []
    space_gid = font.has_glyph(32) or 0
    fallback_gid = font.has_glyph(ord("?")) or 0
    for ch in text:
        code = ord(ch)
        if code < 32:
            gid = space_gid
        else:
            gid = font.has_glyph(code) or fallback_gid
        if gid:
            out.append(f"{int(gid):04x}")
    return "".join(out)


def _wrap_lines(text: str, font: "fitz.Font", fontsize: float, max_width: float) -> list[str]:
    """多行文本域按宽度折行（逐字符贪心折，中英文都适用）。"""
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not raw:
            lines.append("")
            continue
        cur = ""
        cur_w = 0.0
        for ch in raw:
            try:
                cw = float(font.text_length(ch, fontsize=fontsize))
            except Exception:  # noqa: BLE001
                cw = fontsize
            if cur and cur_w + cw > max_width:
                lines.append(cur)
                cur, cur_w = "", 0.0
            cur += ch
            cur_w += cw
        lines.append(cur)
    return lines


def _text_appearance_stream(value: str, width: float, height: float, font: "fitz.Font",
                            fontsize: float, multiline: bool) -> bytes:
    """生成文本域的 /AP 外观流（/Tx BMC ... EMC 包裹，字体就是嵌入的子集中文字体）。"""
    pad = 2.0
    asc = abs(float(getattr(font, "ascender", 0.86) or 0.86))
    desc = abs(float(getattr(font, "descender", -0.14) or -0.14))
    asc = min(max(asc, 0.6), 1.05)
    desc = min(max(desc, 0.05), 0.35)
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    parts = ["/Tx BMC\n", "q\n", "1 w\n",
             f"1 1 {max(0.0, width - 2.0):.4f} {max(0.0, height - 2.0):.4f} re\n", "W\nn\n"]
    if multiline:
        avail = max(6.0, width - 2.0 * pad - 1.0)
        lines = _wrap_lines(text, font, fontsize, avail)
        step = fontsize * 1.18
        baseline = height - pad - asc * fontsize
        parts.append(f"BT\n0 g\n{pad:.2f} {baseline:.2f} Td\n/{FORM_FONT_RES} {fontsize:.2f} Tf\n")
        for i, line in enumerate(lines):
            if i:
                parts.append(f"0 -{step:.2f} Td\n")
            if line:
                parts.append(f"<{_encode_glyphs(line, font)}> Tj\n")
        parts.append("ET\n")
    else:
        single = " ".join(s for s in text.split("\n") if s) if "\n" in text else text
        avail = max(6.0, width - 2.0 * pad - 1.0)
        fs = float(fontsize)
        try:
            while fs > FORM_MIN_FONT_SIZE and font.text_length(single, fontsize=fs) > avail:
                fs -= 0.5
        except Exception:  # noqa: BLE001
            pass
        fs = max(FORM_MIN_FONT_SIZE, fs)
        baseline = max(0.5, height / 2.0 - (asc - desc) / 2.0 * fs)
        parts.append(f"BT\n0 g\n{pad:.2f} {baseline:.2f} Td\n/{FORM_FONT_RES} {fs:.2f} Tf\n")
        if single:
            parts.append(f"<{_encode_glyphs(single, font)}> Tj\n")
        parts.append("ET\n")
    parts.append("Q\nEMC\n")
    return "".join(parts).encode("latin-1")


def _raw_widget_rect(doc: fitz.Document, wxref: int) -> tuple[float, float, float, float] | None:
    try:
        kind, raw = doc.xref_get_key(int(wxref), "Rect")
    except Exception:  # noqa: BLE001
        return None
    if kind != "array":
        return None
    try:
        nums = [float(x) for x in raw.strip("[] ").split()]
    except ValueError:
        return None
    if len(nums) != 4:
        return None
    x0, y0, x1, y1 = nums
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def _normalize_widget_rect(doc: fitz.Document, wxref: int) -> tuple[float, float, float, float] | None:
    """把颠倒的 /Rect（原表单里 4 个费用字段上下写反了）写回规范顺序。"""
    rect = _raw_widget_rect(doc, wxref)
    if rect is None:
        return None
    x0, y0, x1, y1 = rect
    try:
        _kind, raw = doc.xref_get_key(int(wxref), "Rect")
        nums = [float(x) for x in raw.strip("[] ").split()]
        if nums[0] > nums[2] or nums[1] > nums[3]:
            doc.xref_set_key(int(wxref), "Rect", f"[{x0:.4f} {y0:.4f} {x1:.4f} {y1:.4f}]")
    except Exception:  # noqa: BLE001
        pass
    return rect


def _value_xref(doc: fitz.Document, wxref: int) -> int:
    """字段值应该写到哪个对象上：独立父域写 /Parent，合并的域直接写控件本身。"""
    try:
        kind, val = doc.xref_get_key(int(wxref), "Parent")
        if kind == "xref":
            parent = int(val.split()[0])
            if doc.xref_get_key(parent, "T")[0] != "null" or doc.xref_get_key(parent, "FT")[0] != "null":
                return parent
    except Exception:  # noqa: BLE001
        pass
    return int(wxref)


def _write_text_widget(doc: fitz.Document, wxref: int, value: str, font_xref: int,
                       font: "fitz.Font", *, multiline: bool = False,
                       fontsize: float = FORM_FONT_SIZE) -> None:
    """把文本值写进控件：/V + 自己生成的中文外观流 /AP + /DA + /DR。"""
    rect = _normalize_widget_rect(doc, wxref)
    if rect is None:
        raise PdfError("控件缺少有效的矩形")
    x0, y0, x1, y1 = rect
    width = max(1.0, x1 - x0)
    height = max(1.0, y1 - y0)
    stream = _text_appearance_stream(value, width, height, font, fontsize, multiline)
    ap = doc.get_new_xref()
    doc.update_object(ap, "<<>>")
    doc.update_stream(ap, stream)
    doc.xref_set_key(ap, "Type", "/XObject")
    doc.xref_set_key(ap, "Subtype", "/Form")
    doc.xref_set_key(ap, "FormType", "1")
    doc.xref_set_key(ap, "BBox", f"[0 0 {width:.4f} {height:.4f}]")
    doc.xref_set_key(ap, "Matrix", "[1 0 0 1 0 0]")
    doc.xref_set_key(ap, "Resources",
                     f"<</Font <</{FORM_FONT_RES} {int(font_xref)} 0 R>> /ProcSet [/PDF /Text]>>")
    vxref = _value_xref(doc, wxref)
    doc.xref_set_key(int(wxref), "AP", f"<</N {ap} 0 R>>")
    doc.xref_set_key(int(wxref), "DR", f"<</Font <</{FORM_FONT_RES} {int(font_xref)} 0 R>>>>")
    doc.xref_set_key(vxref, "DA", f"(0 g /{FORM_FONT_RES} {float(fontsize):.2f} Tf)")
    doc.xref_set_key(vxref, "V", fitz.get_pdf_str(str(value)))


def _write_checkbox(doc: fitz.Document, page_no: int, wxref: int, checked: bool) -> bool:
    for w in doc.load_page(page_no).widgets():
        if int(w.xref) == int(wxref):
            w.field_value = bool(checked)
            w.update()
            return True
    return False


def apply_form_values(doc: fitz.Document, updates: dict[int, object]) -> FormApplyResult:
    """把一批字段的新值写进文档（一次调用 = 一份文档、可跨多页）。

    updates: {控件 xref: 新值}，文本域 str、复选框 bool。没变化的字段跳过。
    只改内存里的文档，落盘由导出完成。
    """
    res = FormApplyResult()
    if not doc_is_open(doc) or not updates:
        return res
    index: dict[int, tuple[int, object]] = {}
    for pno in range(doc.page_count):
        try:
            for w in doc.load_page(pno).widgets():
                index[int(w.xref)] = (pno, w)
        except Exception:  # noqa: BLE001
            continue

    text_jobs: list[tuple[int, int, str, bool]] = []
    check_jobs: list[tuple[int, int, bool]] = []
    normalized_updates: dict[int, object] = {}
    for raw_xref, value in updates.items():
        try:
            wxref = int(raw_xref)
        except (TypeError, ValueError):
            continue
        item = index.get(wxref)
        if item is None:
            res.errors.append("有字段已不存在（可能被其它操作改过）")
            continue
        pno, w = item
        kind = _widget_kind(w)
        flags = _field_flags(w)
        if kind == "text":
            if flags & fitz.PDF_FIELD_IS_READ_ONLY:
                res.errors.append("只读字段不能填写")
                continue
            if flags & (fitz.PDF_TX_FIELD_IS_PASSWORD | fitz.PDF_TX_FIELD_IS_COMB):
                res.errors.append("不支持填写密码域/组合域")
                continue
            s = "" if value is None else str(value)
            s = s.replace("\r\n", "\n").replace("\r", "\n")
            try:
                maxlen = int(w.text_maxlen or 0)
            except Exception:  # noqa: BLE001
                maxlen = 0
            if maxlen > 0 and len(s) > maxlen:
                s = s[:maxlen]
            old = str(w.field_value or "")
            if s == old:
                continue
            text_jobs.append((wxref, pno, s, bool(flags & fitz.PDF_TX_FIELD_IS_MULTILINE)))
            normalized_updates[wxref] = s
        elif kind == "checkbox":
            if flags & fitz.PDF_FIELD_IS_READ_ONLY:
                res.errors.append("只读复选框不能修改")
                continue
            target = bool(value)
            if target == _checkbox_checked(w.field_value):
                continue
            check_jobs.append((wxref, pno, target))
            normalized_updates[wxref] = target
        else:
            res.errors.append("暂不支持填写该类型字段")
            continue

    # V5 自动计算：本次改了某条计算规则的源字段，就按最新值把结果字段一起算出来写入
    # （原 PDF 的合计等字段靠 Acrobat 的 AFSimple_Calculate JS；这里在写入前先模拟）
    calc_rules = form_calculations(doc)
    if calc_rules:
        name_xref: dict[str, int] = {}
        for wxref, (_pno, w) in index.items():
            if _widget_kind(w) == "text":
                name_xref.setdefault(str(w.field_name or ""), wxref)
        current: dict[str, str] = {}
        for nm, wxref in name_xref.items():
            w = index[wxref][1]
            current[nm] = str(normalized_updates.get(wxref, w.field_value or ""))
        changed_names = {str(index[wx][1].field_name or "") for wx in normalized_updates
                         if _widget_kind(index[wx][1]) == "text"}
        for rule in calc_rules:
            if not any(s in changed_names for s in rule.sources):
                continue
            txref = name_xref.get(rule.target)
            if txref is None:
                continue
            pno_t, tw = index[txref]
            flags_t = _field_flags(tw)
            if flags_t & fitz.PDF_FIELD_IS_READ_ONLY:
                continue
            if flags_t & (fitz.PDF_TX_FIELD_IS_PASSWORD | fitz.PDF_TX_FIELD_IS_COMB):
                continue
            new_val = eval_form_calculation(rule, current)
            current[rule.target] = new_val
            old_val = str(tw.field_value or "")
            # 目标字段若已在本次更新里，替换它的写入任务；否则按需追加
            replaced = False
            for i, job in enumerate(text_jobs):
                if job[0] == txref:
                    if new_val == old_val:
                        text_jobs.pop(i)
                        normalized_updates.pop(txref, None)
                    else:
                        text_jobs[i] = (txref, pno_t, new_val, job[3])
                        normalized_updates[txref] = new_val
                    replaced = True
                    break
            if replaced:
                continue
            if new_val == old_val:
                continue
            try:
                maxlen_t = int(tw.text_maxlen or 0)
            except Exception:  # noqa: BLE001
                maxlen_t = 0
            if maxlen_t > 0 and len(new_val) > maxlen_t:
                new_val = new_val[:maxlen_t]
            text_jobs.append((txref, pno_t, new_val,
                              bool(flags_t & fitz.PDF_TX_FIELD_IS_MULTILINE)))
            normalized_updates[txref] = new_val
            changed_names.add(rule.target)

    if not text_jobs and not check_jobs:
        return res

    # 字体子集要覆盖：文档里所有文本域的最终值（旧值 + 本次新值），
    # 这样多页一次保存/重复填写都不会出现缺字。
    chars: set[int] = set()
    for wxref, (_pno, w) in index.items():
        if _widget_kind(w) != "text" or _field_flags(w) & (fitz.PDF_TX_FIELD_IS_PASSWORD | fitz.PDF_TX_FIELD_IS_COMB):
            continue
        val = normalized_updates.get(wxref, w.field_value)
        if isinstance(val, str):
            chars.update(ord(c) for c in val if ord(c) >= 32)
    for _wxref, _pno, s, _ml in text_jobs:
        chars.update(ord(c) for c in s if ord(c) >= 32)

    font_xref = 0
    font: "fitz.Font | None" = None
    if text_jobs:
        try:
            font_page = doc.load_page(text_jobs[0][1])
            font_xref, font = _ensure_form_font(doc, font_page, chars)
        except Exception as exc:  # noqa: BLE001
            res.errors.append(f"嵌入中文字体失败：{exc}")
            return res

    touched: set[int] = set()
    for wxref, pno, target in check_jobs:
        try:
            if _write_checkbox(doc, pno, wxref, target):
                res.ok += 1
                res.changed += 1
                touched.add(int(pno))
            else:
                res.errors.append("复选框写入失败")
        except Exception as exc:  # noqa: BLE001
            res.errors.append(f"复选框写入失败：{exc}")
    if font is not None:
        for wxref, pno, s, ml in text_jobs:
            try:
                _write_text_widget(doc, wxref, s, font_xref, font, multiline=ml)
                res.ok += 1
                res.changed += 1
                touched.add(int(pno))
            except Exception as exc:  # noqa: BLE001
                res.errors.append(f"文本域写入失败：{exc}")
    res.pages = sorted(touched)
    return res


def _rebuild_forms_in_export(out_doc: fitz.Document,
                             copied: Sequence[tuple[fitz.Document, int, "fitz.Page"]],
                             problems: list[str]) -> None:
    """导出时把源页的表单控件（文本域 / 复选框）在输出页上重建，保住已填的值与中文外观。

    同时把源控件上的 /AA 脚本（格式化 / 按键 / 计算）与 AcroForm 的 /CO 计算顺序
    复制到输出文档，导出的 PDF 在 Acrobat 等阅读器里仍能自动计算（如"合计"）。
    """
    pending_text: list[tuple[int, str, bool]] = []   # (xref, value, multiline)
    rebuilt_links: list[tuple[fitz.Document, int, int]] = []  # (源文档, 源控件 xref, 新控件 xref)
    seq = 0
    for src_doc, src_page_no, out_page in copied:
        try:
            widgets = list(src_doc.load_page(src_page_no).widgets())
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("导出读取控件失败: %s", exc)
            continue
        for w in widgets:
            seq += 1
            try:
                kind = _widget_kind(w)
                if kind not in ("text", "checkbox"):
                    continue
                flags = _field_flags(w)
                if kind == "text" and flags & (fitz.PDF_TX_FIELD_IS_PASSWORD | fitz.PDF_TX_FIELD_IS_COMB):
                    continue
                nw = fitz.Widget()
                nw.field_name = str(w.field_name or f"field_{seq}")
                nw.field_type = (fitz.PDF_WIDGET_TYPE_TEXT if kind == "text"
                                 else fitz.PDF_WIDGET_TYPE_CHECKBOX)
                nw.rect = _normalized(fitz.Rect(w.rect))
                nw.field_flags = flags
                try:
                    nw.field_label = str(w.field_label or "")
                except Exception:  # noqa: BLE001
                    pass
                if kind == "text":
                    value = str(w.field_value or "")
                    try:
                        if int(w.text_maxlen or 0) > 0:
                            nw.text_maxlen = int(w.text_maxlen)
                    except Exception:  # noqa: BLE001
                        pass
                    nw.field_value = value
                    nw.text_fontsize = FORM_FONT_SIZE
                else:
                    nw.field_value = bool(_checkbox_checked(w.field_value))
                annot = out_page.add_widget(nw)
                rebuilt_links.append((src_doc, int(w.xref), int(annot.xref)))
                if kind == "text":
                    pending_text.append((int(annot.xref), value,
                                         bool(flags & fitz.PDF_TX_FIELD_IS_MULTILINE)))
            except Exception as exc:  # noqa: BLE001
                problems.append(f"表单控件重建失败：{exc}")
                _LOG.warning("重建控件失败 page=%s: %s", src_page_no, exc)

    if pending_text:
        chars: set[int] = {ord("?")}
        for _xref, value, _ml in pending_text:
            chars.update(ord(c) for c in value if ord(c) >= 32)
        try:
            font_xref, font = _ensure_form_font(out_doc, out_doc[0], chars)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"导出时嵌入中文字体失败：{exc}")
        else:
            for wxref, value, ml in pending_text:
                try:
                    _write_text_widget(out_doc, wxref, value, font_xref, font, multiline=ml)
                except Exception as exc:  # noqa: BLE001
                    problems.append(f"导出时写入表单外观失败：{exc}")
    _copy_form_behavior(out_doc, rebuilt_links, problems)


def _pdf_js_string(js: str) -> str:
    """把 JS 文本写成 PDF 字符串（ASCII 用转义后的字面串，xref_get_key 可读回原文；非 ASCII 用 UTF-16 十六进制）。"""
    try:
        js.encode("ascii")
    except UnicodeEncodeError:
        return _pdf_js_hex(js)
    escaped = js.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return "(" + escaped + ")"


def _pdf_js_hex(js: str) -> str:
    """把 JS 字符串写成带 BOM 的 UTF-16BE 十六进制 PDF 字符串，避免括号/反斜杠转义问题。"""
    raw = b"\xfe\xff" + js.encode("utf-16-be", "replace")
    return "<" + raw.hex().upper() + ">"


def _copy_form_behavior(out_doc: fitz.Document,
                        links: Sequence[tuple[fitz.Document, int, int]],
                        problems: list[str]) -> None:
    """导出时保留表单的自动计算/格式化脚本（/AA）与计算顺序（/CO）。

    links: [(源文档, 源控件 xref, 输出控件 xref)]。JS 采用内联十六进制字符串写入，
    不跨文档复制对象；脚本里的字段名引用不变，字段名在重建时保持原样。
    """
    if not links:
        return
    for src_doc, src_xref, out_xref in links:
        scripts = _widget_aa_scripts(src_doc, src_xref)
        if not scripts:
            continue
        parts = []
        for event in ("K", "F", "V", "C"):
            js = scripts.get(event, "")
            if not js:
                continue
            # 每个事件放一个独立的间接 JavaScript 动作对象（和 Acrobat 原文件结构一致）
            try:
                axref = out_doc.get_new_xref()
                out_doc.update_object(axref, "<<>>")
                out_doc.xref_set_key(axref, "S", "/JavaScript")
                out_doc.xref_set_key(axref, "JS", _pdf_js_string(js))
                parts.append(f"/{event} {axref} 0 R")
            except Exception as exc:  # noqa: BLE001
                problems.append(f"表单脚本写入失败：{exc}")
                _LOG.warning("写入表单动作失败 event=%s: %s", event, exc)
        if not parts:
            continue
        try:
            out_doc.xref_set_key(out_xref, "AA", "<<" + "".join(parts) + ">>")
        except Exception as exc:  # noqa: BLE001
            problems.append(f"表单脚本保留失败：{exc}")
            _LOG.warning("复制表单 /AA 失败 xref=%s: %s", out_xref, exc)

    # 按源文档各自取 AcroForm /CO（计算顺序），映射到输出文档的新控件 xref
    src_docs: dict[int, fitz.Document] = {}
    by_src: dict[int, dict[int, int]] = {}
    for src_doc, src_xref, out_xref in links:
        key = id(src_doc)
        src_docs[key] = src_doc
        by_src.setdefault(key, {})[src_xref] = out_xref
    order: list[int] = []
    for key, src_doc in src_docs.items():
        mapping = by_src[key]
        try:
            cat = src_doc.pdf_catalog()
            typ, val = src_doc.xref_get_key(cat, "AcroForm")
            if typ == "xref":
                acro = int(val.split()[0])
                ctyp, cval = src_doc.xref_get_key(acro, "CO")
            elif typ == "dict":
                ctyp, cval = src_doc.xref_get_key(cat, "AcroForm/CO")
            else:
                continue
            if ctyp != "array":
                continue
            for m in re.finditer(r"(\d+)\s+0\s+R", cval):
                ox = mapping.get(int(m.group(1)))
                if ox is not None and ox not in order:
                    order.append(ox)
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("读取源表单 /CO 失败: %s", exc)
    if order:
        try:
            cat = out_doc.pdf_catalog()
            out_doc.xref_set_key(
                cat, "AcroForm/CO", "[" + " ".join(f"{x} 0 R" for x in order) + "]")
        except Exception as exc:  # noqa: BLE001
            problems.append(f"表单计算顺序保留失败：{exc}")
            _LOG.warning("写入导出 /CO 失败: %s", exc)


def snapshot_document(doc: fitz.Document, out_path: str) -> str:
    """整份文档快照（保留表单控件与已填外观），给"填写表单"撤销/重做用。"""
    try:
        doc.save(out_path, garbage=1, deflate=True, encryption=fitz.PDF_ENCRYPT_NONE)
    except Exception as exc:  # noqa: BLE001
        raise PdfError(f"文档快照失败：{exc}") from exc
    return out_path