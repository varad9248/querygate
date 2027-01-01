import asyncio
from contextlib import asynccontextmanager
import logging
import os

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.approvals import router as approvals_router
from app.api.auth import router as auth_router
from app.api.documents import router as documents_router
from app.api.metrics import router as metrics_router
from app.api.query import router as query_router
from app.api.retrieval import router as retrieval_router
from app.core.config import get_settings
from app.db.session import AsyncSessionLocal
from app.retrieval.reranker import get_reranker
from app.services.embeddings import get_embedding_model

logger = logging.getLogger("querygate.app")


async def verify_production_db_role() -> None:
    """Fail fast in production if DATABASE_URL connects as SUPERUSER or BYPASSRLS."""
    if not get_settings().is_production:
        return
    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(
                text(
                    "SELECT current_user, rolsuper, rolbypassrls "
                    "FROM pg_roles WHERE rolname = current_user"
                )
            )
        ).one()
    if row.rolsuper or row.rolbypassrls:
        raise RuntimeError(
            f"SECURITY: DATABASE_URL connects as privileged role '{row.current_user}' "
            f"(rolsuper={row.rolsuper}, rolbypassrls={row.rolbypassrls}). "
            "In production, use a NOSUPERUSER NOBYPASSRLS role."
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    await verify_production_db_role()
    if os.environ.get("SKIP_MODEL_PRELOAD") != "1":
        # Pre-load local ONNX models off the event loop so first query does not stall
        await asyncio.to_thread(get_embedding_model)
        if get_settings().enable_reranker:
            await asyncio.to_thread(get_reranker)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    settings.validate_production()

    app = FastAPI(
        title="QueryGate API",
        version="0.5.0",
        description="Permission-Aware Enterprise RAG + Governed Action Platform",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def limit_request_body_size(request: Request, call_next):
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > settings.max_request_body_bytes:
                    return JSONResponse(
                        status_code=413,
                        content={"detail": "Request body exceeds maximum allowed size."},
                    )
            except ValueError:
                return JSONResponse(
                    status_code=400,
                    content={"detail": "Invalid Content-Length header."},
                )
        return await call_next(request)

    @app.exception_handler(Exception)
    async def generic_exception_handler(request: Request, exc: Exception):
        logger.exception("Unhandled exception on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error"},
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
    async def health() -> dict[str, object]:
        return {
            "status": "ok",
            "version": app.version,
            "uploads_enabled": get_settings().uploads_enabled,
        }

    app.include_router(auth_router)
    app.include_router(documents_router)
    app.include_router(retrieval_router)
    app.include_router(query_router)
    app.include_router(approvals_router)
    app.include_router(metrics_router)
    return app


app = create_app()
