from uuid import UUID

from app.schemas.files import ProjectFileRead


class AnnotationFileRead(ProjectFileRead):
    annotation_file_id: UUID
    column_format: str
    entry_count: int
    assembly: str | None
