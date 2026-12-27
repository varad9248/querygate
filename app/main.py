from fastapi import FastAPI

from app.api.auth import router as auth_router
from app.api.documents import router as documents_router
from app.api.retrieval import router as retrieval_router


def create_app() -> FastAPI:
    app = FastAPI(
        title="QueryGate API",
        version="0.2.0",
        description="Permission-Aware Enterprise RAG + Governed Action Platform (Phase 2: Retrieval)",
    )

    @app.get("/health", tags=["health"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "phase": "2-retrieval"}

    app.include_router(auth_router)
    app.include_router(documents_router)
    app.include_router(retrieval_router)
    return app


app = create_app()
