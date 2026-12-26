# Boniforce MCP Connector — Public Documentation

> **Hosting target:** publish this page at
> `https://www.boniforce.de/docs/mcp/` (or `https://help.boniforce.de/connector/`)
> before submitting to Anthropic. Anthropic's submission policy requires a
> live public docs URL by the publish date — a GitHub README is accepted
> but a help-center page is preferred and reduces review friction.
>
> Source: this file. Render however your site does markdown (Astro, MkDocs,
> Notion, WordPress page, etc.). Update the version footer when the
> connector ships a new release.

---

## What is the Boniforce connector?

The Boniforce connector is an **MCP server** that brings German credit
checks and sector intelligence directly into ChatGPT, Claude, and any
other MCP-compatible AI assistant. You ask in plain language, the
assistant calls Boniforce on your behalf, and the answer lands in the
chat — no tab-switching, no copy-paste.

It exposes two data surfaces:

1. **Boniforce credit data** — Boniscore, credit-limit recommendation,
   balance-sheet history, per-year financial ratios. Built on
   Bundesanzeiger filings. Per-user authentication via your own
   `sk_live-…` Boniforce API key.

2. **Sectorbench sector intelligence** — current health score, 12-month
   trend, monthly AI-written briefing, and Destatis insolvency series for
   10 German sectors. Operator-funded; no extra credentials needed.

Connector URL: **`https://mcp.boniforce.de/mcp`**

---

## Who can use it?

- **Claude.ai** (Pro, Max, Team, Enterprise) — *Settings → Connectors →
  Add custom connector*.
- **Claude Desktop** (Mac, Windows) — same path.
- **ChatGPT** — requires an available registered Boniforce app. Free-plan
  support remains unverified; the direct-MCP ZIP is desktop-only.
- **Any MCP-compatible client** that supports Streamable HTTP + OAuth 2.1.

Available installation options depend on your account and workspace settings.

---

## Get your Boniforce API key

1. Log into your **Boniforce dashboard** at
   [boniforce.de](https://www.boniforce.de).
2. Open **API-Schlüssel** in the sidebar.
3. Click **"Neuen Schlüssel erstellen"**, name it (e.g. `claude` or
   `chatgpt`), confirm.
4. Copy the key **immediately** — it starts with `sk_live-…` and is shown
   only once.

Treat the key like a password. Revoke or rotate it any time from the same
page; revocation disconnects the connector instantly.

If you do not have a Boniforce account, contact your Boniforce account
manager or sign up at [boniforce.de](https://www.boniforce.de).

---

## Add to Claude

1. **Settings → Connectors → Add custom connector**.
2. Paste `https://mcp.boniforce.de/mcp` and save.
3. Claude opens a browser tab on `mcp.boniforce.de/oauth/login`.
4. Paste your Boniforce API key, check the app and address shown, and select
   **Allow access**. The tools then appear in Claude.

The key is validated against `api.boniforce.de` on submission, encrypted
at rest, and bound to your Claude account via OAuth.

## Add to ChatGPT with a plugin

The [v0.6.1 direct-MCP ZIP](https://github.com/Boniforce/boniforce-mcp/raw/refs/heads/main/releases/boniforce-credit-check-plugin-0.6.1.zip)
is for desktop/Codex. Uploading it can result in a **Desktop only** plugin,
which cannot run in ChatGPT web.

The customer-facing web integration requires the registered Boniforce app and
an app-linked package, followed by appropriate distribution. Free-plan access
has not yet been verified. Do not ask Free users to enable developer mode.
After public availability is established, users install the directory listing,
complete OAuth, and test by listing existing reports without spending credits.

See the [installation guide](CHATGPT_PLUGIN_INSTALL.md) for developer setup,
package selection and troubleshooting, and the
[submission dossier](CHATGPT_PLUGIN_SUBMISSION.md) for public distribution.


## What you can ask

| Plain-English ask                                            | Under the hood |
|--------------------------------------------------------------|----------------|
| *"Find Müller GmbH on Boniforce."*                           | `search_companies` |
| *"Boniscore für Müller GmbH, HRB 12345 in München."*                      | `create_report` → `get_job_status` (poll) → `get_report` |
| *"Show me the balance-sheet history."*                       | `get_report_financial_data` |
| *"Eigenkapitalquote-Trend der letzten 3 Jahre?"*             | `get_report_financial_analysis` |
| *"Welche Berichte habe ich diese Woche erstellt?"*           | `list_reports` |
| *"Wie ist die Lage in der Bauwirtschaft?"*                   | `get_branch` |
| *"Monatliches Briefing für die Automobilindustrie."*         | `get_branch_news` |
| *"12 Monate Insolvenzen Einzelhandel."*                      | `get_branch_insolvency_history` |
| *"Ranke alle 10 deutschen Branchen nach Score."*             | `get_branch_ranking` |

The model picks the right tool sequence on its own — describe what you
want in German or English.

---

## Tool catalogue

### Boniforce credit-data tools (per-user `sk_live-…` key)

| Tool | What it does |
|------|--------------|
| `search_companies` | Company search (1 credit), Germany by default or experimental international search |
| `search_companies_advanced` | German fallback search (5 credits) → `search_result_id` + city |
| `list_reports` | Reports you have already generated |
| `create_report` | Start a Boniscore report (75 credits) |
| `get_report` | Boniscore, credit limit, APPROVE / REVIEW / DECLINE verdict |
| `get_job_status` | Poll a long-running report job (about 120 s typical) |
| `get_financial_data` | Direct financial statements (25 credits) |
| `get_financial_analysis` | Direct financial score + ratios (50 credits) |
| `get_report_financial_data` | Per-year balance-sheet data |
| `get_report_financial_analysis` | Per-year financial ratios + sub-scores |
| `get_company_details` | Address, firmographics, and representatives |
| `get_company_shareholders` | Shareholders (free cached; 25 credits on refresh) |
| `get_company_holdings` | Company holdings (free cached; 25 credits on refresh) |
| `get_credit_intelligence` | Combined review of an existing report with optional German sector comparison |

### Sectorbench sector-intelligence tools (no extra credentials)

| Tool | What it does |
|------|--------------|
| `list_branch_scores` | Snapshot of all 10 sectors |
| `get_branch_ranking` | League table with monthly delta |
| `get_branch` | One sector — composite score + risk level |
| `get_branch_history` | Monthly score history (1–24 months) |
| `get_branch_news` | Current month's AI briefing (drivers, risks, outlook) |
| `get_branch_insolvency_history` | Destatis insolvency series (1–36 months) |
| `get_branch_indicator_history` | One indicator (insolvencies, new orders, production…) over time |
| `list_branch_indicators` | Catalogue of available indicators |
| `get_sectorbench_meta` | Data freshness (last refresh, coverage) |

Sector keys: `automotive`, `healthcare`, `construction`,
`renewable_energy`, `logistics`, `fintech`, `it_services`, `retail`,
`hospitality`, `manufacturing`.

---

## Can I look up a company outside Germany?

Specify the country and full legal name. International search covers other European countries and remains experimental.
The sandbox returned German examples even with `international=true`. Coverage
for other countries has yet to be verified. Confirm the result’s country,
address and legal name before ordering a report. A German sector comparison
does not measure conditions in another country.

## How long does a credit check take?

A new Boniscore report typically completes in **about 120 seconds** — the
system pulls and analyses the latest Bundesanzeiger annual filing on demand.
The plugin follows the existing job and reports a delay if processing takes
longer than usual; it should not create a duplicate paid report. For follow-up questions on the same
company within the same session, the report is reused (no second fetch).

---

## FAQ

**Do I need a separate password?**
No. Your Boniforce API key is the only credential. It is validated
against your Boniforce account when you paste it.

**Will my chat history be sent to Boniforce?**
No. The connector forwards only the structured arguments the model needs
(company name, register number, country, national company ID, sector key). Your conversation stays
between you and your AI provider.

**How is my API key stored?**
Encrypted at rest with Fernet (AES-128-CBC + HMAC-SHA-256). The
encryption key sits in a server-side environment variable that is never
logged or echoed. We never see your Boniforce account password.

**Can I revoke access?**
Yes. Revoke or rotate the key in your Boniforce dashboard — the
connector stops working on the next call until you paste a new one.

**Can my team share one connector?**
Yes. Each teammate adds the same URL (`https://mcp.boniforce.de/mcp`)
and pastes their own Boniforce API key. Sessions are isolated by key
identity (`sha256(api_key)`).

**What sectors are covered by Sectorbench?**
The 10 listed above. Data sources include Destatis (insolvencies), Eurostat,
Bundesbank and the Federal Employment Agency.

**Does it work on free Claude / free ChatGPT plans?**
Plugin and connector availability depends on the account and workspace settings.
Check the installation options exposed by your client.

**What if the report does not finish?**
Keep the job ID and check its status for free. A failed job is terminal.
If submission timed out, check your existing reports before authorizing any
new charge. Use the report date and legal identity to confirm a match.
Company statuses such as inactive or in liquidation can accompany a finished
report with no score or credit limit.

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---------|-------------|-----|
| 401 in the chat | API key revoked or rotated | Reconnect through OAuth and enter your key on the authorization page |
| "No annual filings indexed" on financial drill-down | Filing data unavailable | Use only the evidence available in `get_report` |
| Sector data returns 503 | Operator token unavailable | Server-side issue — please contact support |
| Tools missing from the sidebar | Connector cached an old tool list | Disconnect and reconnect in your client |

---

## Privacy and security

- OAuth 2.1 with PKCE, mandatory `S256` (no `plain`).
- Per-user JWT, 1 h TTL, audience-bound to `mcp.boniforce.de/mcp`.
- API keys stored Fernet-encrypted; user identity is `sha256(api_key)`.
- TLS terminated at Caddy + Let's Encrypt.
- Origin allowlist on `/mcp`: `claude.ai`, `claude.com`, `chatgpt.com`, issuer.

Full privacy policy:
[boniforce.de/datenschutzerklaerung-2/](https://www.boniforce.de/datenschutzerklaerung-2/).

---

## For developers

Source code, self-hosting, OAuth internals, and Custom GPT Actions
recipes live in the GitHub repository:
[github.com/Boniforce/boniforce-mcp](https://github.com/Boniforce/boniforce-mcp).

---

*Last updated: 2026-12-25. Connector version: 0.8.1. Custom GPT Actions schema: 1.2.0.*
