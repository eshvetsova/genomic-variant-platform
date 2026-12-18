from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.domain.analysis import (
    AlleleFrequencyDistribution,
    ClinicalSignificanceCount,
    CoordinateSource,
    GeneCount,
    QualityStatistics,
)
from app.schemas.vcf import VariantRead


class AnnotationWarningRead(BaseModel):
    message: str
    skipped_non_snv_rows: int


class AnnotationRunRead(BaseModel):
    vcf_id: UUID
    matched_count: int
    skipped_files: dict[UUID, str]
    warnings: dict[UUID, AnnotationWarningRead]


class VariantAnnotationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    annotation_file_id: UUID
    gene: str | None
    clinical_significance: str | None
    coordinate_source: CoordinateSource


class AnnotatedVariantRead(VariantRead):
    annotations: list[VariantAnnotationRead]


class VcfSummaryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    total_variant_count: int
    quality: QualityStatistics
    allele_frequency: AlleleFrequencyDistribution
    top_genes: list[GeneCount]
    clinical_significance: list[ClinicalSignificanceCount]
