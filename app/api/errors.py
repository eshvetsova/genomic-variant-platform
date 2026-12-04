from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.domain.errors import (
    ConflictError,
    DomainError,
    InvalidInputError,
    NotFoundError,
    PayloadTooLargeError,
)

COMMON_ERROR_RESPONSES = {
    404: {"description": "Resource not found"},
    409: {"description": "Request conflicts with existing data"},
    413: {"description": "Upload exceeds the configured size limit"},
    422: {"description": "Invalid request"},
}


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def handle_domain_error(request: Request, exc: DomainError) -> JSONResponse:
        del request
        if isinstance(exc, NotFoundError):
            status_code = 404
        elif isinstance(exc, ConflictError):
            status_code = 409
        elif isinstance(exc, PayloadTooLargeError):
            status_code = 413
        elif isinstance(exc, InvalidInputError):
            status_code = 422
        else:
            status_code = 400
        return JSONResponse(status_code=status_code, content={"detail": str(exc)})


def payload_too_large_response(max_upload_bytes: int) -> JSONResponse:
    return JSONResponse(
        status_code=413,
        content={"detail": f"Request body exceeds the {max_upload_bytes} byte upload limit"},
    )
