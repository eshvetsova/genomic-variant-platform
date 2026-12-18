from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from app.domain.analysis import HighRiskVariantQuery, VariantQuery, VcfSummary
from app.models.annotation import AnnotationFile, VariantAnnotation
from app.models.vcf import Variant, VcfFile


@dataclass
class AnnotatedVariant:
    variant: Variant
    annotations: list[VariantAnnotation]


@dataclass(frozen=True)
class VcfSummaryResult:
    summary: VcfSummary
    annotation_completed: bool


class AnalysisRepository(Protocol):
    async def get_vcf(self, vcf_id: UUID) -> VcfFile | None: ...
    async def get_vcf_for_update(self, vcf_id: UUID) -> VcfFile | None: ...
    async def list_annotation_files(self, project_id: UUID) -> Sequence[AnnotationFile]: ...
    def iter_variants(self, vcf_id: UUID) -> AsyncIterator[Variant]: ...
    async def query_variants(
        self, vcf_id: UUID, filters: VariantQuery
    ) -> list[AnnotatedVariant]: ...
    async def list_high_risk_variants(
        self, vcf_file_id: UUID, filters: HighRiskVariantQuery
    ) -> list[AnnotatedVariant]: ...
    async def summarize(self, vcf_file_id: UUID) -> VcfSummaryResult | None: ...
    async def save_annotations(self, rows: list[dict]) -> None: ...
    async def clear_annotations(self, vcf_id: UUID, annotation_file_id: UUID) -> None: ...
    async def complete_annotation(self, vcf: VcfFile) -> None: ...
