from uuid import uuid4

import pytest


@pytest.mark.anyio
async def test_analysis_openapi_uses_vcf_file_id_for_both_paths(file_api_client):
    response = await file_api_client.client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    for endpoint, method in (("annotate", "post"), ("variants", "get")):
        operation = spec["paths"][f"/api/v1/analysis/{{vcf_file_id}}/{endpoint}"][method]
        assert [p["name"] for p in operation["parameters"] if p["in"] == "path"] == ["vcf_file_id"]
    assert "vcf_id" in spec["components"]["schemas"]["AnnotatedVariantRead"]["properties"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "params",
    [
        {"min_quality": "nan"},
        {"max_quality": "inf"},
        {"min_quality": 40, "max_quality": 30},
        {"min_af": 0.5, "max_af": 0.05},
        {"min_af": -0.1},
        {"max_af": 1.1},
        {"limit": 0},
        {"limit": 1001},
        {"offset": -1},
    ],
)
async def test_query_variants_rejects_invalid_parameters(file_api_client, params):
    response = await file_api_client.client.get(
        f"/api/v1/analysis/{uuid4()}/variants", params=params
    )
    assert response.status_code == 422


@pytest.mark.anyio
async def test_query_variants_returns_404_for_unknown_vcf(file_api_client):
    response = await file_api_client.client.get(
        f"/api/v1/analysis/{uuid4()}/variants", params={"gene": "GENE1"}
    )
    assert response.status_code == 404
    assert "X-Annotation-Warning" not in response.headers


@pytest.mark.anyio
@pytest.mark.parametrize(
    "params",
    [{"min_qual": "inf"}, {"min_af": -0.1}, {"min_af": 1.1}, {"limit": 1001}, {"offset": -1}],
)
async def test_high_risk_variants_reject_invalid_thresholds(file_api_client, params):
    response = await file_api_client.client.get(
        f"/api/v1/analysis/{uuid4()}/high-risk-variants", params=params
    )
    assert response.status_code == 422


@pytest.mark.anyio
@pytest.mark.parametrize("params, status", [({}, 404), ({"assembly": "invalid"}, 422)])
async def test_annotate_rejects_unknown_vcf_or_invalid_assembly(file_api_client, params, status):
    response = await file_api_client.client.post(
        f"/api/v1/analysis/{uuid4()}/annotate", params=params
    )
    assert response.status_code == status
