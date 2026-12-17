"""Mechanical checks of the standard. They catch bad references, not bad reasoning."""
import re
from pathlib import Path
import yaml
from .store import ID, parse

MAX_WORDS = 4000
SECTIONS = ["Summary", "Diagram", "How it works", "Key flows",
            "Gotchas and open questions", "Machine facts"]
CITE = re.compile(r"\[src:\s*([^\]:]+?)(?::(\d+)(?:-(\d+))?)?\s*\]")

def check(page: Path, repo: Path, page_id: str) -> list:
    if not page.is_file():
        return [f"page {page.name} was not written"]
    text = page.read_text(errors="ignore")
    meta, body = parse(text)
    errors = []
    if not meta:
        return ["front matter is missing or is not valid YAML"]
    if meta.get("id") != page_id:
        errors.append(f"front matter id must be {page_id}")
    words = len(text.split())
    if words > MAX_WORDS:
        errors.append(f"{words} words; the limit is {MAX_WORDS}")
    found = [h.strip() for h in re.findall(r"^## (.+)$", body, re.M)]
    errors += [f"missing section '## {s}'" for s in SECTIONS if s not in found]
    if "```mermaid" not in body:
        errors.append("no mermaid diagram")
    facts = re.search(r"^## Machine facts\s*```yaml\n(.*?)```", body, re.M | re.S)
    try:
        if not facts or not isinstance(yaml.safe_load(facts[1]), dict):
            errors.append("Machine facts must be one yaml mapping")
    except yaml.YAMLError:
        errors.append("Machine facts yaml does not parse")
    cites = CITE.findall(body)
    if not cites:
        errors.append("no [src: path:lines] citations")
    refs = [(p, a, b) for p, a, b in cites] + [(str(p), "", "") for p in meta.get("sources") or []]
    for rel, start, end in refs:
        f = (repo / rel).resolve()
        if not f.is_relative_to(repo) or not f.is_file():
            errors.append(f"cited file does not exist: {rel}")
        elif start:
            n = len(f.read_text(errors="ignore").splitlines())
            first, last = int(start), int(end or start)
            if not 1 <= first <= last <= n:
                errors.append(f"bad line range {rel}:{start}-{end or start} (file has {n} lines)")
    kids = meta.get("expandable") or []
    if len(kids) < 2:
        errors.append("expandable must list 2 to 8 child topics; every page needs deeper topics "
                      "(at the lowest level use individual functions, branches, data shapes or failure modes)")
    for c in kids:
        if not isinstance(c, dict) or not ID.match(str(c.get("id", ""))) or not c.get("title"):
            errors.append(f"bad expandable entry: {c}")
        elif c["id"] == page_id:
            errors.append("a page cannot expand into itself")
    return sorted(set(errors))
