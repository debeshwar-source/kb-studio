"""Coding runs: one change request, done either by plain Claude Code or by the hybrid system.

Each run works in a throwaway copy of the project (a git worktree), never in the user's repo.
Tokens and cost are read the same way for both approaches, so the two can be compared."""
import json, os, shutil, subprocess, tempfile, time
from pathlib import Path
from . import store

MODEL_DEFAULT = "claude-sonnet-5-5"
APPROACHES = {"claude": "Claude Code", "hybrid": "Hybrid (index + batched edits)"}
HYBRID_PREFIX = ("Start with the files the index names. If they do not answer the question, search the code normally "
                 "(grep, glob, ls) as needed. Read what you need, then make ALL of your edits in a single response, with every "
                 "Edit or Write call together in one message. Do not run any shell command or check after the edits.\n\n")
REASONING_CAP = "2000"

def claude_bin() -> str:
    return os.environ.get("KB_CLAUDE_BIN") or str(Path.home() / ".local/bin/claude")

def _git(repo: Path, *args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd or repo, capture_output=True, text=True)

def _changed_files(diff: str) -> list:
    return sorted(set(__import__("re").findall(r"^diff --git a/(\S+)", diff, __import__("re").M)))

def run(ws: Path, repo: Path, approach: str, request: str, model: str) -> dict:
    """Runs one request with one approach. Returns one row of measurements (also saved in the chat)."""
    if approach == "hybrid" and not (ws / "kb/agent/AGENT.md").exists():
        raise RuntimeError("The hybrid approach needs a machine KB first. Create one in Machine KB mode.")
    base = Path(tempfile.mkdtemp(prefix="kbcode-"))
    dest = base / repo.name
    started = time.time()
    try:
        added = _git(repo, "worktree", "add", "--detach", str(dest), "HEAD")
        if added.returncode:
            raise RuntimeError("Could not make a working copy of the project: " + added.stderr[-200:])
        if approach == "hybrid":
            shutil.copytree(ws / "kb/agent", base / "kb" / "agent")
            (base / "CLAUDE.md").write_text((ws / "kb/agent/AGENT.md").read_text())
        prompt = (HYBRID_PREFIX if approach == "hybrid" else "") + request.strip() + \
                 "\n\nMake the change directly in the working tree. Do not commit, and do not run the server."
        env = dict(os.environ)
        if approach == "hybrid":
            env["MAX_THINKING_TOKENS"] = REASONING_CAP
        cmd = [claude_bin(), "-p", prompt, "--model", model, "--output-format", "stream-json", "--verbose",
               "--max-turns", "40", "--setting-sources", "project", "--strict-mcp-config",
               "--permission-mode", "acceptEdits", "--allowedTools", "Read,Glob,Grep,Edit,Write",
               "--disallowedTools", f"Edit(//{repo.as_posix()}/**)", f"Write(//{repo.as_posix()}/**)"]
        r = subprocess.run(cmd, cwd=base, capture_output=True, text=True, timeout=1800, stdin=subprocess.DEVNULL, env=env)
        result, error = None, None
        for line in r.stdout.splitlines():
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get("type") == "result":
                result = ev
        if result is None:
            raise RuntimeError("Claude Code did not finish: " + (r.stderr or r.stdout)[-300:])
        # the diff of the project copy, without the files we added for the run
        _git(dest, "add", "-A")
        diff = _git(dest, "diff", "--cached", "--", ".", ":(exclude)CLAUDE.md", ":(exclude)kb/agent").stdout
        u = result.get("usage") or {}
        row = {"approach": approach, "approach_name": APPROACHES[approach], "request": request.strip(),
               "model": model, "input": u.get("input_tokens", 0), "cache_write": u.get("cache_creation_input_tokens", 0),
               "cache_read": u.get("cache_read_input_tokens", 0), "output": u.get("output_tokens", 0),
               "turns": result.get("num_turns", 0), "cost": result.get("total_cost_usd", 0) or 0,
               "seconds": round(time.time() - started, 1), "files": _changed_files(diff),
               "diff_lines": len(diff.splitlines()), "error": bool(result.get("is_error")), "at": store.now()}
        row["total"] = row["input"] + row["cache_write"] + row["cache_read"] + row["output"]
        diffs = ws / "coding" / "diffs"
        diffs.mkdir(parents=True, exist_ok=True)
        (diffs / f"{len(read_runs(ws)) + 1:03d}-{approach}.diff").write_text(diff)
        record(ws, row)
        return row
    finally:
        _git(repo, "worktree", "remove", "--force", str(dest))
        _git(repo, "worktree", "prune")
        shutil.rmtree(base, ignore_errors=True)

def read_runs(ws: Path) -> list:
    path = ws / "coding" / "runs.jsonl"
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]

def record(ws: Path, row: dict):
    path = ws / "coding" / "runs.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(row) + "\n")

def table(rows: list) -> str:
    """Markdown table in the same column order as the experiment tables."""
    head = ("| Approach | Input | Output | Total | Turns | Cost | Files changed |\n"
            "| --- | ---: | ---: | ---: | ---: | ---: | --- |")
    lines = [head]
    for r in rows:
        lines.append(f"| {r['approach_name']} | {r['input'] + r['cache_write'] + r['cache_read']:,} | {r['output']:,} | "
                     f"{r['total']:,} | {r['turns']} | ${r['cost']:.4f} | {len(r['files'])} |")
    return "\n".join(lines)

def compare(ws: Path, row: dict) -> str | None:
    """If the same request was run with the other approach, a side-by-side summary with deltas."""
    other = [r for r in read_runs(ws) if r["request"] == row["request"] and r["approach"] != row["approach"]]
    if not other:
        return None
    o = other[-1]
    a, b = (row, o) if row["approach"] == "claude" else (o, row)   # always Claude Code first
    def pct(x, y):
        return f"{(y - x) / x * 100:+.1f}%" if x else "n/a"
    return "\n".join([
        "**Side by side (same request)**", "",
        "| | Claude Code | Hybrid | Delta (Hybrid vs Claude Code) |",
        "| --- | ---: | ---: | ---: |",
        f"| Total tokens | {a['total']:,} | {b['total']:,} | {pct(a['total'], b['total'])} |",
        f"| Output tokens | {a['output']:,} | {b['output']:,} | {pct(a['output'], b['output'])} |",
        f"| Turns | {a['turns']} | {b['turns']} | {b['turns'] - a['turns']:+d} |",
        f"| Cost | ${a['cost']:.4f} | ${b['cost']:.4f} | {pct(a['cost'], b['cost'])} |",
    ])
