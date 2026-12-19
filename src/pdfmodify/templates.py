"""拼版（N-up）模板：config/templates.json 的读写 + 单位换算 + 格子矩形计算。

模板 schema（用户要能直接拿记事本改，所以字段全部扁平化）：

    {
      "templates": [
        {
          "id": "invoice_2x2", "name": "发票 2×2（A4）",
          "paper": "A4", "orientation": "portrait",
          "cols": 2, "rows": 2,
          "margin_mm": 8, "gap_x_mm": 5, "gap_y_mm": 5,
          "fit": "contain", "order": "row_major", "draw_border": false
        }
      ]
    }

paper 可为 A4/A3/A5/Letter/Legal/Custom；Custom 时读 width_mm / height_mm。

几何：
    1 mm = 72 / 25.4 pt
    cell_w = (sheet_w - 2*margin - (cols-1)*gap_x) / cols
    cell_h = (sheet_h - 2*margin - (rows-1)*gap_y) / rows
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import asdict, dataclass, fields

from . import paths

_LOG = logging.getLogger(__name__)

MM_TO_PT = 72.0 / 25.4

# templates.json 的结构版本：
#   v2  内置模板只留"发票 2×2（A4 横向）"
#   v3  模板多了 auto_rotate（是否自动旋转源页填满格子），可在对话框里改并保存
# 读到 v1 的文件（用户机器上可能残留 5 个旧模板）直接换成内置的；
# v2 → v3 只是多一个字段，保留用户模板，字段缺失时用默认值，读完顺手写回。
TEMPLATE_SCHEMA = 3

# 纸张尺寸（portrait，单位 pt）
PAPER_SIZES: dict[str, tuple[float, float]] = {
    "A3": (841.89, 1190.55),
    "A4": (595.28, 841.89),
    "A5": (419.53, 595.28),
    "A6": (297.64, 419.53),
    "B5": (498.90, 708.66),
    "Letter": (612.0, 792.0),
    "Legal": (612.0, 1008.0),
}

ORDER_LABELS: dict[str, str] = {
    "row_major": "横向填充（左→右，上→下）",
    "col_major": "纵向填充（上→下，左→右）",
    "row_major_rtl": "横向填充（右→左，上→下）",
    "col_major_btt": "纵向填充（下→上，左→右）",
}

ORDER_CHOICES = tuple(ORDER_LABELS)

FIT_LABELS = {"contain": "等比完整放入格子", "cover": "等比铺满格子（超出裁掉）"}


@dataclass
class NupTemplate:
    id: str = "invoice_2x2"
    name: str = "发票 2×2"
    paper: str = "A4"                  # A3 / A4 / A5 / A6 / B5 / Letter / Legal / Custom
    orientation: str = "landscape"     # portrait（纵向）/ landscape（横向）
    cols: int = 2
    rows: int = 2
    margin_mm: float = 8.0
    gap_x_mm: float = 5.0
    gap_y_mm: float = 5.0
    fit: str = "contain"
    order: str = "row_major"
    draw_border: bool = False
    auto_rotate: bool = True           # 源页方向与格子不合时，自动转 90° 填满
    width_mm: float = 210.0            # 仅 paper=Custom 时生效
    height_mm: float = 297.0           # 仅 paper=Custom 时生效

    # ---- 归一化 ----
    def sanitized(self) -> "NupTemplate":
        tpl = NupTemplate(**asdict(self))
        tpl.cols = max(1, min(12, int(self.cols or 1)))
        tpl.rows = max(1, min(12, int(self.rows or 1)))
        tpl.margin_mm = max(0.0, float(self.margin_mm or 0.0))
        tpl.gap_x_mm = max(0.0, float(self.gap_x_mm or 0.0))
        tpl.gap_y_mm = max(0.0, float(self.gap_y_mm or 0.0))
        tpl.orientation = "landscape" if str(self.orientation).lower() == "landscape" else "portrait"
        if tpl.order not in ORDER_CHOICES:
            tpl.order = "row_major"
        if tpl.fit not in FIT_LABELS:
            tpl.fit = "contain"
        if not str(tpl.id).strip():
            tpl.id = "custom"
        if not str(tpl.name).strip():
            tpl.name = tpl.id
        if str(self.paper) not in list(PAPER_SIZES) + ["Custom", "custom"]:
            tpl.paper = "A4"
        tpl.auto_rotate = bool(self.auto_rotate)
        tpl.draw_border = bool(self.draw_border)
        return tpl

    @property
    def capacity(self) -> int:
        return max(1, self.cols * self.rows)

    # ---- 几何 ----
    def sheet_size(self) -> tuple[float, float]:
        if str(self.paper).lower() == "custom":
            width = max(20.0, float(self.width_mm or 210.0)) * MM_TO_PT
            height = max(20.0, float(self.height_mm or 297.0)) * MM_TO_PT
        else:
            width, height = PAPER_SIZES.get(self.paper, PAPER_SIZES["A4"])
        if self.orientation == "landscape":
            width, height = height, width
        return float(width), float(height)

    def cell_size(self) -> tuple[float, float]:
        sheet_w, sheet_h = self.sheet_size()
        margin = self.margin_mm * MM_TO_PT
        gap_x = self.gap_x_mm * MM_TO_PT
        gap_y = self.gap_y_mm * MM_TO_PT
        cell_w = (sheet_w - 2 * margin - (self.cols - 1) * gap_x) / self.cols
        cell_h = (sheet_h - 2 * margin - (self.rows - 1) * gap_y) / self.rows
        return max(1.0, cell_w), max(1.0, cell_h)

    def cell_rect(self, col: int, row: int) -> tuple[float, float, float, float]:
        cell_w, cell_h = self.cell_size()
        margin = self.margin_mm * MM_TO_PT
        gap_x = self.gap_x_mm * MM_TO_PT
        gap_y = self.gap_y_mm * MM_TO_PT
        x0 = margin + col * (cell_w + gap_x)
        y0 = margin + row * (cell_h + gap_y)
        return x0, y0, x0 + cell_w, y0 + cell_h

    def cell_at(self, slot: int) -> tuple[int, int]:
        """第 slot 格对应 (col, row)，语义与 pdfarranger 一致。"""
        cols, rows = self.cols, self.rows
        slot = max(0, slot)
        if self.order == "col_major":
            col, row = slot // rows, slot % rows
        elif self.order == "row_major_rtl":
            row, col = slot // cols, cols - 1 - (slot % cols)
        elif self.order == "col_major_btt":
            col, row = slot // rows, rows - 1 - (slot % rows)
        else:
            row, col = slot // cols, slot % cols
        return max(0, min(cols - 1, col)), max(0, min(rows - 1, row))

    def summary(self) -> str:
        sheet_w, sheet_h = self.sheet_size()
        return (
            f"纸张 {self.paper} {'横向' if self.orientation == 'landscape' else '纵向'}"
            f"（{sheet_w:.0f}×{sheet_h:.0f} pt） · "
            f"{self.cols}×{self.rows}，每张 {self.capacity} 页 · "
            f"外边距 {self.margin_mm:g}mm · "
            f"间距 {self.gap_x_mm:g}×{self.gap_y_mm:g}mm · "
            f"{ORDER_LABELS.get(self.order, self.order)} · "
            f"自动旋转{'开' if self.auto_rotate else '关'}"
        )

    def label(self) -> str:
        """下拉框里显示：模板名 + 纸张方向 + 实际网格（改过参数也一眼看得出几行几列）。"""
        return (f"{self.name} · {self.paper}"
                f"{'横向' if self.orientation == 'landscape' else '纵向'}"
                f" · {self.cols}×{self.rows}")


# --------------------------------------------------------------------------- #
# 拆分（拼版的反向操作）：一页 → 按行列切成多张
# --------------------------------------------------------------------------- #
# 与拼版模板分开存：config/split_templates.json。
# 两者共用同一套几何语义（mm、margin、gap），拆分多了「重合度」：
#   把一页当作"整张纸"，按 cols×rows 切格子；
#   overlap 是相邻两块之间**实际重叠的宽度**（mm）：0=不重叠，就切在格子上；
#   设成 3 就是相邻两块共享 3mm 同一片内容（每块在内部边界处各多带 (3+间距)/2），方便对齐粘贴。
SPLIT_SCHEMA = 1


@dataclass
class SplitTemplate:
    id: str = "even_2x2"
    name: str = "均分 2×2"
    cols: int = 2
    rows: int = 2
    margin_mm: float = 0.0
    gap_x_mm: float = 0.0
    gap_y_mm: float = 0.0
    overlap_x_mm: float = 0.0
    overlap_y_mm: float = 0.0

    def sanitized(self) -> "SplitTemplate":
        tpl = SplitTemplate(**asdict(self))
        tpl.cols = max(1, min(12, int(self.cols or 1)))
        tpl.rows = max(1, min(12, int(self.rows or 1)))
        tpl.margin_mm = max(0.0, float(self.margin_mm or 0.0))
        tpl.gap_x_mm = max(0.0, float(self.gap_x_mm or 0.0))
        tpl.gap_y_mm = max(0.0, float(self.gap_y_mm or 0.0))
        tpl.overlap_x_mm = max(0.0, float(self.overlap_x_mm or 0.0))
        tpl.overlap_y_mm = max(0.0, float(self.overlap_y_mm or 0.0))
        if not str(tpl.id).strip():
            tpl.id = "custom"
        if not str(tpl.name).strip():
            tpl.name = tpl.id
        return tpl

    @property
    def capacity(self) -> int:
        return max(1, self.cols * self.rows)

    def cell_size(self, page_w: float, page_h: float) -> tuple[float, float]:
        margin = self.margin_mm * MM_TO_PT
        gap_x = self.gap_x_mm * MM_TO_PT
        gap_y = self.gap_y_mm * MM_TO_PT
        cell_w = (page_w - 2 * margin - (self.cols - 1) * gap_x) / self.cols
        cell_h = (page_h - 2 * margin - (self.rows - 1) * gap_y) / self.rows
        return cell_w, cell_h

    def tile_rects(self, page_w: float, page_h: float) -> list[tuple[float, float, float, float]]:
        """把 page_w×page_h 的一页切成 cols×rows 块，返回每块的矩形 (x0,y0,x1,y1)，pt。

        - 顺序：逐行，左上 → 右下（与拼版的横向填充一致）
        - 外边距 / 格子间距与拼版同义（放在拼版里留白的边距、格子之间的缝）
        - 重合度 overlap 是相邻两块**实际共享**的宽度（0 = 不重叠，就切在格子上）：
          设了重合度后，每块在内部边界两侧各向外多带 (overlap + gap)/2，
          两块叠起来正好共享 overlap 宽（有间距时也按这个口径算）
        - 结果一律裁到页面范围内；页面太小放不下边距/间距时返回空列表
        """
        if page_w <= 1.0 or page_h <= 1.0:
            return []
        margin = self.margin_mm * MM_TO_PT
        gap_x = self.gap_x_mm * MM_TO_PT
        gap_y = self.gap_y_mm * MM_TO_PT
        cell_w, cell_h = self.cell_size(page_w, page_h)
        if cell_w <= 1.0 or cell_h <= 1.0:
            return []
        ext_x = (self.overlap_x_mm * MM_TO_PT + gap_x) / 2.0 if self.overlap_x_mm > 0 else 0.0
        ext_y = (self.overlap_y_mm * MM_TO_PT + gap_y) / 2.0 if self.overlap_y_mm > 0 else 0.0

        rects: list[tuple[float, float, float, float]] = []
        for row in range(self.rows):
            for col in range(self.cols):
                x0 = margin + col * (cell_w + gap_x)
                y0 = margin + row * (cell_h + gap_y)
                x1 = x0 + cell_w
                y1 = y0 + cell_h
                if col > 0:
                    x0 -= ext_x
                if col < self.cols - 1:
                    x1 += ext_x
                if row > 0:
                    y0 -= ext_y
                if row < self.rows - 1:
                    y1 += ext_y
                x0, y0 = max(0.0, x0), max(0.0, y0)
                x1, y1 = min(page_w, x1), min(page_h, y1)
                if x1 - x0 > 1.0 and y1 - y0 > 1.0:
                    rects.append((x0, y0, x1, y1))
        return rects

    def overlap_for(self, axis: str, page_w: float, page_h: float) -> float:
        """某一轴（x / y）上有几列/几行；该轴方向是否真的会产生重叠（>1 格且设了重合度）。"""
        count = self.cols if axis == "x" else self.rows
        want = (self.overlap_x_mm if axis == "x" else self.overlap_y_mm) * MM_TO_PT
        if count < 2 or want <= 0:
            return 0.0
        return want

    def summary(self, page_w: float | None = None, page_h: float | None = None) -> str:
        text = (
            f"{self.cols}×{self.rows}，每页拆成 {self.capacity} 张 · "
            f"外边距 {self.margin_mm:g}mm · 间距 {self.gap_x_mm:g}×{self.gap_y_mm:g}mm · "
            f"重合度 {self.overlap_x_mm:g}×{self.overlap_y_mm:g}mm"
        )
        if page_w and page_h:
            cell_w, cell_h = self.cell_size(page_w, page_h)
            if cell_w > 1 and cell_h > 1:
                text += f" · 每张约 {cell_w:.0f}×{cell_h:.0f}pt"
        return text

    def label(self) -> str:
        return f"{self.name} · {self.cols}×{self.rows}"


def default_split_templates() -> list[SplitTemplate]:
    """内置拆分模板：均分 2×2、3×3（无外边距、无间距，横纵默认重合度各 5mm）。"""
    return [
        SplitTemplate(id="even_2x2", name="均分 2×2", cols=2, rows=2,
                      overlap_x_mm=5.0, overlap_y_mm=5.0),
        SplitTemplate(id="even_3x3", name="均分 3×3", cols=3, rows=3,
                      overlap_x_mm=5.0, overlap_y_mm=5.0),
    ]


def split_templates_path() -> str:
    return os.path.join(paths.config_dir(), "split_templates.json")


def load_split_templates(path: str | None = None) -> list[SplitTemplate]:
    """读取拆分模板；缺失/损坏时回退内置模板（不写盘）。"""
    target = path or split_templates_path()
    if not os.path.isfile(target):
        return default_split_templates()
    try:
        with open(target, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError) as exc:
        _LOG.warning("读取 split_templates.json 失败，用内置模板: %s", exc)
        return default_split_templates()
    items = raw.get("templates", []) if isinstance(raw, dict) else raw
    known = {f.name for f in fields(SplitTemplate)}
    result = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        try:
            result.append(SplitTemplate(**{k: v for k, v in item.items() if k in known}).sanitized())
        except (TypeError, ValueError) as exc:
            _LOG.warning("拆分模板字段非法，已跳过 %s: %s", item.get("id"), exc)
    return result or default_split_templates()


def save_split_templates(items: list[SplitTemplate], path: str | None = None) -> bool:
    target = path or split_templates_path()
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as handle:
            json.dump({"version": SPLIT_SCHEMA,
                       "templates": [asdict(t.sanitized()) for t in items]},
                      handle, ensure_ascii=False, indent=2)
        return True
    except OSError as exc:
        _LOG.warning("保存拆分模板失败: %s", exc)
        return False


def default_templates() -> list[NupTemplate]:
    """内置模板：目前只保留发票 2×2（A4 横向）这一个。

    每张 A4 横纸（841.89×595.28pt）放 2×2 = 4 张发票，
    每格 391×268pt（长宽比 1.46），正好贴合 A4 竖版发票的 1.41。
    """
    return [
        NupTemplate(id="invoice_2x2", name="发票 2×2",
                    paper="A4", orientation="landscape",
                    cols=2, rows=2,
                    margin_mm=8.0, gap_x_mm=5.0, gap_y_mm=5.0,
                    fit="contain", order="row_major", draw_border=False),
    ]


def templates_path() -> str:
    return os.path.join(paths.config_dir(), "templates.json")


UNNAMED = "未命名"


def unique_name(base: str, existing: list[NupTemplate], skip_id: str = "") -> str:
    """给新模板起一个不重名的名字；空名按"未命名"。"""
    name = (base or "").strip() or UNNAMED
    taken = {t.name for t in existing if t.id != skip_id}
    if name not in taken:
        return name
    index = 2
    while f"{name} {index}" in taken:
        index += 1
    return f"{name} {index}"


def unique_id(base: str, existing: list[NupTemplate], skip_id: str = "") -> str:
    """id 只用于内部区分：ASCII 名直接 slug，中文名统一 custom_N。"""
    slug = re.sub(r"[^a-z0-9]+", "_", (base or "").lower()).strip("_") or "custom"
    taken = {t.id for t in existing if t.id != skip_id}
    if slug not in taken:
        return slug
    index = 2
    while f"{slug}_{index}" in taken:
        index += 1
    return f"{slug}_{index}"


def _from_mapping(raw: dict) -> NupTemplate | None:
    if not isinstance(raw, dict):
        return None
    known = {f.name for f in fields(NupTemplate)}
    try:
        return NupTemplate(**{k: v for k, v in raw.items() if k in known}).sanitized()
    except (TypeError, ValueError) as exc:
        _LOG.warning("模板字段非法，已跳过 %s: %s", raw.get("id"), exc)
        return None


def load_templates(path: str | None = None) -> list[NupTemplate]:
    """读取模板列表；缺失/损坏时回退内置默认模板（不写盘，保持用户目录干净）。"""
    target = path or templates_path()
    if not os.path.isfile(target):
        return default_templates()
    try:
        with open(target, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError) as exc:
        _LOG.warning("读取 templates.json 失败，用内置模板: %s", exc)
        return default_templates()

    items = raw.get("templates", []) if isinstance(raw, dict) else raw
    version = TEMPLATE_SCHEMA
    if isinstance(raw, dict):
        try:
            version = int(raw.get("version", 1) or 1)
        except (TypeError, ValueError):
            version = 1
        if version < 2:
            _LOG.info("templates.json 是旧版（v%s），换成内置模板", version)
            fresh = default_templates()
            save_templates(fresh, target)
            return fresh
    result = [tpl for tpl in (_from_mapping(x) for x in items or []) if tpl is not None]
    if not result:
        return default_templates()
    if isinstance(raw, dict) and version < TEMPLATE_SCHEMA:
        # v2 只是少一个 auto_rotate，字段已有默认值，读完顺手升级到当前版本
        _LOG.info("templates.json 从 v%s 升到 v%s", version, TEMPLATE_SCHEMA)
        save_templates(result, target)
    return result


def save_templates(items: list[NupTemplate], path: str | None = None) -> bool:
    target = path or templates_path()
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as handle:
            json.dump({"version": TEMPLATE_SCHEMA,
                       "templates": [asdict(t.sanitized()) for t in items]},
                      handle, ensure_ascii=False, indent=2)
        return True
    except OSError as exc:
        _LOG.warning("保存模板失败: %s", exc)
        return False