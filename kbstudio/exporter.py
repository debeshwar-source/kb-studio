"""Builds downloadable PDF and Word files from a KB page. Needs Chrome (diagrams) and internet (Mermaid CDN)."""
import html, os, re, shutil, subprocess, tempfile
from pathlib import Path
from . import store

CHROME_NAMES = ("google-chrome", "chromium", "chromium-browser", "chrome", "microsoft-edge")
CHROME_APP = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

def chrome():
    for c in (os.environ.get("KB_CHROME"), CHROME_APP, *map(shutil.which, CHROME_NAMES)):
        if c and Path(c).exists():
            return c
    return None

def _run(args, timeout=120):
    subprocess.run([chrome(), "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
                    "--virtual-time-budget=20000", *args], stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=timeout, check=False)

def make_pdf(page_html: str, out: Path) -> bool:
    if not chrome():
        return False
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "page.html"
        src.write_text(page_html)
        out.unlink(missing_ok=True)
        _run(["--no-pdf-header-footer", f"--print-to-pdf={out}", src.as_uri()])
    return out.exists()

def diagram_png(code: str, out: Path):
    """Renders one Mermaid diagram to a PNG sized to the diagram. Returns its width in CSS px, or 0."""
    if not chrome():
        return 0
    page = ('<body style="margin:0;background:#fff"><div class="mermaid" style="display:inline-block;padding:12px">'
            f'{html.escape(code)}</div><script type="module">import m from '
            '"https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";'
            'm.initialize({startOnLoad:true,securityLevel:"strict"});</script></body>')
    with tempfile.TemporaryDirectory() as d:
        src, shot = Path(d) / "d.html", Path(d) / "d.png"
        src.write_text(page)
        flags = [chrome(), "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
                 "--virtual-time-budget=20000"]
        dom = subprocess.run(flags + ["--dump-dom", src.as_uri()], capture_output=True, text=True,
                             timeout=120).stdout
        m = re.search(r'viewBox="[-\d.]+ [-\d.]+ ([\d.]+) ([\d.]+)"', dom)
        if not m:
            return 0
        w, h = int(float(m[1])) + 24, int(float(m[2])) + 24
        _run([f"--window-size={max(w, 100)},{max(h, 100)}", "--force-device-scale-factor=2",
              f"--screenshot={shot}", src.as_uri()])
        if not shot.exists():
            return 0
        shutil.copy(shot, out)
    return w

def make_docx(title: str, body: str, out: Path) -> bool:
    from docx import Document
    from docx.shared import Inches, Pt
    from markdown_it import MarkdownIt
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    doc.add_heading(title, 0)
    md = MarkdownIt("commonmark").enable("table")
    tokens = md.parse(body)

    def runs(par, inline, bold=False, italic=False):
        for t in inline.children or []:
            if t.type == "strong_open": bold = True
            elif t.type == "strong_close": bold = False
            elif t.type == "em_open": italic = True
            elif t.type == "em_close": italic = False
            elif t.type in ("text", "code_inline"):
                r = par.add_run(t.content)
                r.bold, r.italic = bold, italic
                if t.type == "code_inline":
                    r.font.name = "Consolas"
            elif t.type in ("softbreak", "hardbreak"):
                par.add_run("\n")

    i, list_style, rows, row = 0, [], None, None
    while i < len(tokens):
        t = tokens[i]
        if t.type == "heading_open":
            runs(doc.add_heading("", min(int(t.tag[1]), 4) if t.tag != "h1" else 1), tokens[i + 1])
        elif t.type == "paragraph_open" and not (i and tokens[i - 1].type == "list_item_open"):
            runs(doc.add_paragraph(), tokens[i + 1])
        elif t.type in ("bullet_list_open", "ordered_list_open"):
            list_style.append("List Bullet" if t.type == "bullet_list_open" else "List Number")
        elif t.type in ("bullet_list_close", "ordered_list_close"):
            list_style.pop()
        elif t.type == "paragraph_open":      # paragraph inside a list item
            runs(doc.add_paragraph(style=list_style[-1] if list_style else None), tokens[i + 1])
        elif t.type == "fence":
            lang = (t.info or "").strip()
            png = Path(tempfile.mkdtemp()) / "d.png"
            width = diagram_png(t.content, png) if lang == "mermaid" else 0
            if width:
                doc.add_picture(str(png), width=Inches(min(width / 96, 6.2)))
            else:
                p = doc.add_paragraph()
                r = p.add_run(t.content.rstrip())
                r.font.name, r.font.size = "Consolas", Pt(9)
        elif t.type == "table_open":
            rows = []
        elif t.type == "tr_open":
            row = []
        elif t.type == "inline" and row is not None and tokens[i - 1].type in ("th_open", "td_open"):
            row.append(t.content)
        elif t.type == "tr_close":
            rows.append(row); row = None
        elif t.type == "table_close" and rows:
            table = doc.add_table(rows=len(rows), cols=max(map(len, rows)), style="Table Grid")
            for r, cells in enumerate(rows):
                for c, text in enumerate(cells):
                    table.cell(r, c).text = text
            rows = None
        i += 1
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out)
    return out.exists()

def build(ws: Path, page_id: str, log=None) -> dict:
    """Writes workspaces/<chat>/exports/<page>.pdf and .docx. Failures are reported, never fatal."""
    meta, body = store.pages(ws)[page_id]
    title = str(meta.get("title", page_id))
    body = re.split(r"^## Machine facts", body, flags=re.M)[0].strip()
    d = ws / "exports"
    d.mkdir(exist_ok=True)
    done = {}
    for kind, fn in (("pdf", lambda: make_pdf(store.export_html(ws, [page_id], title), d / f"{page_id}.pdf")),
                     ("docx", lambda: make_docx(title, body, d / f"{page_id}.docx"))):
        try:
            done[kind] = bool(fn())
        except Exception as exc:  # noqa: BLE001
            done[kind] = False
            if log:
                log(f"Could not build {kind}: {exc}")
    return done
