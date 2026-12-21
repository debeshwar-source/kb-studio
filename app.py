import html, io, json, os, re, subprocess, sys, zipfile
from datetime import datetime
from pathlib import Path
import streamlit as st
import streamlit.components.v1 as components
from kbstudio import graph as graphmod
from kbstudio import chatd, exporter, job as jobmod, store

st.set_page_config(page_title="KB Studio", layout="wide")

st.markdown("""<style>
:root {--panel:#303030; --hover:#2a2a2a; --line:#333; --muted:#9a9a9a;}
/* sidebar */
[data-testid="stSidebar"] {border-right: 1px solid #2c2c2c;}
.wordmark {font: 500 1.9rem ui-serif, Georgia, serif; padding: .2rem .4rem 1rem;}
[data-testid="stSidebar"] button[kind="tertiary"], [data-testid="stSidebar"] button[kind="secondary"] {
  justify-content: flex-start; text-align: left; border: 0; border-radius: 10px; padding: .4rem .7rem; font-size: .96rem;}
[data-testid="stSidebar"] button[kind="secondary"], .st-key-newchat button {background: var(--panel);}
[data-testid="stSidebar"] button[kind="tertiary"]:hover {background: var(--hover);}
[data-testid="stSidebar"] button p {text-align: left; width: 100%; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;}
[data-testid="stSidebar"] button > div {justify-content: flex-start; width: 100%;}
[data-testid="stSidebar"] [data-testid="stPopover"] button {border: 0; background: transparent; padding: .2rem;}
[data-testid="stSidebar"] input {border-radius: 10px; background: #2a2a2a; border: 0;}
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] {margin-top: 1.1rem; font-size: .8rem; letter-spacing: .02em; color: var(--muted);}
/* page */
.block-container {max-width: 820px; padding: 2rem 1.5rem 6rem;}
.hero {text-align: center; font: 400 2.8rem ui-serif, Georgia, serif; margin: 22vh 0 1.4rem;}
.hero .spark {color: #d97757; margin-right: .4rem;}
/* messages: plain assistant text, soft bubble on the right for you, generous spacing between turns */
[data-testid="stChatMessage"] {background: transparent; padding: 0; margin: 0 0 1.6rem;}
[data-testid="stChatMessage"] [data-testid^="stChatMessageAvatar"] {display: none;}
[data-testid="stChatMessage"] p, [data-testid="stChatMessage"] li {font-family: ui-serif, Georgia, "Times New Roman", serif; font-size: 1.06rem; line-height: 1.7;}
[data-testid="stChatMessage"] code {font-size: .86em; background: #262626; color: #cfd8c5; border-radius: 5px; padding: .08em .35em;}
[data-testid="stChatMessage"] {display: flex; width: 100%;}
[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {justify-content: flex-end;}
[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) [data-testid="stChatMessageContent"] {
  background: var(--panel); border-radius: 18px; padding: .65rem 1.1rem; width: fit-content; max-width: 80%; flex: 0 1 auto; margin: 0 0 0 auto !important;}
/* file cards */
[class*="st-key-card-"] {background: #232323; border: 1px solid var(--line); border-radius: 14px; padding: .4rem .6rem;}
[class*="st-key-card-"] [data-testid="stExpander"] {border: 0; background: transparent;}
[class*="st-key-card-"] [data-testid="stExpander"] summary {padding: .3rem 0; color: var(--muted); font-size: .92rem;}
[class*="st-key-card-"] [data-testid="stExpanderDetails"] {border-top: 1px solid var(--line); padding-top: .9rem;}
[class*="st-key-card-"] p {font-size: .95rem;}
/* composer */
[data-testid="stChatInput"] {max-width: 772px; margin-inline: auto; position: sticky; bottom: 1rem; z-index: 5; border-radius: 24px; background: var(--panel); border: 1px solid #3a3a3a; min-height: 6.2rem;}
[data-testid="stChatInput"] > div, [data-testid="stChatInput"] textarea {background: transparent;}
[data-testid="stChatInput"] textarea {font-size: 1.05rem;}
h1, h2, h3, h4 {font-family: ui-serif, Georgia, serif; font-weight: 500;}
[data-testid="stTextInput"] input, [class*="st-key-card-"] textarea {border-radius: 12px;}
[class*="st-key-card-"] [data-testid="stForm"] {padding: 0; margin-bottom: .6rem;}
</style>""", unsafe_allow_html=True)


def running(ws):
    s = store.read_json(ws / "status.json", {})
    if s.get("status") != "running":
        return None
    try:
        os.kill(s["pid"], 0) if os.name != "nt" else None
        return s
    except (OSError, KeyError):
        store.write_json(ws / "status.json", {**s, "status": "failed", "error": "Worker stopped."})
        return None

def start(ws, **job):
    if running(ws):
        st.warning("A job is already running.")
        return
    store.touch(ws)
    # written before the worker starts, so it can never overwrite the worker's status
    store.write_json(ws / "status.json", {**job, "status": "running", "pid": os.getpid(), "step": "Starting"})
    if job["kind"] == "chat":
        chatd.send(ws, job)               # a long-lived worker keeps the Claude session open between messages
    else:
        store.write_json(ws / "job.json", job)
        subprocess.Popen([sys.executable, "-m", "kbstudio.job", str(ws)], cwd=store.APP,
                         stdin=subprocess.DEVNULL, start_new_session=True)
    st.rerun()

SRC = re.compile(r"\[src: ([^\]]+)\]")
DONE = re.compile(r"^(Created|Updated) \*\*(.*?)\*\* \(`[a-z0-9-]+`\)\..*$", re.S)
ALSO = re.compile(r"_Updated: ((?:`[a-z0-9-]+`(?:, )?)+)_")

def tidy(text):
    """Plain-language version of a stored message: no page ids, quieter citations."""
    if m := DONE.match(text):
        verb = "updated" if m[1] == "Updated" else "written"
        return f"I've {verb} **{m[2]}**. You can download it below. Tell me what to change and I'll update it."
    text = ALSO.sub(lambda m: "_I also updated: " + ", ".join(
        str(all_pages.get(p, ({},))[0].get("title", p)) for p in re.findall(r"`([a-z0-9-]+)`", m[1])) + "_", text)
    return SRC.sub(lambda m: f":gray[({m[1]})]", text)

def friendly(line):
    """What Claude is doing right now, from the newest log line."""
    tool = line.split(" ", 1)[0] if line else ""
    arg = Path(line.split(" ", 1)[1]).name if " " in line and tool in ("Read", "Edit", "Write") else ""
    return {"Read": f"Reading {arg}".strip(), "Glob": "Searching the code", "Grep": "Searching the code",
            "Agent": "Looking through the code", "Skill": "Getting ready", "Edit": "Writing", "Write": "Writing",
            "Claude:": "Writing the answer", "Turn": "Finishing up"}.get(tool, "Working")

@st.fragment(run_every=0.7)
def job_panel(ws):
    """The assistant's reply while it is being written."""
    s = running(ws)
    if not s:
        st.rerun(scope="app")
    log = ws / "job.log"
    lines = log.read_text(errors="ignore").splitlines() if log.exists() else []
    live = ws / "live.md"
    with st.chat_message("assistant"):
        if live.exists() and live.read_text().strip():
            st.markdown(tidy(live.read_text()))
        st.caption(f"{friendly(lines[-1][9:] if lines else '')}…")
        if lines:
            with st.expander("Details"):
                st.code("\n".join(lines[-15:]), language="text")

def walk(pid, depth=0, seen=None):
    seen = seen if seen is not None else set()
    if pid in seen or pid not in all_pages:
        return
    seen.add(pid)
    yield pid, depth
    for c in store.children(all_pages[pid][0]):
        yield from walk(c["id"], depth + 1, seen)

def _new_chat():
    st.session_state.chat = store.new_chat().name

def _open_chat(name):
    st.session_state.chat = name

def _delete_chat(name):
    if running(store.WORKSPACES / name):
        st.session_state.flash = "Wait for the reply to finish before deleting this chat."
    elif store.delete_chat(store.WORKSPACES / name):
        st.session_state.pop("chat", None) if st.session_state.get("chat") == name else None

def _rename_chat(name):
    new = st.session_state.get(f"rename-{name}", "").strip()
    if new:
        store.touch(store.WORKSPACES / name, title=new)

st.sidebar.markdown('<div class="wordmark">KB Studio</div>', unsafe_allow_html=True)
st.sidebar.button("＋  New chat", key="newchat", on_click=_new_chat, width="stretch", type="tertiary")
find = st.sidebar.text_input("Search chats", key="find", placeholder="🔍  Search chats", label_visibility="collapsed").strip().lower()
chats = store.chats()
if not chats:
    _new_chat()
    chats = store.chats()
if st.session_state.get("chat") not in {c["id"] for c in chats}:
    st.session_state.chat = chats[0]["id"]
cid = st.session_state.chat
st.sidebar.caption("Recents")
for c in [c for c in chats if find in c["title"].lower()][:60]:
    row, menu = st.sidebar.columns([6, 1], vertical_alignment="center")
    row.button(c["title"], key=f"chat-{c['id']}", on_click=_open_chat, args=(c["id"],), width="stretch",
               type="secondary" if c["id"] == cid else "tertiary")
    with menu.popover("⋯", width="stretch"):
        st.text_input("Rename", value=c["title"], key=f"rename-{c['id']}", on_change=_rename_chat, args=(c["id"],))
        st.button("🗑 Delete chat", key=f"del-{c['id']}", on_click=_delete_chat, args=(c["id"],), width="stretch")
if msg := st.session_state.pop("flash", None):
    st.sidebar.warning(msg)

ws = store.WORKSPACES / cid
meta_ws = store.read_json(ws / "meta.json", {})
all_pages, states = store.pages(ws), store.state(ws)
job = running(ws)
have_kb = "root" in all_pages
tree = dict(walk("root"))
if tree:
    st.sidebar.caption("Documents")
    if st.session_state.get("page") not in tree:
        st.session_state.page = "root"
    for pid_ in tree:
        ok = "✓  " if states.get(pid_, {}).get("status") == "approved" else ""
        st.sidebar.button(ok + str(all_pages[pid_][0].get("title", pid_)), key=f"nav-{cid}-{pid_}",
                          on_click=lambda p=pid_: st.session_state.update(page=p), width="stretch",
                          type="secondary" if pid_ == st.session_state.page else "tertiary")
    if len(tree) > 1:
        st.sidebar.caption("Your comments apply to the selected document.")
with st.sidebar.expander("More"):
    st.download_button("Download this chat", store.zip_chat(ws), f"{cid}.zip", width="stretch", type="tertiary")
    if tree:
        st.download_button("Approved documents for AI tools", store.export(ws), "kb.jsonl", width="stretch", type="tertiary")
    runs = store.history(ws)
    if runs:
        st.caption("Past runs")
        pick = st.selectbox("Past runs", runs, label_visibility="collapsed", format_func=lambda d: (
            lambda r: f"{d.name[4:6]}/{d.name[6:8]} {d.name[9:11]}:{d.name[11:13]} · {r.get('kind')}")(
            store.read_json(d / "run.json", {})))
        for name_, label, lang in (("log.txt", "Activity log", "text"), ("page.md", "Document source", "markdown")):
            f = pick / name_
            if f.exists():
                with st.popover(label, width="stretch"):
                    st.code(f.read_text(errors="ignore")[-20000:], language=lang)
pid = st.session_state.get("page") if have_kb else None

messages = store.read_json(store.chat_path(ws, "_chat"), {}).get("messages", [])
hero = not have_kb and not messages and not job

def repo_row():
    """Small repo path field and Create KB button."""
    modes = ["human", "machine"]
    mode = meta_ws.get("mode") if meta_ws.get("mode") in modes else "human"
    mpick = st.radio("Mode", modes, index=modes.index(mode), horizontal=True, key=f"mode-{cid}",
                     format_func=lambda m: "Human KB" if m == "human" else "Machine KB (for coding agents)",
                     disabled=bool(job), label_visibility="collapsed")
    if mpick != mode:
        store.touch(ws, mode=mpick)
        st.rerun()
    machine = mpick == "machine"
    rc1, rcm, rc2 = st.columns([5, 2, 2])
    path = rc1.text_input("Repository path", value=meta_ws.get("repo") or "", key=f"repo-{cid}",
                          placeholder="Local repository path, e.g. /Users/me/project",
                          label_visibility="collapsed", disabled=have_kb or bool(job)).strip()
    repo = Path(path).expanduser().resolve() if path else None
    if repo and not repo.is_dir():
        rc1.error("That folder does not exist.")
        repo = None
    if repo and str(repo) != meta_ws.get("repo"):
        store.set_repo(ws, repo)
    cur = jobmod.model_for(ws)
    models = list(jobmod.MODELS) + ([cur] if cur not in jobmod.MODELS else [])   # KB_MODEL may be a full id
    pick = rcm.selectbox("Model", models, index=models.index(cur), key=f"model-{cid}-{cur}",
                         format_func=lambda m: jobmod.MODELS.get(m, m), label_visibility="collapsed",
                         disabled=bool(job), help="Claude model used for this chat")
    if pick != cur:
        store.touch(ws, model=pick)
        st.rerun()
    if machine:
        if rc2.button("Create machine KB", type="primary", width="stretch",
                      disabled=bool(job) or (ws / "kb/agent/AGENT.md").exists() or repo is None,
                      help="Write AGENT.md and recipes for a coding agent into kb/agent/"):
            start(ws, kind="agent", page_id="agent")
    elif rc2.button("Create KB (10 pages)", type="primary", width="stretch",
                    disabled=bool(job) or have_kb or repo is None,
                    help="Write an overview of the whole project, at most 10 pages"):
        start(ws, kind="overview", page_id="root")
    return repo

MIMES = {"pdf": "application/pdf",
         "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
LEGACY = re.compile(r"^(?:Created|Updated) \*\*.*\*\* \(`([a-z0-9-]+)`\)")

def file_buttons(container, pid_, key):
    """PDF and Word download buttons for one page; builds them on demand if they do not exist yet."""
    files = {k: ws / "exports" / f"{pid_}.{k}" for k in MIMES}
    have = [k for k, f in files.items() if f.exists()]
    if not have:
        if container.button("Create PDF and Word", key=f"prep-{key}", disabled=bool(job), width="stretch"):
            with st.spinner("Building the files…"):
                exporter.build(ws, pid_)
            st.rerun()
        return
    for col, k in zip(container.columns(len(have)), have):
        col.download_button("⬇ " + {"pdf": "PDF", "docx": "Word"}[k], files[k].read_bytes(), f"{pid_}.{k}", MIMES[k],
                            key=f"dl-{key}-{k}", width="stretch")

def doc_details(key, pid_):
    """Review loop for one document: comment, get a new version, repeat until approved. Then topics to expand."""
    meta, body = all_pages[pid_]
    info = states.get(pid_, {})
    status = info.get("status", "draft")
    if changed := store.stale_files(repo, info) if repo else []:
        st.warning("The code has changed since this was written: " + ", ".join(changed))
        if st.button("Update this document", key=f"refresh-{key}", disabled=bool(job)):
            store.write_json(ws / "kb/reviews" / f"{pid_}.open.json",
                             [{"section": "All", "comment": "The code changed; update the document: " + ", ".join(changed)}])
            start(ws, kind="revise", page_id=pid_)
    if info.get("errors"):
        st.warning("Some automatic checks did not pass:\n- " + "\n- ".join(info["errors"][:10]))
    if status == "approved":
        st.markdown(f"✓ Approved by {info.get('reviewer', 'a reviewer')}")
    else:
        with st.form(f"review-{key}", clear_on_submit=False, border=False):
            comments = st.text_area("Review comments", key=f"cmt-{key}", label_visibility="collapsed", height=150,
                                    placeholder="Your review comments. For example: explain the retry logic in more "
                                                "detail, or add a diagram of the request flow.")
            name = st.text_input("Your name", key=f"rev-{key}", label_visibility="collapsed", placeholder="Your name")
            send_col, ok_col = st.columns(2)
            sent = send_col.form_submit_button("Send review comments", type="primary", width="stretch", disabled=bool(job))
            approved = ok_col.form_submit_button("Approve", width="stretch", disabled=bool(job))
        if (sent or approved) and not name.strip():
            st.warning("Please add your name.")
        elif sent and not comments.strip():
            st.warning("Write a comment first, or press Approve if the document is ready.")
        elif sent:
            if repo is None:
                st.warning("Add the folder of your project first.")
            else:
                q_ = f'Review comments from {name.strip()} on "{meta.get("title", pid_)}":\n{comments.strip()}'
                store.touch(ws)
                store.post(ws, "user", q_)
                start(ws, kind="chat", page_id="_chat", context=pid_, question=q_)
        elif approved:
            store.set_state(ws, pid_, status="approved", reviewer=name.strip())
            st.rerun()
    items = store.children(meta)
    st.divider()
    if not items:
        if st.button("Suggest topics to expand", key=f"deeper-{key}", disabled=bool(job)):
            title_ = meta.get("title", pid_)
            q_ = (f"Add 3 to 6 further topics to the document \"{title_}\": distinct, more granular parts of it "
                  "(functions, flows, edge cases, data shapes) that each deserve a page. Put them in its expandable "
                  "list with paths. Change nothing else.")
            if repo is not None:
                store.touch(ws)
                store.post(ws, "user", q_)
                start(ws, kind="chat", page_id="_chat", context=pid_, question=q_)
    for c in items:
        lc, rc = st.columns([4, 2], vertical_alignment="center")
        lc.markdown(f"{c.get('title', c['id'])}")
        lc.caption(str(c.get("why", "")))
        if c["id"] in all_pages:
            rc.caption("Already written")
        elif rc.button("Write this page", key=f"exp-{key}-{c['id']}", disabled=bool(job), width="stretch"):
            start(ws, kind="expand", page_id=c["id"], parent=pid_, title=str(c.get("title", "")),
                  paths=c.get("paths", []), level=int(meta.get("level", 1)) + 1)
    raw = (ws / "kb/pages" / f"{pid_}.md").read_text(errors="ignore")
    st.download_button("Download for AI tools (Markdown)", raw, f"{pid_}.md", "text/markdown",
                       key=f"md-{key}", type="tertiary")

def file_cards(i, m):
    """Generated documents appear in the chat as downloadable file cards."""
    ids = m.get("files") or ([x[1] for x in [LEGACY.match(m["text"])] if x] if m["role"] == "assistant" else [])
    for pid_ in ids:
        if pid_ not in all_pages:
            continue
        have = [{"pdf": "PDF", "docx": "Word"}[k] for k in MIMES if (ws / "exports" / f"{pid_}.{k}").exists()]
        with st.container(border=True, key=f"card-{i}-{pid_}"):
            info, btns = st.columns([5, 4], vertical_alignment="center")
            info.markdown(f"**{all_pages[pid_][0].get('title', pid_)}**")
            info.caption(" · ".join(have) if have else "Files not created yet")
            file_buttons(btns, pid_, f"{i}-{pid_}")
            doc_details(f"{i}-{pid_}", pid_)

def graph_panel(ws):
    """The chat's code graph, drawn as a picture. Built by the graph tool from the chat's own graph folder."""
    if not (ws / "graph" / "graph.db").exists():
        return
    with st.expander("Code graph (picture of the communities and how they connect)"):
        html_file = ws / "graph" / "graph.html"
        repo = Path(store.read_json(ws / "meta.json", {}).get("repo") or "")
        if not html_file.exists():
            if st.button("Draw the code graph", key=f"draw-{ws.name}"):
                with st.spinner("Drawing the graph"):
                    try:
                        graphmod.visualize(ws, repo)
                    except RuntimeError as exc:
                        st.error(str(exc))
                st.rerun()
            return
        st.download_button("⬇ Open the code graph picture (HTML, opens in any browser)", html_file.read_bytes(),
                           "code-graph.html", "text/html", width="stretch", key=f"graph-html-{ws.name}")
        pdf_file = ws / "graph" / "code-graph.pdf"
        if pdf_file.exists():
            st.download_button("⬇ Code graph (PDF)", pdf_file.read_bytes(), "code-graph.pdf", "application/pdf",
                               width="stretch", key=f"graph-pdf-{ws.name}")
        elif st.button("Make a PDF of the code graph", key=f"pdf-{ws.name}"):
            with st.spinner("Making the PDF"):
                try:
                    graphmod.pdf(ws)
                except RuntimeError as exc:
                    st.error(str(exc))
            st.rerun()
        if st.button("Open the code graph in my browser", key=f"open-graph-{ws.name}"):
            subprocess.Popen(["open", str(html_file)])   # KB Studio runs on this Mac, so this opens the local file
        st.caption(f"Or open it yourself: {html_file}")

def agent_cards(ws):
    """Machine-KB files of this chat: one download per file, plus a zip. Shown whenever the chat has them."""
    base = ws / "kb/agent"
    files = sorted(base.rglob("*.md")) if base.exists() else []
    if not files:
        return
    graph_panel(ws)
    with st.container(border=True):
        st.markdown("**Machine KB** for coding agents: download a file, or all of them")
        for p in files:
            rel = p.relative_to(base).as_posix()
            st.download_button(rel, p.read_bytes(), p.name, "text/markdown", width="stretch",
                               key=f"agent-{ws.name}-{rel}")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for p in files:
                z.write(p, p.relative_to(base).as_posix())
        st.download_button("⬇ All files (.zip)", buf.getvalue(), "machine-kb.zip", "application/zip",
                           width="stretch", type="tertiary", key=f"agent-zip-{ws.name}")

def composer():
    return st.chat_input("Ask a question, or tell me what to change" if have_kb else "Ask anything about your code",
                         disabled=bool(job))

if hero:
    hour = datetime.now().hour
    hello = "Good morning" if hour < 12 else "Good afternoon" if hour < 18 else "Good evening"
    st.markdown(f'<div class="hero"><span class="spark">✳</span> {hello}</div>', unsafe_allow_html=True)
    q = composer()
    repo = repo_row()
    st.caption("Add the folder of your project and press **Create KB** for a written overview, or just ask about the code. "
               "After that, tell me what to change and I'll update the document.")
else:
    repo = repo_row()
    for i, m in enumerate(messages):
        with st.chat_message(m["role"]):
            st.markdown(tidy(m["text"]))
            file_cards(i, m)
    agent_cards(ws)
    if job:
        job_panel(ws)
    else:
        last = store.read_json(ws / "status.json", {})
        if last.get("status") == "failed":
            with st.expander("Something went wrong. Show details"):
                log = ws / "job.log"
                st.code(log.read_text(errors="ignore")[-4000:] if log.exists() else last.get("error", ""), language="text")
    q = composer()
if q:
    if repo is None:
        st.warning("Add the folder of your project first.")
    else:
        store.touch(ws)
        store.post(ws, "user", q.strip())
        start(ws, kind="chat", page_id="_chat", context=pid, question=q.strip())
