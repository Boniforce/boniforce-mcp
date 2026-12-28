# Boniforce for ChatGPT & Claude

**Supplier credit checks for AI procurement agents, company reports and German sector data.**

[Hosted MCP setup](https://www.boniforce.de/en/mcp/) · [REST API](https://www.boniforce.de/en/api/) · [German setup guide](https://www.boniforce.de/mcp-connector/)

## How can an AI agent check a German supplier before paying a deposit?

An agent can use the hosted Boniforce MCP server at `https://mcp.boniforce.de/mcp`
to retrieve a supplier's **Boniscore (0–100)** from an authorised company report.
Higher values indicate stronger creditworthiness. Boniforce calculates the score
using a fixed formula. The agent reads the saved value and explains the evidence.

Suppose a supplier asks for 30% up front on a €100,000 order. The buyer has
**€30,000 at risk** before delivery. A supplier check can support the review.

1. Match the company on the quote to the legal entity. For a German registered company, check its register type, number and court. If several companies match, ask the buyer to choose.
2. Use `list_reports` and `get_report(report_id)` to check for a suitable saved report. Keep the report ID, original date and latest available financial year alongside the score.
3. If a new check is necessary, get approval for the cost. Run `search_companies` if needed, confirm the match, start `create_report` once and follow the same job with `get_job_status`. Read the completed report with `get_report`.
4. Keep a numeric `score` of `0` distinct from `null`. Refer missing scores, unknown dates and stale reports to a buyer. Verify payment instructions separately. A credit limit cannot establish a safe deposit or guarantee delivery.

[Try eight fictional supplier checks](https://www.boniforce.de/en/supplier-credit-check-ai-agents/) · [Developer examples](https://www.boniforce.de/en/developers/)

### What does a check cost?

| Action | Boniforce credits |
| --- | ---: |
| List or reread saved reports, keeping the original report date | 0 |
| Basic company search | 1 |
| New company report | 75 |
| One basic search and one new report | **76** |

The [portal price](https://www.boniforce.de/preisliste/) applies to a separate
100-credit portal check. [Production API pricing](https://www.boniforce.de/en/api/)
depends on volume. A new report usually takes 30 to 120 seconds. Check the
existing job after a timeout to avoid paying twice.

### Where does the Boniscore come from?

[Boniforce's methodology](https://www.boniforce.de/en/how-it-works/) distinguishes
the fixed scoring formula from AI summaries and news checks. Published accounts
provide the historical financial figures. Depending on the company and country,
Boniforce reports may also draw on registers, licensed or restricted information
and proprietary data. A new report can still contain older annual accounts.
An industry score from [SectorBench](https://sectorbench.theaiwhisperer.cloud)
describes the sector. Only the matching company report establishes its Boniscore.

## Lieferantenbonität mit einem KI-Agenten im Einkauf prüfen

Bei einer Bestellung über 100.000 € und 30 % Anzahlung geht der Einkauf mit
30.000 € in Vorleistung. Über den [gehosteten MCP-Server](https://www.boniforce.de/mcp-connector/)
oder die [REST-API](https://www.boniforce.de/api/) kann der Agent den Lieferanten
abgleichen und den [nach fester Formel berechneten Boniscore](https://www.boniforce.de/so-funktioniert-boniforce/)
abrufen. Eine einfache Suche kostet 1 Credit und ein neuer Bericht 75 Credits,
zusammen 76 Credits. Das erneute Lesen kostet 0 Credits und behält den
ursprünglichen Berichtsstand bei.

> Suche einen vorhandenen Bericht für den Lieferanten auf dem Angebot.
> Nenne Firma, Registerdaten, Berichts-ID, Datum und Boniscore, soweit vorhanden.
> Zeige fehlende Angaben und prüfe das Geschäftsjahr der letzten Bilanz.
> Gib keine Credits aus. Die Anzahlung gebe ich selbst frei.

[Lieferantenprüfung vor der Anzahlung an acht Beispielen ausprobieren](https://www.boniforce.de/integrationen/lieferantenpruefung-ki-agenten/)

---

## Company identification in MCP 0.8.1, plugin 0.6.1 and Actions 1.2.0

For international and German companies, `get_credit_intelligence` reports
`review.score_status` as `available` or `unavailable`. A failed report read
preserves the error and any other returned sections. It does not establish
that the company lacks filings or that its country is unsupported. Reuse
the report ID for later free reads. Never reorder to recover a missing score.


Refresh tool discovery or reimport the Actions schema after deploying the server.
The plugin ZIP alone cannot change the hosted API.

- Check recent reports for free with `list_reports` and `get_report`. Confirm the
  entity and report age (up to 30 days). A company's `active`, `inactive` or
  `liquidation` status says nothing about job completion. A completed report can
  lack a score or limit.
- To search other European countries, use `search_companies(query=…, international=true)`.
  Verify the country and legal entity. Prefer `search_result_id` and keep
  `international=true` on `create_report`, `get_financial_data` and
  `get_financial_analysis`. The alternative uses `international=true`,
  `national_id` and the top-level `country` name, never the `address.country` code.
  The sandbox returned German fixtures and rejected synthetic national IDs.
  Live foreign coverage remains unverified. SectorBench comparisons cover Germany.
- Without a German search ID, use `register_type`, `register_number` and
  `register_court` for direct financials. Add `company_name` to create a report.
- Confirm costs before paid calls. Searches cost 1 credit (advanced 5), reports
  75, direct financial data 25, analysis 50 and each ownership refresh 25.
  After an uncertain timeout, check the existing job or list reports. A request
  may have been charged. Never automatically resubmit it.

## What you get

🔍 **Search by company name** — Germany is the default. Advanced search is German-only.
International search is experimental and requires a country check before you proceed.

📊 **Boniscore + credit-limit recommendation on demand** — score from 0–100,
APPROVE / REVIEW / DECLINE verdict, conservative + balanced + aggressive
credit-limit scenarios.

📑 **Drill into the numbers** — balance-sheet history (Eigenkapital,
Verbindlichkeiten, Bilanzsumme…) and per-year financial ratios, all from
Bundesanzeiger filings.

🏢 **Understand ownership and management** — retrieve representatives,
shareholders, and company holdings for an existing report.

⚡ **Works mid-conversation** — the model decides when to call Boniforce, so
you can ask follow-ups in plain language: *"Compare it to last year"*,
*"Should I raise the limit?"*, *"Spit out an email to the customer."*

🏭 **German sector intelligence** — current branch-health score (0–100),
12-month trend, monthly news briefing, and Destatis insolvency series
for 10 sectors (Automotive, Construction, Healthcare, Renewable Energy,
Logistics, FinTech, IT Services, Retail, Hospitality, Manufacturing).
Sourced from Destatis, Eurostat, and Bundesbank via Sectorbench.

🔐 **Your data stays yours** — the connector uses your personal Boniforce
API key. We never see passwords. Revoke access in one click from your
Boniforce dashboard. Sector data uses a shared operator token, invisible
to you.

---

## Get your Boniforce API key

You'll need this once, when you first connect.

1. Log in to your **Boniforce account** at [boniforce.de](https://boniforce.de).
2. In the left sidebar click **API-Schlüssel**.
3. Click the yellow button **"Neuen Schlüssel erstellen"** in the top-right.
4. Give it a name (e.g. `chatgpt` or `claude`) and confirm.
5. **Copy the full key now** — it starts with `sk_live-…` and is shown only once.

![Where to find Boniforce API keys in the dashboard](assets/get-api-key.png)

Treat the key like a password. You can revoke or rotate it any time on the
same page; revoking immediately disconnects the AI assistant.

## Add Boniforce to ChatGPT

**The current v0.6.1 direct-MCP ZIP is a desktop package.** ChatGPT can accept
its upload but mark it **Desktop only**, so installing it does not make scoring
available in a ChatGPT web conversation.

> **Paid ChatGPT plan required (Plus or higher).** The uploaded plugin works
> only in the ChatGPT desktop app's **Work** mode (the **Chat | Work** toggle at
> the top of a new chat), and Work mode requires a paid ChatGPT plan: Plus or
> higher. In **Chat** mode the plugin is not available and Boniforce is never
> called.

For the customer-facing ChatGPT integration, Boniforce must register and
publish its MCP app, then distribute a plugin that references that app.
The public directory is available across ChatGPT plans, but each app's plan,
region, workspace and permission requirements still apply. **Free ChatGPT
support is not yet verified for Boniforce.** A Free ChatGPT account also does
not remove Boniforce's existing account and credit requirements.

### Customer setup after publication

1. Open the published Boniforce listing in ChatGPT's Plugins directory.
2. Install it and connect your Boniforce account when prompted.
3. Complete OAuth only on `https://mcp.boniforce.de`.
4. Start a new chat, select Boniforce, and ask:

> Zeige meine vorhandenen Boniforce-Berichte, ohne Credits auszugeben.

Do not send Free users through developer mode or ask them to paste API keys
into chat. An empty report list is a successful connection test. Report
creation is a separate charged action.

### Developer testing and packages

- [Desktop/Codex package v0.6.1](https://github.com/Boniforce/boniforce-mcp/raw/refs/heads/main/releases/boniforce-credit-check-plugin-0.6.1.zip): direct remote MCP connection; **not a ChatGPT web installer**.
- ChatGPT app-linked package: build using a real registered `plugin_asdk_app_…`
  ID. It excludes both MCP configuration files and links `.app.json` from both
  manifests. A `Plugin_…` listing ID is not a registered app ID.
- Public distribution: submit the MCP endpoint and skills through OpenAI's
  **With MCP** process. A private testing connection or workspace publication
  does not grant access to unrelated Free accounts.

The [installation guide](docs/CHATGPT_PLUGIN_INSTALL.md) covers the exact build
and connection steps. The [submission dossier](docs/CHATGPT_PLUGIN_SUBMISSION.md)
tracks what remains before public release.

Sources: [OpenAI plugin access and Desktop-only restrictions](https://help.openai.com/en/articles/20001256-plugins-in-chatgpt-and-codex),
[Packaging registered apps](https://developers.openai.com/plugins/build/plugins),
[Public submission](https://developers.openai.com/plugins/deploy/submission).

### Add to Claude

1. Open **Settings → Connectors → Add custom connector**.
2. Enter `https://mcp.boniforce.de/mcp`.
3. Complete OAuth using your own Boniforce API key on the Boniforce page.

### Install in Codex

For Codex users, the repository also provides a plugin marketplace:

```bash
codex plugin marketplace add Boniforce/boniforce-mcp
codex plugin add boniforce-credit-check@boniforce
```

Start a new conversation after installation. The plugin source is in
[`plugins/boniforce-credit-check`](plugins/boniforce-credit-check).

### Try it

Die Boniforce-Tools tauchen nach dem Verbinden in deiner Chat-Seitenleiste
auf. Beispiel-Fragen:

**Boniscore — einzelne Firmen prüfen**

> *"Erstelle mir einen Boniforce-Bericht für die Boniforce GmbH und gib mir Score und Kreditlimit."*

> *"Such Müller GmbH bei Boniforce und zeig mir den aktuellen Boniscore."*

> *"Liste die letzten fünf Berichte, die ich generiert habe."*

> *"Wie ist die Eigenkapitalquote-Entwicklung der letzten drei Jahre für SAP SE?"*

**Sectorbench — deutsche Branchen-Intelligenz**

> *"Wie ist die aktuelle Lage in der Bauwirtschaft? Score, Trend, Insolvenzen."*

> *"Ranke alle 10 deutschen Branchen nach Gesundheits-Score."*

> *"Gib mir das aktuelle monatliche Briefing für die Automobilindustrie."*

> *"Insolvenz-Trend Einzelhandel der letzten 24 Monate."*

> *"Score-Verlauf der Logistik-Branche der letzten 12 Monate, bitte mit Trend-Bewertung."*

> *"Welche Indikatoren gibt's für Healthcare? Dann zeig mir den Verlauf der Insolvenzfälle."*

> *"Wie aktuell sind die Sectorbench-Daten gerade?"*

**Boniscore + Branche kombiniert**

> *"Boniscore für Müller GmbH plus Branchen-Briefing für Logistik."*

> *"Prüf die Bonität der Solar Bau GmbH und vergleich sie mit der Lage der Branche Erneuerbare Energien."*

> *"Erstelle einen Bericht für Lufthansa Cargo und gib mir parallel den aktuellen Logistik-Branchen-Trend."*

---

## Frequently asked

**Do I need a separate password for the connector?**
No. Your Boniforce API key is the only credential. We validate it against
your Boniforce account when you paste it; that's it.

**Where do I get my API key?**
Log in to your Boniforce dashboard. The key starts with `sk_live-…`. If you
don't have one yet, contact your Boniforce admin.

**How long does a credit check take?**
A new report usually takes **30 to 120 seconds**. Boniforce assembles the
available company data and analyses the financial statements. The plugin
follows the existing job until completion or reports a delay.
It should not create a duplicate report because the first one is taking longer.

**Will my chat history be sent to Boniforce?**
No. The model only sends Boniforce the company identifiers it needs (name +
HRB number). Your conversation stays between you and Anthropic / OpenAI.

**Can I revoke access?**
Yes — anywhere your Boniforce key can be rotated. As soon as the key is
invalidated, the connector stops working until you paste a new one.

**Does my ChatGPT account support plugins?**
Use the Plugins menu shown above. Archive upload and custom MCP connection
availability can vary by account and workspace settings. If an option is
missing, check Developer mode or ask your workspace administrator.

**Can my whole team share one MCP server?**
Yes. Each teammate adds the same URL `https://mcp.boniforce.de/mcp` and
pastes their own Boniforce API key. Their data is isolated by API-key
identity — no shared sessions.

---

## What you can ask the AI to do

| Plain-English ask                                            | What happens under the hood |
|--------------------------------------------------------------|------------------------------|
| *"Find Müller GmbH on Boniforce."*                           | `search_companies`          |
| *"Get the Boniscore for Müller GmbH, HRB 12345, München."*           | `create_report` → `get_job_status` (poll) → `get_report` |
| *"Show me the balance-sheet history."*                       | `get_report_financial_data` |
| *"What's the equity ratio trend the last three years?"*      | `get_report_financial_analysis` |
| *"Which reports did I generate this week?"*                  | `list_reports`              |
| *"How is the construction sector doing?"*                    | `get_branch` (sector score) |
| *"Give me the latest news briefing for automotive."*         | `get_branch_news`           |
| *"Show me 12 months of insolvencies in retail."*             | `get_branch_insolvency_history` |
| *"Rank all 10 German sectors by health score."*              | `get_branch_ranking`        |

The agent picks the right tool sequence on its own — you just describe what
you want in plain language (German or English).

---

<details>
<summary><strong>For developers / IT — self-hosting, internals, source code</strong></summary>

This repo is the open-source server behind `mcp.boniforce.de`. You can run
your own instance for private routing, custom OAuth, or development.

### Architecture

```
ChatGPT / Claude  ──HTTPS──▶  reverse proxy (Caddy or Traefik)
                                   │
                                   ▼
                              FastMCP server (Python 3.11)
                                   │
                                   ├─ OAuth 2.1 + DCR + PKCE     (auth.py)
                                   ├─ MCP Streamable HTTP        (server.py)
                                   ├─ REST + OpenAPI mirror      (rest_api.py)
                                   ├─ Boniforce httpx wrapper    (boniforce_client.py)
                                   ├─ Sectorbench httpx wrapper  (sectorbench_client.py)
                                   └─ SQLite + Fernet            (storage.py, crypto.py)
                                   │
                ┌──────────────────┼─────────────────────────────┐
                ▼                                                ▼
       api.boniforce.de                       sectorbench.theaiwhisperer.cloud
       (per-user sk_live key)                 (shared sbk_ operator token)
```

The Boniforce API key submitted by a user is validated against
`api.boniforce.de`, then encrypted at rest. The user identifier is
`sha256(token)` — same key on a different device = same MCP user.

### Tools exposed via MCP

Boniforce credit-data tools (require a per-user `sk_live-…` key linked via
the OAuth flow):

| Tool                              | HTTP                                                            |
|-----------------------------------|-----------------------------------------------------------------|
| `search_companies`                | `GET /v1/search`                                                |
| `search_companies_advanced`       | `GET /v1/search/advanced`                                       |
| `list_reports`                    | `GET /v1/reports`                                               |
| `create_report`                   | `POST /v1/reports`                                              |
| `get_report`                      | `GET /v1/reports/{report_id}`                                   |
| `get_job_status`                  | `GET /v1/jobs/{job_id}/status`                                  |
| `get_financial_data`              | `GET /v1/financial_data`                                        |
| `get_financial_analysis`          | `GET /v1/financial_data/analysis`                               |
| `get_report_financial_data`       | `GET /v1/reports/{report_id}/financial_data`                    |
| `get_report_financial_analysis`   | `GET /v1/reports/{report_id}/financial_data/analysis`           |
| `get_credit_intelligence`         | Concurrent report, company, finance, and sector aggregation     |
| `get_company_details`             | `GET /v1/company/{report_id}/details`                           |
| `get_company_shareholders`        | `GET /v1/company/{report_id}/shareholders`                      |
| `get_company_holdings`            | `GET /v1/company/{report_id}/holdings`                          |

Sectorbench branch-data tools (JWT-gated; upstream call uses the operator's
shared `BF_SECTORBENCH_TOKEN` — end users do **not** need a Sectorbench key):

| Tool                              | Sectorbench HTTP                                                |
|-----------------------------------|-----------------------------------------------------------------|
| `list_branch_scores`              | `GET /api/v1/scores`                                            |
| `get_branch_ranking`              | `GET /api/v1/scores/ranking`                                    |
| `get_branch`                      | `GET /api/v1/branches/{branch_key}`                             |
| `get_branch_history`              | `GET /api/v1/branches/{branch_key}/history?months=12`           |
| `get_branch_news`                 | `GET /api/v1/branches/{branch_key}/news`                        |
| `get_branch_insolvency_history`   | `GET /api/v1/branches/{branch_key}/insolvency/history?months=12`|
| `get_branch_indicator_history`    | `GET /api/v1/branches/{branch_key}/indicators/{indicator_key}/history` |
| `list_branch_indicators`          | `GET /api/v1/indicators`                                        |
| `get_sectorbench_meta`            | `GET /api/v1/meta`                                              |

### Sectorbench REST endpoints (Custom GPT Actions surface)

Same data, REST-shaped for ChatGPT Custom GPT Actions which speak OpenAPI 3.1
rather than MCP. Spec at `/api/openapi.json`. Same JWT auth as `/mcp`.

| operationId                  | HTTP                                                                  |
|------------------------------|-----------------------------------------------------------------------|
| `listBranchScores`           | `GET /api/v1/branches`                                                |
| `getBranchRanking`           | `GET /api/v1/branches/ranking`                                        |
| `getBranch`                  | `GET /api/v1/branches/{branch_key}`                                   |
| `getBranchHistory`           | `GET /api/v1/branches/{branch_key}/history?months=12`                 |
| `getBranchNews`              | `GET /api/v1/branches/{branch_key}/news`                              |
| `getBranchInsolvencyHistory` | `GET /api/v1/branches/{branch_key}/insolvency/history?months=12`      |
| `getBranchIndicatorHistory`  | `GET /api/v1/branches/{branch_key}/indicators/{indicator_key}/history`|
| `listIndicators`             | `GET /api/v1/indicators`                                              |
| `getSectorbenchMeta`         | `GET /api/v1/sectorbench/meta`                                        |

`branch_key` ∈ `automotive | healthcare | construction | renewable_energy | logistics | fintech | it_services | retail | hospitality | manufacturing`. In-memory TTL cache (default 600s) shields the shared 600 req/h Sectorbench quota.

### Quick deploy (Docker + Caddy)

Requirements: Linux host, Docker + Compose, public domain pointing at the host.

```bash
git clone https://github.com/Boniforce/boniforce-mcp
cd boniforce-mcp/deploy

sed -i 's/mcp\.your-domain\.tld/your.domain.tld/' Caddyfile

cat > ../.env <<EOF
BF_ISSUER_URL=https://your.domain.tld
BF_DB_PATH=/var/lib/boniforce-mcp/db.sqlite
BF_ENCRYPTION_KEY=$(docker run --rm python:3.11-slim sh -c "pip install -q cryptography && python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'")
BF_OAUTH_SIGNING_KEY="$(docker run --rm python:3.11-slim sh -c "pip install -q cryptography && python -c 'from cryptography.hazmat.primitives import serialization as s; from cryptography.hazmat.primitives.asymmetric import rsa; k=rsa.generate_private_key(65537,2048); print(k.private_bytes(s.Encoding.PEM,s.PrivateFormat.PKCS8,s.NoEncryption()).decode().replace(chr(10), chr(92)+chr(110)), end=\"\")'")"
BF_API_BASE=https://api.boniforce.de
BF_HOST=0.0.0.0
BF_PORT=8000
# Optional — enables the Sectorbench branch-data endpoints under /api/v1/branches/*
# Leave empty to disable (those endpoints will return 503).
BF_SECTORBENCH_TOKEN=
EOF
chmod 600 ../.env

docker compose up -d --build
```

Connector URL: `https://your.domain.tld/mcp`. Users self-provision on first
connect — no admin commands.

### Behind an existing Traefik

```bash
MCP_HOST=mcp.your-domain.tld \
docker compose -f deploy/docker-compose.traefik.yml up -d --build
```

The compose file registers a `Host(${MCP_HOST})` router on the existing
`traefik-public` network with the `letsencrypt` cert resolver.

### Local development

```bash
python3.11 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
uvicorn boniforce_mcp.server:app --port 8000
npx @modelcontextprotocol/inspector http://localhost:8000/mcp
```

### Endpoints

| Path                                           | Purpose                                |
|------------------------------------------------|----------------------------------------|
| `/mcp`                                         | MCP Streamable HTTP transport          |
| `/.well-known/oauth-authorization-server`      | OAuth 2.1 metadata (RFC 8414)          |
| `/.well-known/oauth-protected-resource`        | Protected resource metadata (RFC 9728) |
| `/oauth/register`                              | Dynamic Client Registration (RFC 7591) |
| `/oauth/authorize`                             | OAuth authorization (PKCE)             |
| `/oauth/login`                                 | API-key validation form                |
| `/oauth/consent`                               | Allow or refuse an app's access        |
| `/oauth/token`                                 | Token endpoint                         |
| `/jwks.json`                                   | JSON Web Key Set                       |

### Security model

* The Boniforce API key is the only user credential. Validated against
  `api.boniforce.de` on every connect, stored Fernet-encrypted in SQLite.
* User identity = `sha256(token)`. Same key on a different device = same user.
* OAuth access tokens: short-lived (1 h) RS256 JWTs, audience-bound to the
  canonical MCP resource URL. Refresh tokens: opaque, single-use, hashed.
* PKCE mandatory (`S256`); `plain` rejected per OAuth 2.1.
* TLS terminated at the reverse proxy; the application listens only on the
  internal port.

### Tests

```bash
pytest
```

Covers the httpx client (mocked Boniforce backend), the full OAuth 2.1 PKCE
flow including DCR + refresh, invalid-token rejection, PKCE failure
rejection, and JWKS shape.

Run `python -m pytest -q -rsx tests/sandbox_contract.py` for the live contract
checks. They use public API specifications and a synthetic Boniforce test key
with a fixed sandbox host. The scheduled workflow also runs them every Monday.
A skip means the sandbox supplied no international fixture. An expected failure
on a national ID means the sandbox still requires a search ID or German
register fields. Neither result verifies international production coverage.

</details>

---

## License

[MIT](LICENSE).

## Contact

Issues + PRs welcome here. For Boniforce account questions or partnerships:
contact your Boniforce account manager.
