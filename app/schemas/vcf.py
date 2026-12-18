from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.schemas.files import ProjectFileRead


class VcfFileRead(ProjectFileRead):
    vcf_file_id: UUID
    sample_count: int
    variant_count: int
    assembly: str | None


class VariantRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    variant_id: int
    vcf_file_id: UUID
    chrom: str
    pos: int
    vcf_id: str | None
    ref: str
    alt: str | None
    qual: float | None
    filter: str | None
    af: float | None
    info: dict


class VcfFileDetail(VcfFileRead):
    variants: list[VariantRead]
