"""Background worker: python -m kbstudio.job <workspace>. Survives browser refreshes."""
import asyncio, json, os, subprocess, sys, time
from pathlib import Path
from claude_agent_sdk import (AgentDefinition, AssistantMessage, ClaudeAgentOptions, CLINotFoundError, ResultMessage,
                              StreamEvent, TextBlock, ToolUseBlock, query)
from . import coder, exporter, graph, indexer, store, titles as titlemod, validate

TIMEOUT = 1800
# Token controls. Override with KB_MODEL, KB_EFFORT (low|medium|high), KB_MAX_TURNS.
DEFAULT_MODEL, DEFAULT_EFFORT, DEFAULT_MAX_TURNS = "claude-sonnet-5-5", "medium", 60
# Models the user can pick per chat (model id -> label shown in the UI).
MODELS = {"claude-fable-5-2": "Fable 5.2",
          "claude-opus-5-5": "Opus 5.5: most capable",
          "claude-sonnet-5-5": "Sonnet 5.5: balanced",
          "claude-haiku-5-5": "Haiku 5.5: fastest, cheapest"}

def model_for(ws: Path) -> str:
    """The chat's chosen model, else KB_MODEL, else the default."""
    chosen = store.read_json(ws / "meta.json", {}).get("model")
    return chosen if chosen in MODELS else (os.environ.get("KB_MODEL") or DEFAULT_MODEL)

EXPLORER = AgentDefinition(
    description="Read-only code explorer. Give it one component, path group or question; it returns a short "
                "factual summary with file:line citations. Use it instead of reading many files yourself.",
    prompt=("You explore code for a knowledge base writer. Read only what the question needs, using Glob, "
            "Grep and Read. Reply in at most 300 words of bullet points. Every claim ends with a citation "
            "like [src: path/file.py:12-30] that you have seen with your own eyes. State what you did not "
            "check. Never paste code blocks longer than 5 lines."),
    tools=["Read", "Glob", "Grep"],
    model=os.environ.get("KB_EXPLORER_MODEL") or DEFAULT_MODEL,
    effort="low", maxTurns=25)

def options(ws: Path, repo: Path, session=None, chat=False) -> ClaudeAgentOptions:
    root = "/" + repo.as_posix()          # '//abs/path' is an absolute rule
    deny = [f"Read({root}/**/{g})" for g in (".env*", "*.pem", "*.key", "*secret*", "*credential*")]
    machine = store.read_json(ws / "meta.json", {}).get("mode") == "machine"
    return ClaudeAgentOptions(
        cwd=ws, add_dirs=[repo],
        tools=["Read", "Glob", "Grep", "Write", "Edit", "Skill", "Agent"],
        allowed_tools=["Skill", "Agent", "Edit(./kb/pages/**)" if chat else "Edit(./kb/**)"]
                      + (["mcp__code-review-graph"] if machine else []),
        mcp_servers=graph.mcp_servers(ws, repo) if machine else {},
        agents={"explorer": EXPLORER},
        disallowed_tools=deny,
        permission_mode="dontAsk", strict_mcp_config=True,
        setting_sources=["project"],      # loads the skills copied into the workspace
        model=model_for(ws),
        effort=os.environ.get("KB_EFFORT") or DEFAULT_EFFORT,
        max_turns=int(os.environ.get("KB_MAX_TURNS") or DEFAULT_MAX_TURNS),
        cli_path=os.environ.get("KB_CLAUDE_BIN") or None,
        include_partial_messages=True,
        resume=session)

def _say(log, text):
    log.write(f"{time.strftime('%H:%M:%S')} {text}\n")
    log.flush()

class Stream:
    """Turns SDK messages into the progress log plus live.md, the reply text as it is being written."""
    def __init__(self, ws: Path, log):
        self.ws, self.log, self.done, self.cur, self.t = ws, log, "", "", 0.0

    def _write(self, force=False):
        if force or time.time() - self.t > 0.1:
            (self.ws / "live.md").write_text(self.done + self.cur)
            self.t = time.time()

    def feed(self, msg):
        """Returns the ResultMessage when the turn is over."""
        if isinstance(msg, StreamEvent):
            ev = msg.event or {}
            d = ev.get("delta") or {}
            if ev.get("type") == "content_block_delta" and d.get("type") == "text_delta" \
                    and not msg.parent_tool_use_id:
                self.cur += d.get("text", "")
                self._write()
        elif isinstance(msg, AssistantMessage):
            for b in msg.content:
                if isinstance(b, ToolUseBlock):
                    i = b.input or {}
                    arg = i.get("file_path") or i.get("path") or i.get("pattern") or i.get("skill") or ""
                    _say(self.log, f"{b.name} {arg}".strip())
                elif isinstance(b, TextBlock) and b.text.strip() and not msg.parent_tool_use_id:
                    _say(self.log, "Claude: " + " ".join(b.text.split())[:200])
                    self.done += b.text.strip() + "\n\n"
                    self.cur = ""
            self._write(force=True)
        elif isinstance(msg, ResultMessage):
            u = msg.usage or {}
            _say(self.log, f"Turn finished: {msg.num_turns} turns, input {u.get('input_tokens', 0)} + "
                           f"cached {u.get('cache_read_input_tokens', 0)}, output {u.get('output_tokens', 0)}, "
                           f"cost ${msg.total_cost_usd or 0:.3f}")
            return msg

async def _turn(ws: Path, repo: Path, prompt: str, session, log, chat=False):
    result, stream = None, Stream(ws, log)
    async for msg in query(prompt=prompt, options=options(ws, repo, session, chat)):
        result = stream.feed(msg) or result
    return result

def run_claude(ws: Path, repo: Path, prompt: str, session=None, chat=False):
    """Runs one turn through the Claude Agent SDK, appends messages to job.log, returns (session id, answer text)."""
    if os.environ.get("KB_FAKE_AGENT"):   # test hook: a stub script instead of the model
        r = subprocess.run([sys.executable, os.environ["KB_FAKE_AGENT"], "-p", prompt, "--add-dir", str(repo)],
                           cwd=ws, check=True, capture_output=True, text=True)
        return "s1", (json.loads(r.stdout.strip().splitlines()[-1]).get("answer", "") if chat else "")
    with open(ws / "job.log", "a") as log:
        try:
            result = asyncio.run(asyncio.wait_for(_turn(ws, repo, prompt, session, log, chat), TIMEOUT))
        except CLINotFoundError:
            raise RuntimeError("Claude Code CLI not found. Install it and sign in first, "
                               "or set KB_CLAUDE_BIN to its path.")
        except asyncio.TimeoutError:
            raise RuntimeError(f"Claude run timed out after {TIMEOUT}s")
    if not result or result.is_error:
        raise RuntimeError(f"Claude run failed: {(result and result.result) or 'no result; see the log'}")
    return result.session_id or session, result.result or ""

def prompt_for(job: dict, repo: Path) -> str:
    head = f"Repository (read only): {repo}\n"
    pid = job["page_id"]
    if job["kind"] == "overview":
        return head + "Use the kb-overview skill."
    if job["kind"] == "expand":
        return head + (f"Use the kb-expand skill.\nid: {pid}\nparent: {job['parent']}\n"
                       f"level: {job['level']}\ntitle: {job['title']}\npaths: {job['paths']}")
    return head + f"Use the kb-revise skill on page id: {pid}"

def export_files(ws: Path, page_ids):
    """PDF and Word copies of pages, shown as download cards in the chat."""
    if os.environ.get("KB_SKIP_EXPORT"):
        return
    with open(ws / "job.log", "a") as log:
        for pid in page_ids:
            _say(log, f"Building PDF and Word files for {pid}")
            exporter.build(ws, pid, log=lambda t: _say(log, t))

async def chat_turn(ws: Path, repo: Path, job: dict, ask):
    """One chat message. Questions are answered; review comments are applied to the page."""
    path = store.chat_path(ws, "_chat")
    chat = store.read_json(path, {"session": None, "messages": []})
    before = {p.stem: p.read_text() for p in (ws / "kb/pages").glob("*.md")}
    listing = "\n".join(f"- {pid}: {m.get('title', pid)}" for pid, (m, _) in store.pages(ws).items()) or "(none yet)"
    ctx = job.get("context")
    prompt = (
        f"Repository (read only): {repo}\nKB pages so far:\n{listing}\n"
        + (f"The engineer is viewing kb/pages/{ctx}.md\n" if ctx in before else "")
        + "\nYou are chatting with a senior engineer. Decide what the message is:\n"
          "- A question: answer concisely, cite sources like [src: path/file.py:12-30], change no files.\n"
          "- A review comment or change request about a document: load the `kb-standard` skill, then edit the "
          "page (the one being viewed unless they name another) so every comment is addressed, keeping the "
          "format, citations and diagrams valid. Then reply with one line per comment saying what you changed, "
          "or why you did not.\n"
          "Never edit anything outside kb/pages. Use the `explorer` subagent when an answer needs more than a "
          f"couple of files.\n\nMessage: {job['question']}")
    if store.read_json(ws / "meta.json", {}).get("mode") == "machine":
        try:
            if not (graph.graph_dir(ws) / "graph.db").exists():
                await asyncio.to_thread(graph.build, ws, repo)
        except RuntimeError as exc:
            store.post(ws, "assistant", f"⚠️ {exc}")
            return
        prompt = graph.chat_rules(ws) + prompt
    session, answer = await ask(prompt, chat.get("session"))
    changed = [p.stem for p in (ws / "kb/pages").glob("*.md") if before.get(p.stem) != p.read_text()]
    for pid in changed:
        page = ws / "kb/pages" / f"{pid}.md"
        errors = validate.check(page, repo, pid)
        if errors:
            session, _ = await ask(f"Fix these problems in kb/pages/{pid}.md:\n- " + "\n- ".join(errors[:30]), session)
            errors = validate.check(page, repo, pid)
        meta, _ = store.parse(page.read_text())
        store.set_state(ws, pid, status="draft", errors=errors, commit=store.commit_of(repo),
                        hashes=store.file_hashes(repo, meta.get("sources")))
    if changed:
        titles = [str(store.parse((ws / "kb/pages" / f"{p}.md").read_text())[0].get("title", p)) for p in changed]
        answer += "\n\n_I updated: " + ", ".join(titles) + "_"
    chat = store.read_json(path, chat)          # the app added the question after we read it
    chat["session"] = session
    store.write_json(path, chat)
    await asyncio.to_thread(export_files, ws, changed)
    store.post(ws, "assistant", answer or "(no answer)", files=changed)
    titlemod.make(ws)                   # name the chat from its first question, as soon as it is answered

def main_agent(ws: Path, repo: Path, job: dict):
    """Machine-mode run: writes kb/agent/AGENT.md and recipes for a coding agent, then posts the result."""
    from . import agent_kb
    status = {**job, "status": "running", "pid": os.getpid(), "started": store.now()}

    def update(step, **kw):
        status.update(step=step, **kw)
        store.write_json(ws / "status.json", status)

    try:
        (ws / "job.log").write_text("")
        (ws / "live.md").write_text("")
        (ws / "kb/agent/recipes").mkdir(parents=True, exist_ok=True)
        update("Building the code graph")
        summary = graph.build(ws, repo)
        (ws / "kb/agent/graph_facts.md").write_text(graph.facts(ws, repo))
        (ws / "job.log").open("a").write(f"{time.strftime('%H:%M:%S')} {summary}\n")
        update("Claude is writing the machine KB")
        run_claude(ws, repo, agent_kb.prompt_for(repo))
        agent = ws / "kb/agent/AGENT.md"
        if not agent.exists():
            raise RuntimeError("Claude did not write the guide. Try again, or choose a stronger model for this chat.")
        text = agent.read_text()
        recipes = sorted(p.name for p in (ws / "kb/agent/recipes").glob("*.md"))
        update("Done", status="done")
        store.post(ws, "assistant",
                   f"Your machine KB is ready: a guide of {len(text.split())} words and {len(recipes)} recipes, "
                   "plus the code graph. Open the Machine KB panel below to read the guide, or download the files. "
                   "Ask me anything about the code.")
    except Exception as exc:  # shown in the UI
        update("Failed", status="failed", error=str(exc))
        store.post(ws, "assistant", f"⚠️ That did not finish. {exc} Open \"Something went wrong\" below for the details.")
    finally:
        (ws / "live.md").unlink(missing_ok=True)
        try:
            store.touch(ws)
            store.archive(ws, job, status)
        except OSError:
            pass

def main_explain(ws: Path, repo: Path, job: dict):
    """Writes a plain-language explanation of one machine-KB recipe into kb/agent/explain/."""
    name = job["name"]
    status = {**job, "status": "running", "pid": os.getpid(), "started": store.now()}

    def update(step, **kw):
        status.update(step=step, **kw)
        store.write_json(ws / "status.json", status)

    try:
        (ws / "job.log").write_text("")
        (ws / "live.md").write_text("")
        (ws / "kb/agent/explain").mkdir(parents=True, exist_ok=True)
        update("Claude is explaining the recipe")
        prompt = (f"Repository (read only): {repo}\n"
                  f"Explain the recipe kb/agent/recipes/{name}.md in plain words for a developer who is new to this codebase. "
                  "Read the files it names, and check them against the code before you explain them. Start with one sentence "
                  "saying what kind of change the recipe is for. Then say, in short steps, what to edit and why. Cite each claim "
                  "as [src: path/file.py:12-30]. Keep it under 400 words. Write it to kb/agent/explain/"
                  f"{name}.md and change nothing else.")
        run_claude(ws, repo, prompt)
        out = ws / "kb/agent/explain" / f"{name}.md"
        if not out.exists():
            raise RuntimeError("No explanation was written. Try again.")
        update("Done", status="done")
        store.post(ws, "assistant", f"I've written a plain-language explanation of the **{name.replace('-', ' ')}** recipe. "
                                    "Open it under the recipe in the Machine KB panel.")
    except Exception as exc:  # shown in the UI
        update("Failed", status="failed", error=str(exc))
        store.post(ws, "assistant", f"⚠️ That did not finish. {exc}")
    finally:
        (ws / "live.md").unlink(missing_ok=True)
        try:
            store.touch(ws)
            store.archive(ws, job, status)
        except OSError:
            pass

def main_code(ws: Path, repo: Path, job: dict):
    """A coding request: one run with the chosen approach, measured and posted to the chat."""
    status = {**job, "status": "running", "pid": os.getpid(), "started": store.now()}

    def update(step, **kw):
        status.update(step=step, **kw)
        store.write_json(ws / "status.json", status)

    try:
        (ws / "job.log").write_text("")
        (ws / "live.md").write_text("")
        approach = job.get("approach", "claude")
        update("Making the change in a working copy" if approach == "claude" else "Making the change with the hybrid system")
        model = model_for(ws)
        row = coder.run(ws, repo, approach, job["request"], model)
        update("Done", status="done")
        text = (f"Done with **{row['approach_name']}** in {row['seconds']} s, "
                f"changing {len(row['files'])} file(s)" + (": " + ", ".join(row["files"]) if row["files"] else "") + ".\n\n"
                + coder.table([row]))
        side = coder.compare(ws, row)
        if side:
            text += "\n\n" + side
        store.post(ws, "assistant", text)
    except Exception as exc:  # shown in the UI
        update("Failed", status="failed", error=str(exc))
        store.post(ws, "assistant", f"⚠️ That did not finish. {exc}")
    finally:
        (ws / "live.md").unlink(missing_ok=True)
        try:
            store.touch(ws)
            store.archive(ws, job, status)
        except OSError:
            pass

def main(ws: Path):
    job = store.read_json(ws / "job.json", {})
    repo = Path(store.read_json(ws / "meta.json", {})["repo"])
    if job.get("kind") == "agent":
        return main_agent(ws, repo, job)
    if job.get("kind") == "explain":
        return main_explain(ws, repo, job)
    if job.get("kind") == "code":
        return main_code(ws, repo, job)
    pid = job["page_id"]
    status = {**job, "status": "running", "pid": os.getpid(), "started": store.now()}

    def update(step, **kw):
        status.update(step=step, **kw)
        store.write_json(ws / "status.json", status)

    try:
        (ws / "job.log").write_text("")
        (ws / "live.md").write_text("")
        update("Indexing the repository")
        indexer.build(repo, ws / "index" / "repo_map.md")
        page = ws / "kb/pages" / f"{pid}.md"
        before = page.read_text() if page.exists() else None
        reply = ws / "kb/reviews" / f"{pid}.reply.json"
        reply.unlink(missing_ok=True)
        update("Claude is reading code and writing")
        session, _ = run_claude(ws, repo, prompt_for(job, repo))
        errors = validate.check(page, repo, pid)
        if errors:
            update("Fixing problems found by the checks")
            session, _ = run_claude(ws, repo, f"Fix these problems in kb/pages/{pid}.md:\n- "
                                 + "\n- ".join(errors[:30]), session)
            errors = validate.check(page, repo, pid)
        if not page.exists():
            raise RuntimeError("No page was written. See the log.")
        if job["kind"] == "revise":
            if not reply.exists():
                raise RuntimeError("Claude did not answer the comments; they are still open.")
            if before == page.read_text():
                status["note"] = "The page text did not change; check the replies."
            open_file = ws / "kb/reviews" / f"{pid}.open.json"
            open_file.replace(ws / "kb/reviews" / f"{pid}.done.json")
        meta, _ = store.parse(page.read_text())
        store.set_state(ws, pid, status="draft", errors=errors, commit=store.commit_of(repo),
                        hashes=store.file_hashes(repo, meta.get("sources")))
        title = meta.get("title", pid)
        update("Building PDF and Word files")
        export_files(ws, [pid])
        update("Done", status="done")
        store.post(ws, "assistant", f"I've {'updated' if job['kind'] == 'revise' else 'written'} **{title}**. "
                                    "You can download it below. Tell me what to change and I'll update it.", files=[pid])
    except Exception as exc:  # shown in the UI
        update("Failed", status="failed", error=str(exc))
        store.post(ws, "assistant", f"⚠️ Sorry, that did not finish: {exc}")
    finally:
        (ws / "live.md").unlink(missing_ok=True)
        try:
            store.touch(ws)
            store.archive(ws, job, status)
        except OSError:
            pass

if __name__ == "__main__":
    main(Path(sys.argv[1]))
