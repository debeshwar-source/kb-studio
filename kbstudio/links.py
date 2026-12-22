"""Links between the two KBs of one project: a machine recipe to the human page that covers the same files,
and the review mark kept beside the machine KB. Matching is by file path, so it needs no model."""
import json, re
from pathlib import Path
from . import store

PATH = re.compile(r"[A-Za-z0-9_./-]+\.(?:py|yaml|yml|sql|toml|txt)")

def _same_file(a: str, b: str) -> bool:
    a, b = a.strip("./"), b.strip("./")
    return a == b or a.endswith("/" + b) or b.endswith("/" + a)

def files_in(text: str) -> set:
    return {m for m in PATH.findall(text) if "/" in m or "." in m}

def human_page_for(recipe_text: str, repo) -> dict | None:
    """The human page of the same project whose source files overlap most with this recipe. None if no overlap."""
    if not repo:
        return None
    wanted = files_in(recipe_text)
    best, best_score = None, 0
    for c in store.chats():
        if not c.get("repo") or Path(c["repo"]).resolve() != Path(repo).resolve():
            continue
        for pid, (meta, _) in store.pages(c["ws"]).items():
            sources = [str(s) for s in (meta.get("sources") or [])]
            score = sum(1 for w in wanted if any(_same_file(w, s) for s in sources))
            if score > best_score:
                best, best_score = {"chat": c["id"], "page": pid, "title": str(meta.get("title", pid)), "score": score}, score
    return best

def review_file(ws: Path) -> Path:
    return ws / "kb/agent/review.json"

def reviews(ws: Path) -> dict:
    return store.read_json(review_file(ws), {})

def mark_reviewed(ws: Path, name: str, reviewer: str):
    data = reviews(ws)
    data[name] = {"reviewer": reviewer, "date": store.now()}
    store.write_json(review_file(ws), data)

def clear_review(ws: Path, name: str):
    data = reviews(ws)
    data.pop(name, None)
    store.write_json(review_file(ws), data)
