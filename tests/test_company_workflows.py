"""Verify what actually crosses the wire from both connector interfaces."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastmcp import Client
from starlette.applications import Starlette

from boniforce_mcp.boniforce_client import BoniforceClient

INT = {"international": True, "country": "Austria", "national_id": "FN123"}
DE = {"register_type": "HRB", "register_number": "123", "register_court": "Berlin"}


@pytest.fixture
async def connector(monkeypatch):
    from boniforce_mcp import rest_api, server

    requests = []

    def capture(req):
        requests.append(req)
        if req.url.path == "/v1/reports":
            return httpx.Response(
                200, json={"status": "queued", "job_id": "j", "report_id": "r"}
            )
        return httpx.Response(200, json={"status": "completed", "report_id": "r"})

    monkeypatch.setattr(
        server, "get_access_token", lambda: SimpleNamespace(claims={"sub": "u"})
    )
    monkeypatch.setattr(server.storage, "get_bf_token", AsyncMock(return_value="test"))
    monkeypatch.setattr(
        rest_api, "_authenticate", AsyncMock(return_value=("u", "test"))
    )
    async with (
        httpx.AsyncClient(
            base_url="https://test.invalid", transport=httpx.MockTransport(capture)
        ) as upstream,
        httpx.AsyncClient(
            base_url="https://local.invalid",
            transport=httpx.ASGITransport(app=Starlette(routes=rest_api.routes())),
        ) as rest,
        Client(server._make_mcp()) as mcp,
    ):
        monkeypatch.setitem(server._client_holder, "client", BoniforceClient(upstream))
        yield mcp, rest, requests


@pytest.mark.parametrize(
    "tool,path,args",
    [
        ("search_companies", "search", {"query": "Demo", "international": True}),
        ("create_report", "reports", INT),
        ("get_financial_data", "financial_data", INT),
        ("get_financial_analysis", "financial_data/analysis", INT),
        ("get_financial_data", "financial_data", DE),
        ("create_report", "reports", {"search_result_id": "s", "international": True}),
    ],
)
async def test_forward_company_identifiers(connector, tool, path, args):
    mcp, rest, requests = connector
    await mcp.call_tool(tool, args)
    post = path == "reports"
    res = await rest.request(
        "POST" if post else "GET",
        "/api/v1/" + path,
        **({"json": args} if post else {"params": args}),
    )
    assert res.status_code == 200
    assert len(requests) == 2
    for req in requests:
        assert req.url.path == "/v1/" + path
        if post:
            assert json.loads(req.content) == args
        else:
            assert dict(req.url.params) == dict(httpx.QueryParams(args))


@pytest.mark.parametrize(
    "args",
    [
        DE,
        {**DE, "company_name": " "},
        {"international": True},
        {**INT, "country": ""},
        {**INT, "international": False},
        {**DE, **INT},
        {"search_result_id": " "},
    ],
)
async def test_invalid_identity_never_bills(connector, args):
    mcp, rest, requests = connector
    assert (await mcp.call_tool("create_report", args, raise_on_error=False)).is_error
    assert (await rest.post("/api/v1/reports", json=args)).status_code == 400
    assert not requests


async def test_bad_flag_does_not_fall_back_to_domestic(connector):
    _, rest, requests = connector
    assert (
        await rest.get("/api/v1/search?query=X&international=oops")
    ).status_code == 400
    assert not requests


async def test_mcp_polling_names(connector):
    mcp, _, _ = connector
    job = (
        await mcp.call_tool("create_report", {"search_result_id": "s"})
    ).structured_content
    assert (
        "get_job_status" in job["next_action"]
        and "wait_seconds=40" in job["next_action"]
    )
    done = (await mcp.call_tool("get_job_status", {"job_id": "j"})).structured_content
    assert "get_report" in done["next_action"]


@pytest.mark.parametrize(
    "name,args",
    [
        ("create_report", {"search_result_id": "s"}),
        ("search_companies", {"query": "X"}),
        ("search_companies_advanced", {"query": "X"}),
        ("get_financial_data", DE),
        ("get_financial_analysis", DE),
        ("get_company_shareholders", {"report_id": "r"}),
        ("get_company_holdings", {"report_id": "r"}),
    ],
)
async def test_no_retry_after_ambiguous_charge(name, args):
    calls = []

    def timeout(req):
        calls.append(req)
        raise httpx.ReadTimeout("unknown", request=req)

    async with httpx.AsyncClient(
        base_url="https://test.invalid", transport=httpx.MockTransport(timeout)
    ) as http:
        from boniforce_mcp.boniforce_client import BoniforceError

        with pytest.raises(BoniforceError, match="Do not retry"):
            await getattr(BoniforceClient(http), name)("test", **args)
    assert len(calls) == 1


def test_terminal_failure_stops_and_missing_score_is_explained():
    from boniforce_mcp.rest_api import annotate_job_outcome

    for mcp in (True, False):
        failed = annotate_job_outcome({}, "j", "failed", mcp=mcp)
        assert failed["done"] and "failure" in failed["next_action"]
        missing = annotate_job_outcome(
            {"report": {"status": "liquidation"}}, "j", "completed", mcp=mcp
        )
        assert "unavailable score" in missing["next_action"]


async def test_international_result_can_be_used_by_id(monkeypatch):
    from boniforce_mcp import server
    from boniforce_mcp.rest_api import _openapi_spec
    from jsonschema import Draft202012Validator

    foreign = {
        "name": "Demo GmbH",
        "active": True,
        "country": "Austria",
        "national_id": "FN123",
        "address": {"city": "Wien", "country": "AT"},
        "search_result_id": "s",
    }
    responses = {
        "/v1/search": [foreign],
        "/v1/reports": {"status": "queued", "job_id": "j", "report_id": "r"},
        "/v1/jobs/j/status": {"status": "completed", "report_id": "r", "job_id": "j"},
        "/v1/reports/r": {
            "status": "active",
            "report_id": "r",
            "score": 81,
            "company": {"name": "Demo GmbH", "report_id": "r", "register_info": None},
        },
    }

    def upstream(req):
        if req.url.path == "/v1/search":
            assert req.url.params["international"] == "true"
        if req.url.path == "/v1/reports":
            assert json.loads(req.content) == {
                "international": True,
                "search_result_id": "s",
            }
        return httpx.Response(200, json=responses[req.url.path])

    from boniforce_mcp import rest_api

    monkeypatch.setattr(
        rest_api, "_authenticate", AsyncMock(return_value=("u", "test"))
    )
    spec = _openapi_spec()
    async with (
        httpx.AsyncClient(
            base_url="https://test.invalid", transport=httpx.MockTransport(upstream)
        ) as http,
        httpx.AsyncClient(
            base_url="https://local.invalid",
            transport=httpx.ASGITransport(app=Starlette(routes=rest_api.routes())),
        ) as rest,
    ):
        monkeypatch.setitem(server._client_holder, "client", BoniforceClient(http))
        rows = (await rest.get("/api/v1/search?query=Demo&international=true")).json()
        assert rows[0] == foreign
        job = (
            await rest.post(
                "/api/v1/reports",
                json={
                    "international": True,
                    "search_result_id": rows[0]["search_result_id"],
                },
            )
        ).json()
        done = (await rest.get("/api/v1/jobs/" + job["job_id"] + "/status")).json()
        assert done["done"] and done["report"]["score"] == 81
        for schema, obj in (("Company", rows[0]), ("JobStatus", done)):
            Draft202012Validator(
                {
                    "components": spec["components"],
                    "$ref": "#/components/schemas/" + schema,
                }
            ).validate(obj)


def test_saved_sandbox_responses_match_actions():
    """Synthetic examples captured from sandbox.boniforce.de on 2026-12-25."""
    from pathlib import Path
    from jsonschema import Draft202012Validator
    from boniforce_mcp.rest_api import _openapi_spec

    spec = _openapi_spec()
    examples = json.loads(
        (Path(__file__).parent / "fixtures/boniforce_sandbox.json").read_text()
    )
    examples["getReportFinancialData"] = examples["getFinancialData"]
    examples["getReportFinancialAnalysis"] = examples["getFinancialAnalysis"]
    schemas = {
        op["operationId"]: op["responses"]["200"]["content"]["application/json"][
            "schema"
        ]
        for path in spec["paths"].values()
        for op in path.values()
    }
    for operation, payloads in examples.items():
        check = Draft202012Validator(
            {"components": spec["components"], **schemas[operation]}
        )
        for payload in payloads:
            check.validate(payload)


async def test_international_completed_job_with_unreadable_report(connector, monkeypatch):
    from boniforce_mcp import server
    from boniforce_mcp.boniforce_client import BoniforceError

    mcp, _, _ = connector
    client = server._client_holder["client"]
    create = AsyncMock(return_value={"report_id": "r", "job_id": "j", "status": "queued"})
    monkeypatch.setattr(client, "create_report", create)
    monkeypatch.setattr(client, "wait_for_job", AsyncMock(return_value={"status": "completed"}))
    for method in ("get_report", "get_company_details", "get_report_financial_data",
                   "get_report_financial_analysis"):
        monkeypatch.setattr(client, method, AsyncMock(side_effect=BoniforceError(500, "Internal Server Error")))
    job = (await mcp.call_tool("create_report", {**INT, "wait_seconds": 1})).structured_content
    assert job["done"] and job["report_id"] == "r" and job["job_id"] == "j"
    assert job["score_status"] == "unavailable" and job["errors"]["report"]["status"] == 500
    assert "Do not resubmit" in job["next_action"]
    result = (await mcp.call_tool("get_credit_intelligence", {"report_id": "r"})).structured_content
    assert result["review"]["score_status"] == "unavailable"
    assert "Abruf" in result["review"]["score_note"]
    assert len(result["errors"]) == 4 and "report" not in result
    create.assert_awaited_once()
