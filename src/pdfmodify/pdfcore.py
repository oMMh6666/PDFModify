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

import logging
import os
import secrets
from dataclasses import dataclass, field
from typing import NamedTuple, Sequence

import fitz  # PyMuPDF

from .templates import NupTemplate, SplitTemplate

_LOG = logging.getLogger(__name__)

REDACT_TEXT_REMOVE = fitz.PDF_REDACT_TEXT_REMOVE
REDACT_IMAGE_PIXELS = fitz.PDF_REDACT_IMAGE_PIXELS
REDACT_LINE_ART_REMOVE_IF_COVERED = fitz.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED

# 小于这个尺寸（pt）的框选视为误触（1pt 宽的框会真画出一条黑线）
MIN_REDACT_PT = 2.0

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


def open_document(path: str, password: str | None = None) -> fitz.Document:
    """打开 PDF，必要时认证密码。

    Raises:
        PasswordRequired / WrongPassword / PdfError
    """
    if not os.path.isfile(path):
        raise PdfError(f"文件不存在：{path}")
    try:
        doc = fitz.open(path)
    except Exception as exc:  # noqa: BLE001
        raise PdfError(
            f"无法打开 PDF（可能已损坏或加密）：{os.path.basename(path)}\n{exc}"
        ) from exc

    if not doc.needs_pass:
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
                if rotate:
                    new_page = out[len(out) - 1]
                    new_page.set_rotation((new_page.rotation + rotate) % 360)
                written += 1
            except Exception as exc:  # noqa: BLE001
                problems.append(f"第 {index + 1} 页复制失败：{exc}")
        if written == 0:
            raise PdfError("没有可导出的页面（全部被跳过）")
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
# 真涂黑
# --------------------------------------------------------------------------- #
def _normalized(rect: "fitz.Rect") -> fitz.Rect:
    return fitz.Rect(min(rect.x0, rect.x1), min(rect.y0, rect.y1),
                     max(rect.x0, rect.x1), max(rect.y0, rect.y1))


def visual_to_content_rect(page: "fitz.Page", rect: "fitz.Rect") -> fitz.Rect:
    """视觉矩形（含 /Rotate）→ 未旋转内容坐标。"""
    try:
        mapped = fitz.Rect(rect) * page.derotation_matrix
    except Exception:  # noqa: BLE001
        return _normalized(fitz.Rect(rect))
    if not isinstance(mapped, fitz.Rect):
        mapped = fitz.Rect(getattr(mapped, "rect", mapped))
    return _normalized(mapped)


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

    try:
        page.add_redact_annot(target)
        page.apply_redactions(
            images=REDACT_IMAGE_PIXELS,
            graphics=REDACT_LINE_ART_REMOVE_IF_COVERED,
            text=REDACT_TEXT_REMOVE,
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

    try:
        _rasterize_replace(doc, page_no, [target_visual])
    except Exception as exc:  # noqa: BLE001
        outcome.reason = f"深度栅格化失败：{exc}"
        return outcome
    outcome.ok = True
    outcome.rasterized = True
    outcome.reason = "区域含无法单独删除的图案，已整页栅格化（本页文字将不可搜索）"
    return outcome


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