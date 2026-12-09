import gzip
from uuid import UUID

import pytest

from app.models.project import Project
from tests.samples import (
    annotation_bytes,
    simplified_annotation_row,
    vcf_bytes,
    vcf_record,
)

PROJECT_ID = "00000000-0000-0000-0000-000000000001"


@pytest.mark.anyio
async def test_vcf_upload_returns_201_location_and_keeps_storage_key_private(file_api_client):
    result = file_api_client
    response = await result.client.post(
        f"/api/v1/projects/{PROJECT_ID}/vcf/",
        files={"file": ("sample.vcf", vcf_bytes(vcf_record()))},
    )
    assert response.status_code == 201
    assert response.headers["location"].endswith(
        f"/api/v1/projects/{PROJECT_ID}/vcf/{response.json()['vcf_file_id']}"
    )
    assert "s3_key" not in response.json()
    assert len(result.storage.files) == 1
    assert next(iter(result.storage.files)).endswith(response.json()["vcf_file_id"])
    assert result.session.commits == 1


@pytest.mark.anyio
async def test_vcf_list_and_detail_return_200_and_page_variants(file_api_client):
    result = file_api_client
    uploaded = await result.client.post(
        f"/api/v1/projects/{PROJECT_ID}/vcf/",
        files={"file": ("sample.vcf", vcf_bytes(vcf_record(1), vcf_record(2), vcf_record(3)))},
    )
    vcf_id = uploaded.json()["vcf_file_id"]
    listing = await result.client.get(f"/api/v1/projects/{PROJECT_ID}/vcf/")
    page = await result.client.get(f"/api/v1/projects/{PROJECT_ID}/vcf/{vcf_id}?limit=1&offset=1")
    assert listing.status_code == 200
    assert len(listing.json()) == 1
    assert page.status_code == 200
    assert len(page.json()["variants"]) == 1
    assert page.json()["variants"][0]["pos"] == 2
    assert "s3_key" not in page.json()


@pytest.mark.anyio
async def test_vcf_filter_dot_is_returned_as_null(file_api_client):
    result = file_api_client
    uploaded = await result.client.post(
        f"/api/v1/projects/{PROJECT_ID}/vcf/",
        files={"file": ("sample.vcf", vcf_bytes(vcf_record(filter=".")))},
    )
    vcf_id = uploaded.json()["vcf_file_id"]

    detail = await result.client.get(f"/api/v1/projects/{PROJECT_ID}/vcf/{vcf_id}")

    assert detail.status_code == 200
    assert detail.json()["variants"][0]["filter"] is None


@pytest.mark.anyio
async def test_vcf_delete_returns_204_and_removes_object_after_commit(file_api_client):
    result = file_api_client
    uploaded = await result.client.post(
        f"/api/v1/projects/{PROJECT_ID}/vcf/",
        files={"file": ("sample.vcf", vcf_bytes(vcf_record()))},
    )
    file_id = uploaded.json()["vcf_file_id"]
    key = next(iter(result.storage.files))
    response = await result.client.delete(f"/api/v1/projects/{PROJECT_ID}/vcf/{file_id}")
    assert response.status_code == 204
    assert key not in result.storage.files


@pytest.mark.anyio
async def test_annotation_upload_get_list_delete_lifecycle(file_api_client):
    result = file_api_client
    uploaded = await result.client.post(
        f"/api/v1/projects/{PROJECT_ID}/annotation/",
        files={"file": ("clinvar.tsv", annotation_bytes(simplified_annotation_row()))},
    )
    assert uploaded.status_code == 201
    annotation_id = uploaded.json()["annotation_file_id"]
    assert uploaded.headers["location"].endswith(
        f"/api/v1/projects/{PROJECT_ID}/annotation/{annotation_id}"
    )
    assert "s3_key" not in uploaded.json()
    listing = await result.client.get(f"/api/v1/projects/{PROJECT_ID}/annotation/")
    detail = await result.client.get(f"/api/v1/projects/{PROJECT_ID}/annotation/{annotation_id}")
    assert listing.status_code == detail.status_code == 200
    assert detail.json()["entry_count"] == 1
    key = next(iter(result.storage.files))
    deleted = await result.client.delete(
        f"/api/v1/projects/{PROJECT_ID}/annotation/{annotation_id}"
    )
    assert deleted.status_code == 204
    assert key not in result.storage.files


@pytest.mark.anyio
async def test_404_for_missing_projects_and_files(file_api_client):
    result = file_api_client
    result.session.project = None
    missing_project = await result.client.get(f"/api/v1/projects/{PROJECT_ID}/vcf/")
    assert missing_project.status_code == 404
    result.session.project = Project(
        project_id=UUID(PROJECT_ID), name="Test cohort", lead_scientist="Dr. Test"
    )
    result.session.vcf_files = []
    missing_vcf = await result.client.get(
        f"/api/v1/projects/{PROJECT_ID}/vcf/00000000-0000-0000-0000-000000000002"
    )
    missing_annotation = await result.client.get(
        f"/api/v1/projects/{PROJECT_ID}/annotation/00000000-0000-0000-0000-000000000003"
    )
    assert missing_vcf.status_code == missing_annotation.status_code == 404


@pytest.mark.anyio
async def test_422_for_invalid_extension_and_invalid_query(file_api_client):
    result = file_api_client
    bad_upload = await result.client.post(
        f"/api/v1/projects/{PROJECT_ID}/vcf/", files={"file": ("file.bin", b"x")}
    )
    bad_page = await result.client.get(f"/api/v1/projects/{PROJECT_ID}/vcf/x?limit=1001")
    assert bad_upload.status_code == 422
    assert bad_page.status_code == 422


@pytest.mark.anyio
async def test_vcf_upload_stores_reference_only_alt_rows_with_null_alt(file_api_client):
    response = await file_api_client.client.post(
        f"/api/v1/projects/{PROJECT_ID}/vcf/",
        files={
            "file": (
                "mixed.vcf",
                vcf_bytes(vcf_record(100, alt="."), vcf_record(200, alt="G")),
            )
        },
    )

    assert response.status_code == 201
    assert response.json()["variant_count"] == 2
    detail = await file_api_client.client.get(
        f"/api/v1/projects/{PROJECT_ID}/vcf/{response.json()['vcf_file_id']}"
    )
    variants = detail.json()["variants"]
    assert [(variant["pos"], variant["alt"]) for variant in variants] == [
        (100, None),
        (200, "G"),
    ]


@pytest.mark.anyio
async def test_413_content_length_rejected_before_body_is_read(file_api_client):
    response = await file_api_client.client.post(
        f"/api/v1/projects/{PROJECT_ID}/vcf/",
        content=b"",
        headers={"Content-Length": "2049"},
    )
    assert response.status_code == 413


@pytest.mark.anyio
async def test_invalid_content_length_falls_through_to_normal_validation(file_api_client):
    response = await file_api_client.client.post(
        f"/api/v1/projects/{PROJECT_ID}/vcf/",
        content=b"",
        headers={"Content-Length": "invalid"},
    )
    assert response.status_code == 422


@pytest.mark.anyio
async def test_413_decompressed_upload_size(file_api_client):
    data = gzip.compress(vcf_bytes(vcf_record()) + b"#" * 3000)
    response = await file_api_client.client.post(
        f"/api/v1/projects/{PROJECT_ID}/vcf/",
        files={"file": ("large.vcf.gz", data)},
    )
    assert response.status_code == 413


@pytest.mark.anyio
async def test_annotation_gzip_extension_is_supported(file_api_client):
    data = gzip.compress(annotation_bytes(simplified_annotation_row()))
    response = await file_api_client.client.post(
        f"/api/v1/projects/{PROJECT_ID}/annotation/",
        files={"file": ("clinvar.tsv.gz", data)},
    )
    assert response.status_code == 201


@pytest.mark.anyio
@pytest.mark.parametrize("filename", ["a.vcf", "a.VCF", "a.vcf.gz"])
async def test_vcf_accepts_documented_extensions(file_api_client, filename):
    result = file_api_client
    data = vcf_bytes(vcf_record())
    if filename.endswith(".gz"):
        data = gzip.compress(data)
    response = await result.client.post(
        f"/api/v1/projects/{PROJECT_ID}/vcf/", files={"file": (filename, data)}
    )
    assert response.status_code == 201


@pytest.mark.anyio
@pytest.mark.parametrize("filename", ["a.tsv", "a.TXT", "a.txt.gz", "a.tsv.gz"])
async def test_annotation_accepts_documented_extensions(file_api_client, filename):
    result = file_api_client
    data = annotation_bytes(simplified_annotation_row())
    if filename.endswith(".gz"):
        data = gzip.compress(data)
    response = await result.client.post(
        f"/api/v1/projects/{PROJECT_ID}/annotation/", files={"file": (filename, data)}
    )
    assert response.status_code == 201


@pytest.mark.anyio
async def test_upload_exact_file_size_check_returns_413(file_api_client):
    content = vcf_bytes(vcf_record()) + b"#" * 3000
    response = await file_api_client.client.post(
        f"/api/v1/projects/{PROJECT_ID}/vcf/",
        files={"file": ("large.vcf", content)},
        headers={"Content-Length": "10"},
    )
    assert response.status_code == 413


@pytest.mark.anyio
@pytest.mark.parametrize("endpoint", ["vcf", "annotation"])
async def test_upload_rejects_filename_over_255_characters(file_api_client, endpoint):
    suffix = ".vcf" if endpoint == "vcf" else ".tsv"
    filename = "x" * (256 - len(suffix)) + suffix
    path = f"/api/v1/projects/{PROJECT_ID}/{endpoint}/"
    content = (
        vcf_bytes(vcf_record())
        if endpoint == "vcf"
        else annotation_bytes(simplified_annotation_row())
    )
    response = await file_api_client.client.post(path, files={"file": (filename, content)})
    assert response.status_code == 422


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", f"/api/v1/projects/{PROJECT_ID}/vcf/"),
        ("get", f"/api/v1/projects/{PROJECT_ID}/vcf/00000000-0000-0000-0000-000000000002"),
        ("delete", f"/api/v1/projects/{PROJECT_ID}/vcf/00000000-0000-0000-0000-000000000002"),
        ("get", f"/api/v1/projects/{PROJECT_ID}/annotation/"),
        ("get", f"/api/v1/projects/{PROJECT_ID}/annotation/00000000-0000-0000-0000-000000000002"),
        (
            "delete",
            f"/api/v1/projects/{PROJECT_ID}/annotation/00000000-0000-0000-0000-000000000002",
        ),
    ],
)
async def test_file_endpoints_return_404_for_missing_project(file_api_client, method, path):
    file_api_client.session.project = None
    response = await getattr(file_api_client.client, method)(path)
    assert response.status_code == 404


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("method", "path", "collection"),
    [
        ("get", f"/api/v1/projects/{PROJECT_ID}/vcf/00000000-0000-0000-0000-000000000002", "vcf"),
        (
            "delete",
            f"/api/v1/projects/{PROJECT_ID}/vcf/00000000-0000-0000-0000-000000000002",
            "vcf",
        ),
        (
            "delete",
            f"/api/v1/projects/{PROJECT_ID}/annotation/00000000-0000-0000-0000-000000000002",
            "annotation",
        ),
    ],
)
async def test_file_detail_and_delete_return_404_when_file_missing(
    file_api_client, method, path, collection
):
    file_api_client.session.vcf_files = []
    file_api_client.session.annotation_files = []
    response = await getattr(file_api_client.client, method)(path)
    assert response.status_code == 404


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", f"/api/v1/projects/{PROJECT_ID}/vcf/00000000-0000-0000-0000-000000000002"),
        ("delete", f"/api/v1/projects/{PROJECT_ID}/vcf/00000000-0000-0000-0000-000000000002"),
        (
            "get",
            f"/api/v1/projects/{PROJECT_ID}/annotation/00000000-0000-0000-0000-000000000002",
        ),
        (
            "delete",
            f"/api/v1/projects/{PROJECT_ID}/annotation/00000000-0000-0000-0000-000000000002",
        ),
    ],
)
async def test_delete_and_detail_missing_resource_return_404(file_api_client, method, path):
    result = file_api_client
    result.session.vcf_files = []
    result.session.annotation_files = []
    response = await getattr(result.client, method)(path)
    assert response.status_code == 404


@pytest.mark.anyio
async def test_annotation_invalid_upload_returns_422(file_api_client):
    response = await file_api_client.client.post(
        f"/api/v1/projects/{PROJECT_ID}/annotation/",
        files={"file": ("clinvar.tsv", b"bad\n")},
    )
    assert response.status_code == 422


@pytest.mark.anyio
async def test_annotation_file_size_is_checked_after_read(file_api_client):
    content = annotation_bytes(simplified_annotation_row()) + b"#" * 3000
    response = await file_api_client.client.post(
        f"/api/v1/projects/{PROJECT_ID}/annotation/",
        files={"file": ("large.tsv", content)},
        headers={"Content-Length": "10"},
    )
    assert response.status_code == 413


@pytest.mark.anyio
async def test_annotation_missing_project_and_file_delete_return_404(file_api_client):
    result = file_api_client
    result.session.project = None
    url = f"/api/v1/projects/{PROJECT_ID}/annotation/00000000-0000-0000-0000-000000000002"
    assert (await result.client.delete(url)).status_code == 404
    result.session.project = Project(
        project_id=UUID(PROJECT_ID), name="Test", lead_scientist="Dr. Test"
    )
    assert (await result.client.delete(url)).status_code == 404


@pytest.mark.anyio
@pytest.mark.parametrize("endpoint", ["vcf", "annotation"])
async def test_upload_missing_project_returns_404(file_api_client, endpoint):
    result = file_api_client
    result.session.project = None
    filename = "a.vcf" if endpoint == "vcf" else "a.tsv"
    content = (
        vcf_bytes(vcf_record())
        if endpoint == "vcf"
        else annotation_bytes(simplified_annotation_row())
    )
    response = await result.client.post(
        f"/api/v1/projects/{PROJECT_ID}/{endpoint}/",
        files={"file": (filename, content)},
    )
    assert response.status_code == 404


@pytest.mark.anyio
@pytest.mark.parametrize("filename", ["bad.txt", "sample.vcf.txt", "sample.gz", ""])
async def test_vcf_rejects_unsupported_extensions(file_api_client, filename):
    response = await file_api_client.client.post(
        f"/api/v1/projects/{PROJECT_ID}/vcf/", files={"file": (filename, b"data")}
    )
    assert response.status_code == 422


@pytest.mark.anyio
@pytest.mark.parametrize("filename", ["bad.vcf", "sample.csv", "sample.gz"])
async def test_annotation_rejects_unsupported_extensions(file_api_client, filename):
    response = await file_api_client.client.post(
        f"/api/v1/projects/{PROJECT_ID}/annotation/", files={"file": (filename, b"data")}
    )
    assert response.status_code == 422
