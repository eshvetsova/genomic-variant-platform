from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from app.api.dependencies import get_analysis_service
from app.api.errors import COMMON_ERROR_RESPONSES
from app.domain.analysis import HighRiskVariantQuery, VariantQuery
from app.repositories.analysis import AnnotatedVariant
from app.schemas.analysis import (
    AnnotatedVariantRead,
    AnnotationRunRead,
    VariantAnnotationRead,
    VcfSummaryRead,
)
from app.schemas.vcf import VariantRead
from app.services.analysis import AnalysisService

router = APIRouter(prefix="/analysis", tags=["Analysis"])

ANNOTATION_WARNING_HEADER = "X-Annotation-Warning"
ANNOTATION_WARNING = "Annotation has not completed for this VCF."
ANNOTATION_WARNING_RESPONSE = {
    "headers": {
        ANNOTATION_WARNING_HEADER: {
            "description": "Present when annotation has not completed for this VCF.",
            "schema": {"type": "string"},
        }
    }
}


def _read_variants(results: list[AnnotatedVariant]) -> list[AnnotatedVariantRead]:
    return [
        AnnotatedVariantRead(
            **VariantRead.model_validate(item.variant).model_dump(),
            annotations=[
                VariantAnnotationRead.model_validate(annotation) for annotation in item.annotations
            ],
        )
        for item in results
    ]


@router.post(
    "/{vcf_file_id}/annotate",
    response_model=AnnotationRunRead,
    responses=COMMON_ERROR_RESPONSES,
)
async def annotate_vcf(
    vcf_file_id: UUID,
    assembly: str | None = None,
    annotation_file_ids: Annotated[list[UUID] | None, Query()] = None,
    service: AnalysisService = Depends(get_analysis_service),
) -> AnnotationRunRead:
    return AnnotationRunRead.model_validate(
        await service.annotate(vcf_file_id, assembly, annotation_file_ids)
    )


@router.get(
    "/{vcf_file_id}/variants",
    response_model=list[AnnotatedVariantRead],
    responses={
        200: {
            "headers": {
                ANNOTATION_WARNING_HEADER: {
                    "description": "Present when gene or significance is requested before "
                    "annotation has completed.",
                    "schema": {"type": "string"},
                }
            }
        },
        404: COMMON_ERROR_RESPONSES[404],
    },
)
async def query_variants(
    vcf_file_id: UUID,
    response: Response,
    filters: Annotated[VariantQuery, Query()],
    service: AnalysisService = Depends(get_analysis_service),
) -> list[AnnotatedVariantRead]:
    results, annotation_pending = await service.query_variants(vcf_file_id, filters)
    if annotation_pending:
        response.headers[ANNOTATION_WARNING_HEADER] = ANNOTATION_WARNING
    return _read_variants(results)


@router.get(
    "/{vcf_file_id}/high-risk-variants",
    response_model=list[AnnotatedVariantRead],
    responses={
        200: ANNOTATION_WARNING_RESPONSE,
        404: COMMON_ERROR_RESPONSES[404],
    },
)
async def list_high_risk_variants(
    vcf_file_id: UUID,
    response: Response,
    filters: Annotated[HighRiskVariantQuery, Query()],
    service: AnalysisService = Depends(get_analysis_service),
) -> list[AnnotatedVariantRead]:
    results, annotation_pending = await service.list_high_risk_variants(vcf_file_id, filters)
    if annotation_pending:
        response.headers[ANNOTATION_WARNING_HEADER] = ANNOTATION_WARNING
    return _read_variants(results)


@router.get(
    "/{vcf_file_id}/summary",
    response_model=VcfSummaryRead,
    responses={
        200: ANNOTATION_WARNING_RESPONSE,
        404: COMMON_ERROR_RESPONSES[404],
    },
)
async def summarize_vcf(
    vcf_file_id: UUID,
    response: Response,
    service: AnalysisService = Depends(get_analysis_service),
) -> VcfSummaryRead:
    summary, annotation_pending = await service.summarize(vcf_file_id)
    if annotation_pending:
        response.headers[ANNOTATION_WARNING_HEADER] = ANNOTATION_WARNING
    return VcfSummaryRead.model_validate(summary)
