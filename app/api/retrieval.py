from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.retrieval.search import retrieve
from app.schemas.auth import CurrentUser
from app.schemas.retrieval import RetrievedChunkOut, SearchRequest, SearchResponse

router = APIRouter(prefix="/retrieval", tags=["retrieval"])


@router.post("/search", response_model=SearchResponse)
async def search_documents(
    payload: SearchRequest,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SearchResponse:
    chunks, latency_ms = await retrieve(
        db,
        query=payload.query,
        workspace_id=user.workspace_id,
        roles=user.roles,
        mode=payload.mode,
        top_k=payload.top_k,
        candidate_k=payload.candidate_k,
    )
    return SearchResponse(
        query=payload.query,
        mode=payload.mode,
        workspace_id=user.workspace_id,
        roles=user.roles,
        total_returned=len(chunks),
        latency_ms=round(latency_ms, 2),
        results=[
            RetrievedChunkOut(
                chunk_id=c.chunk_id,
                document_id=c.document_id,
                workspace_id=c.workspace_id,
                title=c.title,
                source_filename=c.source_filename,
                allowed_roles=c.allowed_roles,
                chunk_index=c.chunk_index,
                content=c.content,
                score=c.score,
                vector_rank=c.vector_rank,
                fts_rank=c.fts_rank,
                rrf_score=c.rrf_score,
                rerank_score=c.rerank_score,
            )
            for c in chunks
        ],
    )
