"""Short titles for chats, written by Claude once a chat has its first exchange, like claude.ai does.
One small Haiku call per chat. A title the user typed is never replaced."""
import os, shutil, subprocess, threading
from pathlib import Path
from . import store

MODEL = "claude-haiku-5-5"
_pending, _lock = set(), threading.Lock()

def _claude() -> str:
    return os.environ.get("KB_CLAUDE_BIN") or shutil.which("claude") or str(Path.home() / ".local/bin/claude")

def needs_title(ws: Path) -> bool:
    """True when the chat has an exchange but no title yet."""
    if store.read_json(ws / "meta.json", {}).get("title"):
        return False
    return bool(store.read_json(store.chat_path(ws, "_chat"), {}).get("messages"))

def make(ws: Path) -> str | None:
    """Ask Claude for a title and save it. Runs in a background thread; never raises."""
    if os.environ.get("KB_FAKE_AGENT"):      # tests use a stand-in for Claude; do not call the real one
        return None
    try:
        if not needs_title(ws):
            return None
        msgs = store.read_json(store.chat_path(ws, "_chat"), {}).get("messages", [])
        first_user = next((m["text"] for m in msgs if m["role"] == "user"), "")
        if not first_user:
            return None
        prompt = ("Below is the first question someone asked in a chat, inside <question> tags. "
                  "Do not answer it. Write a title for the chat: 3 to 6 words that name its topic, sentence case, "
                  "no quotes, no full stop. Reply with the title only.\n\n"
                  f"<question>\n{first_user[:500]}\n</question>")
        r = subprocess.run([_claude(), "-p", prompt, "--model", MODEL, "--output-format", "text", "--max-turns", "1",
                            "--disallowedTools", "Read,Glob,Grep,Edit,Write,Bash"],
                           capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        lines = [l.strip().strip('"').strip("'").rstrip(".") for l in r.stdout.splitlines()
                 if l.strip() and not l.lower().startswith("warning")]
        if r.returncode or not lines:
            return None
        title = lines[0][:60]
        if len(title.split()) > 8 or "**" in title:     # not a short title: keep the chat unnamed for now
            return None
        meta = store.read_json(ws / "meta.json", {})
        if not meta.get("title"):
            # write without touching "updated", so naming a chat does not move it to the top
            store.write_json(ws / "meta.json", {**meta, "title": title, "title_auto": True})
        return title
    except Exception:
        return None
    finally:
        with _lock:
            _pending.discard(ws.name)

def start(ws: Path):
    """Name a chat in the background, once at a time."""
    with _lock:
        if ws.name in _pending or not needs_title(ws):
            return
        _pending.add(ws.name)
    threading.Thread(target=make, args=(ws,), daemon=True).start()
