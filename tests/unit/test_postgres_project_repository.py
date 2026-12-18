from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from sqlalchemy.exc import IntegrityError

from app.domain.errors import ProjectNameAlreadyExistsError
from app.domain.projects import NewProject
from app.infrastructure.postgres.projects import SqlAlchemyProjectRepository
from app.models.project import Project


@pytest.mark.anyio
async def test_create_adds_commits_refreshes_and_returns_record(anyio_backend):
    session = Mock()
    session.commit = AsyncMock()
    session.refresh = AsyncMock(side_effect=lambda project: _populate_database_fields(project))
    session.rollback = AsyncMock()
    repository = SqlAlchemyProjectRepository(session)

    record = await repository.create(NewProject("Cohort", "Dr. Ada", "Study group"))

    added_project = session.add.call_args.args[0]
    assert isinstance(added_project, Project)
    assert added_project.name == "Cohort"
    assert added_project.lead_scientist == "Dr. Ada"
    assert added_project.description == "Study group"
    session.commit.assert_awaited_once()
    session.refresh.assert_awaited_once_with(added_project)
    session.rollback.assert_not_awaited()
    assert record.project_id == UUID(int=1)
    assert record.created_at == datetime(2026, 1, 1, tzinfo=UTC)


@pytest.mark.anyio
async def test_create_maps_unique_name_violation_and_rolls_back(anyio_backend):
    session = Mock()
    session.commit = AsyncMock()
    session.commit.side_effect = _integrity_error("uq_projects_name")
    session.rollback = AsyncMock()
    session.refresh = AsyncMock()
    repository = SqlAlchemyProjectRepository(session)

    with pytest.raises(ProjectNameAlreadyExistsError, match="Cohort"):
        await repository.create(NewProject("Cohort", "Dr. Ada"))

    session.rollback.assert_awaited_once()
    session.refresh.assert_not_awaited()


@pytest.mark.anyio
async def test_create_rolls_back_and_reraises_other_integrity_errors(anyio_backend):
    session = Mock()
    session.commit = AsyncMock()
    error = _integrity_error("some_other_constraint")
    session.commit.side_effect = error
    session.rollback = AsyncMock()
    repository = SqlAlchemyProjectRepository(session)

    with pytest.raises(IntegrityError) as raised:
        await repository.create(NewProject("Cohort", "Dr. Ada"))

    assert raised.value is error
    session.rollback.assert_awaited_once()


@pytest.mark.anyio
async def test_list_returns_records_from_database_results(anyio_backend):
    created_at = datetime(2026, 1, 1, tzinfo=UTC)
    projects = [
        _project(UUID(int=1), "First", created_at),
        _project(UUID(int=2), "Second", created_at),
    ]
    session = Mock()
    session.scalars = AsyncMock(return_value=SimpleNamespace(all=lambda: projects))
    repository = SqlAlchemyProjectRepository(session)

    records = await repository.list()

    assert [(record.project_id, record.name) for record in records] == [
        (UUID(int=1), "First"),
        (UUID(int=2), "Second"),
    ]
    session.scalars.assert_awaited_once()


@pytest.mark.anyio
async def test_delete_existing_project_deletes_and_commits(anyio_backend):
    project_id = UUID(int=1)
    project = _project(project_id, "Cohort", datetime(2026, 1, 1, tzinfo=UTC))
    session = Mock()
    session.get = AsyncMock(return_value=project)
    session.delete = AsyncMock()
    session.commit = AsyncMock()
    repository = SqlAlchemyProjectRepository(session)

    assert await repository.delete(project_id) is True

    session.get.assert_awaited_once_with(Project, project_id)
    session.delete.assert_awaited_once_with(project)
    session.commit.assert_awaited_once()


@pytest.mark.anyio
async def test_delete_missing_project_returns_false_without_writing(anyio_backend):
    project_id = UUID(int=2)
    session = Mock()
    session.get = AsyncMock(return_value=None)
    session.delete = AsyncMock()
    session.commit = AsyncMock()
    repository = SqlAlchemyProjectRepository(session)

    assert await repository.delete(project_id) is False

    session.get.assert_awaited_once_with(Project, project_id)
    session.delete.assert_not_awaited()
    session.commit.assert_not_awaited()


def _populate_database_fields(project: Project) -> None:
    project.project_id = UUID(int=1)
    project.created_at = datetime(2026, 1, 1, tzinfo=UTC)
    project.completed_at = None


def _project(project_id: UUID, name: str, created_at: datetime) -> Project:
    project = Project(name=name, lead_scientist="Dr. Ada")
    project.project_id = project_id
    project.created_at = created_at
    project.completed_at = None
    return project


def _integrity_error(constraint_name: str) -> IntegrityError:
    database_error = Exception("database constraint violation")
    database_error.constraint_name = constraint_name
    return IntegrityError("INSERT", {}, database_error)
