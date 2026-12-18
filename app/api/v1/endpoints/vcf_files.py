from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile, status

from app.api.dependencies import get_vcf_service
from app.api.errors import COMMON_ERROR_RESPONSES
from app.schemas.vcf import VariantRead, VcfFileDetail, VcfFileRead
from app.services.files import VcfService

router = APIRouter(prefix="/projects", tags=["VCF Files"])


@router.get(
    "/{project_id}/vcf/", response_model=list[VcfFileRead], responses=COMMON_ERROR_RESPONSES
)
async def list_vcf_files(
    project_id: UUID,
    service: VcfService = Depends(get_vcf_service),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    return [
        VcfFileRead.model_validate(item)
        for item in await service.list_files(project_id, limit, offset)
    ]


@router.get(
    "/{project_id}/vcf/{vcf_id}", response_model=VcfFileDetail, responses=COMMON_ERROR_RESPONSES
)
async def get_vcf_file(
    project_id: UUID,
    vcf_id: UUID,
    service: VcfService = Depends(get_vcf_service),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
):
    item, variants = await service.get_file(project_id, vcf_id, limit, offset)
    return VcfFileDetail(
        **VcfFileRead.model_validate(item).model_dump(),
        variants=[VariantRead.model_validate(v) for v in variants],
    )


@router.delete(
    "/{project_id}/vcf/{vcf_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    responses=COMMON_ERROR_RESPONSES,
)
async def delete_vcf_file(
    project_id: UUID, vcf_id: UUID, service: VcfService = Depends(get_vcf_service)
) -> Response:
    await service.delete_file(project_id, vcf_id)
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
    assembly: str | None = Form(default=None),
    service: VcfService = Depends(get_vcf_service),
) -> VcfFileRead:
    settings = request.app.state.settings

    async def chunks():
        while chunk := await file.read(1024 * 1024):
            yield chunk

    item = await service.upload_file(
        project_id, file.filename or "", chunks(), settings.MAX_UPLOAD_BYTES, assembly=assembly
    )
    response.headers["Location"] = str(
        request.url_for("get_vcf_file", project_id=str(project_id), vcf_id=str(item.vcf_file_id))
    )
    return VcfFileRead.model_validate(item)
