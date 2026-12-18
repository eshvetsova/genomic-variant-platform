import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from time import perf_counter

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.errors import payload_too_large_response, register_error_handlers
from app.api.v1.endpoints.analysis import router as analysis_router
from app.api.v1.endpoints.annotation_files import router as annotation_files_router
from app.api.v1.endpoints.projects import router as projects_router
from app.api.v1.endpoints.vcf_files import router as vcf_files_router
from app.core.config import Settings
from app.core.logging_config import configure_logging
from app.db.session import create_database_resources
from app.infrastructure.file_storage import FileStorage, S3FileStorage
from app.schemas.project import HealthRead

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    file_storage: FileStorage | None = None,
) -> FastAPI:
    app_settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(app_settings.LOG_LEVEL)
        engine, session_factory = create_database_resources(app_settings.DATABASE_URL)
        app.state.engine = engine
        app.state.session_factory = session_factory
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(
        title=app_settings.PROJECT_NAME,
        openapi_url=f"{app_settings.API_V1_STR}/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = app_settings
    app.state.file_storage = (
        file_storage if file_storage is not None else S3FileStorage(app_settings)
    )
    app.include_router(projects_router, prefix=app_settings.API_V1_STR)
    app.include_router(vcf_files_router, prefix=app_settings.API_V1_STR)
    app.include_router(annotation_files_router, prefix=app_settings.API_V1_STR)
    app.include_router(analysis_router, prefix=app_settings.API_V1_STR)
    request_logger = logging.getLogger("app.requests")
    register_error_handlers(app)

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "Unhandled exception while processing request method=%s path=%s",
            request.method,
            request.url.path,
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error"},
        )

    @app.middleware("http")
    async def log_request(request, call_next):
        started = perf_counter()
        status_code = 500
        try:
            is_upload = request.method == "POST" and request.url.path.endswith(
                ("/vcf/", "/annotation/")
            )
            content_length = request.headers.get("content-length")
            if is_upload and content_length is not None:
                try:
                    oversized = int(content_length) > app_settings.MAX_UPLOAD_BYTES
                except ValueError:
                    oversized = False
                if oversized:
                    status_code = 413
                    return payload_too_large_response(app_settings.MAX_UPLOAD_BYTES)
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            duration_ms = (perf_counter() - started) * 1000
            level = (
                logging.ERROR
                if status_code >= 500
                else logging.WARNING
                if status_code >= 400
                else logging.INFO
            )
            request_logger.log(
                level,
                "HTTP request method=%s path=%s status=%d duration_ms=%.2f",
                request.method,
                request.url.path,
                status_code,
                duration_ms,
            )

    @app.get(
        "/health",
        tags=["Health Check"],
        status_code=200,
        response_model=HealthRead,
    )
    def health_check() -> HealthRead:
        return HealthRead(status="healthy", service=app_settings.PROJECT_NAME)

    return app
