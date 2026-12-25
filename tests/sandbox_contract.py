"""Opt-in live tests. Run python -m pytest -q -rs tests/sandbox_contract.py.

Use only published specs and the synthetic Boniforce sandbox. Never read a
customer key or a configurable host for business requests.
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import yaml
from fastmcp import Client
from jsonschema import Draft202012Validator

from boniforce_mcp.boniforce_client import BoniforceClient

SANDBOX = "https://sandbox.boniforce.de"
TOKEN = "sk_test-SOME_STRING"


@pytest.fixture
async def sandbox(monkeypatch):
    from boniforce_mcp import server

    monkeypatch.setattr(
        server, "get_access_token", lambda: SimpleNamespace(claims={"sub": "demo"})
    )
    monkeypatch.setattr(server.storage, "get_bf_token", AsyncMock(return_value=TOKEN))
    async with (
        httpx.AsyncClient(base_url=SANDBOX, timeout=30) as http,
        Client(server._make_mcp()) as mcp,
    ):
        monkeypatch.setitem(server._client_holder, "client", BoniforceClient(http))
        yield mcp


def schema_fields(spec, op):
    names = {param["name"] for param in op.get("parameters", [])}
    if "requestBody" in op:
        body = op["requestBody"]["content"]["application/json"]["schema"]
        if "$ref" in body:
            body = spec["components"]["schemas"][body["$ref"].split("/")[-1]]
        names.update(body["properties"])
    return names


async def test_live_contracts(sandbox):
    from boniforce_mcp.rest_api import _openapi_spec

    actions = _openapi_spec()
    async with httpx.AsyncClient(timeout=30) as http:
        prod = (
            (await http.get("https://api.boniforce.de/v1/openapi.json"))
            .raise_for_status()
            .json()
        )
        demo = (await http.get(SANDBOX + "/v1/openapi.json")).raise_for_status().json()
        sector = yaml.safe_load(
            (
                await http.get(
                    "https://sectorbench.theaiwhisperer.cloud/api/v1/openapi.yaml"
                )
            )
            .raise_for_status()
            .text
        )
    assert prod["paths"] == demo["paths"]
    assert prod["components"]["schemas"] == demo["components"]["schemas"]
    tools = {
        t.name: t.model_dump(by_alias=True)["inputSchema"]["properties"]
        for t in await sandbox.list_tools()
    }
    from boniforce_mcp.boniforce_client import _operation_name

    for path, operations in prod["paths"].items():
        if path == "/v1/user/api_keys":
            continue
        for method, op in operations.items():
            name = _operation_name(method, path)
            fields = schema_fields(prod, op)
            assert fields <= tools[name].keys(), name
            assert fields <= schema_fields(
                actions, actions["paths"]["/api" + path][method]
            )
    aliases = {
        "/meta": "/sectorbench/meta",
        "/scores": "/branches",
        "/scores/ranking": "/branches/ranking",
    }
    for path, operations in sector["paths"].items():
        local = actions["paths"]["/api/v1" + aliases.get(path, path)]["get"]
        params = {a["name"]: a["schema"] for a in local.get("parameters", [])}
        for param in operations["get"].get("parameters", []):
            if "$ref" in param:
                param = sector["components"]["parameters"][param["$ref"].split("/")[-1]]
            schema = params[param["name"]]
            if param["name"] == "months":
                for key in ("minimum", "maximum", "default"):
                    assert schema[key] == param["schema"][key]
    assert set(
        sector["components"]["parameters"]["BranchKey"]["schema"]["enum"]
    ) == set(actions["components"]["schemas"]["BranchKey"]["enum"])


async def call(client, name, **args):
    result = await client.call_tool(name, args)
    if result.structured_content is not None:
        return result.structured_content
    items = [json.loads(c.text) for c in result.content]
    return items[0] if len(items) == 1 and isinstance(items[0], list) else items


async def test_german_workflow(sandbox):
    from boniforce_mcp.rest_api import _openapi_spec

    spec = _openapi_spec()

    async def checked(name, path, **args):
        data = await call(sandbox, name, **args)
        method = "post" if name == "create_report" else "get"
        op = spec["paths"]["/api/v1/" + path][method]
        schema = op["responses"]["200"]["content"]["application/json"]["schema"]
        Draft202012Validator({"components": spec["components"], **schema}).validate(
            data
        )
        return data

    existing = await checked("list_reports", "reports")
    for row in existing:
        if row.get("status") in ("inactive", "liquidation"):
            report = await checked(
                "get_report", "reports/{report_id}", report_id=row["report_id"]
            )
            assert report.get("score") is None
    match = (await checked("search_companies", "search", query="Muster"))[0]
    await checked("search_companies_advanced", "search/advanced", query="Muster")
    ref = {"search_result_id": match["search_result_id"]}
    job = await checked("create_report", "reports", **ref)
    status = await checked(
        "get_job_status", "jobs/{job_id}/status", job_id=job["job_id"]
    )
    assert status["status"] == "completed" and status["report_id"] == job["report_id"]
    rid = {"report_id": job["report_id"]}
    report = await checked("get_report", "reports/{report_id}", **rid)
    assert report["company"]["name"] == match["name"]
    for field in ("details", "holdings", "shareholders"):
        await checked("get_company_" + field, "company/{report_id}/" + field, **rid)
    register = {
        k: match[k] for k in ("register_type", "register_court", "register_number")
    }
    await checked("create_report", "reports", company_name=match["name"], **register)
    for tool, path in (
        ("financial_data", "financial_data"),
        ("financial_analysis", "financial_data/analysis"),
    ):
        await checked("get_" + tool, path, **ref)
        await checked("get_" + tool, path, **register)
        await checked("get_report_" + tool, "reports/{report_id}/" + path, **rid)
    bundle = await call(sandbox, "get_credit_intelligence", include_sector=False, **rid)
    assert bundle["review"]["financial_series"] and not bundle.get("errors")


async def test_international_search_and_followup(sandbox):
    rows = await call(sandbox, "search_companies", query="Demo", international=True)
    match = next((r for r in rows if r.get("national_id") and r.get("country")), None)
    if not match:
        pytest.skip(
            "Sandbox returned no non-German test record with national_id and country"
        )
    for tool in ("create_report", "get_financial_data", "get_financial_analysis"):
        await call(
            sandbox,
            tool,
            international=True,
            search_result_id=match["search_result_id"],
        )
        await call(
            sandbox,
            tool,
            international=True,
            national_id=match["national_id"],
            country=match["country"],
        )


@pytest.mark.parametrize(
    "tool", ["create_report", "get_financial_data", "get_financial_analysis"]
)
async def test_synthetic_international_identity(sandbox, tool):
    """Probe the published alternate identifier, even on a DE-only sandbox."""
    result = await sandbox.call_tool(
        tool,
        {
            "international": True,
            "country": "Austria",
            "national_id": "DEMO000",
            "company_name": "Demo",
        },
        raise_on_error=False,
    )
    if result.is_error:
        detail = result.content[0].text
        if (
            "returned 400" in detail
            and "register_court" in detail
            and "search_result_id" in detail
        ):
            pytest.xfail("Sandbox requires a search ID or German register fields")
        pytest.fail(detail)
    assert result.structured_content["report_id"]
