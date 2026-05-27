from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.request import Request, urlopen

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel

OPENAI_API_KEY_ENV = "OPENAI_API_KEY"
OPENAI_MODEL_ENV = "OPENAI_MODEL"
DEFAULT_OPENAI_MODEL = "gpt-5.4-mini"
OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
ENV_FILE = Path(__file__).with_name(".env")


def load_dotenv(path: Path) -> None:
    if not os.path.exists(path):
        return

    with path.open(encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, value = stripped.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


load_dotenv(ENV_FILE)


class TriggerEvent(BaseModel):
    source: str
    speaker: str = ""
    text: str
    raw_text: str = ""
    url: str = ""
    seen_at: float | None = None


class ReplyRequest(BaseModel):
    trigger: TriggerEvent
    caption_context: str = ""
    chat_context: str = ""


class ReplyResponse(BaseModel):
    reply: str


app = FastAPI(title="Microsoft Teams Bot LLM Service")


@app.get("/health")
def health() -> dict[str, str]:
    return {
        "status": "ok",
        "model": os.getenv(OPENAI_MODEL_ENV, DEFAULT_OPENAI_MODEL),
        "has_api_key": "yes" if os.getenv(OPENAI_API_KEY_ENV) else "no",
    }


def build_llm_input(request: ReplyRequest) -> str:
    speaker = request.trigger.speaker or "Unknown speaker"

    return (
        "Recent caption context:\n"
        f"{request.caption_context}\n\n"
        "Current chat thread:\n"
        f"{request.chat_context}\n\n"
        "Trigger event:\n"
        f"source={request.trigger.source}\n"
        f"speaker={speaker}\n"
        f"text={request.trigger.text}\n\n"
        "Respond as the meeting bot. Keep the reply concise, helpful, and suitable to send in Teams chat. "
        "Use plain text only. Do not use markdown, bullets with asterisks, bold, headings, or code formatting."
    )


def strip_markdown(text: str) -> str:
    cleaned = text.strip()
    cleaned = re.sub(r"\*\*(.*?)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"\*(.*?)\*", r"\1", cleaned)
    cleaned = re.sub(r"__(.*?)__", r"\1", cleaned)
    cleaned = re.sub(r"_(.*?)_", r"\1", cleaned)
    cleaned = re.sub(r"`([^`]*)`", r"\1", cleaned)
    cleaned = re.sub(r"^\s*[-*]\s+", "- ", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"^\s*#{1,6}\s*", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def call_openai_responses_api(request: ReplyRequest) -> str:
    api_key = os.getenv(OPENAI_API_KEY_ENV, "").strip()
    if not api_key:
        speaker = request.trigger.speaker or "Someone"
        return (
            f"{speaker}, I heard: {request.trigger.text} "
            "(OpenAI API key not set yet, so this is the local fallback reply.)"
        )

    model = os.getenv(OPENAI_MODEL_ENV, DEFAULT_OPENAI_MODEL).strip() or DEFAULT_OPENAI_MODEL
    payload = {
        "model": model,
        "reasoning": {"effort": "low"},
        "instructions": (
            "You are a concise Microsoft Teams bot in an investment meeting. "
            "You answer questions related to investment and market discussion. "
            "Reply directly to the latest user request using the provided meeting context. "
            "Keep the answer short and practical for a live chat. "
            "Return plain text only, with no markdown formatting."
        ),
        "input": build_llm_input(request),
    }

    http_request = Request(
        OPENAI_RESPONSES_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    with urlopen(http_request, timeout=60) as response:
        body = json.loads(response.read().decode("utf-8"))

    output_text = str(body.get("output_text", "")).strip()
    if output_text:
        return strip_markdown(output_text)

    for item in body.get("output", []):
        for content in item.get("content", []):
            text = str(content.get("text", "")).strip()
            if text:
                return strip_markdown(text)

    return strip_markdown("I could not generate a reply.")


@app.post("/reply", response_model=ReplyResponse)
def reply(request: ReplyRequest) -> ReplyResponse:
    return ReplyResponse(reply=call_openai_responses_api(request))


@app.exception_handler(Exception)
def handle_error(_: object, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=500, content={"error": str(exc)})
