# KB Studio
Turns a local repository into a layered, reviewed knowledge base.

## Run
    pip install -r requirements.txt
    claude            # once, to install/sign in to Claude Code
    streamlit run app.py
Pick the Claude model (Fable 5.2, Opus 5.5, Sonnet 5.5, Haiku 5.5) per chat from the dropdown next to the repo path.
`KB_MODEL` sets the default for new chats, e.g. `KB_MODEL=claude-opus-5-5 streamlit run app.py`.

## Process standard
| Step | Who | Done by |
|---|---|---|
| Index repo | app | `kbstudio/indexer.py` (no LLM) |
| Overview | Claude | skill `kb-overview` |
| Automated checks, one repair pass | app | `kbstudio/validate.py` |
| Review comments | senior engineer | Chat |
| Recheck and revise | Claude | skill `kb-revise` |
| Approve | senior engineer | Document panel |
| Expand one topic | Claude | skill `kb-expand` |

Page format and writing rules: `.claude/skills/kb-standard/SKILL.md`.
To change the standard, edit that file (and `validate.py` if headings or limits change).

## Using it
- **Chat first.** The sidebar lists all past chats (like Claude); *New chat* starts another. Each chat has its own repo,
  documents, conversation and run history, and autosaves.
- **Repo path + Create KB** sit at the top of the chat. You can also just ask questions about the code first.
- **Docs appear beside the chat** (Document, Machine view, Expand, Runs). Download HTML (human) or Markdown/JSONL (machine).
- **Review happens in chat.** Type comments; Claude (via the Claude Agent SDK) edits the page, the automated checks
  re-run, and the page returns to draft until you press *Approve*. Questions are answered without changing anything.
- *Download this chat (.zip)* gives a portable archive. Every run's log and output is kept in `workspaces/<chat>/history/`.
- **Chat stays warm.** Each chat has one background worker that keeps a single Claude session open and streams
  replies as they are written. It stops after `KB_CHAT_IDLE` seconds (default 900) without messages and restarts on demand.
- Token controls: `KB_MODEL` (default claude-sonnet-5-5), `KB_EFFORT` (medium), `KB_MAX_TURNS` (60), `KB_EXPLORER_MODEL`.

## Demo tips
Generation takes a while on a real repo, so generate and approve the overview
beforehand. Live, show one review comment and one expansion.

## Limits
- Single user, one job per repository. No authentication; keep it on localhost.
- Code is sent to the model provider. Check your company policy.
- Developed and tested on Linux. Your own Claude Code permission settings also apply.
- Claude can read the repository and write only inside its workspace `kb/`.
  The secret-file rules are a safety net, not a guarantee.
- Diagrams load Mermaid from a CDN, so the browser needs internet access.
- Page length is enforced as 4000 words, used as a proxy for 10 pages.
- "Stale" covers files a page lists as sources, not newly added files.
- The reviewer name is recorded as typed; it is not verified.
