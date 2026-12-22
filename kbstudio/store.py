"""KB files and review state. The app owns status; the model only writes pages."""
import hashlib, io, json, os, re, shutil, signal, subprocess, zipfile
from datetime import datetime, timezone
from pathlib import Path
import yaml

APP = Path(__file__).resolve().parent.parent
WORKSPACES = APP / "workspaces"
ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,120}$")
FRONT = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.S)

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def read_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default

def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    tmp.replace(path)

def _init(ws: Path) -> Path:
    for d in ("index", "kb/pages", "kb/reviews", "kb/chats", "history"):
        (ws / d).mkdir(parents=True, exist_ok=True)
    shutil.copytree(APP / ".claude" / "skills", ws / ".claude" / "skills", dirs_exist_ok=True)
    (ws / "kb" / "facts.md").touch()
    return ws

def new_chat() -> Path:
    """A chat is a workspace: its own repo, KB, conversation and run history."""
    ws = _init(WORKSPACES / datetime.now().strftime("chat-%Y%m%d-%H%M%S-%f"))
    write_json(ws / "meta.json", {"repo": None, "title": None, "created": now(), "updated": now()})
    return ws

def set_repo(ws: Path, repo: Path):
    write_json(ws / "meta.json", {**read_json(ws / "meta.json", {}), "repo": str(repo.resolve())})
    _init(ws)

def touch(ws: Path, **changes):
    write_json(ws / "meta.json", {**read_json(ws / "meta.json", {}), **changes, "updated": now()})

def chat_title(ws: Path, meta: dict) -> str:
    if meta.get("title"):
        return meta["title"]
    first = next((m["text"] for m in read_json(chat_path(ws, "_chat"), {}).get("messages", [])
                  if m["role"] == "user"), "")
    if first:
        return first[:40]
    project = Path(meta["repo"]).name if meta.get("repo") else ""
    kind = "Machine KB" if meta.get("mode") == "machine" else "Human KB"
    return f"{kind} · {project}" if project else "New chat"

def chats() -> list:
    """All chats, newest first (includes workspaces created by earlier versions)."""
    out = []
    for d in WORKSPACES.glob("*/meta.json"):
        ws, meta = d.parent, read_json(d, {})
        out.append({"id": ws.name, "ws": ws, "repo": meta.get("repo"), "title": chat_title(ws, meta),
                    "updated": meta.get("updated") or datetime.fromtimestamp(d.stat().st_mtime, timezone.utc).isoformat()})
    return sorted(out, key=lambda c: c["updated"], reverse=True)

def delete_chat(ws: Path) -> bool:
    """Removes a chat and everything saved in it. Refuses folders outside workspaces/."""
    ws = ws.resolve()
    if ws.parent != WORKSPACES.resolve() or not (ws / "meta.json").exists():
        return False
    try:
        os.kill(int((ws / "chatd.pid").read_text()), signal.SIGTERM)    # stop this chat's worker
    except (OSError, ValueError):
        pass
    shutil.rmtree(ws, ignore_errors=True)
    return True

def post(ws: Path, role: str, text: str, **extra):
    path = chat_path(ws, "_chat")
    chat = read_json(path, {"session": None, "messages": []})
    chat["messages"].append({"role": role, "text": text, "at": now(), **extra})
    write_json(path, chat)

def zip_chat(ws: Path) -> bytes:
    """Portable archive of a chat: pages, conversation, reviews and run history."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(ws.rglob("*")):
            rel = f.relative_to(ws)
            if f.is_file() and rel.parts[0] not in (".claude", "index") and not f.name.endswith(".tmp"):
                z.write(f, rel.as_posix())
    return buf.getvalue()

_HTML = """<!doctype html><meta charset="utf-8"><title>__TITLE__</title>
<style>body{font:16px/1.6 system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;color:#1a1a1a}
pre{background:#f5f5f5;padding:.8rem;overflow:auto}code{font-size:90%}section{margin-bottom:3rem;border-bottom:1px solid #ddd}
table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:.3rem .6rem}.mermaid{background:#fff}</style>
<body><main id="out"></main>
<script type="module">
import {marked} from "https://cdn.jsdelivr.net/npm/marked@12/lib/marked.esm.js";
import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
const pages = __PAGES__;
const out = document.getElementById("out");
for (const p of pages) {
  const s = document.createElement("section");
  s.innerHTML = marked.parse(p.body);
  s.querySelectorAll("pre code.language-mermaid").forEach(c => {
    const d = document.createElement("div"); d.className = "mermaid"; d.textContent = c.textContent; c.parentElement.replaceWith(d);
  });
  out.appendChild(s);
}
mermaid.initialize({startOnLoad: false, securityLevel: "strict"});
await mermaid.run();
</script>"""

def export_html(ws: Path, page_ids, title="Knowledge base") -> str:
    """Human view as one self-contained HTML file (diagrams render in the browser)."""
    all_pages = pages(ws)
    rows = []
    for pid in page_ids:
        if pid in all_pages:
            meta, body = all_pages[pid]
            body = re.split(r"^## Machine facts", body, flags=re.M)[0]
            rows.append({"id": pid, "body": f"# {meta.get('title', pid)}\n\n{body.strip()}"})
    data = json.dumps(rows).replace("</", "<\\/")
    return _HTML.replace("__TITLE__", title.replace("<", "")).replace("__PAGES__", data)

def commit_of(repo: Path) -> str:
    try:
        r = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
                           capture_output=True, text=True, timeout=10)
        return r.stdout.strip() or "n/a"
    except (OSError, subprocess.TimeoutExpired):
        return "n/a"

def parse(text: str):
    m = FRONT.match(text.replace("\r\n", "\n"))
    if not m:
        return {}, text
    try:
        meta = yaml.safe_load(m[1])
    except yaml.YAMLError:
        return {}, m[2]
    return (meta if isinstance(meta, dict) else {}), m[2]

def pages(ws: Path) -> dict:
    out = {}
    for p in sorted((ws / "kb/pages").glob("*.md")):
        if ID.match(p.stem):
            meta, body = parse(p.read_text(errors="ignore"))
            out[p.stem] = (meta, body)
    return out

def children(meta: dict) -> list:
    items = meta.get("expandable")
    return [c for c in items if isinstance(c, dict) and ID.match(str(c.get("id", "")))] \
        if isinstance(items, list) else []

def state(ws):
    return read_json(ws / "state.json", {})

def set_state(ws, page_id, **changes):
    s = state(ws)
    s.setdefault(page_id, {}).update(changes, updated=now())
    write_json(ws / "state.json", s)

def file_hashes(repo: Path, rels) -> dict:
    out = {}
    for rel in rels or []:
        p = (repo / str(rel)).resolve()
        if p.is_relative_to(repo) and p.is_file():
            out[str(rel)] = hashlib.sha1(p.read_bytes()).hexdigest()
    return out

def stale_files(repo: Path, page_state: dict) -> list:
    old = page_state.get("hashes", {})
    new = file_hashes(repo, old)
    return [f for f, h in old.items() if new.get(f) != h]

def export(ws: Path, approved_only=True) -> str:
    """One JSON line per page, for other LLMs and tools."""
    s, rows = state(ws), []
    for pid, (meta, body) in pages(ws).items():
        status = s.get(pid, {}).get("status", "draft")
        if approved_only and status != "approved":
            continue
        rows.append(json.dumps({"id": pid, "title": meta.get("title"), "parent": meta.get("parent"),
                                "status": status, "sources": meta.get("sources"),
                                "commit": s.get(pid, {}).get("commit"), "content": body}, default=str))
    return "\n".join(rows)

def chat_path(ws: Path, page_id: str) -> Path:
    return ws / "kb/chats" / f"{page_id}.json"

def archive(ws: Path, job: dict, status: dict) -> Path:
    """Keeps a permanent record of one run: log, status, resulting page and review files."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    pid = job.get("page_id", "unknown")
    d = ws / "history" / f"{stamp}-{job.get('kind', 'job')}-{pid}"
    d.mkdir(parents=True, exist_ok=True)
    write_json(d / "run.json", {**job, **{k: status.get(k) for k in ("status", "step", "error", "started", "note")},
                                "finished": now()})
    for src, name in ((ws / "job.log", "log.txt"), (ws / "kb/pages" / f"{pid}.md", "page.md"),
                      (ws / "kb/reviews" / f"{pid}.open.json", "comments.json"),
                      (ws / "kb/reviews" / f"{pid}.done.json", "comments.json"),
                      (ws / "kb/reviews" / f"{pid}.reply.json", "replies.json")):
        if src.exists() and job.get("kind") != "chat" or (src.name == "job.log" and src.exists()):
            shutil.copy2(src, d / name)
    if job.get("kind") == "chat" and chat_path(ws, pid).exists():
        shutil.copy2(chat_path(ws, pid), d / "chat.json")
    return d

def history(ws: Path) -> list:
    return sorted((p for p in (ws / "history").glob("*") if (p / "run.json").exists()), reverse=True)
