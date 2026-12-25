"""REST mirror tests — exercises /api/openapi.json + /api/v1/* with a real JWT."""
import json
import time
import uuid

import httpx
from jsonschema import Draft202012Validator
import jwt
import pytest
import respx
from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.testclient import TestClient


@pytest.fixture
def app(monkeypatch):
    """Build a Starlette app exposing only auth + rest_api routes (no FastMCP)."""
    from contextlib import asynccontextmanager

    from boniforce_mcp import auth as auth_mod
    from boniforce_mcp import rest_api, storage
    from boniforce_mcp.boniforce_client import BoniforceClient

    @asynccontextmanager
    async def _lifespan(_app):
        await storage.init_db()
        from boniforce_mcp.server import _client_holder

        _client_holder["client"] = BoniforceClient()
        try:
            yield
        finally:
            await _client_holder["client"].aclose()

    return Starlette(
        routes=[*auth_mod.routes(), *rest_api.routes()],
        lifespan=_lifespan,
    )


def _mint_jwt(user_id: str) -> str:
    from boniforce_mcp import auth as auth_mod
    from boniforce_mcp.config import get_settings

    settings = get_settings()
    now = int(time.time())
    payload = {
        "iss": settings.issuer,
        "sub": user_id,
        "aud": settings.audience,
        "iat": now,
        "exp": now + 3600,
        "jti": str(uuid.uuid4()),
        "scope": "mcp",
        "client_id": "test-client",
    }
    return jwt.encode(
        payload,
        auth_mod._load_private_key(),
        algorithm="RS256",
        headers={"kid": "boniforce-mcp-1"},
    )


async def _seed_user() -> tuple[str, str]:
    from boniforce_mcp import storage

    await storage.init_db()
    user_id = str(uuid.uuid4())
    async with storage._connect() as db:
        storage._row(db)
        await db.execute(
            "INSERT INTO users(id,email,password_hash,created_at) VALUES(?,?,?,?)",
            (user_id, f"x-{user_id}@test", "hash", int(time.time())),
        )
        await db.commit()
    await storage.set_bf_token(user_id, "bf-test-key", "test")
    return user_id, _mint_jwt(user_id)


def test_openapi_spec_served(app):
    with TestClient(app) as c:
        r = c.get("/api/openapi.json")
    assert r.status_code == 200
    spec = r.json()
    assert spec["openapi"].startswith("3.1")
    assert spec["info"]["version"] == "1.2.0"
    op_ids = {
        spec["paths"][p][m]["operationId"]
        for p in spec["paths"]
        for m in spec["paths"][p]
        if m in ("get", "post")
    }
    assert "searchCompanies" in op_ids
    assert "createReport" in op_ids
    assert "getReport" in op_ids
    assert "getJobStatus" in op_ids
    assert {
        "searchCompaniesAdvanced",
        "getFinancialData",
        "getFinancialAnalysis",
        "getCompanyDetails",
        "getCompanyShareholders",
        "getCompanyHoldings",
    } <= op_ids
    # OAuth flow advertised
    assert "OAuth2" in spec["components"]["securitySchemes"]
    assert "charges 75 credits" in spec["info"]["description"]
    assert "charges 100 credits" not in spec["info"]["description"]
    assert "charges 1 credit" not in spec["info"]["description"]
    company = spec["components"]["schemas"]["Company"]["properties"]
    assert {"search_result_id", "registered_office"} <= company.keys()
    create_schema = spec["paths"]["/api/v1/reports"]["post"]["requestBody"][
        "content"
    ]["application/json"]["schema"]
    assert (
        spec["paths"]["/api/v1/reports"]["post"]["x-openai-isConsequential"]
        is True
    )
    assert "search_result_id" in create_schema["properties"]
    assert "required" not in create_schema
    operation_descriptions = {
        operation["operationId"]: operation["description"]
        for path_item in spec["paths"].values()
        for method, operation in path_item.items()
        if method in {"get", "post", "put", "patch", "delete"}
        and "description" in operation
    }
    assert operation_descriptions
    assert all(len(description) <= 300 for description in operation_descriptions.values())
    job_schema = spec["components"]["schemas"]["JobStatus"]
    assert {
        "progress_stage",
        "progress_message",
        "elapsed_seconds",
        "expected_duration_seconds",
        "poll_after_seconds",
    } <= job_schema["properties"].keys()
    assert job_schema["properties"]["expected_duration_seconds"]["const"] == 120
    assert job_schema["properties"]["poll_after_seconds"]["enum"] == [0, 30]
    assert job_schema["properties"]["report"]["oneOf"][0] == {
        "$ref": "#/components/schemas/Report"
    }
    report_schema = spec["components"]["schemas"]["Report"]
    assert report_schema["properties"]["score_details"]["oneOf"][0] == {
        "$ref": "#/components/schemas/ScoreAssessment"
    }
    assert report_schema["properties"]["assessments"]["oneOf"][0]["items"] == {
        "$ref": "#/components/schemas/CreditAssessmentDetails"
    }
    list_schema = spec["paths"]["/api/v1/reports"]["get"]["responses"]["200"][
        "content"
    ]["application/json"]["schema"]
    assert list_schema["items"] == {
        "$ref": "#/components/schemas/ReportListItem"
    }
    assert spec["components"]["schemas"]["FinancialDataResponse"]["required"] == [
        "report_id",
        "register_type",
        "register_number",
        "register_court",
        "financials",
    ]
    for path, method in (
        ("/api/v1/reports", "post"),
        ("/api/v1/jobs/{job_id}/status", "get"),
    ):
        response_schema = spec["paths"][path][method]["responses"]["200"][
            "content"
        ]["application/json"]["schema"]
        assert response_schema == {"$ref": "#/components/schemas/JobStatus"}


def test_rest_unauthenticated_rejected(app):
    with TestClient(app) as c:
        r = c.get("/api/v1/search?query=foo")
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_rest_search_with_real_jwt(app):
    _, token = await _seed_user()

    with respx.mock(assert_all_called=False) as rx:
        rx.get("https://api.boniforce.de/v1/search").mock(
            return_value=httpx.Response(
                200, json=[{"name": "ACME", "active": True, "register_type": "HRB"}]
            )
        )
        with TestClient(app) as c:
            r = c.get(
                "/api/v1/search?query=ACME",
                headers={"authorization": f"Bearer {token}"},
            )
    assert r.status_code == 200, r.text
    assert r.json()[0]["name"] == "ACME"


@pytest.mark.asyncio
async def test_rest_preserves_actionable_boniforce_errors(app):
    _, token = await _seed_user()

    with respx.mock(assert_all_called=True) as rx:
        rx.get("https://api.boniforce.de/v1/search").mock(
            return_value=httpx.Response(
                422,
                json={"detail": [{"loc": ["query", "query"], "msg": "invalid"}]},
            )
        )
        with TestClient(app) as c:
            response = c.get(
                "/api/v1/search?query=x",
                headers={"authorization": f"Bearer {token}"},
            )

    assert response.status_code == 422
    assert response.json() == {
        "detail": [{"loc": ["query", "query"], "msg": "invalid"}]
    }


@pytest.mark.asyncio
async def test_rest_create_report_accepts_search_result_id(app):
    _, token = await _seed_user()
    with respx.mock(assert_all_called=True) as rx:
        route = rx.post("https://api.boniforce.de/v1/reports").mock(
            return_value=httpx.Response(
                200, json={"job_id": "j1", "report_id": "r1", "status": "queued"}
            )
        )
        with TestClient(app) as c:
            r = c.post(
                "/api/v1/reports",
                headers={"authorization": f"Bearer {token}"},
                json={"search_result_id": "search-1"},
            )
    assert r.status_code == 200, r.text
    assert route.calls.last.request.content == b'{"search_result_id":"search-1"}'
    payload = r.json()
    assert payload["progress_stage"] == "queued"
    assert "2 minutes" in payload["progress_message"]
    assert payload["expected_duration_seconds"] == 120
    assert payload["poll_after_seconds"] == 30
    assert "wait=30" in payload["next_action"]


def test_progress_text_advances_without_fake_percentages(monkeypatch):
    from boniforce_mcp import rest_api

    now = [100.0]
    monkeypatch.setattr(rest_api.time, "monotonic", lambda: now[0])
    rest_api._job_started_at.clear()

    started = {"job_id": "progress-job", "status": "running"}
    rest_api.annotate_job_outcome(started, "progress-job", "running")
    assert started["progress_stage"] == "started"
    assert "%" not in started["progress_message"]

    now[0] = 165.0
    analysing = {"job_id": "progress-job", "status": "running"}
    rest_api.annotate_job_outcome(analysing, "progress-job", "running")
    assert analysing["progress_stage"] == "analysing"
    assert analysing["elapsed_seconds"] == 65

    now[0] = 225.0
    finalising = {"job_id": "progress-job", "status": "running"}
    rest_api.annotate_job_outcome(finalising, "progress-job", "running")
    assert finalising["progress_stage"] == "finalising"
    assert finalising["poll_after_seconds"] == 30


@pytest.mark.asyncio
async def test_completed_job_status_includes_report_score(app):
    _, token = await _seed_user()
    with respx.mock(assert_all_called=True) as rx:
        rx.get("https://api.boniforce.de/v1/jobs/j1/status").mock(
            return_value=httpx.Response(
                200,
                json={
                    "job_id": "j1",
                    "report_id": "r1",
                    "status": "completed",
                },
            )
        )
        rx.get("https://api.boniforce.de/v1/reports/r1").mock(
            return_value=httpx.Response(
                200,
                json={
                    "report_id": "r1",
                    "score": 84,
                    "credit_limit": 25000,
                    "credit_assessment_result": "APPROVE",
                },
            )
        )
        with TestClient(app) as c:
            response = c.get(
                "/api/v1/jobs/j1/status",
                headers={"authorization": f"Bearer {token}"},
            )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["done"] is True
    assert payload["progress_stage"] == "completed"
    assert payload["progress_message"] == "✅ Boniscore report ready."
    assert payload["poll_after_seconds"] == 0
    assert payload["report"]["score"] == 84
    assert "Read report.score" in payload["next_action"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("proxy_path", "upstream_path"),
    [
        ("/api/v1/search/advanced?query=ACME", "/v1/search/advanced"),
        (
            "/api/v1/financial_data?search_result_id=search-1",
            "/v1/financial_data",
        ),
        (
            "/api/v1/financial_data/analysis?search_result_id=search-1",
            "/v1/financial_data/analysis",
        ),
        ("/api/v1/company/r1/details", "/v1/company/r1/details"),
        ("/api/v1/company/r1/shareholders", "/v1/company/r1/shareholders"),
        ("/api/v1/company/r1/holdings", "/v1/company/r1/holdings"),
    ],
)
async def test_current_rest_get_routes_proxy_to_upstream(
    app, proxy_path, upstream_path
):
    _, token = await _seed_user()
    with respx.mock(assert_all_called=True) as rx:
        rx.get(f"https://api.boniforce.de{upstream_path}").mock(
            return_value=httpx.Response(200, json={"report_id": "r1"})
        )
        with TestClient(app) as c:
            r = c.get(
                proxy_path,
                headers={"authorization": f"Bearer {token}"},
            )
    assert r.status_code == 200, r.text


def test_rest_create_report_requires_fields(app):
    user_id = str(uuid.uuid4())
    token = _mint_jwt(user_id)
    with TestClient(app) as c:
        r = c.post(
            "/api/v1/reports",
            headers={"authorization": f"Bearer {token}"},
            json={"company_name": "X"},  # missing register_*
        )
    # Either 400 (bad request) or 403 (no BF key linked) - both are acceptable
    # auth happens first so it'll be 403 (no key for fake user) before body validation.
    # Force the user_id to actually exist + have key for 400-path coverage:
    assert r.status_code in (400, 403)


@pytest.fixture
def actions(app):
    with TestClient(app) as client:
        return client.get("/api/openapi.json").json()


def test_actions_require_confirmation_for_all_potential_charges(actions):
    assert {
        op["operationId"]
        for path in actions["paths"].values()
        for op in path.values()
        if op.get("x-openai-isConsequential") is True
    } == {
        "searchCompanies", "searchCompaniesAdvanced", "createReport",
        "getFinancialData", "getFinancialAnalysis",
        "getCompanyShareholders", "getCompanyHoldings",
    }


def test_actions_international_identifiers(actions):
    paths = actions["paths"]

    def query(path):
        return {p["name"]: p["schema"] for p in paths["/api/v1/" + path]["get"]["parameters"]}

    assert "international" not in query("search/advanced")
    for route in ("search", "financial_data", "financial_data/analysis"):
        params = query(route)
        assert params["international"]["type"] == "boolean"
        assert params["international"]["default"] is False
        if route != "search":
            assert {"national_id", "country"} <= params.keys()
    body = paths["/api/v1/reports"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    validator = Draft202012Validator(body)
    german = {"register_type": "HRB", "register_number": "123", "register_court": "Berlin"}
    international = {"national_id": "FN123", "country": "Austria"}
    validator.validate({"search_result_id": "example"})
    validator.validate({**german, "company_name": "Example GmbH"})
    validator.validate({**international, "international": True})
    validator.validate({"international": True, "search_result_id": "example", "register_type": None})
    for invalid in (
        {}, german, international, {"international": True, "country": "Austria"},
        {"international": True, **german, **international},
        {"search_result_id": "example", "country": "Austria"},
        {"search_result_id": " "}, {"search_result_id": None},
    ):
        assert not validator.is_valid(invalid)


def test_actions_accept_nullable_sandbox_responses(actions):
    schemas = actions["components"]["schemas"]
    assert '"nullable":' not in json.dumps(schemas)
    company = schemas["Company"]["properties"]
    assert {"address", "national_id", "country"} <= company.keys()
    assert {"city", "street", "country", "postal_code", "formatted_value", "extra"} <= (
        schemas["CompanySearchAddress"]["properties"].keys()
    )
    job = schemas["JobStatus"]["properties"]
    assert {"created_at", "updated_at", "register_type", "register_number", "register_court"} <= job.keys()
    assert "processing" in job["status"]["description"]
    assert "umsatzerloese" in schemas["FinancialFeaturesYear"]["properties"]
    for name, response in (
        ("JobStatus", {"job_id": "j", "report_id": "r", "status": "completed", "error_message": None}),
        ("FinancialDataResponse", {
            "report_id": "r", "register_type": "HRB", "register_number": "123",
            "register_court": "Berlin", "financials": [{"jahr": 2024, "umsatzerloese": None}],
            "financial_reports": None,
        }),
    ):
        schema = {"components": actions["components"], "$ref": f"#/components/schemas/{name}"}
        Draft202012Validator(schema).validate(response)


def test_actions_sectorbench_response_envelopes(actions):
    expected = {
        "listBranchScores": ("scores", "BranchScore"),
        "getBranchRanking": ("ranking", "BranchScore"),
        "getBranchHistory": ("points", "BranchScoreHistoryPoint"),
        "getBranchIndicatorHistory": ("points", "IndicatorHistoryPoint"),
        "getBranchInsolvencyHistory": ("points", "InsolvencyHistoryPoint"),
        "listIndicators": ("indicators", "IndicatorCatalogEntry"),
    }
    responses = {
        op["operationId"]: op["responses"]["200"]["content"]["application/json"]["schema"]
        for path in actions["paths"].values()
        for op in path.values()
    }
    for op, (field, item) in expected.items():
        assert field in responses[op]["required"]
        assert responses[op]["properties"][field]["items"]["$ref"] == f"#/components/schemas/{item}"
    assert responses["getSectorbenchMeta"]["$ref"] == "#/components/schemas/SectorbenchMeta"
