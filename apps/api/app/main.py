"""FastAPI application entry point."""

from fastapi import FastAPI

from app.routers import exams, health, me, rubrics, scripts
from common.logging import configure_logging
from common.settings import get_settings


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.app_env != "local")

    app = FastAPI(
        title="answer-eval API",
        version="0.1.0",
        description="AI-assisted evaluation of handwritten answer sheets.",
    )
    app.include_router(health.router)
    app.include_router(me.router)
    app.include_router(exams.router)
    app.include_router(rubrics.router)
    app.include_router(scripts.router)
    return app


app = create_app()
