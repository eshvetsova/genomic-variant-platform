import pytest
from starlette.requests import Request

from app.api.errors import register_error_handlers
from app.core.config import Settings
from app.domain.errors import (
    ConflictError,
    DomainError,
    InvalidInputError,
    NotFoundError,
    PayloadTooLargeError,
    ProjectNameAlreadyExistsError,
    ProjectNotFoundError,
)
from app.main import create_app


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (NotFoundError("missing"), 404),
        (ProjectNotFoundError("abc"), 404),
        (ConflictError("conflict"), 409),
        (ProjectNameAlreadyExistsError("cohort"), 409),
        (PayloadTooLargeError("large"), 413),
        (InvalidInputError("invalid"), 422),
        (DomainError("unexpected domain error"), 400),
    ],
)
@pytest.mark.anyio
async def test_every_domain_error_maps_to_expected_status(error, expected, anyio_backend):
    app = create_app(Settings())
    register_error_handlers(app)
    request = Request({"type": "http", "method": "GET", "path": "/"})
    response = await app.exception_handlers[DomainError](request, error)
    assert response.status_code == expected
