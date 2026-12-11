import gzip

import pytest
from sqlalchemy import func, select, update

from app.infrastructure.postgres.analysis import SqlAlchemyAnalysisRepository
from app.models.annotation import VariantAnnotation
from tests.samples import annotation_bytes, simplified_annotation_row, vcf_bytes, vcf_record


@pytest.mark.integration
@pytest.mark.anyio
async def test_variant_query_and_annotation_status(postgres_client):
    project = await postgres_client.post(
        "/api/v1/projects/",
        json={"name": "Variant query", "lead_scientist": "Dr. Integration"},
    )
    assert project.status_code == 201
    project_path = f"/api/v1/projects/{project.json()['project_id']}"

    async def upload_vcf(*records):
        response = await postgres_client.post(
            f"{project_path}/vcf/",
            files={"file": ("cohort.vcf", vcf_bytes(*records, assembly="GRCh38"))},
        )
        assert response.status_code == 201, response.text
        return f"/api/v1/analysis/{response.json()['vcf_file_id']}"

    vcf_path = await upload_vcf(
        vcf_record(100, qual="30", info="AF=0.05"),
        vcf_record(101, qual="31", info="AF=0.1", chrom="chr2"),
        vcf_record(102),
        vcf_record(103, qual="31"),
        vcf_record(104, qual="30", info="AF=0.05"),
        *(vcf_record(pos) for pos in range(105, 151)),
    )
    unmatched_vcf = await upload_vcf(vcf_record(200, qual="30", info="AF=0.05"))
    query_path = f"{vcf_path}/variants"
    warning = "X-Annotation-Warning"

    unfiltered = await postgres_client.get(query_path)
    assert unfiltered.status_code == 200
    assert len(unfiltered.json()) == 50
    assert unfiltered.json()[0]["annotations"] == []
    assert warning not in unfiltered.headers
    assert [
        row["pos"] for row in (await postgres_client.get(query_path, params={"offset": 50})).json()
    ] == [150]

    bounds = {"min_quality": 30, "max_quality": 30, "min_af": 0.05, "max_af": 0.05}
    bounded = await postgres_client.get(query_path, params={**bounds, "chrom": "chr1"})
    assert [row["pos"] for row in bounded.json()] == [100, 104]
    quality = await postgres_client.get(query_path, params={"min_quality": 31, "chrom": "chr2"})
    assert [row["pos"] for row in quality.json()] == [101]
    upper_bounds = await postgres_client.get(query_path, params={"max_quality": 31, "max_af": 0.1})
    assert [row["pos"] for row in upper_bounds.json()] == [100, 101, 104]

    failed_run = await postgres_client.post(f"{vcf_path}/annotate")
    assert failed_run.status_code == 422
    for filters in ({"gene": "GENE1"}, {"significance": "Pathogenic"}):
        pending = await postgres_client.get(query_path, params=filters)
        assert pending.status_code == 200
        assert pending.json() == []
        assert warning in pending.headers

    pathogenic = simplified_annotation_row()
    second_position = simplified_annotation_row("2")
    second_position[8:10] = ["104", "104"]
    benign = simplified_annotation_row("3")
    benign[5] = "Benign"
    other_gene = simplified_annotation_row("4")
    other_gene[4:6] = ["GENE2", "Benign"]
    for index, rows in enumerate(((pathogenic, second_position), (benign,), (other_gene,))):
        uploaded = await postgres_client.post(
            f"{project_path}/annotation/",
            files={"file": (f"clinvar-{index}.tsv", annotation_bytes(*rows))},
        )
        assert uploaded.status_code == 201, uploaded.text

    annotated = await postgres_client.post(f"{vcf_path}/annotate")
    assert annotated.status_code == 200, annotated.text
    assert annotated.json()["matched_count"] == 4
    zero_matches = await postgres_client.post(f"{unmatched_vcf}/annotate")
    assert zero_matches.status_code == 200, zero_matches.text
    assert zero_matches.json()["matched_count"] == 0
    empty = await postgres_client.get(f"{unmatched_vcf}/variants", params={"gene": "GENE1"})
    assert empty.status_code == 200
    assert empty.json() == []
    assert warning not in empty.headers

    first = await postgres_client.get(query_path, params={"gene": "GENE1", "limit": 1})
    assert first.status_code == 200
    assert warning not in first.headers
    assert [row["pos"] for row in first.json()] == [100]
    assert sorted(
        (row["gene"], row["clinical_significance"]) for row in first.json()[0]["annotations"]
    ) == [("GENE1", "Benign"), ("GENE1", "Pathogenic"), ("GENE2", "Benign")]
    second = await postgres_client.get(
        query_path, params={"gene": "GENE1", "limit": 1, "offset": 1}
    )
    assert [row["pos"] for row in second.json()] == [104]
    combined = await postgres_client.get(
        query_path, params={**bounds, "gene": "GENE1", "significance": "Pathogenic"}
    )
    assert [row["pos"] for row in combined.json()] == [100, 104]
    different_annotations = await postgres_client.get(
        query_path, params={"gene": "GENE2", "significance": "Pathogenic"}
    )
    assert different_annotations.status_code == 200
    assert different_annotations.json() == []
    assert warning not in different_annotations.headers


@pytest.mark.integration
@pytest.mark.anyio
async def test_annotation_batches_compressed_matches_and_updates_on_rerun(postgres_client):
    project = await postgres_client.post(
        "/api/v1/projects/",
        json={"name": "Annotation batches", "lead_scientist": "Dr. Integration"},
    )
    assert project.status_code == 201
    project_url = f"/api/v1/projects/{project.json()['project_id']}"

    positions = range(1, 2001)
    variants = vcf_bytes(
        *(vcf_record(pos) for pos in positions), vcf_record(2001, alt="."), assembly="GRCh38"
    )
    uploaded = await postgres_client.post(
        f"{project_url}/vcf/", files={"file": ("bulk.vcf", variants)}
    )
    assert uploaded.status_code == 201, uploaded.text
    analysis_url = f"/api/v1/analysis/{uploaded.json()['vcf_file_id']}"

    records = []
    for pos in positions:
        row = simplified_annotation_row(str(pos))
        row[8:10] = [str(pos), str(pos)]
        records.append(row)
    clinvar = await postgres_client.post(
        f"{project_url}/annotation/",
        files={"file": ("bulk.tsv.gz", gzip.compress(annotation_bytes(*records)))},
    )
    assert clinvar.status_code == 201, clinvar.text

    first = await postgres_client.post(f"{analysis_url}/annotate")
    assert first.status_code == 200, first.text
    assert first.json()["matched_count"] == 2000

    session_factory = postgres_client._transport.app.state.test_session_factory
    async with session_factory() as session:
        await SqlAlchemyAnalysisRepository(session).save_annotations([])
        await session.execute(update(VariantAnnotation).values(clinical_significance="Benign"))
        await session.commit()
    rerun = await postgres_client.post(f"{analysis_url}/annotate")
    assert rerun.status_code == 200, rerun.text
    assert rerun.json()["matched_count"] == 2000

    async with session_factory() as session:
        counts = await session.execute(
            select(VariantAnnotation.clinical_significance, func.count()).group_by(
                VariantAnnotation.clinical_significance
            )
        )
        assert counts.all() == [("Pathogenic", 2000)]
    filtered = await postgres_client.get(
        f"{analysis_url}/variants", params={"significance": "Pathogenic", "offset": 1999}
    )
    assert filtered.status_code == 200
    assert [row["pos"] for row in filtered.json()] == [2000]
