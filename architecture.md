# Architecture

This project is a small Microsoft Teams meeting bot proof of concept. It watches a live Teams meeting, detects when the bot is mentioned, sends recent meeting context to a local LLM service, and posts the answer back into Teams chat.

## Final Demo Version

The working demo used an already-open, signed-in Chrome session with the Teams meeting joined manually. The Python watcher connected to that browser through Chrome DevTools Protocol (CDP), read the Teams DOM, and typed replies into the meeting chat composer.

```text
+-----------------------------+
| Signed-in Chrome            |
| Teams meeting already open  |
| captions + chat visible     |
+-------------+---------------+
              |
              | Chrome CDP
              v
+-----------------------------+
| main.py                     |
| Playwright watcher          |
| reads captions + chat       |
| detects bot mentions        |
| keeps recent context        |
+-------------+---------------+
              |
              | HTTP POST /reply
              v
+-----------------------------+
| llm_service.py              |
| local FastAPI service       |
| OpenAI Responses API        |
| local fallback if no key    |
+-------------+---------------+
              |
              | reply text
              v
+-----------------------------+
| main.py                     |
| finds Teams chat composer   |
| types reply and sends it    |
+-------------+---------------+
              |
              v
+-----------------------------+
| Teams chat                  |
| answer appears live         |
+-----------------------------+
```

## Components

### Teams Browser Session

- A human signs into Teams in Chrome.
- The meeting is opened manually.
- Live captions and the chat panel should be visible.
- Chrome must be launched with remote debugging enabled so Playwright can attach over CDP.

### `main.py`

`main.py` is the browser watcher.

It can:

- attach to an existing Chrome instance with `--cdp-url`
- locate the live Teams tab
- read live captions from Teams caption DOM nodes
- read meeting chat messages from Teams chat DOM nodes
- detect bot mentions in captions or chat
- gather recent caption and chat context
- call a local reply endpoint
- type the returned reply into the Teams chat composer
- write observed events to a JSONL log

The demo command was:

```powershell
uv run python main.py --cdp-url http://127.0.0.1:9222 --watch-live --respond-live --events-file teams_events.jsonl
```

### `llm_service.py`

`llm_service.py` is the local FastAPI service.

It exposes:

- `GET /health`
- `POST /reply`

`POST /reply` receives:

- the triggering caption or chat message
- recent caption context
- current chat context

If `OPENAI_API_KEY` is set, it calls the OpenAI Responses API. If no key is set, it returns a simple local fallback reply so the browser automation can still be tested.

The demo service command was:

```powershell
uv run uvicorn llm_service:app --host 127.0.0.1 --port 8000
```

## Data Flow

```text
Teams captions/chat
  -> Playwright DOM polling
  -> mention detection
  -> recent context builder
  -> local FastAPI /reply
  -> OpenAI Responses API or fallback
  -> Playwright chat composer automation
  -> Teams chat message
```

## Trigger Behavior

- Default bot name: `bot`
- Chat messages only trigger if they are recent.
- Caption triggers wait until the spoken caption line has stayed stable briefly.
- Messages from the bot account can be ignored with `--bot-speaker`.

## Main Technologies

- Python 3.11+
- uv for environment and dependency management
- Playwright for browser automation
- Chrome DevTools Protocol for attaching to a real signed-in Chrome session
- FastAPI and Uvicorn for the local LLM service
- OpenAI Responses API for generated replies
- JSONL for local event logging

## Known Constraints

- This depends on Teams web DOM structure, which may change.
- A signed-in browser session is needed to post messages reliably.
- The user must open Teams, join the meeting, and make captions/chat visible.
- This is a proof of concept, not a production Teams bot with Graph permissions.
