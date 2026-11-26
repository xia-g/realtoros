"""FastAPI application factory, lifespan, and middleware assembly."""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager

from backend.app.config import get_config
from backend.app.router import (
    auth_router, client_router, deal_router, accounting_router, ai_router
)
from backend.platform.errors.base import RealtorOSError
from backend.platform.errors.handlers import realtoros_exception_handler
from backend.platform.idempotency.middleware import idempotency_middleware


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Application startup: verify configuration contracts
    config = get_config()
    yield
    # Application shutdown


def create_app() -> FastAPI:
    """Create and assemble the authoritative REALTOROS FastAPI application."""
    config = get_config()
    
    app = FastAPI(
        title="REALTOROS Platform API",
        version="0.6.0",
        description="Unified Intelligent Operating Platform for the Russian Real Estate Market",
        lifespan=lifespan,
    )

    # Middleware registration
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.middleware("http")(idempotency_middleware)

    # Standard RFC 7807 exception handler
    app.add_exception_handler(RealtorOSError, realtoros_exception_handler)

    # Health check
    @app.get("/healthz", tags=["System"])
    async def health_check():
        return {"status": "healthy", "service": "realtoros-backend", "runtime": "Python 3.13.7"}

    # Register master API routers under /api/v1
    prefix = config.api_prefix
    app.include_router(auth_router, prefix=prefix)
    app.include_router(client_router, prefix=prefix)
    app.include_router(deal_router, prefix=prefix)
    app.include_router(accounting_router, prefix=prefix)
    app.include_router(ai_router, prefix=prefix)

    return app


app = create_app()
