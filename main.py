from __future__ import annotations

import argparse
import json
import re
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from textwrap import dedent
from time import sleep, time
from urllib.error import URLError
from urllib.request import Request, urlopen

from playwright.sync_api import Error, TimeoutError, sync_playwright

DEFAULT_MEETING_URL_FILE = Path("meeting_url.txt")
DEFAULT_TEAMS_HOME_URL = "https://teams.live.com/v2/"
DEFAULT_CDP_URL = "http://127.0.0.1:9222"

JS_DOM_SNAPSHOT = dedent(
    """
    () => {
      const interestingWords = [
        "caption",
        "captions",
        "transcript",
        "subtitle",
        "subtitles",
        "chat",
        "message"
      ];

      const nodes = Array.from(document.querySelectorAll("body *"));
      const results = [];

      for (const node of nodes) {
        const text = (node.innerText || node.textContent || "").replace(/\\s+/g, " ").trim();
        const aria = (node.getAttribute("aria-label") || "").trim();
        const role = (node.getAttribute("role") || "").trim();
        const testId = (node.getAttribute("data-tid") || node.getAttribute("data-testid") || "").trim();
        const placeholder = (node.getAttribute("placeholder") || "").trim();
        const contentEditable = (node.getAttribute("contenteditable") || "").trim();
        const value = "value" in node && typeof node.value === "string" ? node.value.trim() : "";
        const combined = `${node.tagName} ${aria} ${role} ${testId} ${placeholder} ${text} ${value}`.toLowerCase();
        const isPotentialInput =
          node.tagName === "INPUT" ||
          node.tagName === "TEXTAREA" ||
          contentEditable === "true" ||
          role === "textbox";

        if (!text && !isPotentialInput) continue;
        if (!isPotentialInput && !interestingWords.some((word) => combined.includes(word))) continue;

        results.push({
          tag: node.tagName.toLowerCase(),
          aria,
          role,
          testId,
          placeholder,
          contentEditable,
          value: value.slice(0, 200),
          disabled: Boolean(node.disabled),
          text: text.slice(0, 500),
        });
      }

      return results.slice(0, 200);
    }
    """
)

JS_LIVE_CAPTIONS = dedent(
    """
    () => {
      const textNodes = Array.from(document.querySelectorAll('[data-tid="closed-caption-text"]'));

      return textNodes
        .map((textNode, idx) => {
          const captionText = (textNode.innerText || textNode.textContent || "").replace(/\\s+/g, " ").trim();
          if (!captionText) return null;

          const ancestors = [
            textNode,
            textNode.parentElement,
            textNode.parentElement?.parentElement,
            textNode.parentElement?.parentElement?.parentElement,
          ].filter(Boolean);

          let rowText = "";
          for (const node of ancestors) {
            const candidate = (node.innerText || node.textContent || "").replace(/\\s+/g, " ").trim();
            if (candidate.length > rowText.length) {
              rowText = candidate;
            }
          }

          let speaker = "";

          if (rowText && rowText.endsWith(captionText)) {
            speaker = rowText.slice(0, rowText.length - captionText.length).trim();
          }
          if (speaker === captionText) {
            speaker = "";
          }

          return {
            captionId: `caption-${idx}`,
            speaker,
            text: captionText,
            rawText: rowText || captionText,
          };
        })
        .filter(Boolean);
    }
    """
)

JS_CHAT_MESSAGES = dedent(
    """
    () => {
      const items = Array.from(document.querySelectorAll('[data-tid="chat-pane-item"]'));

      return items
        .map((item) => {
          const rawText = (item.innerText || item.textContent || "").replace(/\\s+/g, " ").trim();
          if (!rawText) return null;

          const headingNode = item.querySelector('[role="heading"]');
          const headingText = headingNode
            ? (headingNode.innerText || headingNode.textContent || "").replace(/\\s+/g, " ").trim()
            : "";

          const messageNode = item.querySelector('[data-tid="chat-pane-message"]');
          const messageText = messageNode
            ? (messageNode.innerText || messageNode.textContent || "").replace(/\\s+/g, " ").trim()
            : "";

          const timeNode = item.querySelector('time');
          const timestamp = timeNode ? (timeNode.getAttribute('datetime') || '').trim() : '';
          const timestampLabel = timeNode ? (timeNode.getAttribute('aria-label') || '').trim() : '';
          const timestampText = timeNode
            ? (timeNode.innerText || timeNode.textContent || "").replace(/\\s+/g, " ").trim()
            : "";

          let speaker = "";
          if (headingText.includes(" by ")) {
            speaker = headingText.split(" by ").pop().trim();
          }

          if (!speaker && !messageText) {
            return null;
          }

          return {
            speaker,
            text: messageText || headingText || rawText,
            rawText,
            timestamp,
            timestampLabel,
            timestampText,
          };
        })
        .filter(Boolean);
    }
    """
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Open a Teams meeting in Playwright and capture likely transcript/chat DOM nodes."
    )
    parser.add_argument("--url", help="Teams meeting URL to open.")
    parser.add_argument(
        "--cdp-url",
        default="",
        help="Attach to an already-open Chrome instance over CDP instead of launching a new browser.",
    )
    parser.add_argument(
        "--capture-live-captions",
        action="store_true",
        help="Capture the current live captions from the open Teams page.",
    )
    parser.add_argument(
        "--watch-live",
        action="store_true",
        help="Continuously watch live captions and chat messages from the current Teams page.",
    )
    parser.add_argument(
        "--respond-live",
        action="store_true",
        help="When the bot is mentioned in captions or chat, call the local LLM endpoint and post its reply.",
    )
    parser.add_argument(
        "--login-first",
        action="store_true",
        help="Open Teams first so you can sign in before navigating to the meeting URL.",
    )
    parser.add_argument(
        "--login-url",
        default="https://teams.live.com",
        help="URL to open for the manual sign-in step when --login-first is used.",
    )
    parser.add_argument(
        "--teams-home-url",
        default=DEFAULT_TEAMS_HOME_URL,
        help="Teams URL to open after sign-in so the signed-in session can settle before opening the meeting.",
    )
    parser.add_argument(
        "--browser",
        choices=("chrome", "chromium"),
        default="chrome",
        help="Browser engine to use. Default is installed Chrome.",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run the browser in headless mode and skip interactive prompts.",
    )
    parser.add_argument(
        "--profile-dir",
        help="Persistent browser profile directory. Defaults to a browser-specific folder.",
    )
    parser.add_argument(
        "--snapshot-file",
        default="dom_snapshot.txt",
        help="File to write the DOM matches into.",
    )
    parser.add_argument(
        "--events-file",
        default="teams_events.jsonl",
        help="JSONL file to append newly observed captions and chat messages to in watch mode.",
    )
    parser.add_argument(
        "--poll-seconds",
        type=float,
        default=1.0,
        help="Polling interval in seconds for watch mode.",
    )
    parser.add_argument(
        "--bot-name",
        default="bot",
        help="Bot name to listen for in captions and chat.",
    )
    parser.add_argument(
        "--bot-aliases",
        default="bot,@bot,investment bot,@investment bot",
        help="Comma-separated aliases that should trigger the bot.",
    )
    parser.add_argument(
        "--caption-context-words",
        type=int,
        default=500,
        help="Number of recent caption words to send to the LLM on trigger.",
    )
    parser.add_argument(
        "--llm-endpoint",
        default="http://127.0.0.1:8000/reply",
        help="Local FastAPI endpoint that accepts trigger text and recent context and returns a reply.",
    )
    parser.add_argument(
        "--self-speaker",
        default="Bot Operator",
        help="Speaker name for the bot account. Matching events will not trigger replies.",
    )
    parser.add_argument(
        "--trigger-cooldown-seconds",
        type=float,
        default=0.0,
        help="Legacy fallback cooldown for repeated triggers. Leave at 0 to rely on time-aware dedupe.",
    )
    parser.add_argument(
        "--recent-chat-seconds",
        type=float,
        default=60.0,
        help="Only respond to chat messages that are this recent according to the Teams message timestamp.",
    )
    parser.add_argument(
        "--caption-stable-seconds",
        type=float,
        default=2.5,
        help="Only respond to a caption line after it has stayed unchanged for this many seconds.",
    )
    parser.add_argument(
        "--wait-seconds",
        type=float,
        default=10,
        help="Seconds to wait before capturing the snapshot in headless mode.",
    )
    return parser.parse_args()


def resolve_meeting_url(cli_url: str | None) -> str:
    if cli_url:
        return cli_url
    return DEFAULT_MEETING_URL_FILE.read_text(encoding="utf-8").strip()


def resolve_profile_dir(cli_profile_dir: str | None, browser: str) -> Path:
    if cli_profile_dir:
        return Path(cli_profile_dir)
    return Path(f".playwright-profile-{browser}")


def write_snapshot(path: Path, current_url: str, entries: list[dict]) -> None:
    lines = [f"URL: {current_url}", f"Matches: {len(entries)}", ""]
    for index, entry in enumerate(entries, start=1):
        lines.append(
            f"[{index}] tag={entry['tag']} role={entry['role']} aria={entry['aria']} "
            f"testId={entry['testId']} placeholder={entry['placeholder']} "
            f"contentEditable={entry['contentEditable']} disabled={entry['disabled']}"
        )
        if entry["value"]:
            lines.append(f"value={entry['value']}")
        if entry["text"]:
            lines.append(entry["text"])
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def write_captions_snapshot(path: Path, current_url: str, captions: list[dict]) -> None:
    lines = [f"URL: {current_url}", f"Captions: {len(captions)}", ""]
    for index, caption in enumerate(captions, start=1):
        lines.append(f"[{index}] speaker={caption['speaker']}")
        lines.append(caption["text"])
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def append_event(path: Path, event: dict) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=True) + "\n")


def render_context_line(event: dict) -> str:
    speaker = event.get("speaker", "").strip()
    text = event.get("text", "").strip()
    source = event.get("source", "").strip()
    prefix = f"[{source}]"
    if speaker:
        return f"{prefix} {speaker}: {text}"
    return f"{prefix} {text}"


def wait_for_page_to_settle(page) -> None:
    page.wait_for_load_state("domcontentloaded")
    try:
        page.wait_for_load_state("networkidle", timeout=5000)
    except TimeoutError:
        pass
    page.wait_for_timeout(1000)


def capture_dom_snapshot(page) -> tuple[str, list[dict]]:
    last_error: Error | None = None

    for _ in range(2):
        wait_for_page_to_settle(page)
        try:
            return page.url, page.evaluate(JS_DOM_SNAPSHOT)
        except Error as exc:
            last_error = exc
            if "Execution context was destroyed" not in str(exc):
                raise
            page.wait_for_timeout(1500)

    assert last_error is not None
    raise last_error


def capture_live_captions(page) -> tuple[str, list[dict]]:
    wait_for_page_to_settle(page)
    return page.url, page.evaluate(JS_LIVE_CAPTIONS)


def capture_chat_messages(page) -> tuple[str, list[dict]]:
    wait_for_page_to_settle(page)
    return page.url, page.evaluate(JS_CHAT_MESSAGES)


def get_target_page_from_browser(browser) -> object:
    if not browser.contexts:
        raise RuntimeError("No browser contexts found on the CDP connection.")

    all_pages = []
    for context in browser.contexts:
        all_pages.extend(context.pages)

    if not all_pages:
        raise RuntimeError("No open pages found in the connected browser context.")

    for page in all_pages:
        if "teams.live.com" in page.url:
            return page

    return all_pages[0]


def normalize_event_key(source: str, item: dict) -> str:
    caption_id = item.get("captionId", "").strip() or item.get("caption_id", "").strip()
    speaker = item.get("speaker", "").strip()
    text = item.get("text", "").strip()
    timestamp = item.get("timestamp", "").strip()
    normalized_speaker = normalize_trigger_text(speaker)
    normalized_text = normalize_trigger_text(text)
    return f"{source}|{caption_id}|{normalized_speaker}|{normalized_text}|{timestamp}"


def normalize_trigger_text(text: str) -> str:
    normalized = text.strip().lower()
    normalized = re.sub(r"[^a-z0-9\s]", " ", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def parse_aliases(bot_name: str, aliases_text: str) -> list[str]:
    aliases = [bot_name.strip().lower()] if bot_name.strip() else []
    aliases.extend(part.strip().lower() for part in aliases_text.split(",") if part.strip())
    deduped = []
    for alias in aliases:
        if alias and alias not in deduped:
            deduped.append(alias)
    return deduped


def event_mentions_bot(event: dict, aliases: list[str]) -> bool:
    raw_text = event.get("raw_text", "") or event.get("rawText", "")
    text = event.get("text", "").strip().lower()
    combined_text = f"{raw_text} {event.get('text', '')}".strip().lower()
    if not text or not aliases:
        return False

    if "?" in raw_text or "?" in event.get("text", ""):
        return True

    for alias in aliases:
        escaped = re.escape(alias.lower())
        if re.search(rf"(^|\W){escaped}($|\W)", combined_text):
            return True

    return False


def is_self_event(event: dict, self_speaker: str) -> bool:
    speaker = event.get("speaker", "").strip().lower()
    return bool(self_speaker.strip()) and speaker == self_speaker.strip().lower()


def trigger_fingerprint(event: dict) -> str:
    speaker = event.get("speaker", "").strip().lower()
    text = normalize_trigger_text(event.get("text", ""))
    return f"{event.get('source', '')}|{speaker}|{text}"


def is_similar_trigger(current: str, previous: str) -> bool:
    if not current or not previous:
        return False
    return current == previous or current in previous or previous in current


def parse_timestamp_to_epoch(timestamp: str) -> float | None:
    cleaned = timestamp.strip()
    if not cleaned:
        return None
    try:
        return datetime.fromisoformat(cleaned.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def is_recent_chat_event(event: dict, max_age_seconds: float, now: float) -> bool:
    if max_age_seconds <= 0:
        return True
    timestamp = parse_timestamp_to_epoch(event.get("timestamp", ""))
    if timestamp is None:
        return True
    return now - timestamp <= max_age_seconds


def should_skip_answer(
    event: dict,
    answered_fingerprints: deque[str],
    trigger_cooldown_seconds: float,
    handled_trigger_times: dict[str, float],
    now: float,
) -> bool:
    fingerprint = trigger_fingerprint(event)
    if any(is_similar_trigger(fingerprint, prior) for prior in answered_fingerprints):
        return True

    if trigger_cooldown_seconds > 0:
        last_handled_at = handled_trigger_times.get(fingerprint, 0.0)
        if now - last_handled_at < trigger_cooldown_seconds:
            return True

    return False


def build_caption_context(caption_history: deque[str], max_words: int) -> str:
    words_left = max_words
    chosen_lines: list[str] = []

    for line in reversed(caption_history):
        line_words = line.split()
        if not line_words:
            continue
        if words_left <= 0:
            break
        if len(line_words) <= words_left:
            chosen_lines.append(line)
            words_left -= len(line_words)
        else:
            chosen_lines.append(" ".join(line_words[-words_left:]))
            words_left = 0

    chosen_lines.reverse()
    return "\n".join(chosen_lines)


def build_chat_context(page) -> str:
    _, messages = capture_chat_messages(page)
    lines = [render_context_line({"source": "chat", **message}) for message in messages if message.get("text", "").strip()]
    return "\n".join(lines)


def call_llm_endpoint(endpoint: str, trigger_event: dict, caption_context: str, chat_context: str) -> str:
    payload = {
        "trigger": trigger_event,
        "caption_context": caption_context,
        "chat_context": chat_context,
    }
    request = Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=30) as response:
        body = json.loads(response.read().decode("utf-8"))
    return str(body.get("reply", "")).strip()


def post_reply_to_teams(page, reply: str) -> None:
    if not reply:
        return

    textbox = page.get_by_role("textbox", name="Type a message")
    textbox.fill(reply)
    page.get_by_role("button", name="Send (Ctrl+Enter)").click()


def watch_live_teams(
    page,
    events_file: Path,
    poll_seconds: float,
    *,
    respond_live: bool,
    bot_name: str,
    bot_aliases: str,
    caption_context_words: int,
    llm_endpoint: str,
    self_speaker: str,
    trigger_cooldown_seconds: float,
    recent_chat_seconds: float,
    caption_stable_seconds: float,
) -> None:
    seen_keys: set[str] = set()
    handled_trigger_times: dict[str, float] = {}
    answered_fingerprints: deque[str] = deque(maxlen=200)
    caption_history: deque[str] = deque(maxlen=400)
    active_captions: dict[str, dict] = {}
    aliases = parse_aliases(bot_name, bot_aliases)
    events_file.parent.mkdir(parents=True, exist_ok=True)

    print(f"Watching Teams captions and chat continuously. Writing events to {events_file.resolve()}")
    if respond_live:
        print(
            f"Bot mentions will call {llm_endpoint} "
            f"with the latest {caption_context_words} caption words and the current full chat thread."
        )
    print("Press Ctrl+C to stop.")

    try:
        while True:
            now = time()
            current_url, captions = capture_live_captions(page)
            current_caption_ids: set[str] = set()
            for caption in captions:
                key = normalize_event_key("caption", caption)
                if key in seen_keys:
                    event = {
                        "source": "caption",
                        "caption_id": caption.get("captionId", ""),
                        "speaker": caption.get("speaker", ""),
                        "text": caption.get("text", ""),
                        "raw_text": caption.get("rawText", ""),
                        "url": current_url,
                        "seen_at": now,
                    }
                else:
                    seen_keys.add(key)
                    event = {
                        "source": "caption",
                        "caption_id": caption.get("captionId", ""),
                        "speaker": caption.get("speaker", ""),
                        "text": caption.get("text", ""),
                        "raw_text": caption.get("rawText", ""),
                        "url": current_url,
                        "seen_at": now,
                    }
                    append_event(events_file, event)
                    caption_history.append(render_context_line(event))
                    print(f"[caption] {event['speaker']}: {event['text']}")

                text_key = normalize_trigger_text(event["text"])
                caption_state_key = event.get("caption_id", "").strip() or normalize_trigger_text(event["speaker"]) or f"unknown-{text_key}"
                current_caption_ids.add(caption_state_key)
                state = active_captions.get(caption_state_key)
                if state is None or text_key != state["text_key"]:
                    active_captions[caption_state_key] = {
                        "event": event,
                        "text_key": text_key,
                        "first_seen_at": now,
                        "last_changed_at": now,
                        "last_seen_at": now,
                        "responded": False,
                    }
                else:
                    state["event"] = event
                    state["last_seen_at"] = now

            stale_caption_ids = [
                speaker_key
                for speaker_key, state in active_captions.items()
                if speaker_key not in current_caption_ids and now - state["last_seen_at"] > max(caption_stable_seconds * 2, 5.0)
            ]
            for speaker_key in stale_caption_ids:
                del active_captions[speaker_key]

            for state in list(active_captions.values()):
                event = state["event"]
                if state["responded"]:
                    continue
                if not event.get("text", "").strip():
                    continue
                if now - state["last_changed_at"] < caption_stable_seconds:
                    continue
                if is_self_event(event, self_speaker):
                    state["responded"] = True
                    continue
                if not event_mentions_bot(event, aliases):
                    state["responded"] = True
                    continue
                if should_skip_answer(
                    event,
                    answered_fingerprints,
                    trigger_cooldown_seconds,
                    handled_trigger_times,
                    now,
                ):
                    state["responded"] = True
                    continue

                fingerprint = trigger_fingerprint(event)
                handled_trigger_times[fingerprint] = now
                event = {
                    **event,
                    "responded_at": now,
                }
                if respond_live:
                    try:
                        reply = call_llm_endpoint(
                            llm_endpoint,
                            event,
                            build_caption_context(caption_history, caption_context_words),
                            build_chat_context(page),
                        )
                        if reply:
                            post_reply_to_teams(page, reply)
                            answered_fingerprints.append(fingerprint)
                            print(f"[reply] {reply}")
                    except URLError as exc:
                        print(f"[error] Failed to reach LLM endpoint: {exc}")
                state["responded"] = True

            current_url, messages = capture_chat_messages(page)
            for message in messages:
                key = normalize_event_key("chat", message)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                event = {
                    "source": "chat",
                    "speaker": message.get("speaker", ""),
                    "text": message.get("text", ""),
                    "raw_text": message.get("rawText", ""),
                    "timestamp": message.get("timestamp", ""),
                    "timestamp_label": message.get("timestampLabel", ""),
                    "timestamp_text": message.get("timestampText", ""),
                    "url": current_url,
                    "seen_at": now,
                }
                append_event(events_file, event)
                print(f"[chat] {event['speaker']}: {event['text']}")
                if not respond_live:
                    continue
                if is_self_event(event, self_speaker):
                    continue
                if not event_mentions_bot(event, aliases):
                    continue
                if not is_recent_chat_event(event, recent_chat_seconds, now):
                    continue
                if should_skip_answer(
                    event,
                    answered_fingerprints,
                    trigger_cooldown_seconds,
                    handled_trigger_times,
                    now,
                ):
                    continue

                fingerprint = trigger_fingerprint(event)
                handled_trigger_times[fingerprint] = now
                try:
                    reply = call_llm_endpoint(
                        llm_endpoint,
                        event,
                        build_caption_context(caption_history, caption_context_words),
                        build_chat_context(page),
                    )
                    if reply:
                        post_reply_to_teams(page, reply)
                        answered_fingerprints.append(fingerprint)
                        print(f"[reply] {reply}")
                except URLError as exc:
                    print(f"[error] Failed to reach LLM endpoint: {exc}")

            sleep(poll_seconds)
    except KeyboardInterrupt:
        print("Stopped live Teams watcher.")


def main() -> int:
    args = parse_args()
    snapshot_file = Path(args.snapshot_file)
    events_file = Path(args.events_file)
    cdp_url = args.cdp_url.strip()

    if cdp_url:
        print(f"Connecting to existing Chrome over CDP at {cdp_url}.")
        if args.watch_live:
            print("Watching live captions and chat from the current Teams page.")
        if args.respond_live:
            print("Bot mention responses are enabled.")
        elif args.capture_live_captions:
            print("Capturing live captions from the current Teams page.")
        else:
            print("Capturing a DOM snapshot from the current Teams page.")
    else:
        meeting_url = resolve_meeting_url(args.url)
        profile_dir = resolve_profile_dir(args.profile_dir, args.browser)
        profile_dir.mkdir(parents=True, exist_ok=True)

        print(f"Opening Teams meeting in {args.browser}.")
        if args.headless:
            print(f"Headless mode enabled. Waiting {args.wait_seconds} seconds before snapshot.")
        elif args.login_first:
            print("Sign in first, then continue to the meeting and open captions/chat if needed.")
        else:
            print("Log in, join the meeting, turn on captions/chat if needed, then come back here.")

        launch_kwargs = {
            "user_data_dir": str(profile_dir.resolve()),
            "headless": args.headless,
            "no_viewport": not args.headless,
            "args": [] if args.headless else ["--start-maximized"],
        }
        if args.browser == "chrome":
            launch_kwargs["channel"] = "chrome"

    with sync_playwright() as playwright:
        if cdp_url:
            browser = playwright.chromium.connect_over_cdp(cdp_url)
            page = get_target_page_from_browser(browser)
            if args.watch_live:
                watch_live_teams(
                    page,
                    events_file,
                    args.poll_seconds,
                    respond_live=args.respond_live,
                    bot_name=args.bot_name,
                    bot_aliases=args.bot_aliases,
                    caption_context_words=args.caption_context_words,
                    llm_endpoint=args.llm_endpoint,
                    self_speaker=args.self_speaker,
                    trigger_cooldown_seconds=args.trigger_cooldown_seconds,
                    recent_chat_seconds=args.recent_chat_seconds,
                    caption_stable_seconds=args.caption_stable_seconds,
                )
            elif args.capture_live_captions:
                current_url, captions = capture_live_captions(page)
                write_captions_snapshot(snapshot_file, current_url, captions)
            else:
                current_url, entries = capture_dom_snapshot(page)
                write_snapshot(snapshot_file, current_url, entries)
            if not args.watch_live:
                print(f"Snapshot saved to {snapshot_file.resolve()}")
            browser.close()
        else:
            context = playwright.chromium.launch_persistent_context(**launch_kwargs)
            page = context.pages[0] if context.pages else context.new_page()
            if args.login_first and not args.headless:
                page.goto(args.login_url, wait_until="domcontentloaded")
                input("Switch back to this terminal and press Enter after you have finished signing in: ")
                wait_for_page_to_settle(page)
                page.goto(args.teams_home_url, wait_until="domcontentloaded")
                input("Press Enter after the signed-in Teams home page is visible: ")
                wait_for_page_to_settle(page)

            page.goto(meeting_url, wait_until="domcontentloaded")

            if args.headless:
                page.wait_for_timeout(int(args.wait_seconds * 1000))
            else:
                input("Press Enter once the meeting is open and the relevant UI is visible: ")

            if args.watch_live:
                watch_live_teams(
                    page,
                    events_file,
                    args.poll_seconds,
                    respond_live=args.respond_live,
                    bot_name=args.bot_name,
                    bot_aliases=args.bot_aliases,
                    caption_context_words=args.caption_context_words,
                    llm_endpoint=args.llm_endpoint,
                    self_speaker=args.self_speaker,
                    trigger_cooldown_seconds=args.trigger_cooldown_seconds,
                    recent_chat_seconds=args.recent_chat_seconds,
                    caption_stable_seconds=args.caption_stable_seconds,
                )
            elif args.capture_live_captions:
                current_url, captions = capture_live_captions(page)
                write_captions_snapshot(snapshot_file, current_url, captions)
            else:
                current_url, entries = capture_dom_snapshot(page)
                write_snapshot(snapshot_file, current_url, entries)

            if not args.watch_live:
                print(f"Snapshot saved to {snapshot_file.resolve()}")
            if not args.headless and not args.watch_live:
                input("Press Enter to close the browser: ")
            context.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
