"""Multi-turn contextual query rewriting via the official google-genai SDK."""

from __future__ import annotations

import asyncio
import logging
from typing import Literal

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from app.core.config import get_settings

logger = logging.getLogger("querygate.rewriter")

REWRITE_TIMEOUT_SECONDS = 5.0

REWRITE_SYSTEM_INSTRUCTION = (
    "You rewrite a user's follow-up question into a single standalone, self-contained "
    "search query for an enterprise handbook retriever. Resolve pronouns and references "
    "like 'it', 'that', 'they', 'what about', using ONLY the provided conversation history. "
    "Preserve key technical nouns, acronyms, and numbers. "
    "Output ONLY the rewritten query text—no quotes, no explanation, no preamble."
)


class ChatHistoryTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=1000)


def _format_history(history: list[ChatHistoryTurn], max_turns: int = 4) -> str:
    # Each turn is up to 2 messages (user + assistant)
    recent = history[-(max_turns * 2) :]
    lines = []
    for msg in recent:
        label = "User" if msg.role == "user" else "Assistant"
        snippet = msg.content.strip().replace("\n", " ")
        if len(snippet) > 400:
            snippet = snippet[:397].rstrip() + "…"
        lines.append(f"{label}: {snippet}")
    return "\n".join(lines)


async def rewrite_query_with_history(
    query: str,
    history: list[ChatHistoryTurn],
    timeout_seconds: float = REWRITE_TIMEOUT_SECONDS,
) -> str:
    """Rewrite a follow-up query into a standalone search query using Gemini (5s timeout)."""
    if not history:
        return query.strip()

    settings = get_settings()
    if not settings.gemini_api_key:
        return query.strip()

    client = genai.Client(api_key=settings.gemini_api_key)
    prompt = (
        f"Conversation history:\n{_format_history(history)}\n\n"
        f"Follow-up question: {query.strip()}\n\n"
        "Standalone search query:"
    )

    try:
        coro = client.aio.models.generate_content(
            model=settings.gemini_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=REWRITE_SYSTEM_INSTRUCTION,
            ),
        )
        response = await asyncio.wait_for(coro, timeout=timeout_seconds)
        rewritten = (getattr(response, "text", None) or "").strip().strip('"').strip("'")
        if not rewritten or len(rewritten) > 400:
            return query.strip()
        return rewritten
    except asyncio.TimeoutError:
        logger.warning("Query rewrite timed out after %.1fs; falling back to original query", timeout_seconds)
        return query.strip()
    except Exception:
        logger.exception("Query rewrite failed; falling back to original query")
        return query.strip()
