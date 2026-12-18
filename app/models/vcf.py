from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Uuid,
    false,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.file import ProjectFileMixin


class VcfFile(ProjectFileMixin, Base):
    __tablename__ = "vcf_files"

    vcf_file_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False)
    variant_count: Mapped[int] = mapped_column(Integer, nullable=False)
    assembly: Mapped[str | None] = mapped_column(String(16))
    annotation_completed: Mapped[bool] = mapped_column(nullable=False, server_default=false())


class Variant(Base):
    __tablename__ = "variants"
    __table_args__ = (Index("ix_variants_vcf_file_id", "vcf_file_id"),)

    variant_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    vcf_file_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("vcf_files.vcf_file_id", ondelete="CASCADE"), nullable=False
    )
    chrom: Mapped[str] = mapped_column(String(255), nullable=False)
    pos: Mapped[int] = mapped_column(BigInteger, nullable=False)
    vcf_id: Mapped[str | None] = mapped_column(String, nullable=True)
    ref: Mapped[str] = mapped_column(String, nullable=False)
    alt: Mapped[str | None] = mapped_column(String, nullable=True)
    qual: Mapped[float | None] = mapped_column(Float, nullable=True)
    filter: Mapped[str | None] = mapped_column(String, nullable=True)
    af: Mapped[float | None] = mapped_column(Float, nullable=True)
    info: Mapped[dict] = mapped_column(JSONB, nullable=False)
