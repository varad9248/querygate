from functools import lru_cache

from fastembed.rerank.cross_encoder import TextCrossEncoder

from app.core.config import get_settings


@lru_cache(maxsize=1)
def get_reranker(model_name: str | None = None) -> TextCrossEncoder:
    resolved_model = model_name or get_settings().reranker_model
    return TextCrossEncoder(model_name=resolved_model)


def rerank_documents(
    query: str,
    documents: list[str],
    model_name: str | None = None,
) -> list[float]:
    """Score (query, document) pairs using the local cross-encoder reranker."""
    if not documents:
        return []
    reranker = get_reranker(model_name)
    return [float(score) for score in reranker.rerank(query, documents)]
