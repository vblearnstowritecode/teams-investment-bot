# AGENT_REPLICATE.md — Teams Investment Bot

Exact instructions to install, launch Chrome CDP, start the local LLM service, and run the Teams meeting watcher.

## 1. Prerequisites

- Windows PowerShell
- Python 3.11+
- `uv`
- Google Chrome
- Microsoft Teams account
- Optional: OpenAI API key (if omitted, `llm_service.py` serves a local fallback reply)
- Dependencies (`pyproject.toml`): `fastapi>=0.116.0,<1.0.0`, `playwright>=1.53.0,<2.0.0`, `uvicorn>=0.35.0,<1.0.0`

## 2. Setup & Environment Variables

```powershell
git clone https://github.com/vblearnstowritecode/teams-investment-bot.git
cd teams-investment-bot
uv sync
uv run playwright install
Copy-Item .env.example .env
```

Edit `.env` (git-ignored; never commit):
```text
OPENAI_API_KEY=your_key_here
OPENAI_MODEL=gpt-5.4-mini
```

## 3. Run Commands (3 Windows)

### Window 1: Launch Chrome with CDP
Close existing Chrome windows first, then run:
```powershell
& "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir="$env:TEMP\teams-bot-chrome"
```
In that Chrome window: sign into Teams, join the meeting, open the meeting chat panel, and turn on live captions (if using spoken triggers).

### Window 2: Start Local LLM Service
```powershell
uv run uvicorn llm_service:app --host 127.0.0.1 --port 8000
```
Health check:
```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

### Window 3: Start Teams Watcher
```powershell
uv run python main.py --cdp-url http://127.0.0.1:9222 --watch-live --respond-live --events-file teams_events.jsonl
```
Test in Teams chat or captions: `Hey bot, what do you think about India equities?`

### Useful CLI Flags
- Custom trigger word: `--bot-name assistant`
- Ignore bot account messages: `--bot-speaker "Bot Operator"`
- Capture captions only: `--capture-live-captions`
- Watch without replying: `--watch-live` (omit `--respond-live`)

## 4. Key File Map

- `main.py` — Playwright CDP watcher for Teams captions/chat and live chat responder.
- `llm_service.py` — Local FastAPI server (`/health` and reply endpoint) backed by OpenAI or fallback.
- `architecture.md` — Technical architecture and demo shape notes.
- `.env.example` — Environment variable template (`OPENAI_API_KEY`, `OPENAI_MODEL`).
- `pyproject.toml` / `uv.lock` — Python dependency specification and lockfile.
