from collections.abc import AsyncIterator

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.infrastructure.file_storage import FileStorage
from app.infrastructure.postgres.analysis import SqlAlchemyAnalysisRepository
from app.infrastructure.postgres.files import (
    SqlAlchemyAnnotationRepository,
    SqlAlchemyVcfRepository,
)
from app.infrastructure.postgres.projects import SqlAlchemyProjectRepository
from app.services.analysis import AnalysisService
from app.services.files import AnnotationService, VcfService
from app.services.projects import ProjectService


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with session_factory() as session:
        yield session


async def get_project_service(
    request: Request,
    session: AsyncSession = Depends(get_db),
) -> ProjectService:
    repository = SqlAlchemyProjectRepository(session, request.app.state.file_storage)
    return ProjectService(repository)


async def get_file_storage(request: Request) -> FileStorage:
    return request.app.state.file_storage


async def get_vcf_service(request: Request, session: AsyncSession = Depends(get_db)) -> VcfService:
    return VcfService(SqlAlchemyVcfRepository(session, request.app.state.file_storage))


async def get_annotation_service(
    request: Request, session: AsyncSession = Depends(get_db)
) -> AnnotationService:
    return AnnotationService(
        SqlAlchemyAnnotationRepository(session, request.app.state.file_storage)
    )


async def get_analysis_service(
    request: Request, session: AsyncSession = Depends(get_db)
) -> AnalysisService:
    return AnalysisService(
        SqlAlchemyAnalysisRepository(session),
        request.app.state.file_storage,
        max_upload_bytes=request.app.state.settings.MAX_UPLOAD_BYTES,
    )
