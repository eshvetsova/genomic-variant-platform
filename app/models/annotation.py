from uuid import UUID, uuid4

from sqlalchemy import Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.file import ProjectFileMixin


class AnnotationFile(ProjectFileMixin, Base):
    __tablename__ = "annotation_files"

    annotation_file_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid4
    )
    column_format: Mapped[str] = mapped_column(String(32), nullable=False)
    entry_count: Mapped[int] = mapped_column(Integer, nullable=False)
