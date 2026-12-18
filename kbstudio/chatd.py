"""One long-lived worker per chat: python -m kbstudio.chatd <workspace>.

Keeps a single Claude session open between messages (no restart per question) and streams the reply
into live.md as it is written. The app drops messages into <workspace>/inbox/; the worker exits after
KB_CHAT_IDLE seconds (default 900) without messages and is started again on demand."""
import asyncio, json, os, signal, subprocess, sys, time
from pathlib import Path
from claude_agent_sdk import ClaudeSDKClient
from . import job as J, store

IDLE = int(os.environ.get("KB_CHAT_IDLE") or 900)

def alive(ws: Path) -> bool:
    try:
        os.kill(int(Path(ws / "chatd.pid").read_text()), 0)
        return True
    except (OSError, ValueError):
        return False

def send(ws: Path, job: dict):
    """Called by the app: queue one chat message and make sure a worker is there to answer it."""
    box = ws / "inbox"
    box.mkdir(exist_ok=True)
    store.write_json(box / f"{time.time_ns()}.json", job)
    if not alive(ws):
        subprocess.Popen([sys.executable, "-m", "kbstudio.chatd", str(ws)], cwd=store.APP,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)

def stop(ws: Path):
    try:
        os.kill(int(Path(ws / "chatd.pid").read_text()), signal.SIGTERM)
    except (OSError, ValueError):
        pass

async def serve(ws: Path):
    repo = Path(store.read_json(ws / "meta.json", {})["repo"])
    pidfile, client, client_model, last = ws / "chatd.pid", None, None, time.time()
    pidfile.write_text(str(os.getpid()))

    async def ask(prompt, session):
        nonlocal client, client_model
        if os.environ.get("KB_FAKE_AGENT"):
            return await asyncio.to_thread(J.run_claude, ws, repo, prompt, session, True)
        with open(ws / "job.log", "a") as log:
            if client is not None and client_model != J.model_for(ws):
                await client.disconnect()          # the user switched model: reconnect and resume the session
                client = None
            if client is None:
                client_model = J.model_for(ws)
                client = ClaudeSDKClient(J.options(ws, repo, session, chat=True))
                await client.connect()
            await client.query(prompt)
            stream, result = J.Stream(ws, log), None

            async def read():
                nonlocal result
                async for msg in client.receive_response():
                    result = stream.feed(msg) or result
            await asyncio.wait_for(read(), J.TIMEOUT)
        if not result or result.is_error:
            raise RuntimeError(f"Claude run failed: {(result and result.result) or 'no result; see the log'}")
        return result.session_id or session, result.result or ""

    try:
        while ws.exists():
            files = sorted((ws / "inbox").glob("*.json"))
            if not files:
                if time.time() - last > IDLE:
                    pidfile.unlink(missing_ok=True)
                    await asyncio.sleep(0.3)
                    if not list((ws / "inbox").glob("*.json")):
                        break
                    pidfile.write_text(str(os.getpid()))
                    last = time.time()
                await asyncio.sleep(0.2)
                continue
            job = store.read_json(files[0], {})
            files[0].unlink()
            status = {**job, "status": "running", "pid": os.getpid(), "started": store.now(),
                      "step": "Claude is reading code to answer"}
            store.write_json(ws / "status.json", status)
            (ws / "job.log").write_text("")
            (ws / "live.md").write_text("")
            try:
                await J.chat_turn(ws, repo, job, ask)
                status.update(status="done", step="Done")
            except Exception as exc:  # shown in the chat
                client = None                      # start a fresh connection next time
                status.update(status="failed", step="Failed", error=str(exc))
                store.post(ws, "assistant", f"⚠️ Sorry, that did not finish: {exc}")
            finally:
                (ws / "live.md").unlink(missing_ok=True)
                store.write_json(ws / "status.json", status)
                store.touch(ws)
                store.archive(ws, job, status)
                last = time.time()
    finally:
        if client is not None:
            try:
                await client.disconnect()
            except Exception:  # noqa: BLE001
                pass
        if pidfile.exists() and pidfile.read_text() == str(os.getpid()):
            pidfile.unlink(missing_ok=True)

if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    asyncio.run(serve(Path(sys.argv[1])))
