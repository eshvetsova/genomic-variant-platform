from unittest.mock import create_autospec
from uuid import UUID

import pytest

from app.domain.analysis import HighRiskVariantQuery
from app.domain.errors import NotFoundError
from app.infrastructure.file_storage import InMemoryFileStorage
from app.models.vcf import Variant, VcfFile
from app.repositories.analysis import AnalysisRepository, AnnotatedVariant
from app.services.analysis import AnalysisService

VCF_FILE_ID = UUID(int=1)


@pytest.fixture
def analysis_service():
    repository = create_autospec(AnalysisRepository, instance=True, spec_set=True)
    return AnalysisService(repository, InMemoryFileStorage()), repository


@pytest.mark.anyio
async def test_annotate_rejects_unknown_vcf_before_reading_sources(analysis_service):
    service, repository = analysis_service
    repository.get_vcf_for_update.return_value = None

    with pytest.raises(NotFoundError, match=str(VCF_FILE_ID)):
        await service.annotate(VCF_FILE_ID)

    repository.get_vcf_for_update.assert_awaited_once_with(VCF_FILE_ID)
    repository.list_annotation_files.assert_not_awaited()


@pytest.mark.anyio
async def test_high_risk_service_raises_for_unknown_vcf_without_querying_variants(analysis_service):
    service, repository = analysis_service
    repository.get_vcf.return_value = None

    with pytest.raises(NotFoundError, match=str(VCF_FILE_ID)):
        await service.list_high_risk_variants(VCF_FILE_ID, HighRiskVariantQuery())

    repository.get_vcf.assert_awaited_once_with(VCF_FILE_ID)
    repository.list_high_risk_variants.assert_not_awaited()


@pytest.mark.anyio
async def test_high_risk_service_warns_and_skips_query_until_annotation_completes(analysis_service):
    service, repository = analysis_service
    repository.get_vcf.return_value = VcfFile(vcf_file_id=VCF_FILE_ID, annotation_completed=False)

    assert await service.list_high_risk_variants(VCF_FILE_ID, HighRiskVariantQuery()) == ([], True)
    repository.list_high_risk_variants.assert_not_awaited()


@pytest.mark.anyio
async def test_high_risk_service_passes_thresholds_to_repository_after_annotation(analysis_service):
    service, repository = analysis_service
    repository.get_vcf.return_value = VcfFile(vcf_file_id=VCF_FILE_ID, annotation_completed=True)
    filters = HighRiskVariantQuery(min_qual=125, min_af=0.25)
    rows = [
        AnnotatedVariant(variant=Variant(variant_id=1, vcf_file_id=VCF_FILE_ID), annotations=[])
    ]
    repository.list_high_risk_variants.return_value = rows

    assert await service.list_high_risk_variants(VCF_FILE_ID, filters) == (rows, False)
    repository.list_high_risk_variants.assert_awaited_once_with(VCF_FILE_ID, filters)
