"""Stage 0: deterministic repo map. No LLM, so it is cheap and repeatable."""
import ast, os, re
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", "venv", ".venv", "__pycache__", "dist", "build",
             "target", "vendor", ".idea", ".next", "coverage"}
CODE = {".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".rs", ".rb", ".cs",
        ".cpp", ".cc", ".c", ".h", ".hpp", ".kt", ".swift", ".scala", ".php", ".sql", ".sh"}
OTHER = {".md", ".yaml", ".yml", ".toml", ".json", ".xml", ".gradle", ".proto"}
SECRET = re.compile(r"(^\.env)|(\.(pem|key|p12|pfx)$)|secret|credential", re.I)
SYMBOL = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:public\s+|private\s+|protected\s+)?(?:static\s+)?(?:async\s+)?"
    r"(?:class|interface|struct|enum|trait|function|func|fn|def)\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)", re.M)

def _symbols(path: Path, text: str):
    if path.suffix == ".py":
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            return [], []
        syms = [f"{n.name}:{n.lineno}" for n in tree.body
                if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))]
        imports = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                imports.update(a.name for a in n.names)
            elif isinstance(n, ast.ImportFrom):
                imports.add("." * n.level + (n.module or ""))
        return syms, sorted(imports)
    return [f"{m[1]}:{text.count(chr(10), 0, m.start(1)) + 1}" for m in SYMBOL.finditer(text)], []

def build(repo: Path, out: Path, max_chars: int = 60_000) -> dict:
    entries, total = [], 0
    for root, dirs, files in os.walk(repo):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            p = Path(root) / name
            if p.is_symlink() or SECRET.search(name) or p.suffix.lower() not in CODE | OTHER:
                continue
            if p.stat().st_size > 1_000_000:
                continue
            text = p.read_text(errors="ignore")
            lines = text.count("\n") + 1
            syms, imports = _symbols(p, text) if p.suffix in CODE else ([], [])
            total += lines if p.suffix in CODE else 0
            entries.append((p.relative_to(repo).as_posix(), lines, syms, imports))
    rows = [f"# Repo map: {repo.name}", f"files: {len(entries)}, code lines: {total}", ""]
    for rel, lines, syms, imports in entries:
        rows.append(f"## {rel} ({lines} lines)")
        if syms:
            rows.append("symbols: " + ", ".join(syms[:40]))
        if imports:
            rows.append("imports: " + ", ".join(imports[:30]))
    text = "\n".join(rows)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n[TRUNCATED: use Glob and Grep for the rest]"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    return {"files": len(entries), "lines": total}
