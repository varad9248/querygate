import re
from typing import Iterable

from app.retrieval.search import RetrievedChunk
from app.schemas.sdui import CitationItem

# Matches bracketed citations containing one or more comma-separated IDs, e.g.
# [550e8400-e29b-41d4-a716-446655440000] or [id1, id2, fake-chunk-id],
# ignoring markdown link brackets followed by '('.
CITATION_PATTERN = re.compile(
    r"\[([A-Za-z0-9][A-Za-z0-9_-]{3,}(?:\s*,\s*[A-Za-z0-9][A-Za-z0-9_-]{3,})*)\](?!\()"
)


def extract_cited_ids(text: str) -> list[str]:
    """Return unique cited chunk IDs in order of first appearance (handles comma-separated lists)."""
    seen: set[str] = set()
    ordered: list[str] = []
    for match in CITATION_PATTERN.finditer(text):
        for raw_id in match.group(1).split(","):
            cid = raw_id.strip()
            if cid and cid not in seen:
                seen.add(cid)
                ordered.append(cid)
    return ordered


def verify_citations(
    answer_text: str,
    retrieved_chunks: Iterable[RetrievedChunk],
    snippet_max_chars: int = 280,
) -> tuple[list[CitationItem], list[str]]:
    """Verify inline [chunk_id] references against the user's retrieved top-K chunks.

    Returns (verified_citations, dropped_hallucinated_ids).
    """
    chunk_map = {str(chunk.chunk_id): chunk for chunk in retrieved_chunks}
    cited_ids = extract_cited_ids(answer_text)

    verified: list[CitationItem] = []
    dropped: list[str] = []

    for cid in cited_ids:
        chunk = chunk_map.get(cid)
        if chunk is None:
            dropped.append(cid)
            continue

        snippet = chunk.content.strip().replace("\n", " ")
        if len(snippet) > snippet_max_chars:
            snippet = snippet[: snippet_max_chars - 1].rstrip() + "…"

        verified.append(
            CitationItem(
                chunk_id=cid,
                document_id=str(chunk.document_id),
                title=chunk.title,
                source_filename=chunk.source_filename,
                snippet=snippet,
                score=round(float(chunk.score), 4),
            )
        )

    return verified, dropped
