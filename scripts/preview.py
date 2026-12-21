#!/usr/bin/env python3
"""article/qiita.md を Qiita 風の HTML にして tmp/preview/index.html へ書き出す。標準ライブラリだけで動く。
第 1 引数に原稿のパスを渡すと、その原稿を tmp/preview/<原稿のファイル名の拡張子なし>.html へ書き出す。"""
import html
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SRC = ROOT / "article" / "qiita.md"
SRC = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEFAULT_SRC
# 既定の原稿は従来どおり index.html。別の原稿は上書きを避けるため原稿名にする。
OUT = ROOT / "tmp" / "preview" / ("index.html" if SRC == DEFAULT_SRC else f"{SRC.stem}.html")
REMOTE = "https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/"
LOCAL = "../../article/figures/"

IMG_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)\)")
LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
CODE_RE = re.compile(r"`([^`]+)`")
HTML_TAG_RE = re.compile(r"</?[A-Za-z][^>]*>")
HTML_IMG_RE = re.compile(r"<img\s[^>]*>")
HTML_ATTR_RE = re.compile(r'\b(src|width|alt)="([^"]*)"')
BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")


def html_img(tag: str) -> str:
    """原稿の <img …> から src・width・alt だけを残した img 要素にする（src は REMOTE を LOCAL に読み替える）。"""
    attrs = {k: v for k, v in HTML_ATTR_RE.findall(tag)}
    if "src" not in attrs:
        return html.escape(tag)
    parts = [f'src="{html.escape(attrs["src"].replace(REMOTE, LOCAL), quote=True)}"']
    for k in ("width", "alt"):
        if k in attrs:
            parts.append(f'{k}="{html.escape(attrs[k], quote=True)}"')
    return "<img " + " ".join(parts) + ">"


def inline(text: str) -> str:
    """行内記法を HTML にする。先にコード・画像・リンクを退避して escape の二重掛けを防ぐ。"""
    slots: list[str] = []

    def keep(s: str) -> str:
        slots.append(s)
        return f"\x00{len(slots) - 1}\x00"

    text = CODE_RE.sub(lambda m: keep(f"<code>{html.escape(m[1])}</code>"), text)
    text = HTML_IMG_RE.sub(lambda m: keep(html_img(m[0])), text)
    text = IMG_RE.sub(
        lambda m: keep(
            f'<a href="{html.escape(m[2], quote=True)}" target="_blank" rel="noopener">'
            f'<img src="{html.escape(m[2], quote=True)}" alt="{html.escape(m[1], quote=True)}"></a>'
        ),
        text,
    )
    text = LINK_RE.sub(
        lambda m: keep(f'<a href="{html.escape(m[2], quote=True)}">{html.escape(m[1])}</a>'),
        text,
    )
    text = BOLD_RE.sub(lambda m: keep(f"<strong>{html.escape(m[1])}</strong>"), text)
    text = html.escape(text)
    return re.sub(r"\x00(\d+)\x00", lambda m: slots[int(m[1])], text)


def split_row(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def render(md: str) -> tuple[str, str]:
    """(題名, 本文 HTML) を返す。"""
    lines = md.splitlines()
    title = ""
    out: list[str] = []
    para: list[str] = []
    i = 0

    def flush() -> None:
        if para:
            out.append("<p>" + "<br>".join(inline(p) for p in para) + "</p>")
            para.clear()

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            flush()
            lang = stripped[3:].strip()
            buf: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            cls = f' class="language-{html.escape(lang, quote=True)}"' if lang else ""
            out.append(f"<pre><code{cls}>{html.escape(chr(10).join(buf))}</code></pre>")
        elif not stripped:
            flush()
        elif (m := re.match(r"(#{1,3})\s+(.*)", stripped)):
            flush()
            level, text = len(m[1]), m[2]
            if level == 1 and not title:
                title = text
                out.append(f'<h1 class="title">{inline(text)}</h1>')
            else:
                out.append(f"<h{level}>{inline(text)}</h{level}>")
        elif stripped.startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            flush()
            head = split_row(stripped)
            i += 2
            rows: list[list[str]] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(split_row(lines[i]))
                i += 1
            i -= 1
            th = "".join(f"<th>{inline(c)}</th>" for c in head)
            body = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in rows)
            out.append(f"<table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>")
        elif re.match(r"^([-*]|\d+\.)\s+", stripped):
            flush()
            ordered = stripped[0].isdigit()
            tag = "ol" if ordered else "ul"
            items: list[str] = []
            while i < len(lines) and re.match(r"^\s*([-*]|\d+\.)\s+", lines[i]):
                items.append(re.sub(r"^\s*([-*]|\d+\.)\s+", "", lines[i]))
                i += 1
            i -= 1
            out.append(f"<{tag}>" + "".join(f"<li>{inline(t)}</li>" for t in items) + f"</{tag}>")
        else:
            para.append(stripped)
        i += 1
    flush()
    return title, "\n".join(out)


def count_chars(md: str) -> int:
    """見出し行・画像行・リンク URL・空白・HTML タグ・表の区切り行・表の縦棒を除いた字数。"""
    n = 0
    for line in md.splitlines():
        s = line.strip()
        if re.match(r"#{1,6}\s", s) or re.fullmatch(r"!\[[^\]]*\]\([^)]*\)", s):
            continue
        if re.fullmatch(r"\|[\s:|-]+\|", s):
            continue
        s = IMG_RE.sub("", s)
        s = LINK_RE.sub(lambda m: m[1], s)
        s = HTML_TAG_RE.sub("", s)
        if s.startswith("|"):
            s = s.replace("|", "")
        n += len(re.sub(r"\s+", "", s))
    return n


CSS = """
body{margin:0;background:#fff;color:#333;font-family:-apple-system,"Hiragino Sans",sans-serif;font-size:16px;line-height:1.8}
main{max-width:688px;margin:0 auto;padding:24px 16px 80px}
.meta{color:#888;font-size:12px;margin-bottom:24px}
h1{font-size:28px;font-weight:700;line-height:1.4;margin:0 0 32px}
h2{font-size:24px;line-height:1.5;margin:48px 0 16px;padding-bottom:8px;border-bottom:1px solid #ddd}
h3{font-size:20px;line-height:1.5;margin:32px 0 12px}
p{margin:0 0 16px}
img{max-width:100%;height:auto}
a{color:#3b7bbf}
code{background:#f1f3f5;border-radius:3px;padding:2px 4px;font-size:.9em}
pre{background:#f6f8fa;padding:16px;overflow-x:auto;border-radius:6px;line-height:1.5}
pre code{background:none;padding:0}
table{border-collapse:collapse;margin:0 0 16px}
th,td{border:1px solid #ddd;padding:6px 12px}
th{background:#f6f8fa}
"""


def main() -> int:
    md = SRC.read_text(encoding="utf-8").replace(REMOTE, LOCAL)
    title, body = render(md)
    figures = len(IMG_RE.findall(md))
    chars = count_chars(md)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    page = (
        '<!DOCTYPE html>\n<html lang="ja"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{html.escape(title or 'preview')}</title><style>{CSS}</style></head><body><main>"
        f'<div class="meta">本文 {chars} 字 / 図 {figures} 枚 / 書き出し {now}</div>\n{body}\n</main></body></html>\n'
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(page, encoding="utf-8")
    for rel in sorted(set(re.findall(r"\.\./\.\./article/figures/[^)\s\"]+", md))):
        if not (OUT.parent / rel).resolve().exists():
            print(f"図がまだ無い: {rel.rsplit('/', 1)[-1]}", file=sys.stderr)
    print(f"{OUT.relative_to(ROOT)}: {chars} 字 / 図 {figures} 枚")
    return 0


if __name__ == "__main__":
    sys.exit(main())
