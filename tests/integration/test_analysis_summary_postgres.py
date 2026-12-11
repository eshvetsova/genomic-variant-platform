from uuid import UUID, uuid4

import pytest
from sqlalchemy import update

from app.models.vcf import Variant
from tests.samples import annotation_bytes, simplified_annotation_row, vcf_bytes, vcf_record


@pytest.mark.integration
@pytest.mark.anyio
async def test_vcf_summary_aggregates_and_annotation_warning(postgres_client):
    project = await postgres_client.post(
        "/api/v1/projects/",
        json={"name": "VCF summary", "lead_scientist": "Dr. Integration"},
    )
    assert project.status_code == 201
    project_path = f"/api/v1/projects/{project.json()['project_id']}"

    async def upload_vcf(*records):
        response = await postgres_client.post(
            f"{project_path}/vcf/",
            files={"file": ("cohort.vcf", vcf_bytes(*records, assembly="GRCh38"))},
        )
        assert response.status_code == 201, response.text
        return response.json()["vcf_file_id"]

    frequencies = [0, 0.009, 0.01, 0.05, 0.10, 0.499, 0.50, 1]
    quality = ["10", "20", "30", "60"]
    vcf_file_id = await upload_vcf(
        *(
            vcf_record(
                100 + index,
                qual=quality[index] if index < len(quality) else ".",
                info=f"AF={frequencies[index]}" if index < len(frequencies) else ".",
            )
            for index in range(12)
        )
    )
    other_vcf_file_id = await upload_vcf(vcf_record(200, qual="1000", info="AF=0.01"))
    empty_vcf_file_id = await upload_vcf()
    summary_url = f"/api/v1/analysis/{vcf_file_id}/summary"
    empty_summary_url = f"/api/v1/analysis/{empty_vcf_file_id}/summary"

    # The importer rejects out-of-range AF. Simulate a previously stored invalid value.
    session_factory = postgres_client._transport.app.state.test_session_factory
    async with session_factory() as session:
        await session.execute(
            update(Variant)
            .where(Variant.vcf_file_id == UUID(vcf_file_id), Variant.pos == 111)
            .values(af=1.1)
        )
        await session.commit()

    unknown = await postgres_client.get(f"/api/v1/analysis/{uuid4()}/summary")
    assert unknown.status_code == 404
    warning = "X-Annotation-Warning"
    pending = await postgres_client.get(summary_url)
    assert pending.status_code == 200, pending.text
    assert warning in pending.headers
    initial = pending.json()
    assert initial["total_variant_count"] == 12
    assert initial["quality"] == {"mean": 30, "median": 25, "min": 10, "max": 60}
    assert initial["allele_frequency"] == {
        "buckets": [
            {
                "lower_bound": lower,
                "upper_bound": upper,
                "upper_inclusive": upper == 1,
                "variant_count": count,
            }
            for lower, upper, count in (
                (0, 0.01, 2),
                (0.01, 0.05, 1),
                (0.05, 0.10, 1),
                (0.10, 0.50, 2),
                (0.50, 1, 2),
            )
        ],
        "missing_count": 3,
        "out_of_range_count": 1,
    }
    assert initial["top_genes"] == initial["clinical_significance"] == []

    empty = await postgres_client.get(empty_summary_url)
    assert empty.status_code == 200
    assert warning in empty.headers
    assert empty.json()["total_variant_count"] == 0
    assert empty.json()["quality"] == {"mean": None, "median": None, "min": None, "max": None}
    assert all(
        bucket["variant_count"] == 0 for bucket in empty.json()["allele_frequency"]["buckets"]
    )

    def annotation(position, gene, significance="Pathogenic"):
        row = simplified_annotation_row(str(position))
        row[4:6] = [gene, significance]
        row[8:10] = [str(position), str(position)]
        return row

    primary = [
        *(annotation(100 + index, f"GENE{index:02}") for index in range(11)),
        annotation(111, "GENE10"),
        annotation(200, "UNRELATED", "Uncertain significance"),
    ]
    secondary = [annotation(100, "GENE00"), annotation(110, "GENE10", "Benign")]
    for name, rows in (("primary", primary), ("secondary", secondary)):
        uploaded = await postgres_client.post(
            f"{project_path}/annotation/",
            files={"file": (f"{name}.tsv", annotation_bytes(*rows))},
        )
        assert uploaded.status_code == 201, uploaded.text
    for file_id, matches in ((vcf_file_id, 14), (other_vcf_file_id, 1), (empty_vcf_file_id, 0)):
        run = await postgres_client.post(f"/api/v1/analysis/{file_id}/annotate")
        assert run.status_code == 200, run.text
        assert run.json()["matched_count"] == matches

    complete = await postgres_client.get(summary_url)
    assert complete.status_code == 200, complete.text
    assert warning not in complete.headers
    assert complete.json() == {
        **initial,
        "top_genes": [
            {"gene": "GENE10", "variant_count": 2},
            *({"gene": f"GENE{index:02}", "variant_count": 1} for index in range(9)),
        ],
        "clinical_significance": [
            {"significance": "Benign", "variant_count": 1},
            {"significance": "Pathogenic", "variant_count": 12},
        ],
    }
    completed_empty = await postgres_client.get(empty_summary_url)
    assert completed_empty.status_code == 200
    assert warning not in completed_empty.headers
    assert completed_empty.json() == empty.json()
