from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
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
    assembly: Mapped[str | None] = mapped_column(String(16))


class VariantAnnotation(Base):
    __tablename__ = "annotations"
    __table_args__ = (
        CheckConstraint(
            "coordinate_source IN ('position_vcf', 'start')",
            name="ck_annotations_coordinate_source",
        ),
        UniqueConstraint(
            "variant_id",
            "annotation_file_id",
            "gene",
            "clinical_significance",
            name="uq_annotations_classification",
            postgresql_nulls_not_distinct=True,
        ),
    )

    annotation_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    variant_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("variants.variant_id", ondelete="CASCADE"), nullable=False
    )
    annotation_file_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("annotation_files.annotation_file_id", ondelete="CASCADE"),
        nullable=False,
    )
    gene: Mapped[str | None] = mapped_column(String, nullable=True)
    clinical_significance: Mapped[str | None] = mapped_column(String, nullable=True)
    assembly: Mapped[str | None] = mapped_column(String(16))
    coordinate_source: Mapped[str | None] = mapped_column(String(16))
