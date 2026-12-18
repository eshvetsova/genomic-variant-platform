from uuid import UUID

import pytest
from sqlalchemy import func, select

from app.models.annotation import VariantAnnotation
from app.models.vcf import Variant
from tests.samples import annotation_bytes, simplified_annotation_row, vcf_bytes, vcf_record


@pytest.mark.integration
@pytest.mark.anyio
async def test_postgres_full_upload_lifecycle_batches_jsonb_long_alleles_and_cascades(
    postgres_client,
):
    project_response = await postgres_client.post(
        "/api/v1/projects/",
        json={"name": "File lifecycle", "lead_scientist": "Dr. Integration"},
    )
    assert project_response.status_code == 201
    project_id = project_response.json()["project_id"]
    storage = postgres_client._transport.app.state.file_storage

    rows = [
        vcf_record(position, info="DP=7;AF=0.4", filter="." if position == 1 else "PASS")
        for position in range(1, 1002)
    ]
    rows.append(vcf_record(1002, alt=".", info="DP=8"))
    long_ref = "A" * 12_000
    long_alt = "T" * 12_000
    rows.append(vcf_record(2000, ref=long_ref, alt=long_alt, info="DP=9"))
    upload = await postgres_client.post(
        f"/api/v1/projects/{project_id}/vcf/",
        files={"file": ("cohort.vcf", vcf_bytes(*rows))},
    )
    assert upload.status_code == 201
    vcf_id = upload.json()["vcf_file_id"]
    vcf_key = next(key for key in storage.files if "/vcf/" in key)
    session_factory = postgres_client._transport.app.state.test_session_factory
    async with session_factory() as session:
        variant_count = await session.scalar(
            select(func.count()).select_from(Variant).where(Variant.vcf_file_id == UUID(vcf_id))
        )
        af = await session.scalar(
            select(Variant.af).where(
                Variant.vcf_file_id == UUID(vcf_id), Variant.pos == 1, Variant.alt == "C"
            )
        )
        filter_value = await session.scalar(
            select(Variant.filter).where(
                Variant.vcf_file_id == UUID(vcf_id), Variant.pos == 1, Variant.alt == "C"
            )
        )
        reference_only_count = await session.scalar(
            select(func.count())
            .select_from(Variant)
            .where(
                Variant.vcf_file_id == UUID(vcf_id),
                Variant.pos == 1002,
                Variant.alt.is_(None),
            )
        )
        missing_af = await session.scalar(
            select(Variant.af).where(Variant.vcf_file_id == UUID(vcf_id), Variant.pos == 2000)
        )
    assert variant_count == 1003
    assert reference_only_count == 1
    assert af == 0.4
    assert filter_value is None
    assert missing_af is None

    first_page = await postgres_client.get(
        f"/api/v1/projects/{project_id}/vcf/{vcf_id}?limit=1000&offset=0"
    )
    last_page = await postgres_client.get(
        f"/api/v1/projects/{project_id}/vcf/{vcf_id}?limit=10&offset=1000"
    )
    assert len(first_page.json()["variants"]) == 1000
    assert first_page.json()["variants"][0]["info"] == {"DP": 7, "AF": 0.4}
    assert len(last_page.json()["variants"]) == 3
    long_variant = last_page.json()["variants"][-1]
    assert len(long_variant["ref"]) == len(long_variant["alt"]) == 12_000

    annotation = await postgres_client.post(
        f"/api/v1/projects/{project_id}/annotation/",
        files={"file": ("clinvar.tsv", annotation_bytes(simplified_annotation_row()))},
    )
    assert annotation.status_code == 201
    annotation_id = annotation.json()["annotation_file_id"]
    annotation_key = next(key for key in storage.files if "/annotation/" in key)

    vcf_delete = await postgres_client.delete(f"/api/v1/projects/{project_id}/vcf/{vcf_id}")
    assert vcf_delete.status_code == 204
    async with session_factory() as session:
        remaining_variants = await session.scalar(
            select(func.count()).select_from(Variant).where(Variant.vcf_file_id == UUID(vcf_id))
        )
    assert remaining_variants == 0
    assert vcf_key not in storage.files
    assert (
        await postgres_client.get(f"/api/v1/projects/{project_id}/vcf/{vcf_id}")
    ).status_code == 404

    project_delete = await postgres_client.delete(f"/api/v1/projects/{project_id}/")
    assert project_delete.status_code == 204
    assert annotation_key not in storage.files
    assert (
        await postgres_client.get(f"/api/v1/projects/{project_id}/annotation/{annotation_id}")
    ).status_code == 404


@pytest.mark.integration
@pytest.mark.anyio
@pytest.mark.parametrize("file_kind", ["vcf", "annotation"])
async def test_deleting_either_file_cascades_to_annotations(postgres_client, file_kind):
    project = await postgres_client.post(
        "/api/v1/projects/",
        json={"name": "Annotation cascade", "lead_scientist": "Dr. Integration"},
    )
    assert project.status_code == 201
    url = f"/api/v1/projects/{project.json()['project_id']}"
    vcf = await postgres_client.post(
        f"{url}/vcf/",
        files={"file": ("sample.vcf", vcf_bytes(vcf_record(100), assembly="GRCh38"))},
    )
    assert vcf.status_code == 201, vcf.text
    vcf_id = vcf.json()["vcf_file_id"]
    source = await postgres_client.post(
        f"{url}/annotation/",
        files={"file": ("source.tsv", annotation_bytes(simplified_annotation_row()))},
    )
    assert source.status_code == 201, source.text
    run = await postgres_client.post(f"/api/v1/analysis/{vcf_id}/annotate")
    assert run.status_code == 200, run.text

    session_factory = postgres_client._transport.app.state.test_session_factory
    count_annotations = select(func.count()).select_from(VariantAnnotation)
    async with session_factory() as session:
        assert await session.scalar(count_annotations) == 1

    file_id = vcf_id if file_kind == "vcf" else source.json()["annotation_file_id"]
    deleted = await postgres_client.delete(f"{url}/{file_kind}/{file_id}")
    assert deleted.status_code == 204, deleted.text
    async with session_factory() as session:
        assert await session.scalar(count_annotations) == 0
