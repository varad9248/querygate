from functools import lru_cache

from fastembed import TextEmbedding

from app.core.config import get_settings

EMBEDDING_DIM = 384


@lru_cache(maxsize=1)
def get_embedding_model(model_name: str | None = None) -> TextEmbedding:
    resolved_model = model_name or get_settings().embedding_model
    return TextEmbedding(model_name=resolved_model)


def embed_texts(texts: list[str], model_name: str | None = None) -> list[list[float]]:
    """Compute local 384-dim embeddings using BAAI/bge-small-en-v1.5."""
    if not texts:
        return []
    model = get_embedding_model(model_name)
    vectors = [vec.tolist() for vec in model.embed(texts)]
    for vec in vectors:
        if len(vec) != EMBEDDING_DIM:
            raise ValueError(f"Expected {EMBEDDING_DIM}-dim embedding, got {len(vec)}")
    return vectors
