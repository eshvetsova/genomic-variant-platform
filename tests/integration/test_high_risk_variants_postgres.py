from uuid import uuid4

import pytest

from tests.samples import annotation_bytes, simplified_annotation_row, vcf_bytes, vcf_record


@pytest.mark.integration
@pytest.mark.anyio
async def test_high_risk_variants_filter_and_warn_until_annotation_completes(postgres_client):
    project = await postgres_client.post(
        "/api/v1/projects/",
        json={"name": "High risk report", "lead_scientist": "Dr. Integration"},
    )
    assert project.status_code == 201
    project_url = f"/api/v1/projects/{project.json()['project_id']}"

    async def upload_vcf(*records):
        upload = await postgres_client.post(
            f"{project_url}/vcf/",
            files={"file": ("cohort.vcf", vcf_bytes(*records, assembly="GRCh38"))},
        )
        assert upload.status_code == 201, upload.text
        return f"/api/v1/analysis/{upload.json()['vcf_file_id']}"

    analysis_url = await upload_vcf(
        vcf_record(100, qual="100", info="AF=0.1"),
        vcf_record(101, qual="110", info="AF=0.2"),
        vcf_record(102, qual="99", info="AF=0.1"),
        vcf_record(103, qual="100", info="AF=0.09"),
        vcf_record(104, info="AF=0.1"),
        vcf_record(105, qual="100"),
        vcf_record(106, qual="120", info="AF=0.3"),
        vcf_record(107, qual="120", info="AF=0.3"),
        *(vcf_record(pos, qual="100", info="AF=0.1") for pos in range(108, 158)),
        vcf_record(158, qual="120", info="AF=0.3"),
        vcf_record(159, qual="100", info="AF=0"),
    )
    other_analysis_url = await upload_vcf(vcf_record(300, qual="120", info="AF=0.3"))
    unmatched_analysis_url = await upload_vcf(vcf_record(400, qual="120", info="AF=0.3"))
    report_url = f"{analysis_url}/high-risk-variants"
    warning = "X-Annotation-Warning"

    unknown = await postgres_client.get(f"/api/v1/analysis/{uuid4()}/high-risk-variants")
    assert unknown.status_code == 404
    pending = await postgres_client.get(report_url)
    assert pending.status_code == 200
    assert pending.json() == []
    assert warning in pending.headers

    def annotation(position, significance="Pathogenic"):
        row = simplified_annotation_row(str(position))
        row[5] = significance
        row[8:10] = [str(position), str(position)]
        return row

    primary = [
        annotation(100),
        annotation(101, "Likely_pathogenic"),
        *(annotation(pos) for pos in range(102, 106)),
        annotation(106, "Conflicting classifications of pathogenicity"),
        annotation(108, "likely Pathogenic"),
        *(annotation(pos) for pos in range(109, 158)),
        annotation(158, "Pathogenic/Likely_pathogenic"),
        annotation(159),
        annotation(300),
    ]
    secondary = [annotation(100, "likely Pathogenic")]
    disagreement = [annotation(100, "Benign")]
    for name, rows in (("primary", primary), ("secondary", secondary), ("benign", disagreement)):
        uploaded = await postgres_client.post(
            f"{project_url}/annotation/",
            files={"file": (f"{name}.tsv", annotation_bytes(*rows))},
        )
        assert uploaded.status_code == 201, uploaded.text
    for url in (analysis_url, other_analysis_url):
        run = await postgres_client.post(f"{url}/annotate")
        assert run.status_code == 200, run.text

    default = await postgres_client.get(report_url)
    assert default.status_code == 200, default.text
    assert warning not in default.headers
    assert [row["pos"] for row in default.json()] == [100, 101, *range(108, 156)]
    assert sorted(a["clinical_significance"] for a in default.json()[0]["annotations"]) == [
        "Pathogenic",
        "likely Pathogenic",
    ]
    tail = await postgres_client.get(report_url, params={"offset": 50})
    assert [row["pos"] for row in tail.json()] == [156, 157, 158]
    first = await postgres_client.get(report_url, params={"limit": 1})
    second = await postgres_client.get(report_url, params={"limit": 1, "offset": 1})
    assert [row["pos"] for row in first.json()] == [100]
    assert len(first.json()[0]["annotations"]) == 2
    assert [row["pos"] for row in second.json()] == [101]
    normalized = await postgres_client.get(
        f"{analysis_url}/variants", params={"significance": " LiKeLy__  pathogenic "}
    )
    assert [row["pos"] for row in normalized.json()] == [100, 101, 108]

    general = await postgres_client.get(f"{analysis_url}/variants", params={"limit": 1})
    assert general.status_code == 200
    assert {a["clinical_significance"] for a in general.json()[0]["annotations"]} == {
        "Benign",
        "Pathogenic",
        "likely Pathogenic",
    }
    relaxed = await postgres_client.get(
        report_url, params={"min_qual": 99, "min_af": 0.09, "limit": 100}
    )
    assert [row["pos"] for row in relaxed.json()] == [100, 101, 102, 103, *range(108, 159)]
    strict = await postgres_client.get(report_url, params={"min_qual": 110, "min_af": 0.2})
    assert [row["pos"] for row in strict.json()] == [101, 158]
    assert [
        annotation["clinical_significance"] for annotation in strict.json()[1]["annotations"]
    ] == ["Pathogenic/Likely_pathogenic"]
    zero_af = await postgres_client.get(report_url, params={"min_af": 0, "limit": 100})
    assert zero_af.status_code == 200
    assert [row["pos"] for row in zero_af.json()] == [100, 101, 103, *range(108, 160)]
    empty = await postgres_client.get(report_url, params={"min_af": 1})
    assert empty.status_code == 200
    assert empty.json() == []
    assert warning not in empty.headers

    unmatched_run = await postgres_client.post(f"{unmatched_analysis_url}/annotate")
    assert unmatched_run.status_code == 200
    assert unmatched_run.json()["matched_count"] == 0
    unmatched_report = await postgres_client.get(f"{unmatched_analysis_url}/high-risk-variants")
    assert unmatched_report.status_code == 200
    assert unmatched_report.json() == []
    assert warning not in unmatched_report.headers
