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