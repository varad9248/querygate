from fastapi import FastAPI

from app.api.auth import router as auth_router
from app.api.documents import router as documents_router


def create_app() -> FastAPI:
    app = FastAPI(
        title="QueryGate API",
        version="0.1.0",
        description="Permission-Aware Enterprise RAG + Governed Action Platform (Phase 1: Foundation)",
    )

    @app.get("/health", tags=["health"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "phase": "1-foundation"}

    app.include_router(auth_router)
    app.include_router(documents_router)
    return app


app = create_app()
