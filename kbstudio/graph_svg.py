"""The code graph's communities and the links between them, drawn as an SVG that renders inside the page.
Built from the graph tool's own architecture output, so no model is involved."""
import json, math, random, shutil
from pathlib import Path
from . import graph

PALETTE = ["#7fb3d5", "#d97757", "#a3c9a8", "#e6c07b", "#c39bd3", "#f1948a", "#85c1e9", "#f8c471",
           "#82e0aa", "#bb8fce", "#f5b041", "#73c6b6", "#e59866", "#aed6f1", "#d7bde2"]
W, H = 900, 620

def overview(ws: Path, repo: Path) -> dict:
    """Communities and the links between them. Cached in the chat folder; rebuilt when the graph is rebuilt."""
    cache = graph.graph_dir(ws) / "overview.json"
    db = graph.graph_dir(ws) / "graph.db"
    if cache.exists() and db.exists() and cache.stat().st_mtime >= db.stat().st_mtime:
        return json.loads(cache.read_text())
    arch = graph._json(ws, repo, "architecture")
    data = {"communities": [{"name": c["name"], "size": c.get("size", 1), "cohesion": c.get("cohesion", 0)}
                            for c in arch.get("communities", [])],
            "links": [{"a": e["source_community"], "b": e["target_community"], "n": e.get("edge_count", 1)}
                      for e in arch.get("cross_community_edges", [])]}
    cache.write_text(json.dumps(data))
    return data

def _layout(names, links, radius):
    """Force-directed positions (linked communities pull together, all push apart), then pushed apart
    so no two circles overlap. Deterministic, and scaled to fill the picture evenly."""
    rnd = random.Random(7)
    n = len(names)
    pos = {c: [math.cos(2 * math.pi * i / n) * 0.5 + rnd.uniform(-.01, .01),
               math.sin(2 * math.pi * i / n) * 0.5 + rnd.uniform(-.01, .01)] for i, c in enumerate(names)}
    k = 1.0 / math.sqrt(n)
    temp = 0.12
    for _ in range(400):
        disp = {c: [0.0, 0.0] for c in names}
        for a in names:
            for b in names:
                if a < b:
                    dx, dy = pos[a][0] - pos[b][0], pos[a][1] - pos[b][1]
                    d = max(math.hypot(dx, dy), 1e-4)
                    f = k * k / d
                    disp[a][0] += dx / d * f; disp[a][1] += dy / d * f
                    disp[b][0] -= dx / d * f; disp[b][1] -= dy / d * f
        for l in links:
            dx, dy = pos[l["a"]][0] - pos[l["b"]][0], pos[l["a"]][1] - pos[l["b"]][1]
            d = max(math.hypot(dx, dy), 1e-4)
            f = d * d / k
            disp[l["a"]][0] -= dx / d * f; disp[l["a"]][1] -= dy / d * f
            disp[l["b"]][0] += dx / d * f; disp[l["b"]][1] += dy / d * f
        for c in names:
            dx, dy = disp[c]
            d = max(math.hypot(dx, dy), 1e-4)
            step = min(d, temp)
            pos[c][0] += dx / d * step; pos[c][1] += dy / d * step
        temp = max(temp * 0.99, 0.002)
    # uniform scale into the picture, keeping proportions
    xs = [p[0] for p in pos.values()]; ys = [p[1] for p in pos.values()]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    span = max(max(xs) - min(xs), max(ys) - min(ys), 1e-6)
    scale = min((W - 2 * 110) / span, (H - 2 * 110) / span)
    out = {c: [W / 2 + (pos[c][0] - cx) * scale, H / 2 + (pos[c][1] - cy) * scale + 20] for c in names}
    # push apart overlapping circles (labels need room too)
    for _ in range(200):
        moved = False
        for a in names:
            for b in names:
                if a < b:
                    dx, dy = out[a][0] - out[b][0], out[a][1] - out[b][1]
                    d = max(math.hypot(dx, dy), 1e-4)
                    need = radius[a] + radius[b] + 26
                    if d < need:
                        push = (need - d) / 2
                        out[a][0] += dx / d * push; out[a][1] += dy / d * push
                        out[b][0] -= dx / d * push; out[b][1] -= dy / d * push
                        moved = True
        if not moved:
            break
    for c in names:
        out[c][0] = min(max(out[c][0], radius[c] + 12), W - radius[c] - 12)
        out[c][1] = min(max(out[c][1], radius[c] + 40), H - radius[c] - 40)
    return {c: tuple(v) for c, v in out.items()}

def svg(data: dict) -> str:
    comms = data["communities"]
    if not comms:
        return ""
    names = [c["name"] for c in comms]
    links = [l for l in data["links"] if l["a"] in names and l["b"] in names]
    biggest = max(c["size"] for c in comms)
    radius = {c["name"]: 14 + 26 * math.sqrt(c["size"] / biggest) for c in comms}
    xy = _layout(names, links, radius)
    color = {n: PALETTE[i % len(PALETTE)] for i, n in enumerate(names)}
    maxn = max([l["n"] for l in links] or [1])
    out = [f'<svg viewBox="0 0 {W} {H}" width="100%" role="img" aria-label="Code graph: communities and how they connect" '
           'style="background:#15171c;border-radius:14px;font-family:-apple-system,Helvetica,Arial,sans-serif">']
    for l in links:
        (x1, y1), (x2, y2) = xy[l["a"]], xy[l["b"]]
        w = 1.2 + 6 * l["n"] / maxn
        out.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="#8a93a6" '
                   f'stroke-opacity="0.55" stroke-width="{w:.1f}"><title>{l["a"]} ↔ {l["b"]}: {l["n"]} links</title></line>')
    for c in comms:
        x, y = xy[c["name"]]
        r = radius[c["name"]]
        out.append(f'<g><circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" fill="{color[c["name"]]}" fill-opacity="0.85" '
                   f'stroke="#15171c" stroke-width="2"><title>{c["name"]}: {c["size"]} nodes, cohesion {c["cohesion"]}</title></circle>'
                   f'<text x="{x:.1f}" y="{y + r + 15:.1f}" text-anchor="middle" fill="#e8e8e8" font-size="13" stroke="#15171c" stroke-width="4" paint-order="stroke">{c["name"]}</text>'
                   f'<text x="{x:.1f}" y="{y + 4:.1f}" text-anchor="middle" fill="#15171c" font-size="11" font-weight="600">{c["size"]}</text></g>')
    out.append(f'<text x="24" y="34" fill="#e8e8e8" font-size="15" font-weight="600">Code graph: {len(comms)} communities</text>')
    out.append(f'<text x="24" y="54" fill="#9a9a9a" font-size="12">Circle size = number of code items. Line thickness = links between communities.</text>')
    out.append("</svg>")
    return "".join(out)
