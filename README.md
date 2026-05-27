# Teams Investment Bot

This is a small proof-of-concept bot for a live Microsoft Teams meeting. It watches captions and chat, detects when the bot is called, asks a local LLM service for a response, and posts the reply into Teams chat.

## What You Need

- Windows PowerShell
- Python 3.11+
- `uv`
- Google Chrome
- A Microsoft Teams account
- Optional: an OpenAI API key

## Setup

Install dependencies:

```powershell
uv sync
```

Install Playwright's browser support if needed:

```powershell
uv run playwright install
```

Create a local `.env` file from `.env.example`:

```powershell
Copy-Item .env.example .env
```

Edit `.env` and set your own key:

```text
OPENAI_API_KEY=your_key_here
OPENAI_MODEL=gpt-5.4-mini
```

If you do not set `OPENAI_API_KEY`, the app still runs with a local fallback reply.

## Start Chrome for CDP

Close existing Chrome windows first, then launch Chrome with remote debugging:

```powershell
& "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir="$env:TEMP\teams-bot-chrome"
```

In that Chrome window:

1. Sign into Teams.
2. Join the Teams meeting.
3. Open the meeting chat panel.
4. Turn on live captions if you want spoken prompts to trigger the bot.

## Start the Local LLM Service

Open a second PowerShell window in this folder:

```powershell
uv run uvicorn llm_service:app --host 127.0.0.1 --port 8000
```

Optional health check:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

## Start the Teams Watcher

Open a third PowerShell window in this folder:

```powershell
uv run python main.py --cdp-url http://127.0.0.1:9222 --watch-live --respond-live --events-file teams_events.jsonl
```

Now ask something in Teams chat or captions with the word `bot`, for example:

```text
Hey bot, what do you think about India equities?
```

The watcher should call the local service and post the answer into Teams chat.

## Useful Options

Change the bot trigger name:

```powershell
uv run python main.py --cdp-url http://127.0.0.1:9222 --watch-live --respond-live --bot-name assistant
```

Ignore messages from the bot account:

```powershell
uv run python main.py --cdp-url http://127.0.0.1:9222 --watch-live --respond-live --bot-speaker "Bot Operator"
```

Capture current captions without responding:

```powershell
uv run python main.py --cdp-url http://127.0.0.1:9222 --capture-live-captions
```

Watch captions and chat without posting replies:

```powershell
uv run python main.py --cdp-url http://127.0.0.1:9222 --watch-live
```

## Files

- `main.py`: Teams browser watcher and chat responder.
- `llm_service.py`: local FastAPI reply service.
- `architecture.md`: technical architecture and demo shape.
- `.env.example`: example environment file.
- `pyproject.toml` and `uv.lock`: dependency definition and lockfile.

## Safety

Do not share your `.env` file. It is ignored by git and is not needed in the shared package.
