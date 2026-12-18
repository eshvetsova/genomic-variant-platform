from uuid import UUID

from fastapi import APIRouter, Depends, Response, status

from app.api.dependencies import get_project_service
from app.api.errors import COMMON_ERROR_RESPONSES
from app.schemas.project import ProjectCreate, ProjectRead
from app.services.projects import ProjectService

router = APIRouter(prefix="/projects", tags=["Projects"])


@router.post(
    "/",
    response_model=ProjectRead,
    status_code=status.HTTP_201_CREATED,
    responses=COMMON_ERROR_RESPONSES,
)
async def create_project(
    project: ProjectCreate, service: ProjectService = Depends(get_project_service)
) -> ProjectRead:
    record = await service.create_project(**project.model_dump())
    return ProjectRead.model_validate(record)


@router.get("/", response_model=list[ProjectRead], responses=COMMON_ERROR_RESPONSES)
async def list_projects(
    service: ProjectService = Depends(get_project_service),
) -> list[ProjectRead]:
    return [ProjectRead.model_validate(project) for project in await service.list_projects()]


@router.delete(
    "/{project_id}/",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    responses=COMMON_ERROR_RESPONSES,
)
async def delete_project(
    project_id: UUID, service: ProjectService = Depends(get_project_service)
) -> Response:
    await service.delete_project(project_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
