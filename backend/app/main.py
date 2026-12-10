from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app import __version__
from app.analyze_api import router as analyze_router
from app.config import get_settings


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Dark Pattern Detector API",
        version=__version__,
        description="Prototype API. Findings are indicative signals, not legal determinations.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    @app.get("/health", response_model=HealthResponse, tags=["system"])
    def health() -> HealthResponse:
        return HealthResponse(status="ok", service="dark-pattern-detector", version=__version__)

    app.include_router(analyze_router)

    return app


app = create_app()
