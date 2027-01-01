from dataclasses import dataclass
from functools import lru_cache
import re

from tokenizers import Tokenizer

from app.core.config import get_settings

SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")


@dataclass(frozen=True)
class Chunk:
    index: int
    content: str
    token_count: int


@lru_cache(maxsize=1)
def get_tokenizer(model_name: str | None = None) -> Tokenizer:
    resolved_model = model_name or get_settings().embedding_model
    tokenizer = Tokenizer.from_pretrained(resolved_model)
    # Disable automatic truncation so count_tokens always reports the TRUE length
    if hasattr(tokenizer, "no_truncation"):
        tokenizer.no_truncation()
    elif getattr(tokenizer, "truncation", None) is not None:
        tokenizer.truncation = None
    return tokenizer


def count_tokens(text: str, model_name: str | None = None) -> int:
    tokenizer = get_tokenizer(model_name)
    return len(tokenizer.encode(text, add_special_tokens=True).ids)


def _split_oversized_unit(
    text: str,
    max_tokens: int,
    overlap_tokens: int,
    tokenizer: Tokenizer,
) -> list[str]:
    """Split a single text unit whose token count exceeds max_tokens using exact token IDs."""
    # Reserve 2 tokens for [CLS] and [SEP] added during model encoding
    content_budget = max(1, max_tokens - 2)
    step = max(1, content_budget - overlap_tokens)
    token_ids = tokenizer.encode(text, add_special_tokens=False).ids

    pieces: list[str] = []
    start = 0
    while start < len(token_ids):
        end = min(start + content_budget, len(token_ids))
        piece = tokenizer.decode(token_ids[start:end], skip_special_tokens=True).strip()
        if piece:
            # Guard against decode/re-encode BPE boundary drift pushing count over max_tokens
            while piece and len(tokenizer.encode(piece, add_special_tokens=True).ids) > max_tokens:
                end -= 1
                piece = tokenizer.decode(token_ids[start:end], skip_special_tokens=True).strip()
            if piece:
                pieces.append(piece)
        if end >= len(token_ids):
            break
        start += step
    return pieces


def _expand_to_units(
    text: str,
    target_tokens: int,
    max_tokens: int,
    overlap_tokens: int,
    tokenizer: Tokenizer,
) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text.strip()) if p.strip()]
    units: list[str] = []
    for para in paragraphs:
        if len(tokenizer.encode(para, add_special_tokens=True).ids) <= target_tokens:
            units.append(para)
            continue

        sentences = [s.strip() for s in SENTENCE_SPLIT_RE.split(para) if s.strip()]
        for sent in sentences:
            if len(tokenizer.encode(sent, add_special_tokens=True).ids) <= max_tokens:
                units.append(sent)
            else:
                units.extend(_split_oversized_unit(sent, max_tokens, overlap_tokens, tokenizer))
    return units


def _take_tail_overlap(
    text: str,
    overlap_tokens: int,
    tokenizer: Tokenizer,
) -> str:
    if overlap_tokens <= 0:
        return ""
    ids = tokenizer.encode(text, add_special_tokens=False).ids
    if not ids:
        return ""
    tail_ids = ids[-overlap_tokens:]
    return tokenizer.decode(tail_ids, skip_special_tokens=True).strip()


def chunk_text(
    text: str,
    target_tokens: int | None = None,
    max_tokens: int | None = None,
    overlap_tokens: int | None = None,
    model_name: str | None = None,
) -> list[Chunk]:
    """Chunk text using the actual BAAI/bge-small-en-v1.5 tokenizer.

    Every returned chunk is guaranteed to have 1 <= token_count <= max_tokens (<= 400).
    """
    settings = get_settings()
    target = target_tokens if target_tokens is not None else settings.chunk_target_tokens
    maximum = max_tokens if max_tokens is not None else settings.chunk_max_tokens
    overlap = overlap_tokens if overlap_tokens is not None else settings.chunk_overlap_tokens

    if maximum > 400:
        raise ValueError("chunk_max_tokens must not exceed 400 per QueryGate specification")
    if target > maximum:
        target = maximum

    cleaned = text.strip()
    if not cleaned:
        return []

    tokenizer = get_tokenizer(model_name)
    units = _expand_to_units(cleaned, target, maximum, overlap, tokenizer)

    chunks: list[Chunk] = []
    current_parts: list[str] = []

    def _flush() -> None:
        if not current_parts:
            return
        chunk_body = "\n\n".join(current_parts).strip()
        if not chunk_body:
            current_parts.clear()
            return
        tok_count = len(tokenizer.encode(chunk_body, add_special_tokens=True).ids)
        if tok_count > maximum:
            for sub in _split_oversized_unit(chunk_body, maximum, overlap, tokenizer):
                sub_count = len(tokenizer.encode(sub, add_special_tokens=True).ids)
                chunks.append(Chunk(index=len(chunks), content=sub, token_count=sub_count))
        else:
            chunks.append(Chunk(index=len(chunks), content=chunk_body, token_count=tok_count))

    for unit in units:
        if not current_parts:
            current_parts.append(unit)
            continue

        candidate = "\n\n".join([*current_parts, unit])
        candidate_tokens = len(tokenizer.encode(candidate, add_special_tokens=True).ids)
        if candidate_tokens <= target:
            current_parts.append(unit)
            continue

        # Flush current chunk and seed next chunk with bounded token overlap
        prev_body = "\n\n".join(current_parts)
        _flush()
        current_parts = []

        tail = _take_tail_overlap(prev_body, overlap, tokenizer)
        if tail:
            with_tail = f"{tail}\n\n{unit}"
            if len(tokenizer.encode(with_tail, add_special_tokens=True).ids) <= maximum:
                current_parts = [tail, unit]
            else:
                current_parts = [unit]
        else:
            current_parts = [unit]

    _flush()
    return chunks
