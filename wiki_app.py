#!/usr/bin/env python3
"""
Hermes LLM Wiki Server
Serves markdown wiki files as a browsable, searchable web interface.
"""

import os
import re
from html import escape
from flask import Flask, abort, send_from_directory, jsonify, request

import markdown as md_lib

WIKI_PATH = os.environ.get("WIKI_PATH", os.path.expanduser("~/wiki"))
WIKI_TITLE = os.environ.get("WIKI_TITLE", "Home Lab Wiki")

app = Flask(__name__)

# ─── Markdown Extensions ───────────────────────────────────────
MD_EXTENSIONS = [
    "extra",       # tables, footnotes, fenced_code, etc.
    "codehilite",  # syntax highlighting
    "toc",         # table of contents
    "sane_lists",
    "smarty",      # smart quotes
    "wikilinks",   # [[wikilinks]]
]

MD_EXTENSION_CONFIGS = {
    "codehilite": {"css_class": "codehilite", "linenums": False},
    "toc": {"permalink": "¶"},
    "wikilinks": {"base_url": "/page/", "end_url": "", "html_class": "wiki-link"},
}


# ─── Helpers ────────────────────────────────────────────────────

def get_all_pages():
    root_metadata = {"SCHEMA.md", "index.md", "log.md", "README.md"}
    pages = []
    for root, dirs, files in os.walk(WIKI_PATH):
        rel = os.path.relpath(root, WIKI_PATH)
        if rel.startswith("raw") or rel.startswith("_archive") or rel.startswith("."):
            continue
        for f in sorted(files):
            # Only root-level control files are metadata. Nested README pages,
            # such as coding/README.md, are real navigable content.
            if f.endswith(".md") and not (rel == "." and f in root_metadata):
                pages.append(os.path.relpath(os.path.join(root, f), WIKI_PATH))
    return pages


def get_wiki_page(slug):
    for root, dirs, files in os.walk(WIKI_PATH):
        rel = os.path.relpath(root, WIKI_PATH)
        if rel.startswith("raw") or rel.startswith("_archive") or rel.startswith("."):
            continue
        for f in files:
            if not f.endswith(".md"):
                continue
            full = os.path.join(root, f)
            rp = os.path.relpath(full, WIKI_PATH)
            name_no_ext = f[:-3]
            slug_clean = slug.replace(".md", "")
            if name_no_ext == slug_clean or rp == slug_clean or rp == slug_clean + ".md":
                return full, rp
    return None


def convert_markdown(text, page_path=None):
    text = re.sub(r'!\[\[([^\]]+)\]\]', lambda m: _image_tag(m.group(1), page_path), text)
    html = md_lib.markdown(text, extensions=MD_EXTENSIONS,
                           extension_configs=MD_EXTENSION_CONFIGS, output_format="html5")
    # Mark missing wiki-links
    def mark_missing(m):
        from urllib.parse import unquote
        target = unquote(m.group(1).split("/page/")[-1] if "/page/" in m.group(1) else m.group(1))
        if not get_wiki_page(target):
            return f'<a href="{m.group(1)}" class="wiki-link missing"'
        return m.group(0)
    html = re.sub(r'<a href="([^"]+)" class="wiki-link"', mark_missing, html)
    return html


def _image_tag(name, page_path=None):
    dirs = [os.path.join(WIKI_PATH, "raw", "assets")]
    if page_path:
        dirs.append(os.path.dirname(page_path))
    for d in dirs:
        full = os.path.join(d, name)
        if os.path.exists(full):
            return f'<img src="/raw/{name}" class="wiki-image" alt="{escape(name)}" />'
    return f'<span class="broken-image" title="Not found: {name}">📷 {escape(name)}</span>'


def extract_frontmatter(text):
    lines = text.split("\n")
    if lines and lines[0].strip() == "---":
        end = 1
        while end < len(lines) and lines[end].strip() != "---":
            end += 1
        if end < len(lines):
            meta = {}
            for line in lines[1:end]:
                if ":" in line:
                    key, _, val = line.partition(":")
                    key = key.strip()
                    val = val.strip().strip("'\"")
                    if val.startswith("[") and val.endswith("]"):
                        val = [v.strip().strip("'\"") for v in val[1:-1].split(",")]
                    meta[key] = val
            return meta, "\n".join(lines[end + 1:])
    return {}, text


def get_index_data():
    index_path = os.path.join(WIKI_PATH, "index.md")
    if not os.path.exists(index_path):
        return {"sections": [], "total_pages": 0}
    with open(index_path, encoding="utf-8") as f:
        content = f.read()
    sections = []
    cur_section = None
    cur_items = []
    for line in content.split("\n"):
        if line.startswith("## "):
            if cur_section is not None:
                sections.append({"name": cur_section, "items": cur_items})
            cur_section = line[3:].strip()
            cur_items = []
        elif line.strip().startswith("- [["):
            m = re.match(r'- \[\[([^\]]+)\]\]\s*[—–-]?\s*(.*)', line)
            if m:
                cur_items.append({"name": m.group(1), "description": m.group(2).strip()})
            else:
                m2 = re.match(r'- \[\[([^\]]+)\]\]', line)
                if m2:
                    cur_items.append({"name": m2.group(1), "description": ""})
    if cur_section is not None:
        sections.append({"name": cur_section, "items": cur_items})
    m = re.search(r'Total pages:\s*(\d+)', content)
    total = int(m.group(1)) if m else len(get_all_pages())
    return {"sections": sections, "total_pages": total}


def search_wiki(query):
    results = []
    q = query.lower()
    for root, dirs, files in os.walk(WIKI_PATH):
        rel = os.path.relpath(root, WIKI_PATH)
        if rel.startswith("raw") or rel.startswith("_archive") or rel.startswith("."):
            continue
        for f in sorted(files):
            if not f.endswith(".md") or f in ("SCHEMA.md", "log.md"):
                continue
            full = os.path.join(root, f)
            rp = os.path.relpath(full, WIKI_PATH)
            with open(full, encoding="utf-8") as fp:
                text = fp.read()
            meta, body = extract_frontmatter(text)
            title = meta.get("title", f[:-3])
            score = 0
            if q in title.lower():
                score += 10
            tags = meta.get("tags", [])
            if isinstance(tags, str):
                tags = [tags]
            for tag in tags:
                if q in tag.lower():
                    score += 5
            idx = body.lower().find(q)
            context = ""
            if idx >= 0:
                score += 3
                start = max(0, idx - 60)
                end = min(len(body), idx + len(q) + 60)
                context = ("…" if start > 0 else "") + body[start:end] + ("…" if end < len(body) else "")
            if score > 0:
                results.append({
                    "slug": rp.replace(".md", ""),
                    "title": title,
                    "tags": tags if isinstance(tags, list) else [tags],
                    "score": score,
                    "context": context,
                })
    results.sort(key=lambda x: -x["score"])
    return results


# ─── Styling ────────────────────────────────────────────────────

CSS = """\
:root {
    --bg: #0d1117; --bg-card: #161b22; --bg-hover: #1c2333;
    --border: #30363d; --text: #e6edf3; --text-muted: #8b949e;
    --accent: #58a6ff; --accent2: #3fb950; --accent3: #d29922; --danger: #f85149;
    --nav-width: 280px;
}
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans',Helvetica,Arial,sans-serif;background:var(--bg);color:var(--text);line-height:1.6;display:flex;min-height:100vh}
.sidebar{width:var(--nav-width);background:var(--bg-card);border-right:1px solid var(--border);position:fixed;top:0;left:0;height:100vh;overflow-y:auto;z-index:100;display:flex;flex-direction:column}
.sidebar-header{padding:16px;border-bottom:1px solid var(--border)}
.sidebar-header h1{font-size:16px;font-weight:600;color:var(--text)}
.sidebar-header h1 a{color:inherit;text-decoration:none}
.sidebar-header .subtitle{font-size:12px;color:var(--text-muted);margin-top:2px}
.sidebar-search{padding:12px;border-bottom:1px solid var(--border)}
.sidebar-search input{width:100%;padding:8px 12px;background:var(--bg);border:1px solid var(--border);border-radius:6px;color:var(--text);font-size:13px;outline:none}
.sidebar-search input:focus{border-color:var(--accent);box-shadow:0 0 0 2px rgba(88,166,255,0.3)}
.sidebar-nav{flex:1;overflow-y:auto;padding:8px 0}
.nav-section{margin-bottom:4px}
.nav-section-title{padding:6px 16px;font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.5px;color:var(--text-muted)}
.nav-item{display:flex;align-items:center;padding:5px 16px 5px 24px;color:var(--text-muted);text-decoration:none;font-size:14px;transition:all .15s;border-left:2px solid transparent}
.nav-item:hover{background:var(--bg-hover);color:var(--text)}
.nav-item.active{color:var(--accent);background:rgba(88,166,255,0.1);border-left-color:var(--accent)}
.nav-item-desc{font-size:12px;color:var(--text-muted);margin-left:8px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.main{margin-left:var(--nav-width);flex:1;padding:32px 48px;max-width:960px}
.main-header{margin-bottom:24px;padding-bottom:16px;border-bottom:1px solid var(--border)}
.main-header h1{font-size:28px;font-weight:600}
.main-header .meta{font-size:13px;color:var(--text-muted);margin-top:8px}
.main-header .meta span{margin-right:16px}
.main-header .meta .tag{display:inline-block;padding:2px 8px;border-radius:12px;font-size:11px;background:rgba(88,166,255,0.15);color:var(--accent);margin-right:4px}
.main-content{padding-bottom:40px}
.main-content h1{font-size:24px;margin:24px 0 12px;border-bottom:1px solid var(--border);padding-bottom:8px}
.main-content h2{font-size:20px;margin:20px 0 10px}
.main-content h3{font-size:17px;margin:16px 0 8px}
.main-content p{margin:8px 0}
.main-content a{color:var(--accent);text-decoration:none}
.main-content a:hover{text-decoration:underline}
.main-content a.wiki-link{color:var(--accent2)}
.main-content a.wiki-link:hover{text-decoration:underline}
.main-content a.wiki-link.missing{color:var(--danger);font-style:italic}
.main-content code{background:rgba(240,246,252,0.1);padding:2px 6px;border-radius:4px;font-size:13px;font-family:'SFMono-Regular',Consolas,'Liberation Mono',Menlo,monospace}
.main-content pre{background:var(--bg-card);border:1px solid var(--border);border-radius:6px;padding:16px;overflow-x:auto;margin:12px 0}
.main-content pre code{background:none;padding:0;font-size:13px;line-height:1.45}
.main-content blockquote{border-left:3px solid var(--accent);padding-left:12px;margin:12px 0;color:var(--text-muted)}
.main-content table{border-collapse:collapse;width:100%;margin:12px 0;font-size:14px}
.main-content th,.main-content td{border:1px solid var(--border);padding:8px 12px;text-align:left}
.main-content th{background:var(--bg-card);font-weight:600}
.main-content tr:nth-child(even){background:rgba(255,255,255,0.02)}
.main-content ul,.main-content ol{padding-left:24px;margin:8px 0}
.main-content li{margin:4px 0}
.main-content hr{border:none;border-top:1px solid var(--border);margin:24px 0}
.main-content img.wiki-image{max-width:100%;border-radius:6px;margin:12px 0}
.main-content .codehilite{background:var(--bg-card);border-radius:6px}
.main-content .toc{background:var(--bg-card);border:1px solid var(--border);border-radius:6px;padding:12px 20px;margin:12px 0}
.search-result{padding:12px 16px;border:1px solid var(--border);border-radius:6px;margin:8px 0;transition:background .15s}
.search-result:hover{background:var(--bg-hover)}
.search-result h3{font-size:16px;margin:0 0 4px}
.search-result h3 a{color:var(--accent);text-decoration:none}
.search-result h3 a:hover{text-decoration:underline}
.search-result .context{font-size:13px;color:var(--text-muted);margin:4px 0}
.search-result .tags{margin-top:4px}
.search-result .tag{display:inline-block;padding:1px 6px;border-radius:10px;font-size:11px;background:rgba(88,166,255,0.12);color:var(--accent);margin-right:4px}
.home-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:12px;margin:16px 0}
.home-card{background:var(--bg-card);border:1px solid var(--border);border-radius:8px;padding:16px;transition:border-color .15s,background .15s}
.home-card:hover{border-color:var(--accent);background:var(--bg-hover)}
.home-card h3{font-size:15px;margin:0 0 4px}
.home-card h3 a{color:var(--accent);text-decoration:none}
.home-card h3 a:hover{text-decoration:underline}
.home-card p{font-size:13px;color:var(--text-muted);margin:0}
.empty-state{text-align:center;padding:48px;color:var(--text-muted)}
.empty-state h2{font-size:20px;margin-bottom:8px}
@media(max-width:768px){.sidebar{width:100%;position:relative;height:auto}.main{margin-left:0;padding:16px}}
"""


def _get_pygments_css():
    try:
        from pygments.formatters import HtmlFormatter
        return f"<style>{HtmlFormatter(style='dracula').get_style_defs('.codehilite')}</style>"
    except ImportError:
        return ""


def render_html(title, content, current_page="", query=""):
    """Build the full HTML page with sidebar layout."""
    idx = get_index_data()
    nav = ""
    for sec in idx.get("sections", []):
        items = ""
        for item in sec.get("items", []):
            active = " active" if current_page == item["name"] else ""
            desc = f'<span class="nav-item-desc">— {escape(item["description"])}</span>' if item.get("description") else ""
            items += f'<a href="/page/{escape(item["name"])}" class="nav-item{active}">{escape(item["name"])}{desc}</a>\n'
        nav += f'<div class="nav-section"><div class="nav-section-title">{escape(sec["name"])}</div>\n{items}</div>'

    mermaid_js = """<script src="https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.min.js"></script>
<script>
document.addEventListener('DOMContentLoaded', function() {
    const MERMAID_KW = ['flowchart', 'graph ', 'sequenceDiagram', 'classDiagram',
        'stateDiagram', 'erDiagram', 'gantt', 'pie ', 'journey', 'gitgraph',
        'mindmap', 'timeline', 'block', 'packet', 'kanban', 'xychart-beta'];
    const blocks = Array.from(document.querySelectorAll('pre code')).filter(function(code) {
        if (!code.textContent) return false;
        var first = code.textContent.trim().split('\\n')[0];
        return MERMAID_KW.some(function(kw) { return first.startsWith(kw); });
    });
    if (blocks.length === 0) return;

    mermaid.initialize({
        startOnLoad: false,
        theme: 'dark',
        themeVariables: {
            background: '#161b22',
            primaryColor: '#1c2333',
            primaryTextColor: '#e6edf3',
            primaryBorderColor: '#30363d',
            lineColor: '#58a6ff',
            secondaryColor: '#0d1117',
            tertiaryColor: '#161b22',
            fontSize: '14px',
        }
    });

    blocks.forEach(function(code, i) {
        var pre = code.parentElement;
        var wrapper = document.createElement('div');
        wrapper.className = 'mermaid-wrapper';
        wrapper.id = 'mermaid-' + i;
        var mermaidDiv = document.createElement('div');
        mermaidDiv.className = 'mermaid';
        mermaidDiv.textContent = code.textContent;
        wrapper.appendChild(mermaidDiv);
        pre.parentNode.replaceChild(wrapper, pre);
    });

    try {
        mermaid.run({ querySelector: '.mermaid' });
    } catch(e) {
        console.error('Mermaid render error:', e);
    }
});
</script>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)} — {escape(WIKI_TITLE)}</title>
<style>{CSS}</style>
<style>
.mermaid-wrapper {{
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 16px;
    margin: 12px 0;
    overflow-x: auto;
    text-align: center;
}}
pre code.language-mermaid {{
    display: none;
}}
</style>
{_get_pygments_css()}
{mermaid_js}
</head>
<body>
<nav class="sidebar">
<div class="sidebar-header">
<h1><a href="/">📚 {escape(WIKI_TITLE)}</a></h1>
<div class="subtitle">{idx.get("total_pages",0)} pages</div>
</div>
<div class="sidebar-search">
<form action="/search" method="get">
<input type="text" name="q" placeholder="Search wiki…" value="{escape(query)}">
</form>
</div>
<div class="sidebar-nav">{nav}</div>
</nav>
<main class="main"><div class="main-content">
{content}
</div></main>
</body>
</html>"""


# ─── Routes ─────────────────────────────────────────────────────

@app.route("/")
def home():
    idx = get_index_data()
    content = f"""<div class="main-header">
<h1>📚 {escape(WIKI_TITLE)}</h1>
<div class="meta"><span>{idx.get("total_pages",0)} pages</span> <span><a href="/index">View Index</a></span></div>
</div>"""
    for sec in idx.get("sections", []):
        content += f"<h2>{escape(sec['name'])}</h2><div class=\"home-grid\">"
        for item in sec.get("items", []):
            desc = f"<p>{escape(item['description'])}</p>" if item.get("description") else ""
            content += f'<div class="home-card"><h3><a href="/page/{escape(item["name"])}">{escape(item["name"])}</a></h3>{desc}</div>'
        content += "</div>"
    if not idx.get("sections"):
        content = '<div class="empty-state"><h2>Your wiki is empty</h2><p>Start adding pages to see them here.</p></div>'
    return render_html("Home", content)


@app.route("/page/<path:slug>")
def view_page(slug):
    slug = slug.replace(".md", "")
    result = get_wiki_page(slug)
    if not result:
        abort(404)
    path, _ = result
    with open(path, encoding="utf-8") as f:
        text = f.read()
    meta, body = extract_frontmatter(text)
    title = meta.get("title", slug.replace("-", " ").title())
    html = convert_markdown(body, page_path=path)

    meta_html = ""
    if meta.get("created") or meta.get("updated") or meta.get("tags") or meta.get("confidence"):
        meta_html = '<div class="meta">'
        if meta.get("created"):
            meta_html += f"<span>Created: {escape(meta['created'])}</span>"
        if meta.get("updated"):
            meta_html += f"<span>Updated: {escape(meta['updated'])}</span>"
        if meta.get("confidence"):
            meta_html += f"<span>Confidence: {escape(meta['confidence'])}</span>"
        tags = meta.get("tags", [])
        if isinstance(tags, str):
            tags = [tags]
        if tags:
            meta_html += "<span>" + "".join(f'<span class="tag">{escape(t)}</span>' for t in tags) + "</span>"
        meta_html += "</div>"

    content = f'<div class="main-header"><h1>{escape(title)}</h1>{meta_html}</div>' + html
    return render_html(title, content, current_page=slug)


@app.route("/search")
def search():
    query = request.args.get("q", "").strip()
    results = search_wiki(query) if query else []
    content = f"""<div class="main-header">
<h1>🔍 Search Results</h1>
<div class="meta"><span>Query: "{escape(query)}"</span> <span>{len(results)} result{"s" if len(results)!=1 else ""}</span></div>
</div>"""
    if results:
        for r in results:
            ctx = f'<div class="context">{escape(r["context"])}</div>' if r.get("context") else ""
            tags = "".join(f'<span class="tag">{escape(t)}</span>' for t in r.get("tags", []))
            content += f'<div class="search-result"><h3><a href="/page/{escape(r["slug"])}">{escape(r["title"])}</a></h3>{ctx}<div class="tags">{tags}</div></div>'
    else:
        content += '<div class="empty-state"><h2>No results found</h2><p>Try different keywords or <a href="/">browse the wiki</a>.</p></div>'
    return render_html(f"Search: {query}", content, query=query)


@app.route("/index")
def view_index():
    idx = get_index_data()
    content = f"""<div class="main-header">
<h1>📋 Wiki Index</h1>
<div class="meta"><span>{idx.get("total_pages",0)} pages</span></div>
</div>"""
    for sec in idx.get("sections", []):
        content += f"<h2>{escape(sec['name'])}</h2><table><thead><tr><th>Page</th><th>Description</th></tr></thead><tbody>"
        for item in sec.get("items", []):
            content += f'<tr><td><a href="/page/{escape(item["name"])}">{escape(item["name"])}</a></td><td>{escape(item["description"])}</td></tr>'
        content += "</tbody></table>"
    if not idx.get("sections"):
        content = '<div class="empty-state"><h2>No pages yet</h2></div>'
    return render_html("Wiki Index", content)


@app.route("/raw/<path:filename>")
def raw_file(filename):
    return send_from_directory(os.path.join(WIKI_PATH, "raw", "assets"), filename)


@app.route("/api/pages")
def api_pages():
    pages = []
    for root, dirs, files in os.walk(WIKI_PATH):
        rel = os.path.relpath(root, WIKI_PATH)
        if rel.startswith("raw") or rel.startswith("_archive") or rel.startswith("."):
            continue
        for f in sorted(files):
            if not f.endswith(".md") or f in ("SCHEMA.md", "index.md", "log.md"):
                continue
            with open(os.path.join(root, f), encoding="utf-8") as fp:
                meta, _ = extract_frontmatter(fp.read())
            pages.append({
                "slug": os.path.relpath(os.path.join(root, f), WIKI_PATH).replace(".md", ""),
                "title": meta.get("title", f[:-3]),
                "tags": meta.get("tags", []),
                "type": meta.get("type", "page"),
            })
    return jsonify(pages)


@app.errorhandler(404)
def not_found(e):
    return render_html("Not Found", '<div class="empty-state"><h2>404 — Page Not Found</h2><p><a href="/">Go home</a></p></div>'), 404


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="LLM Wiki Server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    print(f"📚 Wiki server: http://{args.host}:{args.port}  |  {WIKI_PATH} ({len(get_all_pages())} pages)")
    app.run(host=args.host, port=args.port, debug=args.debug)