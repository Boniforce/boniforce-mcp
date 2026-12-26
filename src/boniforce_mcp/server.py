"""
FastMCP server exposing Boniforce endpoints as tools.

Composition:
- FastMCP app handles MCP protocol on /mcp (Streamable HTTP).
- Starlette wraps it and adds OAuth 2.1 issuer routes from auth.py.
- Tools read the authenticated user via FastMCP's AccessToken context,
  fetch the user's stored Boniforce token, and call BoniforceClient.
"""
from __future__ import annotations

import asyncio
import os
import re
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlparse

from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth.providers.jwt import JWTVerifier
from fastmcp.server.dependencies import get_access_token
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp
from pathlib import Path

from . import __version__, auth, rest_api, storage
from .boniforce_client import BoniforceClient, BoniforceError
from .config import get_settings
from .progress_ui import BONISCORE_PROGRESS_HTML, BONISCORE_PROGRESS_UI_URI
from .credit_review import build_credit_review
from .review_ui import CREDIT_REVIEW_HTML, CREDIT_REVIEW_UI_URI
from .rest_api import SECTORBENCH_BRANCH_KEYS, attach_completed_report, annotate_job_outcome
from .sectorbench_client import SectorbenchClient, SectorbenchError


def _build_verifier() -> JWTVerifier:
    settings = get_settings()
    return JWTVerifier(
        public_key=auth.public_key_pem(),
        issuer=settings.issuer,
        audience=settings.audience,
        algorithm="RS256",
        required_scopes=["mcp"],
    )


def _bf_client_from_state() -> BoniforceClient:
    return _client_holder["client"]


def _sectorbench_client_from_state() -> SectorbenchClient:
    return _client_holder["sectorbench"]


_client_holder: dict[str, Any] = {}


def _boniscore_progress_message(status: str, elapsed_s: float) -> str:
    """Return a concise German status line for report-generation progress."""
    seconds = max(0, round(elapsed_s))
    status = status.lower()
    if status in {"completed", "finished"}:
        return "Der Boniscore-Bericht ist fertig."
    if status in {"failed", "error"}:
        return "Die Boniscore-Berechnung ist fehlgeschlagen."
    if status in {"queued", "pending"}:
        return f"Der Boniscore-Bericht ist eingeplant – {seconds} Sekunden vergangen."
    if status in {"running", "processing", "in_progress"}:
        return f"Der Boniscore wird berechnet – {seconds} Sekunden vergangen."
    return f"Der Boniscore-Bericht wird erstellt – {seconds} Sekunden vergangen."


_SECTORBENCH_WZ_CORE: tuple[tuple[str, set[int]], ...] = (
    ("automotive", {29}),
    ("healthcare", {86, 87, 88}),
    ("construction", {41, 42, 43}),
    ("renewable_energy", {35}),
    ("logistics", {49, 50, 51, 52, 53}),
    ("fintech", {64, 65, 66}),
    ("it_services", {62, 63}),
    ("retail", {47}),
    ("hospitality", {55, 56}),
)
_SECTORBENCH_WZ_BROAD = {30: "automotive", 21: "healthcare", 61: "it_services"}


def _industry_code_values(value: Any, *, under_code_key: bool = False) -> list[str]:
    """Collect industry-code strings without mistaking register numbers for WZ codes."""
    if isinstance(value, dict):
        found: list[str] = []
        scheme = str(value.get("system") or value.get("scheme") or "").upper()
        if scheme:
            under_code_key = scheme.startswith("WZ")
        for key, nested in value.items():
            key_l = str(key).lower()
            if under_code_key and key_l in {"system", "scheme", "source", "label", "name"}:
                continue
            # Foreign classification codes can have exactly the same shape as WZ.
            is_code_key = key_l.startswith("wz") or (under_code_key and key_l in {"code", "value"})
            found.extend(_industry_code_values(nested, under_code_key=is_code_key))
        return found
    if isinstance(value, list):
        found = []
        for nested in value:
            found.extend(_industry_code_values(nested, under_code_key=under_code_key))
        return found
    if under_code_key and isinstance(value, (str, int, float)):
        return [str(value)]
    return []


def _wz_division(value: str) -> int | None:
    text = value.strip().upper()
    match = re.fullmatch(
        r"(?:WZ(?:08|2025)?[- :]*|[A-Z])?(\d{2})(?:[.\-/]\d+)?",
        text,
    )
    if not match:
        return None
    division = int(match.group(1))
    return division if 1 <= division <= 99 else None


def _match_sectorbench_wz(*payloads: Any) -> dict[str, Any] | None:
    """Map the first explicit German WZ code to SectorBench's coverage."""
    for payload in payloads:
        for raw_code in _industry_code_values(payload):
            division = _wz_division(raw_code)
            if division is None:
                continue
            for branch_key, divisions in _SECTORBENCH_WZ_CORE:
                if division in divisions:
                    return {
                        "status": "verified",
                        "confidence": "high",
                        "branch_key": branch_key,
                        "evidence": f"WZ {raw_code}",
                    }
            broad = _SECTORBENCH_WZ_BROAD.get(division)
            if broad:
                return {
                    "status": "verified",
                    "confidence": "medium",
                    "branch_key": broad,
                    "evidence": f"WZ {raw_code} (broad coverage)",
                }
            if 10 <= division <= 33:
                return {
                    "status": "verified",
                    "confidence": "high",
                    "branch_key": "manufacturing",
                    "evidence": f"WZ {raw_code}",
                }
    return None


@asynccontextmanager
async def lifespan(app: Starlette):
    await storage.init_db()
    _client_holder["client"] = BoniforceClient()
    _client_holder["sectorbench"] = SectorbenchClient()
    try:
        yield
    finally:
        await _client_holder["client"].aclose()
        await _client_holder["sectorbench"].aclose()


def _make_mcp() -> FastMCP:
    mcp = FastMCP(
        name="Boniforce",
        version=__version__,
        instructions=(
            "Boniforce provides credit data on German companies, with experimental coverage of "
            "other European countries, and Sectorbench benchmarks for ten German sectors. It "
            "supports business decisions about companies. It scores companies only, not private "
            "individuals.\n\n"
            "CREDITS\n"
            "Paid calls use credits from the user's Boniforce account. A new report COSTS 75 CREDITS, "
            "search_companies 1, search_companies_advanced 5, get_financial_data 25 and "
            "get_financial_analysis 50. Shareholders and holdings cost 25 when older than one week. "
            "All other tools are free. A paid call that timed out may still have been charged; "
            "list_reports shows whether the report exists.\n\n"
            "REPORTS\n"
            "list_reports covers the whole account, including reports from earlier conversations. "
            "create_report returns a job_id, get_job_status reports its progress, and the finished "
            "report stays available for free under its report_id. get_credit_intelligence returns "
            "the report together with company details, financials and sector context.\n\n"
            "Company names are often similar, so register number, address and country identify the "
            "right legal entity. A missing score means that it is unavailable, not that it is zero. "
            "Boniscore and sector score measure different things and are not combined.\n\n"
            "SECTORS (branch_key)\n"
            "automotive: Automobilindustrie; healthcare: Gesundheitswesen, Pharma; construction: "
            "Bauwirtschaft; renewable_energy: Erneuerbare Energien; logistics: Logistik, Transport; "
            "fintech: Fintech, Banken; it_services: IT, Software; retail: Einzelhandel; hospitality: "
            "Gastgewerbe; manufacturing: Produzierendes Gewerbe."
        ),
        auth=_build_verifier(),
    )

    def tool(**kwargs):
        # ChatGPT discovers auth per tool; the JWT verifier enforces it at runtime.
        metadata = dict(kwargs.pop("meta", {}) or {})
        metadata["securitySchemes"] = [{"type": "oauth2", "scopes": ["mcp"]}]
        return mcp.tool(meta=metadata, **kwargs)

    @mcp.resource(
        BONISCORE_PROGRESS_UI_URI,
        mime_type="text/html;profile=mcp-app",
        meta={
            "ui": {
                "prefersBorder": True,
                "csp": {"connectDomains": [], "resourceDomains": [], "frameDomains": []},
            },
            "openai/widgetCSP": {
                "connect_domains": [], "resource_domains": [], "frame_domains": [],
            },
            "openai/widgetDescription": (
                "Live-Status und Ergebnis einer laufenden Boniscore-Prüfung."
            ),
            "openai/widgetPrefersBorder": True,
        },
    )
    def boniscore_progress_ui() -> str:
        """Render the live Boniscore progress card for MCP Apps clients."""
        return BONISCORE_PROGRESS_HTML

    @mcp.resource(
        CREDIT_REVIEW_UI_URI,
        mime_type="text/html;profile=mcp-app",
        meta={
            "ui": {"prefersBorder": True, "csp": {"connectDomains": [], "resourceDomains": [], "frameDomains": []}},
            "openai/widgetCSP": {"connect_domains": [], "resource_domains": [], "frame_domains": []},
            "openai/widgetDescription": "Finanzdiagramme, Branchenvergleich und datenbasierter Prüfbericht mit Quellen und Datenlücken.",
            "openai/widgetPrefersBorder": True,
        },
    )
    def credit_review_ui() -> str:
        """Interactive financial and sector review of the existing evidence pack."""
        return CREDIT_REVIEW_HTML

    async def _user_only() -> str:
        """Validate the JWT and return the user_id. No Boniforce key required.

        Used by Sectorbench tools — they call upstream with the operator's
        shared sbk_… token, not the user's Boniforce key.
        """
        access = get_access_token()
        if access is None or not access.claims:
            raise ToolError("Not authenticated.")
        user_id = access.claims.get("sub")
        if not user_id:
            raise ToolError("Token missing subject claim.")
        return user_id

    async def _user_token() -> tuple[str, str]:
        user_id = await _user_only()
        bf = await storage.get_bf_token(user_id)
        if not bf:
            raise ToolError(
                "No Boniforce API key is linked to this connection. Disconnect and "
                "reconnect the Boniforce connector to sign in with your API key."
            )
        return user_id, bf

    def _wrap(exc: BoniforceError) -> ToolError:
        return ToolError(f"Boniforce API returned {exc.status}: {exc.body}")

    @tool(
        annotations={
            "title": "Search German and European companies",
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": True,
        }
    )
    async def search_companies(query: str, international: bool = False) -> Any:
        """Search for a company by name. Costs 1 credit.

        Covers Germany by default. Set international=true for other European
        countries (experimental). Returns candidates with search_result_id, legal
        name, address, country and register fields or national_id, for use with
        create_report, get_financial_data and get_financial_analysis."""
        _, token = await _user_token()
        try:
            return await _bf_client_from_state().search_companies(token, query, international)
        except BoniforceError as e:
            raise _wrap(e)

    @tool(
        annotations={
            "title": "Advanced German company search",
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": True,
        }
    )
    async def search_companies_advanced(query: str) -> Any:
        """Broader search for German companies by partial or alternative name.
        Costs 5 credits. Useful when search_companies finds no suitable match.
        Returns search_result_id, register fields (may be null) and
        registered_office."""
        _, token = await _user_token()
        try:
            return await _bf_client_from_state().search_companies_advanced(token, query)
        except BoniforceError as e:
            raise _wrap(e)

    @tool(
        annotations={
            "title": "List previously generated reports",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        }
    )
    async def list_reports() -> Any:
        """List the reports already created in the user's Boniforce account. Free.

        Returns name, report_id, status and created_at for each report. Useful for
        finding an existing report before paying for a new one. The status
        describes the company (active, inactive or in liquidation), not the
        progress of a report."""
        _, token = await _user_token()
        try:
            return await _bf_client_from_state().list_reports(token)
        except BoniforceError as e:
            raise _wrap(e)

    @tool(
        annotations={
            "title": "Start a Boniscore report",
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        meta={
            "ui": {
                "resourceUri": BONISCORE_PROGRESS_UI_URI,
                "visibility": ["model", "app"],
            },
            "openai/outputTemplate": BONISCORE_PROGRESS_UI_URI,
            "openai/widgetAccessible": True,
            "openai/toolInvocation/invoking": "Boniscore-Bericht wird erstellt …",
            "openai/toolInvocation/invoked": "Boniscore-Anfrage abgeschlossen",
        },
    )
    async def create_report(
        ctx: Context,
        company_name: str | None = None,
        register_type: str | None = None,
        register_number: str | None = None,
        register_court: str | None = None,
        search_result_id: str | None = None,
        session_id: str | None = None,
        international: bool = False,
        national_id: str | None = None,
        country: str | None = None,
        wait_seconds: int = 0,
    ) -> Any:
        """Start a new Boniscore credit report for one company. Costs 75 credits
        per call, including for a company that already has a report.

        Identify the company with search_result_id, or with company_name,
        register_type, register_number and register_court. For companies outside
        Germany, set international=true with search_result_id, or with national_id
        and country (full country name).

        Returns job_id and report_id right away. The report usually takes 30-120
        seconds; get_job_status returns its progress. wait_seconds (0-40) keeps the
        call open while the report is being prepared."""
        progress = 0

        async def report_progress(message: str) -> None:
            nonlocal progress
            await ctx.report_progress(progress=progress, message=message)
            progress += 1

        async def report_poll_progress(
            _poll_count: int, elapsed_s: float, status: str
        ) -> None:
            await report_progress(_boniscore_progress_message(status, elapsed_s))

        await report_progress("Der Boniscore-Bericht wird angefordert …")
        _, token = await _user_token()
        client = _bf_client_from_state()
        try:
            data = await client.create_report(
                token,
                company_name=company_name,
                register_type=register_type,
                register_number=register_number,
                register_court=register_court,
                search_result_id=search_result_id,
                session_id=session_id,
                international=international,
                national_id=national_id,
                country=country,
            )
        except BoniforceError as e:
            raise _wrap(e)
        ws = max(0, min(40, wait_seconds))
        status_value: str | None = data.get("status")
        if ws and data.get("job_id"):
            await report_progress("Die Boniscore-Berechnung wurde gestartet …")
            try:
                status = await client.wait_for_job(
                    token,
                    data["job_id"],
                    max_wait_s=ws,
                    on_progress=report_poll_progress,
                )
                data["final_status"] = status
                status_value = (status or {}).get("status")
                if (status_value or "").lower() in ("completed", "finished") and data.get(
                    "report_id"
                ):
                    await report_progress("Der fertige Boniscore-Bericht wird geladen …")
                    await attach_completed_report(client, token, data, status_value)
            except BoniforceError as e:
                raise _wrap(e)
        annotate_job_outcome(data, data.get("job_id"), status_value, mcp=True)
        return data

    @tool(
        annotations={
            "title": "Fetch finished Boniscore report",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
        meta={
            "ui": {"visibility": ["model", "app"]},
            "openai/widgetAccessible": True,
        },
    )
    async def get_report(report_id: str) -> Any:
        """Get a finished credit report by report_id. Free.

        Returns the Boniscore (0-100, higher is better), score_details,
        credit_limit, credit_assessment_result (APPROVE, REVIEW or DECLINE) and the
        assessment of each criterion. Score and limit can be null, for example for
        inactive companies or companies in liquidation."""
        _, token = await _user_token()
        try:
            return await _bf_client_from_state().get_report(token, report_id)
        except BoniforceError as e:
            raise _wrap(e)

    @tool(
        annotations={
            "title": "Poll Boniscore job status",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
        meta={
            "ui": {"visibility": ["model", "app"]},
            "openai/widgetAccessible": True,
            "openai/toolInvocation/invoking": "Boniscore-Berechnung läuft …",
            "openai/toolInvocation/invoked": "Boniscore-Status aktualisiert",
        },
    )
    async def get_job_status(
        ctx: Context, job_id: str, wait_seconds: int = 40
    ) -> Any:
        """Get the progress of a report started with create_report. Free.

        Returns status (queued, processing, completed or failed) and done, which is
        true once the job has ended. wait_seconds (0-40, default 40) keeps the call
        open until the job ends or the time is up. Reports usually take 30-120
        seconds in total."""
        _, token = await _user_token()
        ws = max(0, min(40, wait_seconds))
        client = _bf_client_from_state()
        progress = 0

        async def report_poll_progress(
            _poll_count: int, elapsed_s: float, status: str
        ) -> None:
            nonlocal progress
            await ctx.report_progress(
                progress=progress,
                message=_boniscore_progress_message(status, elapsed_s),
            )
            progress += 1

        try:
            if ws:
                await ctx.report_progress(
                    progress=progress,
                    message="Der Status des Boniscore-Berichts wird geprüft …",
                )
                progress += 1
                data = await client.wait_for_job(
                    token,
                    job_id,
                    max_wait_s=ws,
                    on_progress=report_poll_progress,
                )
            else:
                data = await client.get_job_status(token, job_id)
        except BoniforceError as e:
            raise _wrap(e)
        annotate_job_outcome(data, job_id, None, mcp=True)
        return data

    @tool(
        annotations={
            "title": "Balance-sheet history",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        }
    )
    async def get_report_financial_data(report_id: str) -> Any:
        """Get the annual financial statements behind an existing report. Free.

        Returns financials[] with key figures per year (such as net result, equity,
        liabilities, total assets and cash) and financial_reports[] with the
        detailed balance sheet (aktiva, passiva) and income statement (guv). Source:
        published annual accounts in the Bundesanzeiger. Returns 404 when the report
        or its financial data is unavailable."""
        _, token = await _user_token()
        try:
            return await _bf_client_from_state().get_report_financial_data(token, report_id)
        except BoniforceError as e:
            raise _wrap(e)

    @tool(
        annotations={
            "title": "Per-year financial ratio analysis",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        }
    )
    async def get_report_financial_analysis(report_id: str) -> Any:
        """Get the financial ratios and sub-scores per year for an existing report,
        such as the equity ratio (Eigenkapitalquote). Free. Returns 404 when the
        report or its financial data is unavailable."""
        _, token = await _user_token()
        try:
            return await _bf_client_from_state().get_report_financial_analysis(token, report_id)
        except BoniforceError as e:
            raise _wrap(e)

    @tool(
        annotations={
            "title": "Fetch financial statements directly",
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": True,
        }
    )
    async def get_financial_data(
        company_name: str | None = None,
        register_type: str | None = None,
        register_number: str | None = None,
        register_court: str | None = None,
        search_result_id: str | None = None,
        session_id: str | None = None,
        international: bool = False,
        national_id: str | None = None,
        country: str | None = None,
    ) -> Any:
        """Get a company's annual financial statements without creating a credit
        report. Costs 25 credits per call.

        Identify the company with search_result_id or with register_type,
        register_number and register_court. For companies outside Germany, set
        international=true with search_result_id, or with national_id and country
        (full country name)."""
        _, token = await _user_token()
        try:
            return await _bf_client_from_state().get_financial_data(
                token,
                company_name=company_name,
                register_type=register_type,
                register_number=register_number,
                register_court=register_court,
                search_result_id=search_result_id,
                session_id=session_id,
                international=international,
                national_id=national_id,
                country=country,
            )
        except BoniforceError as e:
            raise _wrap(e)

    @tool(
        annotations={
            "title": "Analyze financial statements directly",
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": True,
        }
    )
    async def get_financial_analysis(
        company_name: str | None = None,
        register_type: str | None = None,
        register_number: str | None = None,
        register_court: str | None = None,
        search_result_id: str | None = None,
        session_id: str | None = None,
        international: bool = False,
        national_id: str | None = None,
        country: str | None = None,
    ) -> Any:
        """Get a company's financial score and ratio analysis without creating a
        credit report. Costs 50 credits per call.

        Identify the company with search_result_id or with register_type,
        register_number and register_court. For companies outside Germany, set
        international=true with search_result_id, or with national_id and country
        (full country name)."""
        _, token = await _user_token()
        try:
            return await _bf_client_from_state().get_financial_analysis(
                token,
                company_name=company_name,
                register_type=register_type,
                register_number=register_number,
                register_court=register_court,
                search_result_id=search_result_id,
                session_id=session_id,
                international=international,
                national_id=national_id,
                country=country,
            )
        except BoniforceError as e:
            raise _wrap(e)

    @tool(
        annotations={
            "title": "Company details and representatives",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        }
    )
    async def get_company_details(report_id: str) -> Any:
        """Get address, register information, firmographics and current or former
        representatives (such as managing directors) of the company in an existing
        report. Free."""
        _, token = await _user_token()
        try:
            return await _bf_client_from_state().get_company_details(token, report_id)
        except BoniforceError as e:
            raise _wrap(e)

    @tool(
        annotations={
            "title": "Company shareholders",
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": True,
        }
    )
    async def get_company_shareholders(report_id: str) -> Any:
        """Get the shareholders of the company in an existing report. Free when the
        data was updated within the last week; otherwise it is refreshed for 25
        credits. last_updated shows how recent the data is."""
        _, token = await _user_token()
        try:
            return await _bf_client_from_state().get_company_shareholders(
                token, report_id
            )
        except BoniforceError as e:
            raise _wrap(e)

    @tool(
        annotations={
            "title": "Company holdings",
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": True,
        }
    )
    async def get_company_holdings(report_id: str) -> Any:
        """Get the companies owned by the company in an existing report. Free when
        the data was updated within the last week; otherwise it is refreshed for 25
        credits. last_updated shows how recent the data is."""
        _, token = await _user_token()
        try:
            return await _bf_client_from_state().get_company_holdings(token, report_id)
        except BoniforceError as e:
            raise _wrap(e)

    async def _capture_read(awaitable: Any) -> tuple[Any | None, dict[str, Any] | None]:
        """Capture one optional enrichment layer without failing the whole brief."""
        try:
            return await awaitable, None
        except (BoniforceError, SectorbenchError) as exc:
            return None, {"status": exc.status, "detail": exc.body}
        except Exception as exc:
            return None, {"status": 502, "detail": str(exc)}

    @tool(
        annotations={
            "title": "Complete company credit intelligence",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        },
        meta={
            "ui": {"resourceUri": CREDIT_REVIEW_UI_URI, "visibility": ["model", "app"]},
            "openai/outputTemplate": CREDIT_REVIEW_UI_URI,
            "openai/widgetAccessible": True,
            "openai/toolInvocation/invoking": "Finanz- und Branchenanalyse wird erstellt …",
            "openai/toolInvocation/invoked": "Finanzdiagramme und Prüfbericht bereit",
        },
    )
    async def get_credit_intelligence(
        report_id: str,
        branch_key: str | None = None,
        include_sector: bool = True,
        include_news: bool = False,
    ) -> Any:
        """Get everything available for an existing report in one call, shown as an
        interactive card with charts. Free.

        Combines the report, company details, financial statements and financial
        ratios. If the company's WZ industry code matches one of the ten covered
        German sectors, or branch_key is given, it adds that sector's score, score
        history and insolvency figures; include_news=true also adds the monthly
        sector briefing.

        review contains computed comparisons and known data gaps. It is not a new
        credit score. Parts that could not be loaded are listed under errors.
        review.score_status is unavailable when the Boniscore could not be read."""
        _, token = await _user_token()
        if branch_key is not None:
            _validate_branch(branch_key)

        client = _bf_client_from_state()
        labels = ("report", "company_details", "financial_data", "financial_analysis")
        captured = await asyncio.gather(
            _capture_read(client.get_report(token, report_id)),
            _capture_read(client.get_company_details(token, report_id)),
            _capture_read(client.get_report_financial_data(token, report_id)),
            _capture_read(client.get_report_financial_analysis(token, report_id)),
        )
        bundle: dict[str, Any] = {"report_id": report_id, "errors": {}}
        for label, (data, error) in zip(labels, captured):
            if data is not None:
                bundle[label] = data
            if error is not None:
                bundle["errors"][label] = error

        sector_match: dict[str, Any] | None
        if branch_key is not None:
            sector_match = {
                "status": "inferred",
                "confidence": "medium",
                "branch_key": branch_key,
                "evidence": "branch_key supplied by caller",
            }
        else:
            sector_match = _match_sectorbench_wz(
                bundle.get("company_details"), bundle.get("report")
            )
        bundle["sector_match"] = sector_match or {
            "status": "unavailable",
            "confidence": "none",
        }

        if include_sector and sector_match:
            matched_key = sector_match["branch_key"]
            sector_labels = ["current", "history", "insolvency_history"]
            sector_calls = [
                _capture_read(_sectorbench_client_from_state().get_branch(matched_key)),
                _capture_read(
                    _sectorbench_client_from_state().get_branch_history(matched_key, 12)
                ),
                _capture_read(
                    _sectorbench_client_from_state().get_branch_insolvency_history(
                        matched_key, 12
                    )
                ),
            ]
            if include_news:
                sector_labels.append("news")
                sector_calls.append(
                    _capture_read(
                        _sectorbench_client_from_state().get_branch_news(matched_key)
                    )
                )
            sector_captured = await asyncio.gather(*sector_calls)
            bundle["sector"] = {}
            for label, (data, error) in zip(sector_labels, sector_captured):
                if data is not None:
                    bundle["sector"][label] = data
                if error is not None:
                    bundle["errors"][f"sector.{label}"] = error

        if not bundle["errors"]:
            bundle.pop("errors")
        bundle["review"] = build_credit_review(bundle)
        return bundle

    # ---- Sectorbench branch-data tools ----
    #
    # Auth model differs from the Boniforce tools above: the per-user JWT
    # only gates access (via _user_token), upstream is called with the
    # operator-issued shared sbk_… token configured server-side. End users
    # do NOT need a Sectorbench key. Mirrors rest_api.py /api/v1/branches/*.

    def _wrap_sb(exc: SectorbenchError) -> ToolError:
        if exc.status in (401, 403):
            return ToolError(
                "Sectorbench upstream rejected the operator token "
                "(server config issue, not a user problem)."
            )
        if exc.status == 429:
            retry_after = exc.headers.get("retry-after")
            retry_hint = f" Retry after {retry_after} seconds." if retry_after else ""
            return ToolError(f"Sectorbench rate limit reached.{retry_hint}")
        return ToolError(f"Sectorbench API returned {exc.status}: {exc.body}")

    def _validate_branch(branch_key: str) -> None:
        if branch_key not in SECTORBENCH_BRANCH_KEYS:
            raise ToolError(
                f"Unknown branch_key '{branch_key}'. Valid: "
                f"{', '.join(sorted(SECTORBENCH_BRANCH_KEYS))}."
            )

    def _clamp_months(months: int, maximum: int) -> int:
        if months < 1 or months > maximum:
            raise ToolError(f"months must be between 1 and {maximum}.")
        return months

    @tool(
        annotations={
            "title": "List German sector scores",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        }
    )
    async def list_branch_scores() -> Any:
        """Get the current health score (0-100) of all ten covered German sectors
        (Branchen-Übersicht)."""
        await _user_only()
        try:
            return await _sectorbench_client_from_state().get_all_scores()
        except SectorbenchError as e:
            raise _wrap_sb(e)

    @tool(
        annotations={
            "title": "Rank German sectors by health score",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        }
    )
    async def get_branch_ranking() -> Any:
        """Get the ten covered German sectors ranked by health score, with the change
        in rank since the previous month (Branchen-Ranking)."""
        await _user_only()
        try:
            return await _sectorbench_client_from_state().get_ranking()
        except SectorbenchError as e:
            raise _wrap_sb(e)

    @tool(
        annotations={
            "title": "Sector snapshot",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        }
    )
    async def get_branch(branch_key: str) -> Any:
        """Get the current health score (0-100), its dimensions, risk level and rank
        for one German sector (Branchen-Score). branch_key is one of automotive,
        healthcare, construction, renewable_energy, logistics, fintech, it_services,
        retail, hospitality or manufacturing."""
        await _user_only()
        _validate_branch(branch_key)
        try:
            return await _sectorbench_client_from_state().get_branch(branch_key)
        except SectorbenchError as e:
            raise _wrap_sb(e)

    @tool(
        annotations={
            "title": "Sector score history",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        }
    )
    async def get_branch_history(branch_key: str, months: int = 12) -> Any:
        """Get the monthly health scores of one German sector over the last 1-24
        months, 12 by default (Branchen-Trend)."""
        await _user_only()
        _validate_branch(branch_key)
        m = _clamp_months(months, 24)
        try:
            return await _sectorbench_client_from_state().get_branch_history(
                branch_key, m
            )
        except SectorbenchError as e:
            raise _wrap_sb(e)

    @tool(
        annotations={
            "title": "Sector monthly briefing",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        }
    )
    async def get_branch_news(branch_key: str) -> Any:
        """Get the current monthly briefing for one German sector: drivers, risks and
        outlook (Branchen-Briefing). The briefing is written by AI."""
        await _user_only()
        _validate_branch(branch_key)
        try:
            return await _sectorbench_client_from_state().get_branch_news(branch_key)
        except SectorbenchError as e:
            raise _wrap_sb(e)

    @tool(
        annotations={
            "title": "Sector insolvency history",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        }
    )
    async def get_branch_insolvency_history(
        branch_key: str, months: int = 12
    ) -> Any:
        """Get the monthly number of insolvencies in one German sector over the last
        1-36 months, 12 by default (Insolvenzen). Source: Destatis."""
        await _user_only()
        _validate_branch(branch_key)
        m = _clamp_months(months, 36)
        try:
            return await _sectorbench_client_from_state().get_branch_insolvency_history(
                branch_key, m
            )
        except SectorbenchError as e:
            raise _wrap_sb(e)

    @tool(
        annotations={
            "title": "Sector indicator history",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        }
    )
    async def get_branch_indicator_history(
        branch_key: str, indicator_key: str, months: int = 12
    ) -> Any:
        """Get the monthly values of one economic indicator for one German sector
        over the last 1-24 months, 12 by default. indicator_key is a key from
        list_branch_indicators, such as financial.insolvency_cases or
        market.new_orders_growth_pct. Returns 404 when the sector has no data
        for that indicator."""
        await _user_only()
        _validate_branch(branch_key)
        m = _clamp_months(months, 24)
        try:
            return await _sectorbench_client_from_state().get_indicator_history(
                branch_key, indicator_key, m
            )
        except SectorbenchError as e:
            raise _wrap_sb(e)

    @tool(
        annotations={
            "title": "List sector indicators",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        }
    )
    async def list_branch_indicators() -> Any:
        """List the economic indicators available for German sectors, with
        indicator_key, unit, source and description."""
        await _user_only()
        try:
            return await _sectorbench_client_from_state().get_indicator_catalog()
        except SectorbenchError as e:
            raise _wrap_sb(e)

    @tool(
        annotations={
            "title": "Sectorbench data freshness",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        }
    )
    async def get_sectorbench_meta() -> Any:
        """Get the date of the latest sector data update and the sectors covered."""
        await _user_only()
        try:
            return await _sectorbench_client_from_state().meta()
        except SectorbenchError as e:
            raise _wrap_sb(e)

    return mcp


class WWWAuthenticateResourceMetadataMiddleware(BaseHTTPMiddleware):
    """Inject resource_metadata=... into WWW-Authenticate header per RFC 9728."""

    async def dispatch(self, request, call_next):
        response = await call_next(request)
        if response.status_code == 401:
            existing = response.headers.get("www-authenticate", "")
            iss = get_settings().issuer
            hint = f'resource_metadata="{iss}/.well-known/oauth-protected-resource"'
            if existing.lower().startswith("bearer"):
                if "resource_metadata" not in existing:
                    response.headers["www-authenticate"] = f"{existing}, {hint}"
            else:
                response.headers["www-authenticate"] = f"Bearer {hint}"
        return response


# Anthropic Connectors Directory requires Origin-header validation on MCP
# endpoints. Allowlist the production chat-platform origins plus the
# server's own issuer origin (used by the in-browser OAuth login form). A
# missing Origin header is treated as a non-browser server-to-server call
# and allowed through — those are still gated by OAuth.
_DEFAULT_MCP_ORIGINS = {
    "https://claude.ai",
    "https://claude.com",
    "https://chatgpt.com",
}


def _allowed_mcp_origins() -> frozenset[str]:
    extra = os.environ.get("BF_EXTRA_ALLOWED_ORIGINS", "")
    extras = {o.strip() for o in extra.split(",") if o.strip()}
    issuer_origin = ""
    parsed = urlparse(get_settings().issuer)
    if parsed.scheme and parsed.netloc:
        issuer_origin = f"{parsed.scheme}://{parsed.netloc}"
    return frozenset(_DEFAULT_MCP_ORIGINS | extras | ({issuer_origin} if issuer_origin else set()))


class OriginAllowlistMiddleware(BaseHTTPMiddleware):
    """Reject /mcp requests whose Origin header is set but not on the allowlist.

    Required by Anthropic's Connectors Directory submission and defends
    against DNS-rebinding attacks from malicious local pages.
    """

    async def dispatch(self, request, call_next):
        if request.url.path.startswith("/mcp"):
            origin = request.headers.get("origin")
            if origin and origin not in _allowed_mcp_origins():
                return JSONResponse(
                    {"error": "origin_not_allowed", "origin": origin},
                    status_code=403,
                )
        return await call_next(request)


def _allowed_hosts() -> list[str]:
    parsed = urlparse(get_settings().issuer)
    host = parsed.hostname
    extra = os.environ.get("BF_EXTRA_ALLOWED_HOSTS", "")
    extras = [h.strip() for h in extra.split(",") if h.strip()]
    base = [host] if host else []
    # Test/loopback hosts only enabled in dev (issuer points at localhost) or
    # when explicitly opted in via BF_ALLOW_TEST_HOSTS=1. Keeps "testserver"
    # and bare "localhost" out of the production allowlist where the Host
    # header is fully attacker-controlled.
    dev_issuer = host in ("localhost", "127.0.0.1")
    opt_in = os.environ.get("BF_ALLOW_TEST_HOSTS", "").lower() in ("1", "true", "yes")
    if dev_issuer or opt_in:
        return base + extras + ["localhost", "127.0.0.1", "testserver"]
    return base + extras


def _public_dir() -> Path | None:
    """Locate the bundled `public/` directory at runtime. Checked in order:
    1. `BF_PUBLIC_DIR` env override.
    2. `<cwd>/public` — set when running via `uvicorn` from the repo root
       or the Docker WORKDIR `/app`.
    3. `<repo-root>/public` relative to the source file — used in
       editable installs / local dev.
    Returns None if no candidate exists."""
    candidates = []
    env = os.environ.get("BF_PUBLIC_DIR")
    if env:
        candidates.append(Path(env))
    candidates.append(Path.cwd() / "public")
    candidates.append(Path(__file__).resolve().parents[2] / "public")
    for c in candidates:
        if c.is_dir():
            return c
    return None


def _favicon_routes() -> list:
    """Serve the Anthropic Connectors Directory branding assets (logo,
    favicon, manifest icons) at /favicon/* so the submission form can
    reference stable HTTPS URLs hosted on the MCP origin itself."""
    pub = _public_dir()
    if pub is None:
        return []
    favicon_dir = pub / "favicon"
    if not favicon_dir.is_dir():
        return []
    return [Mount("/favicon", app=StaticFiles(directory=str(favicon_dir)))]


async def openai_domain_challenge(request) -> PlainTextResponse:
    """Serve one portal-issued token; stay unavailable until configured."""
    token = get_settings().openai_verification_token
    if not token:
        return PlainTextResponse("Not configured", status_code=404)
    return PlainTextResponse(token, headers={"Cache-Control": "no-store"})


def build_app() -> Starlette:
    mcp = _make_mcp()
    mcp_app = mcp.http_app(path="/mcp", transport="http")
    outer = Starlette(
        routes=[
            Route("/.well-known/openai-apps-challenge", openai_domain_challenge, methods=["GET"]),
            *auth.routes(),
            *rest_api.routes(),
            *_favicon_routes(),
            Mount("/", app=mcp_app),
        ],
        middleware=[
            Middleware(TrustedHostMiddleware, allowed_hosts=_allowed_hosts()),
            Middleware(OriginAllowlistMiddleware),
            Middleware(WWWAuthenticateResourceMetadataMiddleware),
        ],
        lifespan=lambda _outer: _combined_lifespan(mcp_app),
    )
    return outer


@asynccontextmanager
async def _combined_lifespan(mcp_app: Starlette):
    await storage.init_db()
    _client_holder["client"] = BoniforceClient()
    _client_holder["sectorbench"] = SectorbenchClient()
    inner_lifespan = mcp_app.router.lifespan_context
    try:
        async with inner_lifespan(mcp_app):
            yield
    finally:
        await _client_holder["client"].aclose()
        await _client_holder["sectorbench"].aclose()


# uvicorn entry point: `uvicorn boniforce_mcp.server:app`
app = build_app()


def main() -> None:
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "boniforce_mcp.server:app",
        host=settings.host,
        port=settings.port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
