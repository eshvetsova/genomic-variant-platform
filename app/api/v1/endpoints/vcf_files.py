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
from sqlalchemy import insert, select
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
from app.models.project import Project
from app.models.vcf import Variant, VcfFile
from app.parsers.vcf import parse_vcf
from app.schemas.vcf import VariantRead, VcfFileDetail, VcfFileRead

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/projects", tags=["VCF Files"])


@router.get(
    "/{project_id}/vcf/",
    response_model=list[VcfFileRead],
    responses=COMMON_ERROR_RESPONSES,
)
async def list_vcf_files(
    project_id: UUID,
    session: AsyncSession = Depends(get_db),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[VcfFileRead]:
    project = await session.get(Project, project_id)
    if project is None:
        raise ProjectNotFoundError(project_id)

    result = await session.scalars(
        select(VcfFile)
        .where(VcfFile.project_id == project_id)
        .order_by(VcfFile.uploaded_at.desc(), VcfFile.vcf_file_id)
        .limit(limit)
        .offset(offset)
    )
    return [VcfFileRead.model_validate(vcf_file) for vcf_file in result.all()]


@router.get(
    "/{project_id}/vcf/{vcf_id}",
    response_model=VcfFileDetail,
    responses=COMMON_ERROR_RESPONSES,
)
async def get_vcf_file(
    project_id: UUID,
    vcf_id: UUID,
    session: AsyncSession = Depends(get_db),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> VcfFileDetail:
    project = await session.get(Project, project_id)
    if project is None:
        raise ProjectNotFoundError(project_id)

    vcf_file = await session.scalar(
        select(VcfFile).where(
            VcfFile.project_id == project_id,
            VcfFile.vcf_file_id == vcf_id,
        )
    )
    if vcf_file is None:
        raise NotFoundError(f"VCF file {vcf_id} was not found")

    result = await session.scalars(
        select(Variant)
        .where(Variant.vcf_file_id == vcf_id)
        .order_by(Variant.variant_id)
        .limit(limit)
        .offset(offset)
    )
    return VcfFileDetail(
        **VcfFileRead.model_validate(vcf_file).model_dump(),
        variants=[VariantRead.model_validate(variant) for variant in result.all()],
    )


@router.delete(
    "/{project_id}/vcf/{vcf_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    responses=COMMON_ERROR_RESPONSES,
)
async def delete_vcf_file(
    project_id: UUID,
    vcf_id: UUID,
    session: AsyncSession = Depends(get_db),
    storage: FileStorage = Depends(get_file_storage),
) -> Response:
    project = await session.get(Project, project_id)
    if project is None:
        raise ProjectNotFoundError(project_id)

    vcf_file = await session.scalar(
        select(VcfFile).where(
            VcfFile.project_id == project_id,
            VcfFile.vcf_file_id == vcf_id,
        )
    )
    if vcf_file is None:
        raise NotFoundError(f"VCF file {vcf_id} was not found")

    await DeleteAfterCommitStorage(storage).delete_record(session, vcf_file, vcf_file.s3_key)

    logger.info("VCF file deleted project_id=%s vcf_file_id=%s", project_id, vcf_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{project_id}/vcf/",
    response_model=VcfFileRead,
    status_code=status.HTTP_201_CREATED,
    responses=COMMON_ERROR_RESPONSES,
)
async def upload_vcf_file(
    project_id: UUID,
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_db),
    storage: FileStorage = Depends(get_file_storage),
) -> VcfFileRead:
    original_filename = file.filename or ""
    filename = PurePosixPath(original_filename.replace("\\", "/")).name
    lower_filename = filename.lower()
    compressed = lower_filename.endswith(".vcf.gz")
    if not filename or not (compressed or lower_filename.endswith(".vcf")):
        raise InvalidInputError("File must have a .vcf or .vcf.gz extension")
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
        parse_vcf,
        data,
        compressed=compressed,
        max_bytes=settings.MAX_UPLOAD_BYTES,
    )

    vcf_file_id = uuid4()
    s3_key = f"projects/{project_id}/vcf/{vcf_file_id}"
    vcf_file = VcfFile(
        vcf_file_id=vcf_file_id,
        project_id=project_id,
        filename=filename,
        s3_key=s3_key,
        sample_count=parsed.sample_count,
        variant_count=len(parsed.variants),
    )

    async def stage_rows() -> None:
        session.add(vcf_file)
        await session.flush()

        variant_rows = [
            {
                "vcf_file_id": vcf_file_id,
                "chrom": variant.chrom,
                "pos": variant.pos,
                "vcf_id": variant.vcf_id,
                "ref": variant.ref,
                "alt": variant.alt,
                "qual": variant.qual,
                "filter": variant.filter,
                "af": variant.af,
                "info": variant.info,
            }
            for variant in parsed.variants
        ]
        for offset in range(0, len(variant_rows), 1000):
            await session.execute(insert(Variant), variant_rows[offset : offset + 1000])
        await session.refresh(vcf_file)

    await upload_record(session, storage, s3_key, data, stage_rows)
    response.headers["Location"] = str(
        request.url_for("get_vcf_file", project_id=str(project_id), vcf_id=str(vcf_file_id))
    )

    return VcfFileRead.model_validate(vcf_file)
