# Tally — personal expense & cash tracker

> *Your money, counted.* A self-hosted FastAPI app that replaces the spreadsheet.
> Dashboard, natural-language logging, multi-currency FX, planned payments (one-time and recurring),
> and an MCP sidecar so your AI agent can log expenses too.

Runs on your own machine, backed by your own Postgres, accessible only over
Tailscale. No SaaS, no sharing, no ads.

```mermaid
flowchart LR
    you([You]) --> web[Dashboard]
    you --> agent[Hermes Agent]
    agent -->|MCP| sidecar[mcp sidecar :9000]
    web --> app[Tally :8000]
    sidecar --> app
    app --> pg[(Postgres)]
```

## What it tracks

Two kinds of money data, kept in sync automatically:

- **Balances** — how much you have *right now* per account (stocks)
- **Transactions** — where money went or came from (flows)

Log a transaction → the latest balance auto-adjusts. Capture a manual balance →
it becomes the new baseline. No reconciling.

Transactions use three flows: `expense`, `income`, or `transfer`. The dashboard
spend totals only count `expense` — so CC payments and account-to-account
transfers (use `transfer`) never inflate your spending.

## Quick start

```bash
# 1. Postgres (separate host, reachable over Tailscale)
createdb expenses

# 2. Clone, configure, launch
git clone https://github.com/chiam-ck/tally-expenses.git
cd tally-expenses
cp .env.example .env   # edit: DATABASE_URL, API_KEY, MCP_AUTH_TOKEN, auth creds
docker compose up -d
```

Open `http://<your-host>:8000` from any Tailscale device. Point your phone at
it → Add to Home Screen for an app-like icon.

## Stack

Python 3.12 · FastAPI + Uvicorn · psycopg 3 · Jinja2 · APScheduler · httpx
All charts are dependency-free server-rendered SVG. Timezone: Asia/Singapore.

## API at a glance

| Endpoint | What it does |
|---|---|
| `GET /` | Dashboard: liquid cash, spend donut, daily bars, burn rate, projection |
| `GET /history` | Browse & filter all transactions with pagination |
| `POST /api/parse` | "grab to airport 24" → structured fields (LLM + regex fallback) |
| `POST /api/txn` | Record a transaction (`expense` / `income` / `transfer`) |
| `DELETE /api/txn/{id}` | Undo a mistaken log |
| `POST /api/balance` | Capture today's account balances |
| `GET /api/dashboard` | All dashboard metrics as JSON |
| `GET /api/liquid-cash` | Combined SGD liquid cash as of any date (carry-forward, current FX) |
| `GET /api/reference` | Live accounts, categories, currencies (for agents) |
| `GET /api/transactions` | Filtered list with `expense_total_sgd` |
| `PATCH /api/txn/{txn_id}/metadata` | Compare-and-swap category and display label on an existing standalone manual transaction |
| `GET /api/fx` | Exchange rates (`to_sgd` per currency) |

All `/api/*` routes accept `Authorization: Bearer ***` for programmatic
access — no login cookie needed.

## Scheduled jobs

| Job | When | Does |
|---|---|---|
| Recurring poster | Daily 05:00 | Posts due subscriptions/bills to transactions; skips recurring items marked for the email pipeline |
|                  |             | Optionally notifies via Discord webhook (`DISCORD_RECURRING_WEBHOOK`) |
| Monthly rollover | 1st, 00:05 | Carries latest balances forward to the new month |
| FX update | Daily 00:20 | Fetches live rates from open.er-api.com |
| Weekly digest | Mon 07:00 | Emails a dashboard summary via Resend (optional) |

All idempotent. All fail-soft — a dead FX source keeps the last known rates.

## Planned Payments

Settings → Planned Payments keeps the existing `/settings/recurring` route.
One-time (OTC) uses a single payment date. Monthly recurring charge (MRC)
supports monthly and every-30-day schedules. Annual recurring charge (ARC) repeats yearly. The dashboard adds active expenses due
from tomorrow through month-end, including email-managed payments. Only
Tally-managed payments are posted by the daily job.

On startup, `ensure_recurring_schema()` adds `recurring.charge_type` with
default `MRC`. Legacy yearly MRC definitions migrate to ARC; existing schedules
retain their IDs, dates and posting settings.
Review bounded schedules individually before reclassifying any as OTC.
OTC uses `start_date` as its exact due date. The form also sets the legacy
end date to that day so older posters respect the same window.

### Expired planned-payment archive

The Planned Payments page automatically groups expired definitions in a
collapsed archive: OTCs after their payment date, and MRC/ARC after their
explicit end date. A payment due today remains current until the next
Singapore calendar day. Paused but unexpired definitions remain visible.
The archive is date-derived and requires no timer, cleanup writes or deletion.
An expired definition is not proof of payment; it can still be inspected or
rescheduled. Historical transactions and balances are untouched.
The planned-payments JSON list still returns all definitions by default;
`GET /api/planned-payments?include_archived=false` excludes expired definitions.

### Payday-cycle dashboard

The dashboard follows the configured payday through the calendar day before the
next payday. All spending totals, category breakdown, elapsed days, average
discretionary burn, and daily bars use that same inclusive cycle. Navigate
previous cycles with the arrows. The cash chart overlays the previous cycle
aligned by elapsed cycle day (even in short months); current dates label the
axis and each point identifies its own original date. Earlier cycles show
closing cash and historical spending, never a fabricated historical forecast.
The latest account balances remain live and are explicitly labelled as such.
If income actually arrives before its reporting payday, an owner may configure
an explicit one-off chart allocation in the private instance environment:
`TALLY_CASH_REPORTING_DATES='{"synthetic-txn-id":{"actual_date":"2026-01-24","reporting_date":"2026-01-26"}}'`.
Only matching positive, manually logged external income is eligible. The display
subtracts the income from each daily chart balance from its actual date until
(but excluding) the reporting date, and labels adjusted points. This does not
alter the ledger or bank snapshots, calculate salary, or shift any other income.
No allocation is applied by default.

Select **Show cash forecast** to add the amber projection to the current-cycle
chart. It begins at today's live liquid cash and deducts future planned
OTC/MRC/ARC expenses and the fixed daily unplanned allowance through the day
before payday. Payday-dated expenses and unposted income are excluded. The
default is S$125/day (editable and remembered in the browser). The projected
cash tile remains visible whether the line is shown or hidden. No transactions,
salary posts, or balance updates are created. Average daily burn is actual
discretionary spend divided by elapsed cycle days, not the forecast assumption.
The legacy calendar-month /api/dashboard JSON and weekly digest are unchanged.

### Payday summary API

`GET /api/payday` returns discretionary actual spend from the most recent configured payday
through today, `cycle_days_elapsed` (inclusive), `cycle_avg_daily_burn_sgd`, days to the next payday, `forecast_end` (the preceding day), `forecast_days`, current and projected combined liquid cash,
and the planned/unplanned deductions. The default daily spend is SGD 125;
`?daily_spend=100` overrides it for a read-only scenario. Uses the same payday
projection and planned-payment rules as the dashboard, independent of browser
cookies and calendar-month reporting. Requires the existing API authentication.

### Shared payday setting (v1.18.0)

Settings → Payday lets the owner select a monthly day (1–31, default 25 for
existing installs). Short months use their last day. The setting persists in
`app_config` and supplies both the dashboard and payday summary. `GET
/api/settings/payday` reads it; authenticated `PUT /api/settings/payday` accepts
`{"payday_day": 26}`. Changes affect reporting boundaries, never historical
transactions or recurring-payment schedules.

### Planned Payments API (v1.13.0)

Use the existing API key or MCP token. The JSON API does not need a browser
session. `GET /api/reference` advertises `capabilities.planned_payments`.

| Method | Route | Effect |
|---|---|---|
| GET | `/api/planned-payments` | List definitions, next due dates and revision hashes |
| GET | `/api/planned-payments/{recur_id}` | Get one definition |
| POST | `/api/planned-payments` | Create; exact repeat returns the original ID |
| PUT | `/api/planned-payments/{recur_id}` | Complete replacement with expected revision |
| DELETE | `/api/planned-payments/{recur_id}` | Remove definition with expected revision; keeps prior ledger entries |

Example body for an external email-managed one-time forecast expense:

```json
{"name":"Hotel booking","account_id":"example","category":"Other","amount":100.00,"currency":"SGD","charge_type":"OTC","start_date":"2031-01-15","external_pipeline":true}
```

Resolve live account/category IDs first. OTC's exact due date is `start_date`;
MRC supports monthly and every30; ARC uses yearly with day_of_month and
month_of_year. Legacy MRC/yearly requests normalize to ARC. ARC may omit frequency;
if supplied it must be yearly. `external_pipeline` is explicit: true is forecast only and will not
be auto-posted; false leaves posting to the scheduled job. An API write
creates no immediate transaction or balance change. The forecast includes
future dates only; update the payment date when the expected charge moves.
No automatic reconciliation to a receipt is implied.

PUT takes `{"expected_revision":"<revision from GET>","payment":{...}}`,
with the full writable definition; DELETE takes the expected revision in its
JSON body. A stale revision returns 409; read back before retrying any
uncertain write. A repeated identical POST returns 200 with `created:false`,
while new definitions return 201. Distinguish genuinely separate identical
charges by name/note. No schema migration is needed.

## Agent access (MCP)

The `tally-mcp` sidecar exposes every API endpoint as MCP tools so your AI
agent (Hermes, Claude, etc.) can read and write your finances:

`get_dashboard` · `get_liquid_cash` · `list_reference` · `list_transactions`
`get_fx_rates` · `parse_expense` · `log_transaction` · `log_from_text`
`delete_transaction` · `set_balance` · `list_planned_payments` · `get_planned_payment`
`create_planned_payment` · `update_planned_payment` · `delete_planned_payment`

Agents authenticate with `MCP_AUTH_TOKEN`; the sidecar holds the API key
internally. Two distinct secrets, no key leakage.

## Security

- **Tailscale-only** — no public exposure (Serve, never Funnel)
- **Login gate** — single-user HMAC-signed cookie for browser access
- **API key** — Bearer token for programmatic `/api/*` access
- **MCP token** — separate gate for the agent sidecar
- **Parameterized SQL** — no string interpolation into queries
- **Write validation** — account/category checked against DB on every write

## Docs

- [`ARCHITECTURE.md`](ARCHITECTURE.md) — system design, request flows, trust boundaries
- [`SEMANTIC_LAYER.md`](SEMANTIC_LAYER.md) — domain model for AI agents
- [`SPEC.md`](SPEC.md) — original build spec

## License

[MIT](LICENSE) © 2026 Ck Chiam


### Explicit transaction dates (v1.10.1)

The authenticated `POST /api/txn` and MCP `log_transaction` accept optional
`txn_date` as a strict `YYYY-MM-DD` Singapore calendar date. Omission retains
Singapore today. Invalid dates, timestamps and future dates are rejected before
any write. Both transfer legs receive the same date and commit atomically with
their balance effects; ordinary transaction inserts and balance effects are also
atomic. The response includes the effective `txn_date`.

`GET /api/reference` / MCP `list_reference` advertise
`capabilities.transaction_date.version = 1`, `endpoint = "/api/txn/dated"`,
`atomic_transfer = true`,
`timezone = "Asia/Singapore"`, `max = "today"`, and
`balance_effect = "latest_snapshot"`. Explicit-date MCP calls require this
capability before POST and use the distinct `/api/txn/dated` operation. This
endpoint requires an explicit date and returns 404 on older servers, closing the
rollback race where a server downgrade could silently ignore unknown fields.
Receipt integrations must check it before reserving a write and retain their
source/issuer deduplication, ownership locks and uncertain-outcome reconciliation.

A historical transaction affects the latest balance snapshot once; it does not
recompute old snapshots. Read back with `GET /api/transactions` / MCP
`list_transactions`, matching the exact transaction/source fields and date.
This feature does not authorize replaying historical receipts automatically.


### Edit transaction metadata (v1)

Use the existing write-capable API key. Read the exact transaction first, then
send its current `category` and `display_label` as `expected`, and the desired
values as `replacement`. A null `display_label` clears the label. Other fields,
paired transfer legs, recurring rows, and invalid categories are rejected.
The route is idempotent for an already applied change and returns 409 when the
current values conflict. It never changes the note, transaction ID, financial
fields, source, or balance.

General transaction lists and reports use the current category. The optional
display label appears in History, separately from the stored receipt note.
The same-day, full source-bound receipt-note query used by the receipt verifier
continues to use the original category and exact note for verification; its
`reporting_category` is current. Short or partial receipt searches are ordinary
searches. Labels are searchable in History but cannot create false positive
issuer matches in the API. The new database columns are nullable; no historical
records are rewritten during migration.
