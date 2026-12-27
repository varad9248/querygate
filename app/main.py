from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.approvals import router as approvals_router
from app.api.auth import router as auth_router
from app.api.documents import router as documents_router
from app.api.query import router as query_router
from app.api.retrieval import router as retrieval_router
from app.core.config import get_settings


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="QueryGate API",
        version="0.4.0",
        description="Permission-Aware Enterprise RAG + Governed Action Platform (Phase 4: Approval Action)",
    )

    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health", tags=["health"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "phase": "4-approvals"}

    app.include_router(auth_router)
    app.include_router(documents_router)
    app.include_router(retrieval_router)
    app.include_router(query_router)
    app.include_router(approvals_router)
    return app


app = create_app()
