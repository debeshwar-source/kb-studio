#!/usr/bin/env python3
"""Stand-in for the claude CLI so the app can be tested without a model."""
import json, re, sys
from pathlib import Path
prompt = sys.argv[sys.argv.index("-p") + 1]
repo = Path(sys.argv[sys.argv.index("--add-dir") + 1])
if "\nMessage: " in prompt:                       # chat turn
    question = prompt.split("\nMessage: ", 1)[1]
    if "[edit]" in question:
        page = Path(f"kb/pages/{re.search(r'kb/pages/([a-z0-9-]+)[.]md', prompt)[1]}.md")
        page.write_text(page.read_text() + "\nEdited per review.\n")
    print(json.dumps({"answer": "Stub answer. [src: main.py:1]"}))
    sys.exit(0)
src = sorted(p for p in repo.rglob("*.py"))[0].relative_to(repo).as_posix()
pid = (re.search(r"^id: (\S+)", prompt, re.M) or re.search(r"page id: (\S+)", prompt))
pid = pid[1] if pid else (re.search(r"kb/pages/([a-z0-9-]+)\.md", prompt) or [0, "root"])[1]
parent = "root" if pid != "root" else "null"
kids = "".join(f"\n  - id: {pid}-{k}\n    title: Part {k}\n    why: demo\n    paths: [{src}]" for k in ("core", "flow"))
Path(f"kb/pages/{pid}.md").write_text(f"""---
id: {pid}
title: Demo page {pid}
parent: {parent}
level: {1 if pid == 'root' else 2}
sources: [{src}]
expandable:{kids}
---
## Summary
Stand-in text. [src: {src}:1]
## Diagram
```mermaid
flowchart LR
  A["Start"] --> B["End"]
```
## How it works
Text.
## Key flows
1. One
## Gotchas and open questions
None
## Machine facts
```yaml
components: []
```
""")
if "kb-revise" in prompt:
    Path(f"kb/reviews/{pid}.reply.json").write_text(json.dumps([{"comment": "c", "outcome": "fixed", "note": "n"}]))
print(json.dumps({"type": "result", "session_id": "s1", "is_error": False}))
