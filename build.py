"""Builds the site from posts/*.md into ./site-root files (index.html, posts/*.html, feed.xml).

    pip install markdown pygments pyyaml
    python build.py          # writes the HTML next to the sources
    python build.py --check  # exits 1 if the committed HTML is out of date (used in CI)
"""

from __future__ import annotations

import datetime as dt
import html
import re
import sys
from pathlib import Path

import markdown
import yaml
from pygments.formatters import HtmlFormatter

ROOT = Path(__file__).resolve().parent
SITE = "https://aitanibadova-commits.github.io"
AUTHOR = "Maga"
TITLE = "Maga · reverse engineering notes"
DESCRIPTION = "Notes on reverse engineering, malware analysis and the tools I build for them."

PROJECTS = [
    ("x64dis", "x86-64 disassembler and CFG builder, 99.995% agreement with objdump"),
    ("x64emu", "emulator for untrusted Linux and Windows code"),
    ("cfgdiff", "binary diffing for stripped executables"),
    ("filescope", "static analysis of suspicious files and documents"),
    ("triage-lab", "one report from all of the above, as a CLI and a web service"),
    ("detection-rules", "YARA and Sigma rules with tests"),
]

CSS = """
:root{--bg:#0d1117;--panel:#161b22;--line:#30363d;--text:#e6edf3;--muted:#8b949e;--accent:#58a6ff;--accent2:#bc8cff}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--text);font:17px/1.7 system-ui,-apple-system,"Segoe UI",sans-serif}
main,header,footer{max-width:760px;margin:0 auto;padding:0 22px}
header{padding-top:34px;padding-bottom:6px;display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:8px}
header a.brand{font-weight:700;color:var(--text);font-size:18px}header nav a{margin-left:18px;color:var(--muted);font-size:15px}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
h1{font-size:34px;line-height:1.2;margin:30px 0 8px}h2{font-size:23px;margin:38px 0 10px}h3{font-size:19px}
.meta{color:var(--muted);font-size:14px;margin-bottom:26px}.tag{display:inline-block;border:1px solid var(--line);border-radius:999px;padding:0 9px;margin:0 4px 4px 0;font-size:12.5px;color:var(--muted)}
code{font:14.5px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;background:var(--panel);border:1px solid var(--line);border-radius:5px;padding:1px 5px}
pre{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:14px 16px;overflow-x:auto}
pre code{background:none;border:0;padding:0;font-size:13.5px}
table{border-collapse:collapse;width:100%;font-size:15px;margin:14px 0;display:block;overflow-x:auto}
th,td{border-bottom:1px solid var(--line);padding:7px 10px;text-align:left;vertical-align:top}th{color:var(--muted);font-weight:600}
blockquote{border-left:3px solid var(--accent2);margin:0;padding:2px 16px;color:var(--muted)}
.post-list{list-style:none;padding:0}.post-list li{padding:18px 0;border-bottom:1px solid var(--line)}
.post-list a.title{font-size:21px;font-weight:650;color:var(--text)}.post-list p{margin:6px 0 0;color:var(--muted)}
.intro{color:var(--muted);font-size:18px}.projects{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px;margin:14px 0}
.projects a{display:block;background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:10px 13px;color:var(--text)}
.projects a span{display:block;color:var(--muted);font-size:13.5px;line-height:1.4}
footer{color:var(--muted);font-size:14px;padding-top:30px;padding-bottom:40px;border-top:1px solid var(--line);margin-top:50px}
"""


def page(title: str, body: str, description: str = DESCRIPTION, path: str = "/") -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<meta name="description" content="{html.escape(description)}">
<meta property="og:title" content="{html.escape(title)}">
<meta property="og:description" content="{html.escape(description)}">
<meta property="og:url" content="{SITE}{path}">
<link rel="canonical" href="{SITE}{path}">
<link rel="alternate" type="application/atom+xml" title="{html.escape(TITLE)}" href="/feed.xml">
<link rel="stylesheet" href="/style.css">
<link rel="stylesheet" href="/pygments.css">
</head>
<body>
<header><a class="brand" href="/">Maga</a>
<nav><a href="/">Writing</a><a href="https://github.com/aitanibadova-commits">GitHub</a><a href="https://t.me/cyber0_0M">Telegram</a><a href="/feed.xml">Feed</a></nav></header>
<main>
{body}
</main>
<footer>Written by Maga. Code from the posts lives in the linked repositories, under the MIT license.
Questions or work: <a href="https://t.me/cyber0_0M">Telegram @cyber0_0M</a> · <a href="mailto:aitanibadova@gmail.com">aitanibadova@gmail.com</a></footer>
</body>
</html>
"""


def load_posts() -> list[dict]:
    posts = []
    for f in sorted((ROOT / "posts").glob("*.md")):
        text = f.read_text()
        m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
        if not m:
            raise SystemExit(f"{f.name}: missing front matter")
        meta = yaml.safe_load(m.group(1))
        md = markdown.Markdown(extensions=["fenced_code", "tables", "codehilite", "toc"],
                               extension_configs={"codehilite": {"guess_lang": False, "css_class": "highlight"}})
        body = md.convert(m.group(2))
        slug = f.stem[11:]   # drop the YYYY-MM-DD- prefix
        date = meta["date"] if isinstance(meta["date"], dt.date) else dt.date.fromisoformat(str(meta["date"]))
        posts.append({**meta, "date": date, "slug": slug, "html": body, "path": f"/posts/{slug}.html",
                      "words": len(re.findall(r"\w+", m.group(2)))})
    return sorted(posts, key=lambda p: p["date"], reverse=True)


def render() -> dict[str, str]:
    posts = load_posts()
    out: dict[str, str] = {}
    for p in posts:
        tags = "".join(f'<span class="tag">{html.escape(t)}</span>' for t in p.get("tags", []))
        minutes = max(1, round(p["words"] / 220))
        body = (f'<article><h1>{html.escape(p["title"])}</h1>'
                f'<div class="meta">{p["date"]:%d %B %Y} · {minutes} min read<br>{tags}</div>{p["html"]}</article>')
        out[f"posts/{p['slug']}.html"] = page(f"{p['title']} · Maga", body, p["summary"], p["path"])

    items = "".join(
        f'<li><a class="title" href="{p["path"]}">{html.escape(p["title"])}</a>'
        f'<div class="meta" style="margin:4px 0 0">{p["date"]:%d %B %Y}</div><p>{html.escape(p["summary"])}</p></li>'
        for p in posts)
    projects = "".join(f'<a href="https://github.com/aitanibadova-commits/{n}">{n}<span>{html.escape(d)}</span></a>' for n, d in PROJECTS)
    index = (f'<h1>Reverse engineering notes</h1><p class="intro">I build tools for reverse engineering and malware '
             f'analysis in C++ and Python, and write here about how they work and what they taught me.</p>'
             f'<div class="projects">{projects}</div><h2>Writing</h2><ul class="post-list">{items}</ul>')
    out["index.html"] = page(TITLE, index)
    out["404.html"] = page("Not found · Maga", '<h1>Not found</h1><p>That page does not exist. <a href="/">Back to the posts.</a></p>')

    updated = max(p["date"] for p in posts)
    entries = "".join(f"""
  <entry>
    <title>{html.escape(p['title'])}</title>
    <link href="{SITE}{p['path']}"/>
    <id>{SITE}{p['path']}</id>
    <updated>{p['date']:%Y-%m-%d}T00:00:00Z</updated>
    <summary>{html.escape(p['summary'])}</summary>
  </entry>""" for p in posts)
    out["feed.xml"] = f"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>{html.escape(TITLE)}</title>
  <link href="{SITE}/"/>
  <link rel="self" href="{SITE}/feed.xml"/>
  <id>{SITE}/</id>
  <updated>{updated:%Y-%m-%d}T00:00:00Z</updated>
  <author><name>{AUTHOR}</name></author>{entries}
</feed>
"""
    out["style.css"] = CSS.strip() + "\n"
    out["pygments.css"] = HtmlFormatter(style="github-dark").get_style_defs(".highlight") + "\n.highlight{background:var(--panel)!important}\n"
    out[".nojekyll"] = ""
    return out


def main() -> int:
    check = "--check" in sys.argv
    stale = []
    for rel, content in render().items():
        target = ROOT / rel
        if check:
            if not target.exists() or target.read_text() != content:
                stale.append(rel)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    if stale:
        print("out of date, run python build.py:", ", ".join(stale))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
