"""把仓库根目录的 README.md（含截图）渲染成 assets/readme.pdf。

用法：.venv\\Scripts\\python.exe scripts\\make_readme_pdf.py
输出：docs\\readme.pdf。build.py 打包时会把它复制到程序目录（PDFModify.exe 同目录）。
"""

from __future__ import annotations

import base64
import html as html_mod
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
OUT_PDF = ROOT / "docs" / "readme.pdf"

CSS = """
@page { size: A4; margin: 15mm 13mm 15mm 13mm; }
* { box-sizing: border-box; }
body { font-family: "Microsoft YaHei", "Segoe UI", sans-serif; font-size: 10.2pt;
       line-height: 1.65; color: #1f2328; margin: 0; }
h1 { font-size: 24pt; margin: 6px 0 10px; color: #111827; text-align: center; }
h2 { font-size: 16pt; margin: 22px 0 8px; padding-bottom: 4px; border-bottom: 1px solid #d0d7de; color: #111827; }
h3 { font-size: 12.5pt; margin: 16px 0 6px; color: #111827; }
p { margin: 6px 0; }
hr { border: none; border-top: 1px solid #d0d7de; margin: 14px 0; }
a { color: #0969da; text-decoration: none; word-break: break-all; }
code { font-family: Consolas, "Courier New", monospace; font-size: 9pt;
       background: #f3f4f6; border-radius: 3px; padding: 1px 4px; }
pre { background: #f5f7f9; border: 1px solid #e1e4e8; border-radius: 5px;
      padding: 8px 10px; overflow: hidden; }
pre code { background: transparent; padding: 0; font-size: 8.6pt; white-space: pre-wrap; word-break: break-all; }
table { width: 100%; border-collapse: collapse; margin: 8px 0 12px;
        table-layout: fixed; font-size: 9.2pt; line-height: 1.55; }
th, td { border: 1px solid #d0d7de; padding: 5px 7px; vertical-align: top;
         word-wrap: break-word; overflow-wrap: anywhere; }
th { background: #f3f5f7; font-weight: 600; text-align: left; }
tr:nth-child(even) td { background: #fafbfc; }
table th:first-child, table td:first-child { width: 16%; }
img { max-width: 100%; height: auto; border: 1px solid #d8dee4; border-radius: 4px; margin: 4px 0; }
img[src*="app_icon"] { border: none; width: 96px; }
div[align="center"] { text-align: center; }
blockquote { margin: 8px 0; padding: 4px 12px; color: #57606a; border-left: 3px solid #d0d7de; background: #f8fafc; }
ul, ol { margin: 6px 0; padding-left: 22px; }
li { margin: 3px 0; }
.icon-title { display: block; margin: 0 auto 6px; width: 92px !important; }
.tagline { text-align: center; color: #57606a; font-size: 9.6pt; margin-bottom: 14px; }
"""

INLINE_CODE = re.compile(r"`([^`]+)`")
IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


def inline(text: str) -> str:
    codes: list[str] = []

    def stash_code(m):
        codes.append(f"<code>{html_mod.escape(m.group(1))}</code>")
        return f"\x00{len(codes) - 1}\x00"

    text = INLINE_CODE.sub(stash_code, text)
    text = html_mod.escape(text, quote=False)

    def img_tag(m):
        alt = m.group(1)
        src = m.group(2)
        return f'<img src="{html_mod.escape(src)}" alt="{html_mod.escape(alt)}">'

    text = IMAGE.sub(img_tag, text)

    def link_tag(m):
        label, url = m.group(1), m.group(2)
        if url.startswith(("http://", "https://")):
            return f'<a href="{html_mod.escape(url)}">{label}</a>'
        return f'<a href="{html_mod.escape(url)}">{label}</a>'

    text = LINK.sub(link_tag, text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<em>\1</em>", text)
    for idx, code in enumerate(codes):
        text = text.replace(f"\x00{idx}\x00", code)
    return text


def split_row(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in line.split("|")]


def convert(md: str) -> str:
    lines = md.splitlines()
    out: list[str] = []
    para: list[str] = []
    i = 0

    def flush_para():
        nonlocal para
        if para:
            joined = ""
            for ln in para:
                if joined and re.search(r"[A-Za-z0-9]$", joined) and re.match(r"^[A-Za-z0-9]", ln):
                    joined += " "
                joined += ln.strip()
            out.append(f"<p>{inline(joined)}</p>")
            para = []

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        # fenced code block
        if stripped.startswith("```"):
            flush_para()
            code_lines = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            i += 1
            out.append("<pre><code>" + html_mod.escape("\n".join(code_lines)) + "</code></pre>")
            continue

        if not stripped:
            flush_para()
            i += 1
            continue

        # raw html blocks at column 0
        if line.startswith("<"):
            flush_para()
            block = [line]
            # keep div/img tags on their own lines
            i += 1
            out.append("\n".join(block))
            continue

        m = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if m:
            flush_para()
            level = min(4, len(m.group(1)))
            out.append(f"<h{level}>{inline(m.group(2).strip())}</h{level}>")
            i += 1
            continue

        if re.match(r"^-{3,}$", stripped):
            flush_para()
            out.append("<hr>")
            i += 1
            continue

        # table
        if "|" in line and i + 1 < len(lines) and re.match(
            r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$", lines[i + 1]
        ):
            flush_para()
            header = split_row(line)
            i += 2
            rows = []
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(split_row(lines[i]))
                i += 1
            html = ["<table><thead><tr>"]
            for cell in header:
                html.append(f"<th>{inline(cell)}</th>")
            html.append("</tr></thead><tbody>")
            for row in rows:
                if len(row) < len(header):
                    row = row + [""] * (len(header) - len(row))
                html.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in row[: len(header)]) + "</tr>")
            html.append("</tbody></table>")
            out.append("".join(html))
            continue

        # blockquote
        if stripped.startswith(">"):
            flush_para()
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:].strip())
                i += 1
            out.append("<blockquote>" + inline(" ".join(quote)) + "</blockquote>")
            continue

        # unordered list
        if re.match(r"^\s{0,3}[-*]\s+", line):
            flush_para()
            items = []
            while i < len(lines) and re.match(r"^\s{0,3}[-*]\s+", lines[i]):
                item = re.sub(r"^\s{0,3}[-*]\s+", "", lines[i], count=1)
                i += 1
                # continuation lines (indented or plain until blank/list marker)
                cont = []
                while i < len(lines) and lines[i].strip() and not re.match(r"^\s{0,3}[-*]\s+", lines[i]) \
                        and not lines[i].startswith("#") and "|" not in lines[i]:
                    cont.append(lines[i].strip())
                    i += 1
                if cont:
                    sep = "" if re.search(r"[\u4e00-\u9fff]", item) else " "
                    item = item + sep + sep.join(cont)
                items.append(f"<li>{inline(item)}</li>")
            out.append("<ul>" + "".join(items) + "</ul>")
            continue

        # ordered list
        if re.match(r"^\s{0,3}\d+\.\s+", line):
            flush_para()
            items = []
            while i < len(lines) and re.match(r"^\s{0,3}\d+\.\s+", lines[i]):
                item = re.sub(r"^\s{0,3}\d+\.\s+", "", lines[i], count=1)
                i += 1
                cont = []
                while i < len(lines) and lines[i].strip() and not re.match(r"^\s{0,3}\d+\.\s+", lines[i]) \
                        and not lines[i].startswith("#") and "|" not in lines[i] and not lines[i].lstrip().startswith("- "):
                    cont.append(lines[i].strip())
                    i += 1
                if cont:
                    sep = "" if re.search(r"[\u4e00-\u9fff]", item) else " "
                    item = item + sep + sep.join(cont)
                items.append(f"<li>{inline(item)}</li>")
            out.append("<ol>" + "".join(items) + "</ol>")
            continue

        para.append(line)
        i += 1

    flush_para()
    return "\n".join(out)


def embed_images(doc_html: str) -> str:
    def repl(m):
        attr, src = m.group(1), m.group(2)
        if src.startswith(("data:", "http://", "https://")):
            return m.group(0)
        path = (ROOT / src).resolve()
        if not path.is_file():
            return m.group(0)
        mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        return f'{attr}="data:{mime};base64,{data}"'

    return re.sub(r'(src|href)="([^"]+)"', repl, doc_html)


def build_html() -> str:
    body = convert(README.read_text(encoding="utf-8"))
    body = embed_images(body)
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>PDFModify README</title>
<style>{CSS}</style></head><body>{body}</body></html>"""


def find_browser() -> str:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    raise RuntimeError("找不到 Edge 或 Chrome，无法把 README 打印成 PDF")


def main() -> int:
    html_text = build_html()
    tmpdir = tempfile.mkdtemp(prefix="pdfmodify_readme_")
    html_path = Path(tmpdir) / "readme.html"
    html_path.write_text(html_text, encoding="utf-8")
    profile = Path(tmpdir) / "profile"
    OUT_PDF.parent.mkdir(parents=True, exist_ok=True)
    if OUT_PDF.exists():
        OUT_PDF.unlink()
    cmd = [
        find_browser(),
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--no-default-browser-check",
        f"--user-data-dir={profile}",
        "--no-pdf-header-footer",
        "--virtual-time-budget=5000",
        f"--print-to-pdf={OUT_PDF}",
        html_path.as_uri(),
    ]
    subprocess.run(cmd, check=True, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if not OUT_PDF.is_file() or OUT_PDF.stat().st_size < 10000:
        print("生成失败：", OUT_PDF)
        return 1
    print(f"已生成 {OUT_PDF}  ({OUT_PDF.stat().st_size / 1048576:.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())