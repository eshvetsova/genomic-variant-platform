from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.dependencies import get_db
from app.core.config import Settings
from app.infrastructure.file_storage import InMemoryFileStorage
from app.main import create_app
from app.models.annotation import AnnotationFile
from app.models.project import Project
from app.models.vcf import Variant, VcfFile


class FakeSession:
    def __init__(self):
        self.project_id = UUID("00000000-0000-0000-0000-000000000001")
        self.project = Project(
            project_id=self.project_id,
            name="Test cohort",
            lead_scientist="Dr. Test",
        )
        self.added = []
        self.vcf_files = []
        self.annotation_files = []
        self.variants = []
        self.commits = 0
        self.rollbacks = 0
        self.executed = []

    async def get(self, model, _identity, *, with_for_update=False):
        return self.project if model is Project else None

    async def scalar(self, statement):
        entity = statement.column_descriptions[0].get("entity")
        if entity is VcfFile:
            return self.vcf_files[0] if self.vcf_files else None
        if entity is AnnotationFile:
            return self.annotation_files[0] if self.annotation_files else None
        return None

    async def scalars(self, statement):
        entity = statement.column_descriptions[0].get("entity")
        if entity is VcfFile:
            values = self.vcf_files
        elif entity is AnnotationFile:
            values = self.annotation_files
        elif entity is Variant:
            values = self.variants
        else:
            values = []
        offset = getattr(statement._offset_clause, "value", 0) or 0
        limit = getattr(statement._limit_clause, "value", None)
        values = values[offset : offset + limit] if limit is not None else values[offset:]
        return SimpleNamespace(all=lambda: values)

    def add(self, record):
        self.added.append(record)
        if isinstance(record, VcfFile):
            self.vcf_files = [record]
        elif isinstance(record, AnnotationFile):
            self.annotation_files = [record]

    async def execute(self, statement, rows=None):
        self.executed.append((statement, rows))
        if rows:
            for row in rows:
                self.variants.append(Variant(**row, variant_id=len(self.variants) + 1))

    async def flush(self):
        return None

    async def refresh(self, record):
        record.uploaded_at = datetime.now(UTC)

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1

    async def delete(self, record):
        if isinstance(record, VcfFile):
            self.vcf_files.remove(record)
        elif isinstance(record, AnnotationFile):
            self.annotation_files.remove(record)


@pytest.fixture
async def file_api_client():
    session = FakeSession()
    storage = InMemoryFileStorage()
    app = create_app(Settings(MAX_UPLOAD_BYTES=2048), file_storage=storage)

    async def override_get_db():
        yield session

    app.dependency_overrides[get_db] = override_get_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield SimpleNamespace(client=client, session=session, storage=storage, app=app)
    app.dependency_overrides.pop(get_db, None)
