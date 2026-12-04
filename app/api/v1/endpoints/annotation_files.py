import asyncio
import logging
from pathlib import PurePosixPath
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_db, get_file_storage
from app.api.errors import COMMON_ERROR_RESPONSES
from app.domain.errors import (
    InvalidInputError,
    NotFoundError,
    PayloadTooLargeError,
    ProjectNotFoundError,
)
from app.infrastructure.file_storage import DeleteAfterCommitStorage, FileStorage, upload_record
from app.models.annotation import AnnotationFile
from app.models.project import Project
from app.parsers.annotation import parse_annotation
from app.schemas.annotation import AnnotationFileRead

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/projects", tags=["Annotation Files"])


@router.post(
    "/{project_id}/annotation/",
    response_model=AnnotationFileRead,
    status_code=status.HTTP_201_CREATED,
    responses=COMMON_ERROR_RESPONSES,
)
async def upload_annotation_file(
    project_id: UUID,
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_db),
    storage: FileStorage = Depends(get_file_storage),
) -> AnnotationFileRead:
    original_filename = file.filename or ""
    filename = PurePosixPath(original_filename.replace("\\", "/")).name
    lower_filename = filename.lower()
    compressed = lower_filename.endswith((".tsv.gz", ".txt.gz"))
    if not filename or not (compressed or lower_filename.endswith((".tsv", ".txt"))):
        raise InvalidInputError("File must have a .tsv, .txt, .tsv.gz, or .txt.gz extension")
    if len(filename) > 255:
        raise InvalidInputError("Filename must be 255 characters or fewer")

    project = await session.get(Project, project_id)
    if project is None:
        raise ProjectNotFoundError(project_id)

    settings = request.app.state.settings
    data = await file.read(settings.MAX_UPLOAD_BYTES + 1)
    if len(data) > settings.MAX_UPLOAD_BYTES:
        raise PayloadTooLargeError(
            f"Uploaded file exceeds the {settings.MAX_UPLOAD_BYTES} byte limit"
        )
    parsed = await asyncio.to_thread(
        parse_annotation,
        data,
        compressed=compressed,
        max_bytes=settings.MAX_UPLOAD_BYTES,
    )

    annotation_file_id = uuid4()
    s3_key = f"projects/{project_id}/annotation/{annotation_file_id}"
    annotation_file = AnnotationFile(
        annotation_file_id=annotation_file_id,
        project_id=project_id,
        filename=filename,
        s3_key=s3_key,
        column_format=parsed.column_format,
        entry_count=parsed.entry_count,
    )

    async def stage_rows() -> None:
        session.add(annotation_file)
        await session.flush()
        await session.refresh(annotation_file)

    await upload_record(session, storage, s3_key, data, stage_rows)
    response.headers["Location"] = str(
        request.url_for(
            "get_annotation_file",
            project_id=str(project_id),
            annotation_id=str(annotation_file_id),
        )
    )

    return AnnotationFileRead.model_validate(annotation_file)


@router.get(
    "/{project_id}/annotation/",
    response_model=list[AnnotationFileRead],
    responses=COMMON_ERROR_RESPONSES,
)
async def list_annotation_files(
    project_id: UUID,
    session: AsyncSession = Depends(get_db),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[AnnotationFileRead]:
    project = await session.get(Project, project_id)
    if project is None:
        raise ProjectNotFoundError(project_id)

    result = await session.scalars(
        select(AnnotationFile)
        .where(AnnotationFile.project_id == project_id)
        .order_by(AnnotationFile.uploaded_at.desc(), AnnotationFile.annotation_file_id)
        .limit(limit)
        .offset(offset)
    )
    return [AnnotationFileRead.model_validate(item) for item in result.all()]


@router.get(
    "/{project_id}/annotation/{annotation_id}",
    response_model=AnnotationFileRead,
    responses=COMMON_ERROR_RESPONSES,
)
async def get_annotation_file(
    project_id: UUID,
    annotation_id: UUID,
    session: AsyncSession = Depends(get_db),
) -> AnnotationFileRead:
    project = await session.get(Project, project_id)
    if project is None:
        raise ProjectNotFoundError(project_id)
    item = await session.scalar(
        select(AnnotationFile).where(
            AnnotationFile.project_id == project_id,
            AnnotationFile.annotation_file_id == annotation_id,
        )
    )
    if item is None:
        raise NotFoundError(f"Annotation file {annotation_id} was not found")
    return AnnotationFileRead.model_validate(item)


@router.delete(
    "/{project_id}/annotation/{annotation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    responses=COMMON_ERROR_RESPONSES,
)
async def delete_annotation_file(
    project_id: UUID,
    annotation_id: UUID,
    session: AsyncSession = Depends(get_db),
    storage: FileStorage = Depends(get_file_storage),
) -> Response:
    project = await session.get(Project, project_id)
    if project is None:
        raise ProjectNotFoundError(project_id)

    annotation_file = await session.scalar(
        select(AnnotationFile).where(
            AnnotationFile.project_id == project_id,
            AnnotationFile.annotation_file_id == annotation_id,
        )
    )
    if annotation_file is None:
        raise NotFoundError(f"Annotation file {annotation_id} was not found")

    await DeleteAfterCommitStorage(storage).delete_record(
        session, annotation_file, annotation_file.s3_key
    )

    logger.info(
        "Annotation file deleted project_id=%s annotation_file_id=%s",
        project_id,
        annotation_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
