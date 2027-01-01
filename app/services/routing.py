"""Zero-LLM intent shortcuts and JWT-scoped access summary helpers."""

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Document
from app.schemas.auth import CurrentUser

# Entire normalized message must match a standalone greeting or thanks (never partial substring).
_GREETING_ONLY_RE = re.compile(
    r"^(?:hi|hello|hey|yo|good\s+(?:morning|afternoon|evening)|thanks|thank\s+you|bye|goodbye)$",
    re.IGNORECASE,
)

# Clear first-person questions strictly about the authenticated user's own access/roles/docs.
_MY_ACCESS_RE = re.compile(
    r"^(?:"
    r"what(?:\s+is|'s|\s+are)\s+my\s+(?:access(?:\s*list)?|roles?|permissions?|workspace)"
    r"|my\s+(?:access(?:\s*list)?|roles?|permissions?|workspace|documents|docs|files)"
    r"|which\s+(?:documents|docs|files)\s+can\s+i\s+(?:access|read|see|view)"
    r"|what\s+(?:documents|docs|files)\s+(?:can\s+i\s+(?:access|read|see|view)|do\s+i\s+have\s+access\s+to)"
    r"|what\s+permissions\s+do\s+i\s+have"
    r"|what\s+roles?\s+do\s+i\s+have"
    r"|which\s+workspace\s+am\s+i\s+in"
    r"|show(?:\s+me)?\s+my\s+(?:access(?:\s*list)?|roles?|permissions?|documents|docs|files)"
    r"|list\s+my\s+(?:access(?:\s*list)?|roles?|permissions?|documents|docs|files)"
    r")$",
    re.IGNORECASE,
)


def normalize_shortcut_text(query: str) -> str:
    """Lowercase, strip surrounding punctuation/whitespace, and collapse internal spaces."""
    cleaned = re.sub(r"[^\w\s']", " ", query.strip().lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def get_friendly_reply(query: str, workspace_id: str) -> str | None:
    normalized = normalize_shortcut_text(query)
    if not _GREETING_ONLY_RE.fullmatch(normalized):
        return None
    if normalized.startswith("thank"):
        return "You're welcome! Let me know if you need anything else from your workspace docs."
    if normalized in {"bye", "goodbye"}:
        return "Goodbye! Come back anytime you need help with your runbooks or policies."
    return (
        f"Hi! I'm QueryGate, your assistant for the {workspace_id} workspace. "
        "Ask me anything about your authorized runbooks, policies, or incidents—or ask me to create a ticket "
        "and I'll queue it for your approval."
    )


def is_my_access_query(query: str) -> bool:
    normalized = normalize_shortcut_text(query)
    return bool(_MY_ACCESS_RE.fullmatch(normalized))


async def get_readable_documents(db: AsyncSession, user: CurrentUser) -> list[tuple[str, str]]:
    stmt = (
        select(Document.title, Document.source_filename)
        .where(
            Document.workspace_id == user.workspace_id,
            Document.allowed_roles.overlap(user.roles),
        )
        .order_by(Document.title.asc())
    )
    return [(title, filename) for title, filename in (await db.execute(stmt)).all()]


async def build_my_access_reply(db: AsyncSession, user: CurrentUser) -> str:
    """Build an exact access summary strictly from verified JWT claims and SQL-filtered documents."""
    rows = await get_readable_documents(db, user)
    roles_text = ", ".join(sorted(user.roles))
    lines = [
        f"Workspace: {user.workspace_id}",
        f"Roles: {roles_text}",
        f"Accessible documents ({len(rows)}):",
    ]
    for title, filename in rows:
        lines.append(f"- {title} ({filename})")
    return "\n".join(lines)
