from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update

from app.models.annotation import AnnotationFile, VariantAnnotation
from app.models.vcf import Variant, VcfFile
from tests.samples import annotation_bytes, simplified_annotation_row, vcf_bytes, vcf_record


@pytest.fixture
async def assembly_project(postgres_client):
    created = await postgres_client.post(
        "/api/v1/projects/",
        json={"name": "Assembly matching", "lead_scientist": "Dr. Integration"},
    )
    assert created.status_code == 201
    return f"/api/v1/projects/{created.json()['project_id']}"


@pytest.mark.integration
@pytest.mark.anyio
async def test_annotation_uses_vcf_coordinates_and_assembly_and_preserves_classifications(
    postgres_client, assembly_project
):
    vcf_data = vcf_bytes(
        vcf_record(100, qual="150", info="AF=0.2"),
        vcf_record(101, qual="150", info="AF=0.2"),
        assembly="GRCh38",
    )
    conflict = await postgres_client.post(
        f"{assembly_project}/vcf/",
        data={"assembly": "GRCh37"},
        files={"file": ("sample.vcf", vcf_data)},
    )
    assert conflict.status_code == 422
    uploaded = await postgres_client.post(
        f"{assembly_project}/vcf/", files={"file": ("sample.vcf", vcf_data)}
    )
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["assembly"] == "GRCh38"
    vcf_id = uploaded.json()["vcf_file_id"]
    route = f"/api/v1/analysis/{vcf_id}"
    vcf_url = f"{assembly_project}/vcf/{vcf_id}"
    assert (await postgres_client.get(vcf_url)).json()["assembly"] == "GRCh38"

    # Simulate an upload predating the assembly column so annotation recovers the header.
    session_factory = postgres_client._transport.app.state.test_session_factory
    async with session_factory() as session:
        await session.execute(
            update(VcfFile).where(VcfFile.vcf_file_id == UUID(vcf_id)).values(assembly=None)
        )
        await session.commit()

    benign = simplified_annotation_row("1")
    benign[5], benign[9] = "Benign", "101"
    pathogenic = benign.copy()
    pathogenic[5] = "Pathogenic"
    cross_build = benign.copy()
    cross_build[3:6] = ["GRCh37", "OTHER", "Likely_pathogenic"]
    mixed = annotation_bytes(
        *(row + ["101"] + ["."] * 19 for row in (benign, pathogenic, cross_build, pathogenic)),
        full=True,
    ).replace(b"Column12", b"Start", 1)
    legacy_indel = benign.copy()
    legacy_indel[11] = "AC"
    legacy = annotation_bytes(legacy_indel).replace(b"PositionVCF", b"Start", 1)
    sources = []
    for filename, data in (
        ("mixed.tsv", mixed),
        ("legacy.tsv", legacy),
        ("old-columns.tsv", annotation_bytes(benign)),
    ):
        response = await postgres_client.post(
            f"{assembly_project}/annotation/", files={"file": (filename, data)}
        )
        assert response.status_code == 201, response.text
        sources.append(response.json()["annotation_file_id"])

    storage = postgres_client._transport.app.state.file_storage
    async with session_factory() as session:
        old_source = await session.get(AnnotationFile, UUID(sources[2]))
        storage.files[old_source.s3_key] = storage.files[old_source.s3_key].replace(
            b"GeneSymbol", b"Unused", 1
        )
        variant_id = await session.scalar(
            select(Variant.variant_id).where(
                Variant.vcf_file_id == UUID(vcf_id), Variant.pos == 101
            )
        )
        session.add(
            VariantAnnotation(
                variant_id=variant_id,
                annotation_file_id=UUID(sources[2]),
                gene="LEGACY",
                clinical_significance="Pathogenic",
            )
        )
        await session.commit()
    before = await postgres_client.get(f"{route}/variants")
    assert all(not row["annotations"] for row in before.json())

    bad_selection = await postgres_client.post(
        f"{route}/annotate", params={"annotation_file_ids": str(uuid4())}
    )
    assert bad_selection.status_code == 404
    legacy_only = await postgres_client.post(
        f"{route}/annotate", params={"annotation_file_ids": sources[1]}
    )
    assert legacy_only.status_code == 422
    assert sources[1] in legacy_only.json()["detail"]
    assert "PositionVCF" in legacy_only.json()["detail"]
    assert (await postgres_client.get(vcf_url)).json()["assembly"] is None

    annotated = await postgres_client.post(f"{route}/annotate")
    assert annotated.status_code == 200, annotated.text
    assert annotated.json()["matched_count"] == 1
    assert annotated.json()["warnings"] == {}
    assert set(annotated.json()["skipped_files"]) == set(sources[1:])
    assert "GeneSymbol" in annotated.json()["skipped_files"][sources[2]]
    assert (await postgres_client.get(vcf_url)).json()["assembly"] == "GRCh38"
    variants = (await postgres_client.get(f"{route}/variants")).json()
    assert [row["pos"] for row in variants] == [100, 101]
    assert {item["clinical_significance"] for item in variants[0]["annotations"]} == {
        "Pathogenic",
        "Benign",
    }
    assert {item["coordinate_source"] for item in variants[0]["annotations"]} == {"position_vcf"}
    assert variants[1]["annotations"] == []
    high_risk = (await postgres_client.get(f"{route}/high-risk-variants")).json()
    assert [row["pos"] for row in high_risk] == [100]

    selected = await postgres_client.post(
        f"{route}/annotate", params={"annotation_file_ids": sources[0]}
    )
    assert selected.json()["skipped_files"] == {}
    assert (await postgres_client.get(f"{route}/variants")).json() == variants


@pytest.mark.integration
@pytest.mark.anyio
async def test_annotate_start_fallback_warns_and_matches_only_same_assembly_snvs(
    postgres_client, assembly_project
):
    def clinvar_row(pos, *, assembly="GRCh38", alt="C"):
        row = simplified_annotation_row(str(pos))
        row[3] = assembly
        row[8:10] = [str(pos), str(pos)]
        row[11] = alt
        return row

    clinvar = annotation_bytes(
        clinvar_row(100),
        clinvar_row(101, alt="AC"),
        clinvar_row(102, assembly="GRCh37"),
        clinvar_row(103, assembly="GRCh37", alt="AC"),
    ).replace(b"PositionVCF", b"Start", 1)
    source = await postgres_client.post(
        f"{assembly_project}/annotation/", files={"file": ("clinvar_simplified.tsv", clinvar)}
    )
    assert source.status_code == 201, source.text
    source_id = source.json()["annotation_file_id"]

    vcf = await postgres_client.post(
        f"{assembly_project}/vcf/",
        files={
            "file": (
                "sample.vcf",
                vcf_bytes(
                    vcf_record(100, qual="150", info="AF=0.2"),
                    vcf_record(101, alt="AC", qual="150", info="AF=0.2"),
                    vcf_record(102, qual="150", info="AF=0.2"),
                    assembly="GRCh38",
                ),
            )
        },
    )
    assert vcf.status_code == 201, vcf.text
    route = f"/api/v1/analysis/{vcf.json()['vcf_file_id']}"
    run = await postgres_client.post(f"{route}/annotate")
    assert run.status_code == 200, run.text
    expected_warnings = {
        source_id: {
            "message": "PositionVCF was not found. Using Start for single-base substitutions only.",
            "skipped_non_snv_rows": 1,
        }
    }
    assert run.json()["matched_count"] == 1
    assert run.json()["warnings"] == expected_warnings
    assert run.json()["skipped_files"] == {}

    report = await postgres_client.get(f"{route}/high-risk-variants")
    assert report.status_code == 200, report.text
    assert [row["pos"] for row in report.json()] == [100]
    assert report.json()[0]["annotations"][0]["coordinate_source"] == "start"
    page = await postgres_client.get(f"{route}/variants")
    assert page.status_code == 200, page.text
    assert [row["annotations"] for row in page.json()] == [
        report.json()[0]["annotations"],
        [],
        [],
    ]

    unmatched = await postgres_client.post(
        f"{assembly_project}/vcf/",
        files={"file": ("unmatched.vcf", vcf_bytes(vcf_record(999), assembly="GRCh38"))},
    )
    assert unmatched.status_code == 201, unmatched.text
    unmatched_route = f"/api/v1/analysis/{unmatched.json()['vcf_file_id']}"
    zero = await postgres_client.post(f"{unmatched_route}/annotate")
    assert zero.status_code == 200, zero.text
    assert zero.json()["matched_count"] == 0
    assert zero.json()["warnings"] == expected_warnings


@pytest.mark.integration
@pytest.mark.anyio
async def test_explicit_assembly_for_headerless_inputs(postgres_client, assembly_project):
    vcf_data = vcf_bytes(vcf_record(100))
    anonymous = await postgres_client.post(
        f"{assembly_project}/vcf/", files={"file": ("sample.vcf", vcf_data)}
    )
    assert anonymous.status_code == 201
    assert anonymous.json()["assembly"] is None
    vcf_id = anonymous.json()["vcf_file_id"]
    route = f"/api/v1/analysis/{vcf_id}"
    source = annotation_bytes(simplified_annotation_row()).replace(b"Assembly", b"GeneID", 1)
    uploaded = await postgres_client.post(
        f"{assembly_project}/annotation/",
        data={"assembly": "hg19"},
        files={"file": ("clinvar.tsv", source)},
    )
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["assembly"] == "GRCh37"
    missing = await postgres_client.post(f"{route}/annotate")
    assert missing.status_code == 422
    assert "assembly query parameter" in missing.json()["detail"]
    assert "X-Annotation-Warning" in (await postgres_client.get(f"{route}/summary")).headers
    invalid = await postgres_client.post(f"{route}/annotate", params={"assembly": "unknown"})
    assert invalid.status_code == 422
    assert "Unsupported assembly" in invalid.json()["detail"]
    wrong = await postgres_client.post(f"{route}/annotate", params={"assembly": "GRCh38"})
    assert wrong.status_code == 422
    assert "No usable ClinVar records for GRCh38" in wrong.json()["detail"]

    done = await postgres_client.post(f"{route}/annotate", params={"assembly": "hg19"})
    assert done.status_code == 200, done.text
    assert done.json()["matched_count"] == 1
    stored = await postgres_client.get(f"{assembly_project}/vcf/{vcf_id}")
    assert stored.json()["assembly"] == "GRCh37"
    assert "X-Annotation-Warning" not in (await postgres_client.get(f"{route}/summary")).headers
    different = await postgres_client.post(f"{route}/annotate", params={"assembly": "GRCh38"})
    assert different.status_code == 422

    declared_on_upload = await postgres_client.post(
        f"{assembly_project}/vcf/",
        data={"assembly": "hg19"},
        files={"file": ("second.vcf", vcf_data)},
    )
    assert declared_on_upload.status_code == 201
    assert declared_on_upload.json()["assembly"] == "GRCh37"


@pytest.mark.integration
@pytest.mark.anyio
async def test_annotate_reports_missing_storage_objects(postgres_client, assembly_project):
    vcf = await postgres_client.post(
        f"{assembly_project}/vcf/",
        files={"file": ("sample.vcf", vcf_bytes(vcf_record(100)))},
    )
    assert vcf.status_code == 201
    vcf_id = vcf.json()["vcf_file_id"]
    route = f"/api/v1/analysis/{vcf_id}/annotate"
    source_ids = []
    for _ in range(2):
        source = await postgres_client.post(
            f"{assembly_project}/annotation/",
            files={"file": ("source.tsv", annotation_bytes(simplified_annotation_row()))},
        )
        assert source.status_code == 201
        source_ids.append(source.json()["annotation_file_id"])
    missing_source_id = source_ids[0]
    storage = postgres_client._transport.app.state.file_storage
    await storage.delete(next(key for key in storage.files if key.endswith(missing_source_id)))

    missing_input = await postgres_client.post(
        route, params={"assembly": "GRCh38", "annotation_file_ids": missing_source_id}
    )
    assert missing_input.status_code == 422
    assert "missing from storage" in missing_input.json()["detail"]
    assert missing_source_id in missing_input.json()["detail"]

    recovered = await postgres_client.post(route, params={"assembly": "GRCh38"})
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["matched_count"] == 1
    assert "missing from storage" in recovered.json()["skipped_files"][missing_source_id]

    vcf_data = await postgres_client.post(
        f"{assembly_project}/vcf/",
        files={"file": ("missing.vcf", vcf_bytes(vcf_record(100)))},
    )
    assert vcf_data.status_code == 201
    missing_vcf_id = vcf_data.json()["vcf_file_id"]
    await storage.delete(next(key for key in storage.files if key.endswith(missing_vcf_id)))
    missing_vcf = await postgres_client.post(
        f"/api/v1/analysis/{missing_vcf_id}/annotate", params={"assembly": "GRCh38"}
    )
    assert missing_vcf.status_code == 404
    assert missing_vcf_id in missing_vcf.json()["detail"]
    assert "Re-upload the VCF" in missing_vcf.json()["detail"]
