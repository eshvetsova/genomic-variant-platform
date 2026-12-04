from unittest.mock import AsyncMock, Mock

import pytest

import app.main as main
from app.core.config import Settings
from app.main import create_app


@pytest.mark.anyio
async def test_app_lifespan_opens_and_disposes_database(monkeypatch, anyio_backend):
    engine = Mock()
    engine.dispose = AsyncMock()
    session_factory = object()
    create_resources = Mock(return_value=(engine, session_factory))
    configure = Mock()
    monkeypatch.setattr(main, "create_database_resources", create_resources)
    monkeypatch.setattr(main, "configure_logging", configure)
    app = create_app(Settings())
    async with app.router.lifespan_context(app):
        assert app.state.engine is engine
        assert app.state.session_factory is session_factory
    create_resources.assert_called_once()
    configure.assert_called_once()
    engine.dispose.assert_awaited_once()


@pytest.mark.anyio
async def test_unexpected_exception_handler_returns_500(caplog, anyio_backend):
    from starlette.requests import Request

    app = create_app(Settings())
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/broken",
            "headers": [],
            "query_string": b"",
            "server": ("test", 80),
        }
    )
    handler = app.exception_handlers[Exception]
    with caplog.at_level("ERROR", logger="app.main"):
        response = await handler(request, RuntimeError("broken"))
    assert response.status_code == 500
    assert "Internal server error" in response.body.decode()
