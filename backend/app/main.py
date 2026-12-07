from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import (analytics, auth, conversations, criteria, evaluations, knowledge, organizations, prompts,
                            regression, reviews, users)
from app.core.config import get_settings


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(auth.router)
    app.include_router(organizations.router)
    app.include_router(users.router)
    app.include_router(conversations.router)
    app.include_router(knowledge.router)
    app.include_router(criteria.router)
    app.include_router(prompts.router)
    app.include_router(evaluations.router)
    app.include_router(reviews.router)
    app.include_router(regression.router)
    app.include_router(analytics.router)

    @app.get("/api/health", tags=["health"])
    def health() -> dict:
        return {"status": "ok"}

    return app


app = create_app()
