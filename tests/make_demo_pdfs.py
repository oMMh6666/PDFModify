"""生成 README 截图用的演示 PDF（内容为虚构样例，不涉及真实文件）。

运行：.venv\\Scripts\\python.exe tests\\make_demo_pdfs.py
"""

from __future__ import annotations

import os

import fitz

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "demo")

TITLE_A = "项目验收报告"
BODY_A = [
    "第一条  项目概况",
    "本项目为办公文档处理工具的内部试点，实施周期自 2026 年 3 月起",
    "至 2026 年 11 月止，覆盖文档归档、批量整理与对外交付三个环节。",
    "",
    "第二条  交付内容",
    "1. 桌面客户端一套（Windows 10 / 11）；",
    "2. 批量整理与拼版模块，支持一次处理多份合同与发票；",
    "3. 敏感信息涂黑功能，要求涂黑后原文不可恢复；",
    "4. 使用说明与运维手册各一份。",
    "",
    "第三条  验收结论",
    "经双方现场核对，功能项全部通过，性能满足要求，同意通过验收。",
]
TITLE_B = "报价单"
BODY_B = [
    "客户名称：某某科技有限公司",
    "报价日期：2026-12-08        有效期：30 天",
    "",
    "序号   项目名称                 数量      单价        金额",
    "1      文档整理服务             120       80.00       9,600.00",
    "2      批量拼版处理             40        150.00      6,000.00",
    "3      敏感信息处理             200       12.00       2,400.00",
    "4      现场培训（半天）         1         1,200.00    1,200.00",
    "",
    "合计金额：人民币 壹万玖仟贰佰元整（¥19,200.00）",
    "",
    "备注：以上价格为含税价，付款方式为验收后 15 个工作日内电汇。",
]


def page(doc: fitz.Document, title: str, lines: list[str], index: int, total: int,
         accent: tuple[float, float, float]) -> None:
    rect = fitz.paper_rect("a4")
    pg = doc.new_page(width=rect.width, height=rect.height)
    pg.draw_rect(fitz.Rect(0, 0, rect.width, 96), color=None, fill=accent)
    pg.insert_text((56, 62), title, fontname="china-s", fontsize=24,
                   color=(1, 1, 1))
    pg.insert_text((rect.width - 150, 62), f"第 {index} / {total} 页",
                   fontname="china-s", fontsize=12, color=(1, 1, 1))
    y = 150
    for line in lines:
        if line:
            pg.insert_text((56, y), line, fontname="china-s", fontsize=12,
                           color=(0.16, 0.17, 0.19))
        y += 30
    pg.insert_text((56, rect.height - 48), "本文件为演示样例，内容虚构，仅用于界面截图。",
                   fontname="china-s", fontsize=9, color=(0.55, 0.57, 0.6))


def build(path: str, title: str, body: list[str], pages: int,
          accent: tuple[float, float, float]) -> None:
    doc = fitz.open()
    for i in range(1, pages + 1):
        page(doc, title, body, i, pages, accent)
    doc.save(path)
    doc.close()


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    build(os.path.join(OUT, "demo_验收报告.pdf"), TITLE_A, BODY_A, 6, (0.13, 0.36, 0.62))
    build(os.path.join(OUT, "demo_报价单.pdf"), TITLE_B, BODY_B, 3, (0.72, 0.24, 0.16))
    for name in os.listdir(OUT):
        print(name, os.path.getsize(os.path.join(OUT, name)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())