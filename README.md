# Teams Investment Bot

## For Humans

A proof-of-concept bot for live Microsoft Teams meetings that watches live captions and chat, detects when it is addressed, asks a local LLM service for an answer, and posts the reply back into Teams chat.

```text
Teams meeting (Chrome CDP)
  → main.py watches live captions + chat for trigger ("bot")
  → calls local FastAPI service (llm_service.py)
  → posts reply into Teams meeting chat
```

**How it is put together:**
- **Browser automation over CDP:** Connects Playwright to an authenticated Chrome window running Microsoft Teams—no bot registration or Graph API app needed.
- **Local FastAPI reply service:** `llm_service.py` calls OpenAI (`gpt-5.4-mini` by default) or returns a local fallback reply if `OPENAI_API_KEY` is unset.
- **Flexible triggers & modes:** Customize `--bot-name`, ignore the bot's own messages (`--bot-speaker`), or run read-only (`--watch-live` / `--capture-live-captions`).
- **Architecture notes:** See [architecture.md](./architecture.md) for the deeper design and demo shape.

## For Agents

Want exact `uv` setup, Chrome CDP launch flags, FastAPI/watcher commands, and CLI options?

👉 Read **[AGENT_REPLICATE.md](./AGENT_REPLICATE.md)**
