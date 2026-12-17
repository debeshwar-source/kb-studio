"""End to end through the real UI code, with the model stubbed out."""
import os, shutil, sys, tempfile, time
from pathlib import Path
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))
os.environ["KB_SKIP_EXPORT"] = "1"      # PDF/Word need Chrome and internet; tested separately
os.environ["KB_FAKE_AGENT"] = str(APP / "tests/fake_claude.py")
from kbstudio import store, validate

repo = Path(tempfile.mkdtemp()) / "sample"
repo.mkdir()
(repo / "main.py").write_text("def main():\n    return 1\n")
before = {c["id"] for c in store.chats()}
created = []

def button(at, label):
    return next(b for b in at.button if b.label == label)

def wait(at, ws):
    for _ in range(100):
        s = store.read_json(ws / "status.json", {})
        if s.get("status") != "running":
            assert s["status"] == "done", s
            return at.run()
        time.sleep(0.2)
    raise AssertionError("timeout")

try:
    at = AppTest.from_file(str(APP / "app.py"), default_timeout=30).run()
    button(at, "＋  New chat").click().run()
    ws = store.WORKSPACES / at.session_state["chat"]
    created.append(ws)
    at.text_input[0].input(str(repo)).run()
    assert not at.exception, at.exception
    at.chat_input[0].set_value("What is this?").run()          # a plain question works before any KB
    wait(at, ws)
    button(at, "Create KB (10 pages)").click().run()
    wait(at, ws)
    assert not at.exception, at.exception
    assert store.state(ws)["root"]["errors"] == []
    # review comment given in chat is applied to the page and the page goes back to draft
    at.chat_input[0].set_value("Please explain main() [edit]").run()
    wait(at, ws)
    assert "Edited per review" in (ws / "kb/pages/root.md").read_text()
    assert store.state(ws)["root"]["status"] == "draft"
    texts = [m["text"] for m in store.read_json(store.chat_path(ws, "_chat"), {})["messages"]]
    assert any("I updated: Demo page root" in t for t in texts) and any("I've written **Demo page root**" in t for t in texts)
    assert any(m.get("files") == ["root"] for m in store.read_json(store.chat_path(ws, "_chat"), {})["messages"])
    assert any(b.label == "Create PDF and Word" for b in at.button)       # card exists; files not built (skipped)
    assert not any(b.label.endswith("(HTML)") for b in at.get("download_button"))
    assert len(at.tabs) == 0 and len(at.columns) > 0        # no side panel with tabs
    (ws / "exports").mkdir(exist_ok=True)
    (ws / "exports/root.pdf").write_bytes(b"%PDF-1.4 stub")
    (ws / "exports/root.docx").write_bytes(b"PK stub")
    at.run()
    keys = [b.key for b in at.get("download_button")]
    assert any(k.startswith("dl-") and k.endswith("-pdf") for k in keys) and any(k.endswith("-docx") for k in keys), keys
    # review comments typed inside the document card are applied and a new version is produced
    box = next(a for a in at.text_area if (a.placeholder or "").startswith("Your review comments"))
    box.input("Explain the retries [edit]")
    next(b for b in at.button if b.label == "Send review comments").click().run()
    assert any("add your name" in w.value for w in at.warning)                   # a name is required
    next(t for t in at.text_input if t.placeholder == "Your name").input("Asha")
    next(b for b in at.button if b.label == "Send review comments").click().run()
    wait(at, ws)
    assert (ws / "kb/pages/root.md").read_text().count("Edited per review") == 2
    assert any(m["text"].startswith('Review comments from Asha on "Demo page root"') for m in
               store.read_json(store.chat_path(ws, "_chat"), {})["messages"])
    assert store.state(ws)["root"]["status"] == "draft"
    next(t for t in at.text_input if t.placeholder == "Your name").input("Asha")
    next(b for b in at.button if b.label == "Approve").click().run()
    assert store.state(ws)["root"]["status"] == "approved"
    button(at, "Write this page").click().run()
    wait(at, ws)
    assert "root-core" in store.pages(ws)
    assert len(store.children(store.pages(ws)["root-core"][0])) >= 2           # every level has deeper topics
    empty = ws / "kb/pages/root-core.md"
    empty.write_text(empty.read_text().replace("\n  - id: root-core-core", "\n  - id: x-core").replace(
        "  - id: root-core-flow", "  - id: x-flow").split("expandable:")[0] + "expandable: []\n---\n"
        + empty.read_text().split("---\n", 2)[2])
    assert any("expandable must list" in e for e in validate.check(empty, repo.resolve(), "root-core"))
    assert len(store.history(ws)) >= 4 and not at.exception, at.exception
    html = store.export_html(ws, ["root"])
    assert "Demo page root" in html and "Machine facts" not in html
    assert store.export(ws).count("\n") == 0 and '"root"' in store.export(ws)
    (repo / "main.py").write_text("def main():\n    return 2\n")
    at.run()
    assert any("code has changed" in w.value for w in at.warning)
    bad = ws / "kb/pages/root.md"
    bad.write_text(bad.read_text().replace("main.py:1]", "main.py:99]"))
    assert any("bad line range" in e for e in validate.check(bad, repo.resolve(), "root"))
    # a second chat is separate, and the first stays in the list of past chats
    button(at, "＋  New chat").click().run()
    created.append(store.WORKSPACES / at.session_state["chat"])
    assert at.session_state["chat"] != ws.name and len(store.chats()) >= len(before) + 2
    assert not any(b.label.startswith("Create KB") and not b.disabled for b in at.button)  # no repo yet
    assert store.zip_chat(ws)[:2] == b"PK" and not at.exception
    # deleting a chat from the sidebar menu removes it from the list and from disk
    new_ws = created[-1]
    next(b for b in at.button if b.key == f"del-{new_ws.name}").click().run()
    assert not new_ws.exists() and not at.exception, at.exception
    assert at.session_state["chat"] != new_ws.name and ws.exists()
    print("ALL PASSED")
finally:
    for d in created:
        shutil.rmtree(d, ignore_errors=True)
    shutil.rmtree(repo.parent, ignore_errors=True)
