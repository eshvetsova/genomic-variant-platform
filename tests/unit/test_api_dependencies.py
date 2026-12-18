from types import SimpleNamespace

import pytest
from starlette.requests import Request

from app.api.dependencies import get_db, get_file_storage, get_project_service
from app.infrastructure.file_storage import InMemoryFileStorage
from app.infrastructure.postgres.projects import SqlAlchemyProjectRepository


@pytest.mark.anyio
async def test_get_db_yields_and_closes_session(anyio_backend):
    session = object()

    class SessionContext:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *_args):
            self.closed = True

    app = SimpleNamespace(state=SimpleNamespace(session_factory=lambda: SessionContext()))
    request = Request({"type": "http", "app": app, "headers": [], "path": "/"})
    dependency = get_db(request)
    assert await anext(dependency) is session
    await dependency.aclose()


@pytest.mark.anyio
async def test_get_project_service_wires_storage_and_session(anyio_backend):
    session = object()
    storage = InMemoryFileStorage()
    app = SimpleNamespace(state=SimpleNamespace(file_storage=storage))
    request = Request({"type": "http", "app": app, "headers": [], "path": "/"})
    service = await get_project_service(request, session)
    assert isinstance(service.repository, SqlAlchemyProjectRepository)
    assert service.repository.session is session
    assert service.repository.file_storage is storage


@pytest.mark.anyio
async def test_get_file_storage_returns_app_instance(anyio_backend):
    storage = InMemoryFileStorage()
    app = SimpleNamespace(state=SimpleNamespace(file_storage=storage))
    request = Request({"type": "http", "app": app, "headers": [], "path": "/"})
    assert await get_file_storage(request) is storage
