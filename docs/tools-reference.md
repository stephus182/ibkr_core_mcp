# ClaudeToolkit — Tools Reference

**44 tools total** (40 core + 4 web) exposed by `ClaudeToolkit.tools` and
`ClaudeToolkit.execute()`. By default `ClaudeToolkit.tools` advertises all 44 regardless of
environment (a host can offer fewer with `tools=`, below) — the 4 web tools (`firecrawl_search`, `search_site`, `crawl_site`, `fetch_page`)
are not conditionally omitted from the schema. Their requirements are instead checked at call
time, inside `execute()`: `firecrawl_search` without `FIRECRAWL_API_KEY`, or any of the three
browser tools without the `[scraper]` extra installed, returns an error string rather than the
tool being absent from what's offered to the model.

Each tool returns `(text: str, None)` — `ClaudeToolkit.execute` is annotated `tuple[str, None]`. The second slot is reserved for a future chart-returning tool; no tool populates it, `plotly` is not a dependency, and charting lives in the consumer (`docs/python-package-landscape.md`).

Pass `toolkit.tools` directly to the Anthropic SDK `tools=` parameter. Route responses through `toolkit.execute(block.name, block.input)`.

**Review (2.2.0).** `delete_cache` runs only if the host's approver approves that call. Build the
toolkit with `ClaudeToolkit(client, cache, store, config, approver=fn)`; the call runs only if
`fn(name, shown, actor)` returns exactly `True`. The contract:
- `fn` is called synchronously, on the calling thread, after the schema check. In ClaudIA that
  means `asyncio.to_thread` workers, so two calls can be asked at once;
- the package imposes no timeout;
- `shown` is a copy of the arguments as sent. The handler normalises after it: `delete_cache`
  upper-cases the symbol and defaults `outside_rth` to `false`. Nothing `fn` does to `shown`
  reaches the handler;
- nothing is stored, so the next call asks again.

Without an approver the call is refused (`review_no_approver`); `False` is `review_denied`, and any
other answer or a raise `review_error`. Every other tool runs without review.

**`actor` (2.2.0).** `execute(name, inputs, actor="model")` labels the caller in the audit record
and for the approver: `"model"`, the default, or `"host"` for a call the host makes for itself.
Anything else is refused. The package does not verify it: an approver must not treat `"host"` as
authority.

**`tools=` (2.2.0).** `ClaudeToolkit(…, tools={"get_positions", "get_trades"})` offers only those
tools. `toolkit.tools` lists them, in the usual order, and `execute()` refuses any other known tool
(`not_offered`) before its schema, its review or its handler. `None`, the default, offers all 44;
an empty set offers none; a name that is not one of the 44 raises `ConfigError` at construction.
`build_server(toolkit, …)` lists only the offered tools beside its own two. Every host offers all 44
today, by the operator's decision of 2026-12-01, and the MCP server's `main()` passes nothing.

**What each family needs before it can work.** By default all 44 are advertised; a missing
prerequisite surfaces as an error string from `execute()`, not as an absent tool — so this is
the map for reading one of those errors.

```mermaid
flowchart LR
    classDef need fill:#fff3d6,stroke:#b54708,color:#111827
    classDef fam fill:#e4eefc,stroke:#1849a9,color:#111827
    classDef free fill:#e3f5e8,stroke:#1a7f37,color:#111827

    GW["Authenticated gateway<br/>Docker + browser login"]
    GD["Google OAuth token<br/>+ a folder id"]
    FX["IBKR_FLEX_TOKEN +<br/>IBKR_FLEX_QUERY_ID"]
    SC["the [scraper] extra"]
    FC["FIRECRAWL_API_KEY"]
    NONE["nothing at all"]

    GW --> A["Portfolio · Orders · Contracts ·<br/>Snapshots · Alerts · Watchlists"]
    GW --> MD["fetch_market_data"]
    GD --> MD
    GD --> CS["crawl_site"]
    SC --> CS
    SC --> FP["fetch_page · search_site"]
    FC --> FS["firecrawl_search"]
    FX --> FL["sync_flex_trades<br/>check_flex_coverage"]
    GD -. "archive only — a failure here<br/>is logged, not raised" .-> FL
    NONE --> CO["add_indicators · get_analytics ·<br/>generate_pinescript · run_backtest"]

    class GW,GD,FX,SC,FC need
    class A,MD,CS,FP,FS,FL fam
    class NONE,CO free
```

Two tools have two prerequisites rather than one: `fetch_market_data` reads the Drive cache
*and* falls through to the gateway on a miss, and `crawl_site` drives the local browser *and*
archives to Drive. The single dashed edge is the one place a missing prerequisite is survivable
— a Flex sync writes SQLite before it touches Drive, so an archive failure is logged and the
sync still succeeds.

**IBKR API source:** https://www.interactivebrokers.com/docs/web-api/v1/introduction

---

## Portfolio & Account

### `get_account_summary`
Net liquidation value, total cash, gross position value, and buying power — a single
aggregate snapshot for the account. This endpoint does not carry P&L fields — for
realized/unrealized P&L use `get_ledger` (per-currency) or `get_pnl` (per account
partition, no realized figure); for per-position detail use `get_positions`.

**Inputs:** none

**Output:** Text summary with `Account`, `Net Liquidation`, `Cash`, `Gross Position Val`,
`Buying Power`.

**IBKR endpoint:** `GET /portfolio/{accountId}/summary`

---

### `get_positions`
All open positions for the primary account. Flat entries (`position=0`) are filtered out.

**Inputs:** none

**Output:** Text list of open positions — one line per position with symbol, `qty`, `mktVal`,
`unrealPnL`.

**IBKR endpoint:** `GET /portfolio/{accountId}/positions/0`

---

### `get_pnl`
Real-time account-level P&L — daily and unrealized. **Not** broken down by position (IBKR's
`/iserver/account/pnl/partitioned` returns one summary row per account/model partition, no
per-conid detail); use `get_positions` for per-position unrealized P&L. No realized figure is
returned by this endpoint.

**Inputs:** none

**Output:** Text summary — per-partition unrealized/daily P&L (plus net/excess liquidity where
present), and totals across partitions.

**Note:** On a cold gateway session this endpoint can return an empty result (`{"upnl": {}}`)
even with open positions — live-verified 2026-07-17, same class of warm-up quirk as
`get_market_snapshot` below. The tool self-primes: if the first call comes back empty, it
briefly subscribes/unsubscribes to the `spl` WebSocket topic and retries once before falling
back to "No P&L data returned" — callers don't need to retry or know about the quirk.

**Rate limit:** 1 req/5 secs (official).

**IBKR endpoint:** `GET /iserver/account/pnl/partitioned`

---

### `get_ledger`
Cash balance and ledger information by currency.

**Inputs:** none

**Output:** JSON ledger keyed by currency code (e.g. `"BASE"`, `"USD"`, `"CAD"`).
Each entry has `cashbalance`, `netliquidation`, `unrealizedpnl`, `realizedpnl`.

**IBKR endpoint:** `GET /portfolio/{accountId}/ledger`

---

### `get_allocation`
Portfolio breakdown by asset class, industry, sector, and group.

**Inputs:** none

**Output:** JSON object with `assetClass`, `group` and `sector` sub-objects, each split into
`long` and `short` mappings keyed by class name. There is no `industry` block (measured
2026-09-17; this entry listed one until then).

**IBKR endpoint:** `GET /portfolio/{accountId}/allocation`

---

### `get_pa_periods`
Return the exact period strings accepted by `get_pa_performance` for this account.

**Always call this before `get_pa_performance`** — IBKR returns HTTP 400 for invalid period strings, and the valid set comes from this endpoint. `get_pa_transactions` does not take a period (see below).

**Inputs:** none

**Output:** Text list of valid period strings (documented values: `"1D"`, `"7D"`, `"MTD"`, `"1M"`, `"YTD"`, `"1Y"` — the exact set returned may vary by account age/type).

**IBKR endpoint:** `POST /pa/allperiods`

---

### `get_pa_performance`
Portfolio NAV performance from IBKR Portfolio Analyst.

**Call `get_pa_periods` first** to get the exact period strings IBKR accepts. Passing an invalid string returns HTTP 400 with no useful error message.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `period` | string | ✅ | Period string from `get_pa_periods`, e.g. `"1D"`, `"7D"`, `"MTD"`, `"1M"`, `"YTD"`, `"1Y"` |

**Output:** Text summary of NAV performance data for the requested period.

**Rate limit:** 1 req/15 mins (official).

**IBKR endpoint:** `POST /pa/performance`

---

### `get_pa_transactions`
Transaction history from IBKR Portfolio Analyst for **one symbol**. Covers all order origins (mobile, TWS, API) — not session-scoped.

IBKR's `/pa/transactions` endpoint takes a resolved conid, not a period — `symbol` is resolved to a conid internally (same dispatch used by `get_market_snapshot`/`get_contract_info`), so `search_contract` doesn't need to be called first. Only one instrument is supported per call.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `symbol` | string | ✅ | Ticker symbol to fetch transactions for |
| `sec_type` | string | — | `"STK"` (default), `"IND"`, `"BOND"`, `"FUT"`, or `"CASH"` — used for conid resolution |
| `currency` | string | — | Currency code for the request (default `"USD"`) |
| `days` | integer | — | Optional lookback window in days; omit for IBKR's default range |

**Output:** Text list of transactions (date, description, amount) plus a net total.

**Rate limit:** 1 req/15 mins (official).

**IBKR endpoint:** `POST /pa/transactions`

---

## Orders

### `get_live_orders`
Working orders — Submitted, PreSubmitted, PendingSubmit, ApiPending, PendingCancel.
Also returns `Inactive` orders (exist on IBKR but stalled, e.g. failed risk check).
Filled, Cancelled, ApiCancelled and Expired orders are excluded, as is a row with no status
(`IBKRClient._TERMINAL_STATUSES`); use `get_trades` for executions. IBKR's raw list keeps them:
two orders cancelled at 10:20–10:22 EST on 2026-11-12 still read `Cancelled` there at 11:59 EST.

Uses the IBKR two-call pattern internally: first call instantiates the subscription, second retrieves data.
Source: https://www.interactivebrokers.com/campus/trading-lessons/request-modify-orders/

**Inputs:** none

**Output:** Text list of working orders — one line per order with `orderId`, `ticker`, `side`,
quantity, price, `status`, IBKR's own description of the order (`orderDesc`, which states the
time in force in words — "…, Day"), `outsideRTH`, and origin (`ClaudIA-staged`,
`API (clientId=...)`, or `EXTERNAL`). **Origin is where an order was placed, not whether it can be
changed:** on 2026-11-12 an ES and an F order placed on IBKR Mobile were each modified and cancelled
through this package's gated writes, and IBKR's per-order `cannot_cancel_order` /
`order_not_editable` (on `get_order_status`) read `false` while they worked and `true` once
cancelled. Those flags are IBKR's answer for a given order, and the description sends the model to
them. Until that day the description said such orders "CANNOT be modified or cancelled by the API"
and the label ended "read-only via API", a TWS API rule carried over without a source (register F47;
`docs/audits/live-test-log.md`, run 2026-11-12). `clientId` is not a Live Orders field and no row
carried it that day, so in practice the `CLAUDIA-` reference decides. It survives a modify made
elsewhere: an order staged through this package, its limit then moved on IBKR Mobile, read back
with the same id and the same reference (the same day, O6). A bracket child carries no reference of its own (IBKR puts
`order_ref` on the parent only, `parentId` on the child — measured 2026-10-18), so its origin is its
parent's, read through `parentId` from the same response, and the line reads `(attached child of
order N; …)`; a child whose parent is not in the list reads "origin not determinable from this
row" — `get_order_status`'s `cannot_cancel_order` is then the authority (2026-10-19). The row's `timeInForce` is not printed as the TIF: it
reads `CLOSE` for a DAY order, stock or future (measured 2026-09-24 and 2026-10-02), a value in
no IBKR enum; without a description it is printed under its own name. `get_order_status`
returns the typed `tif`.

**Rate limit:** 1 req/5 secs (official).

**IBKR endpoint:** `GET /iserver/account/orders` (filtered by working statuses)

---

### `diagnose_orders`
Raw unfiltered IBKR orders API response for debugging. Use when `get_live_orders` returns
empty but orders are expected. Shows ALL orders regardless of status and the full response
shape, so you can see whether orders are present but filtered, or genuinely absent.

**Inputs:** none

**Output:** Text list of every order with all fields plus a `[FILTERED by get_live_orders]`
marker on terminal-status orders, the origin by the same rule as `get_live_orders` (a bracket child
inherits its parent's) — or the raw JSON response verbatim for the edge cases where
the response isn't a populated list (empty list, or an unexpected non-list shape).

**IBKR endpoint:** `GET /iserver/account/orders`

---

### `get_order_status`
Status and details for a specific order.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `order_id` | string | ✅ | IBKR order ID (from `get_live_orders`) |

**Output:** Raw JSON order status from IBKR.

**IBKR endpoint:** `GET /iserver/account/order/status/{orderId}`

---

### `preview_order`
Whatif preview — estimated cost, commission, margin impact, and buying power effect,
**without placing the order**. Use before proposing a trade to verify feasibility.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `symbol` | string | ✅ | Ticker, e.g. `"AAPL"` |
| `action` | string | ✅ | `"BUY"` or `"SELL"` |
| `quantity` | number | ✅ | Number of shares/contracts; a fraction (e.g. `1000.5`) is previewed as given; IBKR accepts or refuses it itself — the contract's rules (`fraqTypes` / `fraqInt`) and the account's fractional permission both apply (register F37, 2026-11-07) |
| `order_type` | string | — | `"MKT"` (default), `"LMT"`, `"STP"`, `"STOP_LIMIT"`, or `"MIDPRICE"`. Trailing types (`TRAIL`/`TRAILLMT`) are not supported by this tool. |
| `limit_price` | number | — | Required for `order_type="LMT"`/`"STOP_LIMIT"`; optional price cap for `"MIDPRICE"` |
| `stop_price` | number | — | Required for `order_type="STP"`/`"STOP_LIMIT"` |
| `sec_type` | string | — | `"STK"` (default), `"IND"`, `"BOND"`, `"FUT"` (resolves front month), or `"CASH"` (FX pair, e.g. `"EUR.USD"`) |
| `tif` | string | — | Time in force of the order being previewed: `"DAY"`, `"GTC"`, `"IOC"` or `"OPG"` — four of the five values in IBKR's place-order enum (the fifth, `PAX`, is defined nowhere in IBKR's documentation and is in neither a stock's nor a future's measured rules). `GTD` and the overnight values `OVT` / `OND` are returned per contract by IBKR's contract rules and **cannot be previewed here**. Omitted: the preview is for a DAY order and says so. Full picture: [`order-management-examples.md`](order-management-examples.md) § Time in force |

**Output:** Text summary — the headline names the order type and the time in force
(`Order Preview: BUY 1 ES (STP, GTC)`), then `Contract` — the contract priced, with its conid,
in the form the market-data tools use (`E-mini S&P 500 · ESZ6 · DEC26 · expires 2026-12-18, CME,
USD, conid 515416632`; a stock `<name>, <exchange>, <currency>, conid <n>`; a future IBKR cannot
describe `name unknown, exchange unknown, USD, conid <n>`, never a guess) — then `Time in force`
(with "none was given, so this preview is for a DAY order" when it was omitted), IBKR's refusal
first when it refused, `Order value`, `Commission est.`, `Initial margin`, `Maintenance margin`,
`Equity with loan`, `Position`, and IBKR's warnings. Until 2.2.0 every preview was sent as DAY and
said nothing about it (register F7), and the output named only the symbol it was asked for, so a
model that previewed a futures root had no conid to propose with (claudia_ui gap #96). Measured live
2026-10-02 (BUY 1 ES STP, five what-ifs seconds apart — DAY, DAY, GTC, GTC, DAY): IBKR accepted
the GTC what-if; order value, commission, position and the four warnings were identical between
DAY and GTC. The three live account figures (initial margin, maintenance margin, equity with
loan) moved between two identical DAY previews as well, so they drift with the market and no
effect of the time in force is established.

**IBKR endpoint:** `POST /iserver/account/{accountId}/orders/whatif`

---

## Trades

### `get_trades`
Trade history from IBKR or local SQLite store.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `symbol` | string | — | Filter by symbol |
| `source` | string | — | `"live"` (IBKR API, last 7 days, all origins) or `"store"` (SQLite, full history) — default `"store"` |
| `start` | string | — | Start date `YYYY-MM-DD` (store only) |
| `end` | string | — | End date `YYYY-MM-DD` (store only) |

**Output:** Text list of trade executions — one line per trade with time, symbol, asset class,
side, size, price (plus commission and realized P&L for `source="store"`).

**Note (store, since 2.2.0):** reads the Flex dataset through `FlexDataset.executions` — the
statement executions, each once, newest first — and its realised total is
`FlexDataset.realised_window`'s for the same dates, to the cent (register F20: it summed the
legacy `trades` table until then). The header names the statement's own `toDate`; `end` is
inclusive; `symbol` is IBKR's statement symbol, matched without regard to the case of its ASCII
letters (a future's is its contract symbol, `ESU6`, not `ES`). Fills not yet on a statement are
not listed — `source="live"` has them.

**Note (live):** Returns all trades on the account regardless of order origin (mobile, TWS, API).
Calls IBKR with `?days=7`, the documented maximum for this endpoint.
Source: https://www.interactivebrokers.com/docs/web-api/v1/introduction

**Rate limit:** 1 req/5 secs (official).

**IBKR endpoint (live):** `GET /iserver/account/trades`
**Store:** `FlexDataset.executions()`, the Flex dataset. The legacy `trades` table is not read
(`SQLiteStore.get_trades()` until 2.2.0); `source="live"` records each fill in `flex_trade` as a
placeholder; the legacy table is not written (2.2.0). See `docs/flex-query-reference.md` § *The
`trades` table is legacy*.

---

### `sync_flex_trades`
Fetch full historical trade history from the IBKR Flex Web Service and store it in the Flex
dataset (the `flex_*` tables).
Requires `IBKR_FLEX_TOKEN` and `IBKR_FLEX_QUERY_ID` env vars. T+1 latency — yesterday is the newest possible.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `account_id` | string | — | IBKR account ID (resolved automatically if omitted) |

**Output:** Count of trades fetched, a ⚠ line first when the statement was not stored, plus
coverage summary.

**Flex endpoint:** `https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/`
Source: https://www.ibkrguides.com/clientportal/performanceandstatements/flex3.htm

---

### `sync_flex_archive`
Download all Flex XML files from the `account_data/` Google Drive subfolder and import
them into the local SQLite trade store. Use for historical backfill: upload year-by-year
XML files to Drive first, then run this once. Duplicates are handled automatically.
Runs `check_flex_coverage` at the end.

**Inputs:** none

**Output:** Per-file import counts and coverage summary.

---

### `import_flex_file`
Import a single locally-downloaded IBKR Flex XML file into the SQLite trade store.
Use for historical backfill with files saved to `~/.ibkr_core/flex_archive/`.
Duplicates are handled automatically (idempotent).

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `path` | string | ✅ | Absolute path to the Flex XML file |

**Output:** Import count and confirmation.

---

### `check_flex_coverage`
Report the trade activity date range from the local SQLite store: oldest trade, newest trade,
total record count, and periods of 45+ calendar days with no recorded executions.
Gaps reflect genuine inactivity (30-day min hold periods produce 50–68 day gaps), not
necessarily missing imports — use `verify_flex_import` to distinguish.

**Inputs:** none

**Output:** Coverage summary with date range, trade count, and any gap periods. The first line
carries `⚠ DATA STALE (statement through <toDate>; the newest that can exist is through <the
weekday before today, ET>)` when the store lacks that statement — IBKR's own `toDate`, never a
trade date, so a weekday with no fills is not "behind" — or `⚠ FLEX DATASET EMPTY` when the Flex
tables hold no settled row.

---

### `verify_flex_import`
Integrity check — compares source XML archives in Google Drive `account_data/`
against the tradeIDs of the local Flex dataset (`FlexDataset.trade_ids`; the legacy `trades`
table until 2.2.0).

> **Not read-only, though it never touches trade data.** This entry and the tool's own
> description both said "read-only" until 2026-09-16. The handler writes to the import
> manifest `flex_import_log` — `log_flex_import()` on first encounter and
> `mark_flex_import_verified()` after each successful check — which is why the tool
> correctly declares the `DATABASE` capability. The `trades` table is never written
> (verified in `store.py`, TOOL-05). For each XML file, extracts all tradeIDs and checks
whether they are present in SQLite. Reports per-file counts (XML records vs SQLite matches)
and an aggregate summary. A missing tradeID means that execution was not imported.

**Inputs:** none

**Output:** Per-file verification report and aggregate match summary.

---

## Market Data

### `fetch_market_data`
Fetch OHLCV historical bars for **one listing or one futures contract**. Checks the Google Drive
Parquet cache first; calls IBKR only on a miss. Automatically paginates requests exceeding the
1000 data-point limit using `startTime` chunks. Market-data batch steps 1 and 2 (2026-10-02/03;
operator decisions recorded in claudia_ui's status file; probe evidence in
`claudia_ui/docs/plans/2026-10-03-outside-rth-probe/`).

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `symbol` | string | ✅ | Ticker (`"AAPL"`) or futures root (`"ES"`, `"CL"`) |
| `sec_type` | string | — | **IB's own code**, the enum listing only what this tool serves: `"STK"` (default — stocks and ETFs; a bare `ES` is the stock with that ticker, stated as `STK (by default)`) or `"FUT"`. `IND`/`CASH` resolve already but have no key rule yet; `OPT`/`FOP` are by conid through `get_option_chain`; the handler refuses any other value itself, naming the offer |
| `conid` | integer | — | `FUT` only: the exact contract to fetch (from `get_futures`, a position or a trade), skipping the front-month rule. An **expired** contract's history is what it is for — the result says `expired <date>`; IBKR served ESU5 12 months after expiry and refused ESM5 at 15 (2026-09-25), the boundary not established. With `STK` it is refused (a stock resolves to its US listing from the ticker) |
| `period` | string | ✅ | IBKR's grammar — a whole number and a unit: `min`, `h`, `d`, `w`, `m` (months), `y` — e.g. `"1y"`, `"6m"`, `"3m"`, `"30d"`. **Anything else (`"ytd"`, `"6 months"`) is refused before anything is read**: IBKR does not reject such a period, it answers with a window of its own. A long period is assembled from several requests |
| `bar` | string | — | One of IBKR's step table: `1min`, `2min`, `3min`, `5min`, `10min`, `15min`, `30min`, `1h`, `2h`, `3h`, `4h`, `8h`, `1d` (default), `1w`, `1m`. **Anything else is refused before anything is read** — IBKR substitutes a size of its own for one it does not know. **This tool refuses second bars (`1S`)** (registers F22, F39 — the actor named, 2026-11-07): IBKR does return them, but stamped 60 seconds apart (the last of 300 one-second bars ending 13:59:58 ET is stamped 18:53:59), and no stamp is changed in this package (operator, 2026-10-05); they stay a study-database question |
| `end` | string | — | End date `YYYY-MM-DD` (defaults to today; the result states which was used — `ending 2026-10-02 (today, by default)` or `ending 2026-09-30 (as given)`) |
| `outside_rth` | boolean | — | `false` = regular trading hours as IBKR defines them for the contract; `true` = all hours IBKR has. **Default by type: `STK` false, `FUT` true** (the whole electronic session); the result states which — `regular trading hours (by default for STK)`, `all trading hours (as given)` |

**What a future means here (operator, 2026-10-03):** a root resolves to the **front-month
contract** by the rule every tool uses (the earliest contract still tradeable, gaps #58/#71),
and the bars are **that contract's own** — before it became the front month they are its prints
as a back month, thinner (ESZ6: 4,719 contracts on 2026-09-02, 1.4 million a month later, after
the September roll). There is **no continuous series**: IBKR's own page says Continuous Futures
"can not be used … In the Web API", and TradingView draws one already.

**One contract, one key.** A future is cached under **its own symbol** (`ESZ6_1D_6M_<end>_ALL`),
never the root, so ESU6 and ESZ6 never share an entry and a roll produces a new key by itself;
the result tells the model the exact symbol and hours to pass on: *"Saved to Drive cache under
ESZ6 (all hours) — use symbol ESZ6 and outside_rth=true with add_indicators / run_backtest /
get_analytics."* A contract IBKR cannot describe (no local symbol from
`/iserver/contract/{conid}/info`) is not fetched and not cached — the result says so. A futures
cache **hit** still resolves the root first (one `/trsrv/futures` read plus the contract info,
cached per conid), so it needs the gateway; a stock hit does not.

**No half candle — data is delayed by rule (operator, 2026-10-05; step 5).** An un-anchored
history request's newest bar is the one IBKR is still writing (ES 1h at 18:04 ET: the 18:00 bar,
close and volume moving between two reads a minute apart), and IBKR publishes a bar's last
trades one to four seconds after the bar ends (eight bars watched; `ibkr-api-behaviors-reference.md`).
So **a bar is kept only once its period has ended for a minute before the read** — hard-coded
(`_SETTLE_SECONDS`), applied at the fetch, so the cache holds completed bars only and
`add_indicators`, `run_backtest` and `get_analytics` inherit it. The period is the requested bar
size: a daily bar is kept from the next morning (stocks 09:31 ET, all-hours futures 18:01 ET).
Every fetch result states the read time and names what was left out — `…: 479 bars stamped at
their open (ET) 2026-09-06 18:00 → 2026-10-05 16:00; read from IBKR 2026-10-05 17:28 ET.` and,
during a session, `Not kept: the bar stamped 2026-10-05 18:00 ET — a bar counts once its period
has ended for a minute before the read.`; a fetch whose every bar is still open saves nothing and
says so. A **cache hit** states when its bars were read (`…; read from IBKR 2026-10-05 17:28 ET.`,
from the manifest's `cached_at`; `read time not recorded for this entry` for older rows), because
the same key answers all day: a refresh is `delete_cache` (through the host's approver, since 2.2.0)
then `fetch_market_data`. Entries saved
before 2.2.0 may end with a bar that was still open at their read; the operator flushes the cache
at the pin move. This tool is for analysis and backtesting, not live charting: the live price is
`get_market_snapshot`'s, the live chart is TradingView's.

**The hours are part of the key** (`…_RTH` / `…_ALL`, written both ways, never implied): IBKR's
**daily stock bar changed on 20 of 20 days** with `outsideRth` (AAPL 2026-10-02: `333.26 /
334.54 / 330.61 / 333.69` regular, `331.05 / 334.54 / 330.16 / 333.60` all hours), so the two
series are different data and a regular-session daily bar cannot be cut from an all-hours one.
The operator flushed the pre-2.2.0 cache on 2026-10-03; a row without the hours field is listed
as `legacy (pre-2.2.0 key, unreachable from 2.2.0)` by `list_cache`.

**Stamps are IBKR's and are kept; the reading rule is stated beside them.** An all-hours
futures bar is stamped **at its session open** — 18:00 ET the evening before for ES and CL: the
bar stamped Thursday 18:00 is Friday's session, Sunday's stamp is Monday's session, and a CME
holiday session is **one bar** (Sunday 2026-09-06's stamp covers through Tuesday 09-08's close;
no Monday bar in either series). The regular-hours futures bar is stamped 09:30 ET on the
session's own date, and its close is the same print as the all-hours close (ES 19/19, CL 3/3).
So an all-hours futures series prints its extent as *"126 bars stamped at their open (ET)
2026-04-05 18:00 → 2026-10-01 18:00 (a bar is stamped at its session open: the one opening
Thursday 18:00 is Friday's session)"*, `add_indicators` says *"last bar stamped 2026-10-01 18:00
ET (its session open)"*, and **nothing computes a session date** from a stamp — a calendar
library dates the holiday bar wrong (it lists Labor Day as a CME session), and the stamp is the
source's fact. Stock and regular-hours series print dates as before (both stamps fall on the
session's own date). Session dates are market-data vocabulary; they are not Flex trade dates.

**Volume — what a bar's `v` is (operator, 2026-10-03; research of 2026-09-23 indexed in
`claudia_ui/.firecrawl/market-data/SOURCES.md`; the full convention table by asset class and
source, with every official page, is `docs/market-data-conventions.md`).** IBKR's historical volume is **filtered**: its
own page says combo legs, block trades and derivative-priced trades are excluded, so it "will
be lower than an unfiltered historical data feed"
(https://www.interactivebrokers.com/docs/tws-api/doc/market-data-historical/historical-data-limitations/historical-data-filtering,
https://interactivebrokers.github.io/tws-api/historical_bars.html). **Futures have no
consolidated tape; the exchange is the source**, and CME's daily volume is Globex + Open Outcry +
ClearPort/PNT (https://www.cmegroup.com/market-data/browse-data/exchange-volume.html), with
block trades "identified in the daily volume reports published by the Exchange" (Rule 526 §A0,
https://www.cmegroup.com/rulebook/files/cme-group-Rule-526.pdf) and the futures leg of every
EFRP reported to and cleared by it
(https://www.cmegroup.com/education/articles-and-reports/understanding-efrp-transactions). So a
bar's volume here is the screen volume, and an exchange-sourced chart shows more where
off-screen trade is large. **Witnessed 2026-10-03 on TradingView's ETH charts:** CLX6's Friday
bar — four prices identical, volume 242,152 here against 327.9K there (−26%; crude carries
blocks, EFRPs and TAS); ESZ6's — four prices identical and volume 1,762,000 against 1.76M (ES has
almost no off-screen share). **US stocks and ETFs** have a consolidated tape — the SIPs, CTA
(Tapes A/B) and UTP (Tape C) — and IBKR's history draws on all exchanges through the SIP-network
subscriptions, filtered the same way, so it is not the consolidated figure either; a single
exchange's site is never a consolidated source. Not established: TradingView's own statement
of what its NYMEX volume includes (not scraped). **Units:** a future's volume is in contracts
(ES witnessed 1:1); a stock's is IBKR's `%v`, which its page calls "actual volume/100", and the
core does not convert it — not yet witnessed against the SIP.

**Output:** Summary naming **the listing or contract the bars came from** — IBKR's name,
exchange, currency and conid (a future as `E-mini S&P 500 · ESZ6 · DEC26 · expires 2026-12-18,
CME, USD, conid 515416632`), the security type, the end date and the hours used, the row count
and the extent. The listing is saved on the cache manifest row beside the bars
(`GDriveCache.save(..., outside_rth=, listing=)`, read back by `GDriveCache.entry()`; a future's
row also carries `root`), so a cache hit names it too. `list_cache` prints the hours and the
recorded listing after each entry.

**A cache miss on `add_indicators`, `run_backtest` or `get_analytics`** lists the symbol's cached
windows, each with its hours and name (`No cached data for ESZ6 1D 6m ending 2026-10-03 (regular
hours). Cached for ESZ6: ESZ6 1D 6m ending 2026-10-03 (all hours — E-mini S&P 500 · ESZ6 …)`),
says when the symbol is also the root of cached contracts, points a bare root at the contracts
cached for it, and with nothing cached names the fetch's defaults. Until 2.2.0 it said only
"fetch it first", which sent the model back to repeat a fetch it had just made.

**Note:** Max 1000 data points per request — handled automatically by pagination.
Source: https://www.interactivebrokers.com/docs/web-api/v1/introduction

**Rate limit:** 10 req/sec and 50 req/min on `/iserver/marketdata/history` (IBKR's pacing table,
paced before the request goes out by `rate_limiter.EndpointPacer`). This line said "5 concurrent
requests" until 2026-09-17 — the value IBKR replaced at its 2026-08 documentation move.

**IBKR endpoint:** `GET /iserver/marketdata/history` (paginated via `startTime`)

---

### `get_market_snapshot`
Live real-time snapshot for one or more symbols: last price, bid, ask, volume, high, low, change%.
Resolves symbols to conids automatically.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `symbols` | array[string] | ✅ | For FX: `"EUR.USD"` format. For FUT: root symbol only (`"ES"`, not `"ESH25"`). For international STK: ticker as listed on the exchange. |
| `sec_type` | string | — | `"STK"` (default), `"IND"`, `"FUT"`, `"CASH"`, `"BOND"`. **`OPT` is not supported** — resolve the option conid first via `search_contract` + `get_option_chain`, then pass that conid directly rather than a ticker. |
| `exchange` | string | — | Optional, for STK/IND only — filters to a specific listing (e.g. `"AMS"` Euronext Amsterdam, `"ETR"` Xetra, `"LSE"` London, `"TSE"` Tokyo, `"HKEX"` Hong Kong, `"ASX"` Sydney, `"TSX"` Toronto, `"BVSP"` Brazil, `"NSE"` India). Omit for US equities (SMART routing). Without it, the first search result is used. |

**Output:** JSON array with the live quote fields **by name** — `last`, `bid`, `ask`, `high`,
`low`, `change`, `change_pct`, `volume`, `volume_raw` — plus `conid`. IBKR's numeric codes
(`"31"` last, `"84"` bid, `"86"` ask, `"70"` high, `"71"` low, `"82"`/`"83"` change,
`"87"` volume) and its server bookkeeping are not in the result since 2026-09-11: with the
raw codes the model swapped the pairs live (day low/high reported as bid/ask). One map:
`streaming.SNAPSHOT_FIELD_NAMES`. Each quote also includes `_data_status` (`"Live (Real-Time)"` when
subscribed, `"Delayed (15–20 min)"` when not) and `_quote_time` (ET timestamp) — always report
both to the user. **For `sec_type: "FUT"` each quote also carries `_contract`** — the resolved
contract in IBKR's own terms from a per-conid cache of `GET /iserver/contract/{conid}/info`:
`local_symbol` (`"ESU6"`), `month` (`"SEP26"`, IBKR's `MMMYY` token from `contract_month`),
`expires` (`"2026-09-18"`), `name` (`"E-mini S&P 500"`), `multiplier` (`50.0`). A bare root
always means the front month; the block says which contract that is. Omitted when the read fails
(never guessed). Measured 2026-09-10.

**Note:** Max 100 conids per request, max 50 fields per request. Snapshot subscriptions require
a brief warm-up (≈1s); empty result on first call — retry once.
Source: https://www.interactivebrokers.com/docs/web-api/changelog (Dec 10, 2025)

**IBKR endpoint:** `GET /iserver/marketdata/snapshot`

---

## Contracts

### `search_contract`
Resolve a ticker to exactly **one** contract, with its currency — or return a question.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `symbol` | string | ✅ | Ticker, e.g. `"AAPL"`, `"IBM"` |
| `sec_type` | string | — | `"STK"`, `"IND"`, or `"BOND"` (default `"STK"`) — **the only values `/iserver/secdef/search` supports.** For futures use `get_futures`; for FX use `get_market_snapshot`; for option strikes use `get_option_chain`. |
| `exchange` | string | — | STK only. Disambiguates a ticker that trades on several markets, e.g. `"BATS"`, `"MEXI"`, `"BVME"`. Omit for the US listing. |

**Output — three outcomes for `STK`, none of which is a guess:**

1. **One listing resolved** — a JSON object, not an array:
   `{"symbol", "sec_type", "conid", "currency", "exchange"}`. `currency` is always present
   and reads `"UNKNOWN"` rather than being omitted when IBKR does not state it, because a
   missing unit reads as "the usual currency", which is the assumption this removes.
2. **Ambiguous, or no US listing** — a **question naming every candidate, with no conid in
   it**. Ask the user which market they mean and call again with `exchange`. There is
   deliberately nothing to lift from that reply.
3. **`IND` / `BOND`** — passed through `/iserver/secdef/search` unchanged and returned as a
   raw, *unranked* JSON array. `/trsrv/stocks` is stocks-only and pretending otherwise
   would be a guess.

**This is not a menu.** Until 2026-08-05 it returned every listing in
`/iserver/secdef/search`'s undocumented order while telling the model to use it to discover
conids — measured live, `contracts[0]` for IGV was the **Mexican** listing, and the same
ticker can be a US ETF in USD, a Mexican listing in MXN, and an unrelated Italian company.
Ranking the rows US-first was tried and rejected: it still left the *pick* to the model.

Listing discovery is not lost, it moved to where it is answered rather than implied — an
ambiguous ticker names its candidates here, and `get_contract_info` returns
`valid_exchanges` for a resolved one.

**IBKR endpoint:** `GET /iserver/secdef/search` (STK resolution goes through `/trsrv/stocks`)

---

### `get_contract_info`
Full contract details: conid, exchange, currency, trading hours, margin class. Resolves the
conid internally, so `search_contract` doesn't need to be called first.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `symbol` | string | ✅ | Ticker symbol |
| `sec_type` | string | — | `"STK"`, `"IND"`, `"BOND"`, or `"FUT"` (front-month) — default `"STK"`. **Does not support `CASH` (FX) or `OPT`.** |

**Output:** Full contract JSON from IBKR.

**IBKR endpoint:** `GET /iserver/contract/{conid}/info-and-rules`

---

### `get_option_chain`
Option chain for an underlying symbol: all available expiry months, plus call and put strike
prices for **one** month (default: nearest expiry). Uses IBKR's documented
`secdef/search` → `secdef/strikes` flow internally. Returns strikes only — not per-contract
conids or greeks.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `symbol` | string | ✅ | Underlying ticker, e.g. `"AAPL"` |
| `month` | string | — | Expiry month as 3-letter month + 2-digit year, e.g. `"JAN26"` (default: nearest expiry; the response's `months` field lists all available ones) |
| `exchange` | string | — | Default `"SMART"` |

**Output:** JSON object: `{"symbol", "conid", "months": [all expiries], "month": <resolved>, "call": [strikes], "put": [strikes]}`.

Reimplemented 2026-07-07 — a previous version called the undocumented `/trsrv/secdef/chains`,
which 404'd on every call. It no longer does.

**IBKR endpoint:** `GET /iserver/secdef/search` (resolve underlying) + `GET /iserver/secdef/strikes` (strikes for the resolved month)

---

### `get_futures`
Futures contracts for one or more root symbols — expiry months, conids, exchanges.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `symbols` | array[string] | ✅ | Root symbols, e.g. `["CL", "ES", "GC"]` |

**Output:** JSON array of futures contracts with `conid`, `symbol`, `exchange`, `expirationDate`,
**sorted by expiry per root symbol; the earliest STILL-TRADEABLE row carries `front_month: true`**
(the qualifier is load-bearing: IBKR keeps returning a contract after its last trade date, so the
earliest row alone flagged an *expired* one for days after each roll — measured 2026-09-20, ESU6
`ltd` 20260918 still among 22 ES rows two days later; claudia_ui gap #58. Tradeability is decided
by the EARLIER of `ltd` and `expirationDate` — neither alone is the last trade date for every root:
ES Dec-26 reports `expirationDate` 20261218 / `ltd` 20261217, but NYMEX CL reports `ltd` as the
first day of the contract month, AFTER trading stopped on its `expirationDate` (CLV6: 20260922 /
20261001), so `ltd` alone kept an expired CL as the front month after each monthly roll, for as
long as IBKR still listed it (CLV6: listed two days after expiry, gone by day seven; `ltd` itself
was nine days after) — claudia_ui
gap #71, register F16, measured 2026-09-24, fixed in 2.2.0 — and a row
with no usable date is kept, since an unknown date is not a claim that a contract expired. Expired
rows are still listed; they are merely never flagged.) (2026-09-10 —
`/trsrv/futures` itself returns the rows in no date order, Dec 2026 first for ES, and a model once
read list position as a volume ranking; claudia_ui gap #37). **That row also carries `_contract`**
(2026-09-11) — `local_symbol` (e.g. `ESU6`), `month` (`SEP26`), `expires`, `name`, `multiplier` —
from the same per-conid `/iserver/contract/{conid}/info` cache a FUT quote uses, so the model
quotes a measured local symbol instead of deriving one from the month code (it had written
"front month confirmed: ESU6" with no tool result containing that string). A failed read leaves
the row without the block — never a guess.

**IBKR endpoint:** `GET /trsrv/futures`

---

### `get_trading_schedule`
Trading hours and session information for a symbol. Resolves symbol to conid internally.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `symbol` | string | ✅ | Ticker, e.g. `"CL"`, `"AAPL"` |
| `asset_class` | string | — | `"STK"` (default), `"FUT"`, `"OPT"`, `"FX"` |
| `exchange` | string | — | e.g. `"NYMEX"`, `"ISLAND"`. **Omit it** for every venue (the fullest answer). No default — the tool defaulted to `"SMART"`, which returns nothing, until 2026-09-16 (TOOL-R1); this row still said so until 2026-09-17 |

**Output:** the endpoint's JSON, passed through unchanged. Each row carries `id`,
`tradeVenueId`, `exchange`, `description`, `timezone` and `schedules[]`, where each schedule
carries `clearingCycleEndTime`, `tradingScheduleDate`, `sessions[]` (`openingTime`,
`closingTime`, `prop` — `LIQUID` when the whole day is liquid) and `tradingTimes[]`
(`openingTime`, `closingTime`, `cancelDayOrders`). **Verified against a live gateway
2026-09-16**, key for key, and it matches IBKR's API Reference exactly.

> **Corrected twice on 2026-09-16, and the second correction matters.** This line first read
> "JSON with `regularTradingHours`, `liquidHours`, `timezone`, and next/current session".
> Neither `regularTradingHours` nor `liquidHours` exists anywhere — only `timezone` was real.
>
> The first correction then cited
> `v1/endpoints/contract/trading-schedule-by-symbol.md` and so **omitted `exchange` and
> `description`**, which the live gateway does return. IBKR publishes three "trading
> schedule" pages that disagree; the authoritative one for this endpoint is
> [`api-reference/trading/trading-contracts/get-trading-schedule.md`](https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-contracts/get-trading-schedule),
> whose response object matches the wire in all six keys. See `client.get_trading_schedule`
> for which page says what.

**Note on `exchange`: omit it.** Measured live 2026-09-16 on AAPL — no exchange **141 rows**,
`ISLAND` 125, `SMART` **0**.

SMART is IBKR's smart-routing destination and the correct default nearly everywhere in this
package (`get_option_chain`, secdef strikes, alert conditions — all verified live). This
endpoint is the exception: its `exchange` asks for *a venue with published trading hours*, not
a route. SMART has none, so the call returns an empty list rather than an error. The tool
defaulted to SMART until 2026-09-16, which meant the minimal call — `symbol` is its only
required input — answered `[]` for every equity.

**IBKR endpoint:** `GET /trsrv/secdef/schedule`

---

## Cache

### `check_cache`
Check whether a specific dataset is cached in Google Drive.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `symbol` | string | ✅ | The symbol `fetch_market_data` reported — a ticker (`AAPL`) or, for a future, the contract's own symbol (`ESZ6`), never the root |
| `timeframe` | string | ✅ | e.g. `"1D"` |
| `period` | string | ✅ | e.g. `"1Y"` |
| `end` | string | ✅ | End date `YYYY-MM-DD` |
| `outside_rth` | boolean | — | The hours the cached series covers, as `fetch_market_data` reported: `false` = regular trading hours (**default**, stated on the result), `true` = all hours. A key part since 2.2.0 |

**Output:** `"HIT"` or `"MISS"`.

---

### `list_cache`
List all datasets cached in Google Drive.

**Inputs:** none

**Output:** `"Drive cache is empty."`, or a text list — one line per dataset,
`<key>: <rows> bars, cached <YYYY-MM-DD>`.

---

### `delete_cache`
Delete a specific dataset from the Google Drive cache. Use when stale data needs re-fetching.

**Requires review (2.2.0):** it runs only if the host's approver returns `True` for the call, and is
refused without one. Over MCP it is always refused: the server has no approver.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `symbol` | string | ✅ | The symbol `fetch_market_data` reported — a ticker (`AAPL`) or, for a future, the contract's own symbol (`ESZ6`), never the root |
| `timeframe` | string | ✅ | e.g. `"1D"` |
| `period` | string | ✅ | e.g. `"1Y"` |
| `end` | string | ✅ | End date `YYYY-MM-DD` |
| `outside_rth` | boolean | — | The hours the cached series covers, as `fetch_market_data` reported: `false` = regular trading hours (**default**, stated on the result), `true` = all hours. A key part since 2.2.0 |

**Output:** Confirmation message.

---

## Analysis

### `add_indicators`
Load cached market data and compute technical indicators on its last bar, **with TradingView's
settings, under TradingView's names, every one printed on the result**. Full reference — each
setting's definition, default and official page: [`indicators-reference.md`](indicators-reference.md).

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `symbol` | string | ✅ | The symbol `fetch_market_data` reported — a ticker (`AAPL`) or, for a future, the contract's own symbol (`ESZ6`), never the root |
| `timeframe` | string | ✅ | e.g. `"1D"` |
| `period` | string | ✅ | e.g. `"1Y"` |
| `end` | string | ✅ | End date `YYYY-MM-DD` |
| `outside_rth` | boolean | — | The hours the cached series covers, as `fetch_market_data` reported: `false` = regular trading hours (**default**, stated on the result), `true` = all hours. A key part since 2.2.0 |
| `source` | string | — | Price source of the moving averages and the Bollinger bands — TradingView's *Source*. One of `open`, `high`, `low`, `close`, `hl2` = (high + low)/2, `hlc3` = (high + low + close)/3, `ohlc4` = (open + high + low + close)/4, `hlcc4` = (high + low + close + close)/4. **Default `hl2`**, stated on the result (TradingView's own default is `close`) |
| `oscillator_source` | string | — | Price source of RSI and MACD, the same eight names. **Default `close`** — the price both are defined on, and TradingView's default |
| `ma_type` | string | — | Type of the moving averages and of the bands' basis (TradingView's *Basis MA Type*): `SMA`, `EMA`, `SMMA (RMA)`, `WMA`, `VWMA`. On the bands it moves the basis line only; the deviation stays the population standard deviation of the source. **Default `SMA`**. An `EMA` or `SMMA (RMA)` line adds `(over N bars)`: a recursive average's value depends on how much history it was computed over (EMA 200 hl2: 7,759.90 over 479 bars, 7,759.77 over 1,500; TradingView's `ES1!` 7,759.80 over years — witnessed 2026-10-06; on ESZ2026's own chart, equal to the cent, 2026-11-12) |
| `ma_periods` | integer[] | — | Lengths of the moving averages to report, in bars, e.g. `[25, 50, 100, 200]`. **None by default** — no average line |
| `band_period` | integer | — | Bollinger bands *Length*. **Default `20`** |
| `band_stds` | number[] | — | Bollinger bands *StdDev* — one band pair per value, e.g. `[1, 2, 2.5]`. **Default `[2]`** |
| `offset` | integer | — | TradingView's *Offset* for the averages and bands, in bars. The values are unchanged: a positive offset draws the line to the right, so the last bar shows the value computed that many bars earlier; a negative one draws it to the left, and nothing sits on the last bar. **Default `0`** |

**Output.** Two notes come first:

- **How to report what follows** (register F40, 2026-10-20: live, the model had dropped an EMA's
  `(over N bars)` and called it "rising").
- **How a continuous chart differs from the contract computed here** (register F4, 2026-11-12, wording
  approved by the operator; `docs/indicators-reference.md` § 12 has the measurements).

Then three lines of configuration, each setting marked `(by default)` or `(as given)`, then one line per
value:

```text
Indicators for ESZ6 1h, all trading hours (as given) (last bar stamped 2026-10-01 18:00 ET (its session open)):
  Quote each line as printed, '(over N bars)' included — the bar count is part of the value; no line carries a slope, trend or direction.
  A future contract is computed on its own contract's prices. A continuous chart (TradingView's ES1!, for example) joins contracts, so its bars before a contract switch are the earlier contract's, back-adjusted only if that chart setting is on. A line that reaches back across a switch can therefore read differently: window lines (SMA, WMA, VWMA, the bands' width, Stoch, %R) only while their window spans the switch, and recursive lines (EMA, SMMA, RSI, MACD, ATR) by an amount that shrinks with every bar after it. To compare, use the chart of the contract itself.
  Averages and bands — source: hl2 = (high + low)/2 (by default); type: SMA (by default); offset: 0 (by default)
  Bands — length: 200 (as given); StdDev: 1, 2.5 (as given)
  RSI and MACD — source: close (by default)
  SMA 25 hl2: <value>
  SMA 200 hl2: <value>
  BB 200 SMA hl2 1: <basis> / <upper> / <lower> (basis / upper / lower)
  BB 200 SMA hl2 2.5: <basis> / <upper> / <lower> (basis / upper / lower)
  last close <close> = SMA 200 hl2 + <n> StdDev (1 StdDev = <value>: population standard deviation of hl2 over 200 bars)
  RSI(14) close: <value>
  MACD(12,26,9) close: <value>  Signal: <value>
  ATR(14): <value>
  VWAP: <value, or the reason there is none>
  Stoch %K/%D (14,3): <value> / <value>
  Williams %R (14): <value>
  Volume Ratio (20): <value>x avg
```

- **The labels are TradingView's chart-legend labels** — `SMA 200 hl2` (type, length, source),
  `BB 200 SMA hl2 2.5` (length, basis type, source, StdDev) — so a line is held against the line
  of the same name on a chart.
- **`last close … ± n StdDev`** says where the last bar's **close** sits against the bands'
  basis, in the bands' own deviations. The average and the deviation are the source's.
- **A line never prints `nan`.** Too few bars reads `n/a — 126 bars in the window, 200 needed;
  fetch a longer period`; a value the indicator's definition leaves undefined (a flat window
  under RSI) reads `n/a — undefined on the last bar`. Nothing is fetched behind the scenes:
  ask for a period longer than the longest length.
- **A source or type outside TradingView's lists is refused with the list** — never computed on
  `close` under the name that was asked for.
- **VWAP** is printed for regular-hours intraday bars only. On daily or coarser bars it has no
  meaning; on an **all-hours** series the session crosses the UTC day this VWAP restarts on, so
  none is computed. Both read `n/a` with the reason (see
  [`indicators-reference.md`](indicators-reference.md) § 7).
- **Not offered:** MACD's two MA-type inputs, RSI's smoothing and divergence, a timeframe other
  than the cached bars'.

**Prerequisite:** Data must be cached. Call `fetch_market_data` first if needed.

---

### `run_backtest`
Execute a Python strategy in a sandboxed `RestrictedPython` environment.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `code` | string | ✅ | Python code. Must set `df['signal'] = 1` (long), `0` (flat), or `-1` (short) |
| `symbol` | string | ✅ | The symbol `fetch_market_data` reported — a ticker (`AAPL`) or, for a future, the contract's own symbol (`ESZ6`), never the root |
| `timeframe` | string | ✅ | e.g. `"1D"` |
| `period` | string | ✅ | e.g. `"1Y"` |
| `end` | string | ✅ | End date `YYYY-MM-DD` |
| `outside_rth` | boolean | — | The hours the cached series covers, as `fetch_market_data` reported: `false` = regular trading hours (**default**, stated on the result), `true` = all hours. A key part since 2.2.0 |
| `strategy_name` | string | — | Human-readable label |

**Output:** Sharpe ratio, Sortino ratio, total return, max drawdown, trade count, win rate.
Result is persisted to `SQLiteStore.backtest_results`.

**Sandbox:** `RestrictedPython` — no file I/O, no network, no `import`. `df`, `pd`, `np`
are pre-injected. Code is limited to 4096 characters and 10-second execution timeout.

**Prerequisite:** Data must be cached.

---

### `get_analytics`
Full analytics report on a cached dataset.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `symbol` | string | ✅ | The symbol `fetch_market_data` reported — a ticker (`AAPL`) or, for a future, the contract's own symbol (`ESZ6`), never the root |
| `timeframe` | string | ✅ | e.g. `"1D"` |
| `period` | string | ✅ | e.g. `"1Y"` |
| `end` | string | ✅ | End date `YYYY-MM-DD` |
| `outside_rth` | boolean | — | The hours the cached series covers, as `fetch_market_data` reported: `false` = regular trading hours (**default**, stated on the result), `true` = all hours. A key part since 2.2.0 |

**Output:** Total return, CAGR, Sharpe, Sortino, Calmar, max drawdown, max drawdown duration
(bars), bars analyzed.

---

### `generate_pinescript`
Generate a PineScript v5 script for TradingView. Two modes, selected by `source`:

- `source="indicators"` (default) — emits an indicator study from a list of indicators.
- `source="backtest"` — emits a `strategy()` script from the most recent stored
  `run_backtest` result for the symbol, with real metrics in the header. Always use this
  mode after `run_backtest` instead of writing PineScript by hand.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `symbol` | string | ✅ | Ticker (used in comments/title) |
| `source` | string | — | `"indicators"` (default) or `"backtest"` |
| `indicators` | array[string] | — | For `source="indicators"`: one or more of `"rsi"`, `"macd"`, `"bollinger_bands"`, `"ema"`, `"sma"`, `"atr"`. **Lengths and price sources are TradingView inputs in the generated study, not parameters here**: each indicator opens at its default length (RSI 14, MACD 12/26/9, bands 20 / 2, EMA 20, SMA 20, ATR 14) on `close`, and each one that takes a source declares `input.source(close, "… Source")`, so (H + L)/2 or any other source is one choice in the script's settings on the chart — per indicator, as with TradingView's own |
| `strategy_name` | string | — | Script title; for `source="backtest"` also filters which stored run to use (default: most recent for the symbol) |
| `timeframe` | string | — | For `source="backtest"`: cache timeframe of the backtested bars, for chart-timeframe inference (optional) |
| `period` | string | — | For `source="backtest"`: cache period key (optional) |
| `end` | string | — | For `source="backtest"`: cache end-date key (optional) |

Only `symbol` is required — `indicators` is optional (used only in `source="indicators"` mode).

**Output:** PineScript v5 code starting with `//@version=5`. Can be pasted directly into
TradingView Pine Editor.

**Note:** In `source="indicators"` mode, generated code is a functional template — entry/exit
conditions use placeholder logic that should be customized for your specific strategy. In
`source="backtest"` mode, the script reflects the actual stored backtest's signal logic and
metrics.

---

## Alerts

IBKR alerts are server-side — they fire even when ClaudIA is not running and are delivered
to the IBKR mobile app.

> **Creating or modifying one is not possible through the Client Portal Gateway as published.**
> The gateway refuses any request body carrying `>=` or `<=` with an opaque HTTP 403 before IBKR
> sees it, and IBKR's alert engine refuses the three operators the gateway lets through
> (`can't recognize fix [>]`) — measured 2026-09-16, every workaround eliminated in
> `docs/ibkr-api-behaviors-reference.md` § Price alerts. Not this package's defect and not one it
> can fix. `create_price_alert` and `modify_price_alert` stay (the request they build is correct
> against IBKR's page and a real alert), say so in their descriptions, and return that
> explanation rather than an opaque error. **Listing, deleting and toggling existing alerts
> work.** For alerts this machine evaluates itself, see the MCP server's `add_price_alert`
> (`docs/mcp-server-reference.md`). This section described both write tools as working until
> 2026-09-17.

Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/alerts/introduction

### `get_alerts`
List all IBKR price alerts configured on the account.

**Inputs:** none

**Output:** JSON array of alerts, **snake_case as IBKR sends them**: `order_id` (the alert ID),
`alert_name`, `alert_active` (1/0, an enum int), `alert_repeatable` (1/0), `alert_triggered`
(a real bool), `account`, `order_time`. There is no `conditions` array on this endpoint. This
entry listed camelCase keys and a `conditions` array until 2026-09-17.

**IBKR endpoint:** `GET /iserver/account/{accountId}/alerts`

---

### `create_price_alert`
Create a native IBKR server-side price alert.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `symbol` | string | ✅ | Ticker, e.g. `"AAPL"`, `"CL"`, or `"EUR.USD"` for CASH |
| `operator` | string | ✅ | `">="` (at or above) or `"<="` (at or below) |
| `price` | number | ✅ | Price threshold |
| `sec_type` | string | — | `"STK"`, `"IND"`, or `"BOND"` (default `"STK"`) — resolved via contract search; `"FUT"` — resolved to the front-month contract; `"CASH"` — FX pair, `symbol` must be `"BASE.QUOTE"` e.g. `"EUR.USD"`. **`OPT` is not supported** (options need a strike/expiry, not just a symbol). |
| `tif` | string | — | `"GTC"` (default) or `"GTD"` — IBKR documents no `"DAY"` (this row offered it until 2026-09-17) |
| `expire_time` | string | — | Required when `tif` is `"GTD"`: when the alert terminates if never triggered, `'YYYYMMDD-HH:mm:ss'` |
| `outside_rth` | boolean | — | `true` = also monitor extended hours (pre/after-market); default `false` |
| `name` | string | — | Human-readable label (auto-generated if omitted) |
| `repeat` | boolean | — | Repeat after firing (default `false`) |

**Output:** today, the explanation above — the gateway refuses the request before IBKR sees it.
When the block lifts: JSON confirmation with the new alert's `orderId`.

**Note:** the alert condition's exchange is always `"SMART"` — including for futures — because
`create_price_alert`'s conid-resolution path (shared with `get_market_snapshot`) does not
return a resolved listing exchange to build the condition from.

**IBKR endpoint:** `POST /iserver/account/{accountId}/alert`

---

### `modify_price_alert`
Modify an existing IBKR price alert. Fetches the current alert by ID and applies only the
fields you provide, leaving others unchanged. Use `get_alerts` first to find the alert ID.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `alert_id` | string | ✅ | Alert ID from `get_alerts` (`order_id` field) |
| `price` | number | — | New price threshold |
| `operator` | string | — | `">="` or `"<="` |
| `tif` | string | — | `"GTC"` or `"GTD"` — the same vocabulary as `create_price_alert` (this row offered `"DAY"` until 2026-09-17, TOOL-R3) |
| `expire_time` | string | — | Required when `tif` becomes `"GTD"` and the alert carries no expiry yet, `'YYYYMMDD-HH:mm:ss'` |
| `outside_rth` | boolean | — | `true` = extended hours, `false` = regular hours only |
| `name` | string | — | New alert name |

**Output:** today, the explanation above. When the block lifts: JSON confirmation.

**IBKR endpoint:** `POST /iserver/account/{accountId}/alert` (update via same create endpoint)

---

### `delete_alert`
Delete an IBKR alert permanently.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `alert_id` | string | ✅ | Alert ID from `get_alerts` (`order_id` field) |

**Output:** JSON confirmation.

**IBKR endpoint:** `DELETE /iserver/account/{accountId}/alert/{alertId}`

---

### `activate_alert`
Activate or deactivate an alert without deleting it.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `alert_id` | string | ✅ | Alert ID from `get_alerts` |
| `activate` | boolean | — | `true` to activate (default), `false` to deactivate |

**Output:** JSON confirmation.

**IBKR endpoint:** `POST /iserver/account/{accountId}/alert/activate`

---

## Watchlists

### `get_watchlists`
List all IBKR watchlists and their contents.

**Inputs:** none

**Output:** A summary line per watchlist, then the raw JSON array. Each entry has `id`, `name`,
`read_only` and `instruments` (the array of contracts).

IBKR splits watchlists into `user_lists` (yours) and `system_lists` (IB-created, e.g. "US
Indices and ETFs"); both are returned, and the IB-created ones are marked `read-only,
IB-created` in the summary and carry `read_only: true`. `/iserver/watchlists` returns metadata
only, so the handler makes one additional `/iserver/watchlist?id=…` call per watchlist to fill
in the contents — a watchlist whose contents fail to load is still listed, annotated
`could not be read`, rather than silently dropped.

**IBKR endpoint:** `GET /iserver/watchlists`

---

## Notifications

### `get_notifications`
IBKR FYI notifications — account alerts, order fills, margin calls, news.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `max_results` | integer | — | Maximum to return (default 10, max 10 per request) |

**Output:** text — a header `FYI Notifications (<n> unread)` (or `unread count unavailable`
when `/fyi/unreadnumber` fails, which it did with HTTP 423 on a healthy gateway on 2026-09-16)
followed by one line per notification, `- [read|UNREAD] <title>`. IBKR names the fields with
letter codes — `MS` title, `MD` body, `D` date, `ID`, `R` read flag — and sends no `id`, `date`,
`headline`, `body` or `isRead`, which is what this entry listed until 2026-09-17 (the same guess
that rendered every notification as `- [UNREAD] ?` until TOOL-10).

**Note:** IBKR enforces a hard cap of 10 notifications per request.
Source: https://www.interactivebrokers.com/docs/web-api/v1/introduction

**IBKR endpoint:** `GET /fyi/notifications`

---

## Scanner

### `run_scanner`
Run an IBKR market scanner.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `scan_code` | string | ✅ | Scanner type (see below) |
| `instrument` | string | — | `"STK"` (default) |
| `location_code` | string | — | `"STK.US.MAJOR"` (default) |
| `max_results` | integer | — | Default 25 |

**Common `scan_code` values:**

| Code | Description |
|------|-------------|
| `TOP_PERC_GAIN` | Top % gainers today |
| `TOP_PERC_LOSE` | Top % losers today |
| `MOST_ACTIVE` | Most active by volume |
| `HIGH_VS_13W_HL` | Near 13-week highs |
| `LOW_VS_13W_HL` | Near 13-week lows |
| `NEAR_52W_HL` | Near 52-week high |

**Output:** JSON array of matching contracts with `conid`, `symbol`, `company`, and scan-specific fields.

**Rate limit:** 1 req/sec (official).

**IBKR endpoint:** `POST /iserver/scanner/run`

---

## Web tools (optional)

**Four tools, one job each, no fallback between them** (restructured 2026-07-30). Only
`firecrawl_search` needs `FIRECRAWL_API_KEY`; the other three are a local browser and public
sitemaps, and cost nothing. The three browser tools need the `[scraper]` extra.

| Tool | Engine | Job |
|---|---|---|
| `firecrawl_search` | Firecrawl | Find pages **anywhere** — the only whole-web search |
| `search_site` | Crawl4AI | Find pages **on one site**, BM25-ranked |
| `crawl_site` | Crawl4AI | **Archive a site** to Drive `web_docs/{url-slug}/` |
| `fetch_page` | Crawl4AI | **Read one page** as markdown |

The first two *find* and return URLs; the last two *read*. Neither finder returns page text —
follow one with `fetch_page`. Rationale and the measurements behind it:
`docs/web-scraper-reference.md` §1.1.

### `firecrawl_search`
Search **the whole web** — a query with no site in mind. The one job only Firecrawl can do:
Crawl4AI's seeder is domain-scoped by construction, so it can search *a* site but never *the
web*. Optionally saves a snapshot to Drive.

Returns URLs, titles and a ~400-character snippet — **not** full page text. Until 2026-07-30 it
re-fetched every result through up to five concurrent local browsers; `fetch_page` is that route
now, and measures better.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `query` | string | ✅ | Search query |
| `limit` | integer | — | Max results (1–10, default 5) |
| `save_to_drive` | boolean | — | Save markdown snapshot to Drive `web_docs/searches/` (default `false`) |
| `wait_for_ms` | integer | — | Advanced. Milliseconds to wait for JavaScript rendering before extraction. Omitted from the request entirely when unset |
| `proxy` | string | — | Advanced. `basic` (1 credit), `enhanced` (up to 5), or `auto` (basic, retried through enhanced on failure). Omitted when unset |

**Output:** Ranked results with URL, title and a short snippet, ending with a pointer to `fetch_page`.

---

### `search_site`

Find the pages on **one** site that match a query, BM25-ranked against each page's extracted
`<head>`. Free — public sitemaps plus the Common Crawl index, no key, no credits. Returns URLs
and titles, not page text.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `domain` | string | ✅ | Bare hostname, e.g. `docs.crawl4ai.com` — no scheme, no path |
| `query` | string | ✅ | What to look for on that site |
| `limit` | integer | — | Max matches (1–50, default 10). Bounds the *answer*, not the candidate pool |
| `source` | string | — | `sitemap` / `cc` / `sitemap+cc` (default) |

**A nonsense query returns nothing, and that is the point.** BM25 does not score a non-match
0.0 — it gives *every* page an identical neutral 0.5. The first live run answered "zzzq
nonexistent topic xyzzy" with ten confidently-ranked pages (Privacy Policy, Contributing Guide,
home page). "Nothing matched" is a completely flat distribution, not a low score, and that is
what the tool now detects. Measured: real queries peak at 1.000 with 4–5 distinct scores;
nonsense queries produce 87 URLs at exactly 0.500 with one.

**Output:** A ranked list with scores and titles, or an explicit "no pages matched" that tells
the model not to retry the same query or treat any page on the site as the source.

---

### `crawl_site`

Archive a site to Drive with the local browser: breadth-first from a root URL, same-host only,
into `web_docs/{url-slug}/`. Free. Replaced `firecrawl_crawl` on 2026-07-30 — same
`WebDocsStore`, same Drive layout, same 48h manifest cache, because that store never knew which
engine produced its pages. It also archives sites behind a login, which the paid rung could not
do at all.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `url` | string | ✅ | Root URL (public http/https). SSRF-validated before the browser starts |
| `max_pages` | integer | — | 1–100, default 25. ~1.2 s per page |
| `max_depth` | integer | — | 0–5, default 2. Link-hops from the root; 0 fetches only the root |
| `force_refresh` | boolean | — | Skip the 48h Drive cache (default `false`) |

**A page count is not evidence of content.** Crawling `docs.crawl4ai.com/core/` returned one
44-byte page — nginx's `403 Forbidden`, because that path is a directory prefix — and an earlier
build reported "Crawl complete: saved 1 page(s)" while filing the error into the archive.
Nothing is saved when every page grades `fallback`, and the reply quotes the offending text. Use
a real page URL, not a path prefix.

Every hop stays on the root's host (`include_external=False`) — a safety property, not just
scoping: it stops a hostile page walking the crawler onto another host. The Playwright
per-request SSRF guard is installed as well, and matters most here, because a deep crawl follows
links nobody could pre-validate.

**Output:** Pages saved, byte count, whether a login profile was used, and the Drive manifest
timestamp — or a cache-hit notice that fetched nothing.

---

### `fetch_page`

Fetch **one** page with a real local browser and return it as markdown. No
Firecrawl attempt, no Drive write, no credits.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `url` | string | ✅ | Page URL to fetch (public http/https only) |

**Output:** the page markdown, prefixed with its byte count and a line stating
whether a saved login profile was used for that domain — or, when nothing came
back, an explicit "returned no content" naming the likely cause.

**Thin content is flagged, not just measured.** A byte count is not a warning: a
reply reading `# Fetched: <url>` / `(1 B)` followed by one byte still looks like a
successful fetch of a short page. When the result fails `assess_quality` — the
same word-count and paywall-marker signal crawl_site and firecrawl_search branch on, not a
second threshold invented for this tool — the reply carries an explicit "this
content looks incomplete … do not treat it as the full page". Measured live
2026-07-28: `wsj.com` returns exactly **1 B** and is flagged; `ft.com`'s free
homepage (57,737 B) and a real docs page (11,807 B) are not.

**Some publishers block the browser outright, and no login fixes it.** Re-measured
2026-07-30 with a real WSJ profile in place (331 cookies, `DJSESSION` among them):
`wsj.com` still returns 1 B at **HTTP 401, "Blocked by anti-bot protection:
DataDome captcha"** — the same headless or visible, with the profile or without.
The block precedes authentication. `ft.com` by contrast answers 59,455 B at HTTP
200 with no profile at all. Read a 1 B / 401 result as "this host refuses
automation", not as "the login expired". Detail: `docs/web-scraper-reference.md` §6.

**When to reach for it.** `firecrawl_search` answers "find pages about X
anywhere", `search_site` answers "which page on this site", and `crawl_site`
answers "archive this site". `fetch_page` answers "read me this page" — it is
where the other three hand off, and the **only** route that works for a
paywalled article, since Firecrawl cannot log in. Measured 2026-07-30, it also
beats Firecrawl's extraction on ordinary documentation: 17,364 B in 1.2 s
against 14,341 B in 16.8 s on the same URL. There is no reason to prefer a paid
extraction service for a URL you already hold.

**Paywalled sites** need a one-time interactive login per domain:

```bash
python -m ibkr_core_mcp.local_browser create-profile https://www.wsj.com
```

You log in by hand in a visible browser; only the resulting session is stored,
in a local directory. No password is ever seen by this package and nothing
leaves the machine. Profile lookup broadens from the exact hostname toward the
registrable domain, so one profile for `www.ft.com` also serves `markets.ft.com`.
Full detail: `docs/web-scraper-reference.md` §6.

**Requires the `[scraper]` extra** (`pip install "ibkr_core_mcp[scraper]"` then
`crawl4ai-setup`). Without it the tool returns an install instruction rather
than raising — as it does for a crashed browser or a blocked URL. The URL is
SSRF-validated *before* the browser is constructed, since a late check would
already have made the request.


---

## Capability declarations (2026-09-13)

Every definition in `TOOL_DEFINITIONS` carries a `capabilities` frozenset — `READ_ONLY`,
`COMPUTE`, `NETWORK`, `WEB_FETCH`, `LOCAL_IO`, `GOOGLE_DRIVE`, `DATABASE`, `ACCOUNT_STATE`,
`ORDER_PREVIEW`, `SANDBOX_EXECUTION` — stripped by `ClaudeToolkit.tools` before the schema
reaches the model and returned by `claude_tools.tool_capabilities()`. `ORDER_EXECUTION` is not in
the vocabulary at all, so no tool can declare it; the MCP server derives `ToolAnnotations` from
the set; and `tests/security/test_tool_capabilities.py` fails if a handler's source touches a
sink its declaration omits or if `execute()` dispatches a name with no definition. The per-capability list of mutating tools is in
`SECURITY.md` § Capability declarations.
