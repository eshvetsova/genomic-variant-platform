from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile, status

from app.api.dependencies import get_annotation_service
from app.api.errors import COMMON_ERROR_RESPONSES
from app.schemas.annotation import AnnotationFileRead
from app.services.files import AnnotationService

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
    assembly: str | None = Form(default=None),
    service: AnnotationService = Depends(get_annotation_service),
) -> AnnotationFileRead:
    settings = request.app.state.settings

    async def chunks():
        while chunk := await file.read(1024 * 1024):
            yield chunk

    item = await service.upload_file(
        project_id, file.filename or "", chunks(), settings.MAX_UPLOAD_BYTES, assembly=assembly
    )
    response.headers["Location"] = str(
        request.url_for(
            "get_annotation_file",
            project_id=str(project_id),
            annotation_id=str(item.annotation_file_id),
        )
    )
    return AnnotationFileRead.model_validate(item)


@router.get(
    "/{project_id}/annotation/",
    response_model=list[AnnotationFileRead],
    responses=COMMON_ERROR_RESPONSES,
)
async def list_annotation_files(
    project_id: UUID,
    service: AnnotationService = Depends(get_annotation_service),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    return [
        AnnotationFileRead.model_validate(item)
        for item in await service.list_files(project_id, limit, offset)
    ]


@router.get(
    "/{project_id}/annotation/{annotation_id}",
    response_model=AnnotationFileRead,
    responses=COMMON_ERROR_RESPONSES,
)
async def get_annotation_file(
    project_id: UUID,
    annotation_id: UUID,
    service: AnnotationService = Depends(get_annotation_service),
) -> AnnotationFileRead:
    return AnnotationFileRead.model_validate(await service.get_file(project_id, annotation_id))


@router.delete(
    "/{project_id}/annotation/{annotation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    responses=COMMON_ERROR_RESPONSES,
)
async def delete_annotation_file(
    project_id: UUID,
    annotation_id: UUID,
    service: AnnotationService = Depends(get_annotation_service),
) -> Response:
    await service.delete_file(project_id, annotation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
