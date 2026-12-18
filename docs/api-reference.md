# IBKRClient — API Reference

Full reference for the public `IBKRClient` methods. Most return raw dicts/lists from the IBKR
Client Portal API; **29 return a Pydantic model** from `models.py`, and each of those is
marked in its signature below. A model derives from `IBKRResponse`, which keeps IBKR's payload
as sent and serves it through the mapping protocol — so `row["accountId"]` and `dict(row)` work
exactly as before, and a record that fails validation is passed through as the dict it arrived
as rather than dropped. A model is a `collections.abc.Mapping` to `isinstance` and is never a
`dict` (API-R6); serialise one with `json.dumps(row, default=json_default)`. This paragraph said "all 74 methods return raw dicts/lists" until
2026-09-17 (API-11, API-R3). HTTP errors raise exceptions from
`ibkr_core_mcp.exceptions`. Every endpoint below is sourced from the official Client Portal Web
API reference at https://www.interactivebrokers.com/docs/web-api/v1/introduction (anchored
per-endpoint below) unless explicitly marked unverified.

The client is initialized with a `Config` and an optional `AuthStrategy`:

```python
from ibkr_core_mcp import IBKRClient, Config
from ibkr_core_mcp.auth import BrowserCookieAuth  # default

config = Config.from_env()
client = IBKRClient(config)  # BrowserCookieAuth by default
```

**Security note:** `IBKRClient` only connects to localhost (`localhost`, `127.0.0.1`, `::1`).
Any other `IBKR_GATEWAY_URL` raises `ConfigError` at construction time.

**Account/order ID initialization:** Every order read/write method (`get_live_orders`,
`get_orders_raw`, `get_order_status`, `place_order`, `modify_order`, `cancel_order`,
`reply_order`, `place_bracket_and_confirm`, `attach_order_and_confirm`, `get_order_preview`, `get_bracket_preview`) calls `get_brokerage_accounts()` once per client instance
before its own request — the official docs require `GET /iserver/accounts` to run before
order operations. The call is cached on `_accounts_initialized`; callers never need to invoke
`get_brokerage_accounts()` directly under normal use.

---

## Session

### `ping() -> bool`
Quick connectivity check. Returns `True` if the gateway is reachable and authenticated.
Uses a 5-second timeout; never raises — returns `False` on any error. This is the method
`ConnectivityChecker` polls every 60s in production. Retries once after `tickle()` to work
around an IBKR gateway quirk where the first `/iserver/auth/status` call of a new session
returns `authenticated=false` even when fully logged in.
**Endpoint:** `GET /iserver/auth/status` — official docs list this endpoint as `POST`
(see Note below); GET is production-verified, not changed without a live test.
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/session/authentication-status

### `get_auth_status() -> AuthStatus | dict`
Full authentication status including `authenticated`, `competing`, `connected` fields.
No callers elsewhere in the codebase as of 2026-06-30.
**Endpoint:** `GET /iserver/auth/status` — same documented-vs-implemented HTTP method
discrepancy as `ping()` (docs say `POST` with an empty JSON body); see `ping()`'s entry above.
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/session/authentication-status

### `tickle() -> bool`
Keep the session alive. Call every few minutes during idle periods. `ConnectivityChecker`
calls this every 60s as a side effect of its `/tickle` poll, preventing IBKR auto-logout.
Returns `True` on HTTP 200. Never raises.
**Endpoint:** `POST /tickle`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/session/ping-the-server

### `reauthenticate() -> dict`
Request a new authentication session. Use only when `get_auth_status()` shows
`authenticated=false` and the user has not recently logged in.
**Officially deprecated** — docs direct all reauthentication to `POST /iserver/auth/ssodh/init`
instead, described as "essential for using all endpoints besides `/portfolio`." That endpoint is
not implemented here — it's invoked by the browser-based Gateway login flow
(`https://localhost:5055`) itself, not application code; `GatewayManager` relies on that browser
flow rather than calling it directly.
**Never call proactively** — it terminates any active authenticated session, including fresh
logins.
**Endpoint:** `POST /iserver/reauthenticate` (Deprecated)
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/session/re-authenticate-the-brokerage-session-deprecated

### `validate_sso() -> dict`
Validate the SSO token. Used after initial login to confirm the session is active. No callers
elsewhere in the codebase as of 2026-06-30.
**Endpoint:** `GET /sso/validate`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/session/validate-sso

---

## Market Data

### `get_market_history(conid, period, bar, outside_rth) -> MarketHistory | dict`
Single-page OHLCV bars. **Maximum 1000 data points per request; 10 requests/second and 50
per minute** on this endpoint (IBKR's pacing table, held as `rate_limiter.ENDPOINT_LIMITS` and
paced before the request goes out — exceeding it returns HTTP 429 and a fifteen-minute penalty
box on the IP). This entry read "max 5 concurrent requests" until 2026-09-17, the value IBKR
replaced at its 2026-08 documentation move (API-03). For requests that may exceed the point
limit, use `get_market_history_paginated()`.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `conid` | int | — | Contract ID. For a stock, resolve it through `get_stocks()` and its `isUS` flag — never the first match of `search_contract()` (see that method) |
| `period` | str | `"1y"` | `{1-30}min`, `{1-8}h`, `{1-1000}d`, `{1-792}w`, `{1-182}m`, `{1-15}y`. A period outside this grammar (`"ytd"`) raises `ValueError` before any request — IBKR would answer it with a window of its own |
| `bar` | str | `"1d"` | `1min`, `2min`, `3min`, `5min`, `10min`, `15min`, `30min`, `1h`, `2h`, `3h`, `4h`, `8h`, `1d`, `1w`, `1m` |
| `outside_rth` | bool | `False` | Include pre/post-market bars |

**Case sensitivity (verified live 2026-07-06):** IBKR period/bar units are lowercase.
Uppercase inputs are **not rejected** — the API silently substitutes a ~84-bar default
(`period="6M"` returned 4 months of dailies; `"6m"` returned the true 6 months). This method
lowercases both inputs before the request to avoid the trap.

**Step size** — valid `bar` range and default per `period` (from official docs):

| `period` | valid `bar` range | default `bar` |
|---|---|---|
| `1min` | `1min` | `1min` |
| `1h` | `1min`–`8h` | `1min` |
| `1d` | `1min`–`8h` | `1min` |
| `1w` | `10min`–`1w` | `15min` |
| `1m` | `1h`–`1m` | `30min` |
| `3m` | `2h`–`1m` | `1d` |
| `6m` | `4h`–`1m` | `1d` |
| `1y` | `8h`–`1m` | `1d` |
| `2y` | `1d`–`1m` | `1d` |
| `3y` | `1d`–`1m` | `1w` |
| `15y` | `1w`–`1m` | `1w` |

**Returns:** a `MarketHistory` over `{"startTime": "...", "data": [{"o":..., "h":..., "l":..., "c":..., "v":..., "t":...}, ...]}` — `t` is UNIX milliseconds UTC. The envelope's `high` and `low` are **not prices**: IBKR documents them as `%h/%v/%t` strings (price scaled by `priceFactor` / volume÷100 / minutes from chart start), e.g. `"17510/472117.45/0"`. Bar prices are in `data`.

**Endpoint:** `GET /iserver/marketdata/history`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/historical-market-data

---

### `get_market_history_paginated(conid, period, bar, outside_rth) -> MarketHistory | dict`
**This is the endpoint `ClaudeToolkit.fetch_market_data` uses.**

Same parameters and return shape as `get_market_history()`, but automatically paginates
requests that would exceed the 1000-point limit. Walks backwards from today in calendar-day
chunks sized to stay under 80% of the limit (`_CHUNK_SAFETY = 0.80`), using the `startTime`
parameter, then merges, sorts by timestamp, and deduplicates.

**Chunk sizes by bar** (targeting 80% of the 1000-point limit):

| Bar size | Chunk size | Bars per chunk (approx) |
|----------|------------|-------------------------|
| `1d` | 1000 calendar days | ~690 trading days |
| `1w` | 1000 calendar days | ~142 trading weeks |
| `1h` | 246 calendar days | ~160 trading days × 6.5h |
| `1m` | 1000 calendar days | ~33 months |

**Endpoint:** `GET /iserver/marketdata/history` (chunked via `startTime`)
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/historical-market-data

---

### `get_market_snapshot(conids, fields) -> list[dict]`
Live quotes for one or more contracts. Returns `[]` if the response is not a list.
**Limits:** max 100 conids and max 50 fields per request (officially documented).

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `conids` | list[int] | — | Contract IDs |
| `fields` | list[str] | `["31","55","70","71","82","83","84","86","87","6509"]` | Field codes to request |

**Default field codes:**

| Code | Meaning |
|---|---|
| `31` | Last Price — may be prefixed `C` (prev close) or `H` (halted) |
| `55` | Symbol |
| `70` | High — current day |
| `71` | Low — current day |
| `82` | Change — price change vs. prior close |
| `83` | Change % |
| `84` | Bid Price — highest bid |
| `86` | Ask Price — lowest ask |
| `87` | Volume — day volume (`K`/`M` suffix for thousands/millions) |
| `6509` | Availability — first char: `R`=RealTime, `D`=Delayed, `N`=NotSubscribed, `Z`=Frozen, `Y`=FrozenDelayed, `O`=API agreement incomplete |

**Subscription note:** field `6509` starting with `N` means no market data subscription for
that exchange. NYSE, NASDAQ, and NYSE Arca (ETFs) each require separate IBKR subscriptions —
without one, price fields are absent and `6509` returns `N`. Check Account Management →
Settings → Market Data Subscriptions.

**Warm-up note:** the first snapshot call for a new conid initializes the subscription but
returns no price fields — empty results on first call are normal, retry after ≈1s.

Note: `/iserver/accounts` is officially documented as required only before order writes/reads
(see `get_brokerage_accounts()`), not before market data snapshots — this method does not call it.

**Endpoint:** `GET /iserver/marketdata/snapshot`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/live-market-data-snapshot
Changelog: https://www.interactivebrokers.com/docs/web-api/changelog

---

### `unsubscribe_market_data(conid) -> dict`
Cancel streaming market data for a single contract.
**Endpoint:** `POST /iserver/marketdata/unsubscribe`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/unsubscribe-single

### `unsubscribe_all_market_data() -> dict`
Cancel all active streaming market data subscriptions. No parameters.
**Endpoint:** `GET /iserver/marketdata/unsubscribeall`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/unsubscribe-all

---

## Contract / Security Definition

### `search_contract(symbol, sec_type) -> list[Contract | dict]`
Every contract IBKR matches to a symbol. Returns `[]` if no match.

**The list is not ranked and its first element is not "the" contract.** The endpoint carries no
`isUS` flag, and IBKR documents no order for its results: measured live 2026-07-28, the first
match for `IGV` was the Mexican listing, in MXN (`docs/symbology-reference.md` § 2). To resolve
a stock, use `get_stocks()` — `/trsrv/stocks` carries `isUS` per contract — and stop when the
US listing is not unique, as `docs/api-usage-examples.md` § Market Data does.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `symbol` | str | — | Ticker, e.g. `"AAPL"` |
| `sec_type` | str | `"STK"` | Officially documented valid values: `"STK"`, `"IND"`, `"BOND"` only |

**Returns:** `[{"conid": ..., "symbol": ..., "companyName": ..., "exchange": ..., "currency": ...}, ...]`

**Not supported here** — use the documented endpoint for these asset classes instead:
- `FUT` → `get_futures()` (`GET /trsrv/futures`)
- `CASH` (FX) → `get_currency_pairs()` (`GET /iserver/currency/pairs`)
- `OPT` → `get_option_chain()` (wraps `search_contract()` for the underlying + `get_option_strikes()`), or manually via `search_contract()` then `get_secdef_info()` (`GET /iserver/secdef/info`) for a specific option conid

**Endpoint:** `GET /iserver/secdef/search`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-contract-by-symbol

**Futures, measured 2026-09-10 against the live gateway (the docs disagree with themselves):**
the API Reference documents `secType` as a closed `STK | IND | BOND` enum, IBKR's own guide
"Finding Derivative Products" calls it with `secType=FUT`, and the gateway accepts it:
`symbol=ES&secType=FUT` returns the underlying (conid `11004968`, `companyName "E-mini S&P 500"`,
`companyHeader "E-mini S&P 500 - CME"`) whose FUT `sections` entry carries `exchange "CME"` and
`months "SEP26;DEC26;MAR27;…"` (`MMMYY`, the token `/iserver/secdef/info` takes) — followed by
every equity named `ES` (Eversource on NYSE and MEXI, …), so the type does **not** filter the
list. **An exchange local symbol is not a search input**: `symbol=ESU6` and `symbol=ES SEP26`
both return `{"error": "No symbol found"}`. The month-qualified path is search → `secdef/info`
(below), never search alone. Sources (scraped 2026-09-10, archive `claudia_ui/.firecrawl/ibkr/`):
https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-contracts/get-contract-symbols,
https://www.interactivebrokers.com/docs/web-api/trading/instrument-discovery/finding-derivative-products,
https://www.interactivebrokers.com/campus/trading-lessons/contract-search/

---

### `get_contract_info(conid) -> ContractDetails | dict`
Full contract metadata: exchange, currency, primary exchange, trading class, multiplier, etc.
**Endpoint:** `GET /iserver/contract/{conid}/info`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/contract-information-by-contract-id

### `get_contract_info_and_rules(conid) -> ContractDetails | dict`
Contract info plus trading rules (min tick, order types, etc.).
**Endpoint:** `GET /iserver/contract/{conid}/info-and-rules`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/find-all-info-and-rules-for-a-given-contract

### `get_contract_algos(conid) -> list[Algo | dict]`
Available algorithmic order types for a contract. Returns `[]` if none.
**Endpoint:** `GET /iserver/contract/{conid}/algos`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-algo-params-by-contract-id

### `get_secdef_info(conid) -> SecDefInfo | dict`
Security definition info (type, symbol, currency, exchange, listing exchange).
**Endpoint:** `GET /iserver/secdef/info`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-sec-def-information-by-conid

**Resolving one futures month, measured 2026-09-10** (the request is documented by IBKR's API
group and the CP API lesson; the FUT response is shown nowhere, so it was measured):
`conid=<underlying>&sectype=FUT&month=SEP26&exchange=CME` → **exactly one record** —
`conid 649180671`, `symbol "ES"`, `secType "FUT"`, `listingExchange "CME"`, `maturityDate "20260918"`,
`multiplier "50"`, `tradingClass "ES"`, `desc1 "Sep18'26(50)"`, `currency "USD"`; `desc2`, `ticker`
and `companyName` come back `null` on a future. `month` takes `MMMYY` (`SEP26`) **or** `YYYYMM`
(`202609`); it is case-sensitive (`sep26` → HTTP 500 `No Contracts retrieved`); `sectype` and
`secType` are both accepted; **`exchange` is required** (omitting it → the same HTTP 500). This
method wraps only the `conid` form; a month-qualified wrapper is the futures-identity design of
2026-09-10 (claudia_ui Known Gaps #37). Sources:
https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-contracts/get-contract-info,
https://www.interactivebrokers.com/campus/ibkr-quant-news/how-to-query-contract-details-for-derivatives-in-the-web-api/,
https://www.interactivebrokers.com/campus/trading-lessons/contract-search/

### `get_secdef(conids) -> list[Contract | dict]`
Batch security definitions for up to 200 conids. The response is an **object** wrapping the
array — `{"secdef": [...]}` — and this method unwraps it; reading the body as a bare list
returned `[]` on every call until 2026-07-28 (same defect shape as `get_currency_pairs`).
Each record carries `currency`, `listingExchange`, `countryCode`, `isUS`, `name`,
`assetClass` — the batch source for facts `/iserver/secdef/info` returns one conid at a time.
For a future (measured 2026-09-10 on ES conid 649180671) it also carries `fullName "ES Sep18'26"`,
`name "E-mini S&P 500"`, `expiry "20260918"`, `lastTradingDay "20260918"`, `multiplier 50.0` and
`ticker "ES"` — the batch source for a positions table's long name and month. The exchange local
symbol (`ESU6`) lives only on `GET /iserver/contract/{conid}/info` as `local_symbol`, beside
`text "ES SEP26 (50)"`, `contract_month "202609"` and `company_name`.
**Endpoint:** `GET /trsrv/secdef?conids=<comma-separated>`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-the-security-definition-by-contract-id

---

### `get_option_strikes(conid, sec_type, month, exchange) -> dict[str, list[float]]`
Available strikes for one expiry month, split into call/put arrays.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `conid` | int | — | Underlying's conid |
| `sec_type` | str | — | `"OPT"` |
| `month` | str | — | `{3-char month}{2-char year}`, e.g. `"JAN26"` (**not** `"JAN2026"`) |
| `exchange` | str | `"SMART"` | |

**Returns:** `{"call": [...], "put": [...]}` — the documented response shape (there is no
`"strike"` key).

**Gotcha (officially documented):** this endpoint **always returns empty arrays** unless
`GET /iserver/secdef/search` was called for the same underlying beforehand, in the same
session, **without** the `name` query field — including `name=true` on that prior search call
also suppresses strikes data. `get_option_chain()` below handles this automatically; if you
call `get_option_strikes()` directly, call `search_contract()` for the underlying first.

**Endpoint:** `GET /iserver/secdef/strikes`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-strikes-by-underlying-contract-id

---

### `get_option_chain(symbol, month, exchange) -> OptionChain | dict`
Option chain for an underlying, via the documented two-step discovery flow.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `symbol` | str | — | Underlying ticker |
| `month` | str \| None | `None` | `{3-char month}{2-char year}`, e.g. `"JAN26"`; defaults to the nearest available expiry |
| `exchange` | str | `"SMART"` | |

1. `GET /iserver/secdef/search?symbol=<symbol>` — required first call; primes the session
   (see `get_option_strikes()`'s gotcha above) and is the source of the `OPT` section's
   available expiry months (a `;`-delimited string, e.g. `"JAN26;FEB26;..."`).
2. `GET /iserver/secdef/strikes` for the resolved month.

**Returns:** `{"symbol": ..., "conid": ..., "months": [all expiries], "month": <resolved>,
"call": [strikes], "put": [strikes]}`. Raises `IBKRAPIError` if the underlying has no `OPT`
section in its `secdef/search` response, or that section lists no expiry months.

Reimplemented 2026-07-07 (audit register item 6) — replaces a previous call to
`/trsrv/secdef/chains`, an endpoint absent from the documented CP API that 404'd on every call.
This method **no longer 404s**; it composes the two documented endpoints above internally, and
no longer takes a `currency` parameter.

**Endpoints:** `GET /iserver/secdef/search` + `GET /iserver/secdef/strikes`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-contract-by-symbol

---

### `get_bond_filters(symbol, issue_id) -> dict`
Available filter criteria for bond search. `issue_id` comes from a prior
`/iserver/secdef/search` call and can in turn be passed to `/iserver/secdef/info?issuerId=...`.
**Endpoint:** `GET /iserver/secdef/bond-filters`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-bond-filter-information

---

### `get_futures(symbols) -> list[FutureContract | dict]`
Futures contracts for root symbols.

**Note:** IBKR returns `{"CL": [...], "ES": [...]}` — this method flattens to a list through
`_flatten_buckets`, the one helper the four keyed-list methods share since 2026-09-17
(API-R10). A 2xx `{"error": …}` object raises `IBKRAPIError` with IBKR's message — three of
the four used to iterate the message's characters into one-letter rows — and any other
non-list shape is `[]`.

**Endpoint:** `GET /trsrv/futures`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/security-future-by-symbol

### `front_month(rows, *, today=None) -> FrontMonth` — module-level, no network
The front month among one root's `get_futures` rows: the earliest dated row that can still be
traded, or no row and the reason. It reads today's date in UTC unless `today` is given, and
nothing else. Importable from `ibkr_core_mcp` (since 2026-12-06); it lives in
`claude_tools.py`, beside the tools that apply it.

`FrontMonth` carries `row` (the row passed in, or `None`), `reason` (`None`,
`"nothing_listed"`, `"all_expired"` or `"no_dated_row"`) and `last_trade_date` (`YYYYMMDD`:
the earlier of the row's `ltd` and `expirationDate`; the latest such day with `"all_expired"`;
otherwise 0). How a host uses it: `docs/consumers.md`, "the front-month rule has a public
name".

---

### `get_stocks(symbols) -> list[StockSearchResult | dict]`
Stock contracts for symbols. Same flattening as `get_futures()`, through the same helper.
Each record is one issuer — `{name, assetClass, contracts: [{conid, exchange, isUS}]}` —
and `isUS` is the **only** US-listing signal any contract endpoint returns. This is the
endpoint IBKR designates for resolving stock symbols into conids, and conid is assigned
per *(product, currency)*, so a ticker alone does not identify a contract.
See `docs/symbology-reference.md` for the resolution rule and the IGV defect it fixed.
**Endpoint:** `GET /trsrv/stocks`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/security-stocks-by-symbol

---

### `get_trading_schedule(asset_class, symbol="", exchange="", exchange_filter="", conid="") -> list[TradingSchedule | dict]`
Trading hours, sessions and timezone for a contract. Returns a list of schedule objects
(verified live 2026-06-30 — `list`, not `dict`; re-verified 2026-09-16).

**Pass exactly one of `symbol` or `conid`.** The gateway refuses both together and refuses
neither: `{"error":"Bad Request: assetClass and exactly one of symbol/conid are required"}`.
The method raises `ConfigError` locally for either case rather than spending the request.
Prefer `symbol` — it is the documented parameter; `conid` is accepted but undocumented.

**`exchange="SMART"` returns an empty list.** SMART is IBKR's order router, not a venue with
published hours. `ISLAND` returned 125 rows for AAPL (measured 2026-09-16). An empty result
here is almost always the exchange, not a missing contract.

**Returns** per row: `id`, `tradeVenueId`, `exchange`, `description`, `timezone`,
`schedules[]` → `clearingCycleEndTime`, `tradingScheduleDate`, `sessions[]`, `tradingTimes[]`.
There is no `regularTradingHours` or `liquidHours`.

**Endpoint:** `GET /trsrv/secdef/schedule`
Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-contracts/get-trading-schedule

> **IBKR publishes three disagreeing "trading schedule" pages.** The API Reference above is
> authoritative for this endpoint and matches the wire in all six keys. The older
> `v1/endpoints/contract/trading-schedule-by-symbol` page lists **both** `conid` and `symbol`
> as *Required* — a combination the gateway rejects — and omits `exchange`/`description` from
> its response object; this file cited it until 2026-09-16.
> `v1/endpoints/contract/trading-schedule-new` is a **different endpoint**
> (`GET /contract/trading-schedule`, keyed by `conid`, different response shape) that this
> package does not implement.

### `get_currency_pairs(currency) -> list[CurrencyPair | dict]`
Available FX pairs for a target currency.

**Note:** IBKR returns `{"USD": [{"symbol": "USD.SGD", "conid": ..., "ccyPair": "SGD"}, ...]}` —
this method flattens to a list. Same flattening as `get_futures()`/`get_stocks()`, through the
same helper, so an error object raises rather than parsing as rows.

Corrected 2026-06-30: previously called the undocumented `/iserver/secdef/currency`, which
always returned `[]` (the response is a dict, not a list, so the old `isinstance(list)` check
silently discarded every result). `/iserver/secdef/search` also does not document `CASH` as a
valid `secType` (only `STK`, `IND`, `BOND`) — this is the only documented FX resolution path.

**Endpoint:** `GET /iserver/currency/pairs`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/currency-pairs

### `get_contract_rules(conid, is_buy) -> ContractRules | dict`
Order rules for a contract (min tick, valid order types, size constraints) — **and the times in
force that contract accepts** (`tifTypes`, typed `tif_types`): the per-contract authority, which
can hold values IBKR's place-order enum lacks (`GTD`, `OVT`, `OND`). Entries arrive as IBKR
sends them, `"OND/o,a,LIMIT"`. See `docs/order-management-examples.md` § Time in force.
**The per-contract fractional rule** (since 2026-11-07, register F27): `fractional_order_types`
(`fraqTypes`, IBKR's lowercase order-type names permitted with a fractional quantity) and
`fractional_digits` (`fraqInt`, the decimals allowed) — `[]` / `0` when IBKR sends neither, so a
reply without them reads as "no fractions". Per contract, never per asset class: EUR.USD and EUR.CHF
permit two decimals, CHF.USD none (measured 2026-09-28). The rules do not reflect the account's own
fractional permission — only IBKR's whatif or order reply does.
**Endpoint:** `POST /iserver/contract/rules`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-contract-rules

---

## Portfolio

### `get_accounts() -> list[Account | dict]`
All accounts associated with the authenticated session. Returns `[]` if response is not a list.
**Returns:** `[{"accountId": "U1234567", ...}, ...]`
**Endpoint:** `GET /portfolio/accounts`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/portfolio-accounts

### `get_subaccounts() -> list[Account | dict]`
Sub-accounts (for IB Family accounts / advisors). Returns `[]` if response is not a list.
**Endpoint:** `GET /portfolio/subaccounts`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/portfolio-subaccounts

### `get_account_meta(account_id) -> Account | dict`
Account metadata (display name, status, type).
**Endpoint:** `GET /portfolio/{accountId}/meta`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/specific-accounts-portfolio-information

### `get_account_summary(account_id) -> AccountSummary | dict`
Net liquidation, cash, P&L. The response uses nested `{"amount": value}` objects.
**Endpoint:** `GET /portfolio/{accountId}/summary`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/portfolio-summary

### `get_account_ledger(account_id) -> dict`
Cash balances by currency with detailed ledger fields.
**Endpoint:** `GET /portfolio/{accountId}/ledger`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/portfolio-ledger

### `get_account_allocation(account_id) -> dict`
Portfolio breakdown by asset class, sector, industry.
**Endpoint:** `GET /portfolio/{accountId}/allocation`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/portfolio-allocation-single

---

### `get_positions(account_id, page) -> list[Position | dict]`
Open positions, one page at a time (page 0 = first 100). Returns `[]` if response is
not a list. **Prefer `get_all_positions` below** unless you specifically want one page.

The page size is **100**, not 30 — IBKR's cited page says so twice ("each page will
return up to 100 positions"; "One page contains a maximum of 100 positions"). Nothing in
this package ever chunked by 30, so the figure was a documentation claim only. Corrected
in `client.py` on 2026-09-16 and here on 2026-09-17, the second copy having been missed
(API-05).

**Returns:** `[{"conid": ..., "contractDesc": ..., "position": ..., "mktPrice": ...,
"mktValue": ..., "unrealizedPnl": ..., "realizedPnl": ...}, ...]`

**Endpoint:** `GET /portfolio/{accountId}/positions/{page}`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/positions

---

### `get_all_positions(account_id, max_pages=50) -> list[Position | dict]`
Every open position, paging until a page comes back empty. **Prefer this over
`get_positions`** — both in-package callers used to read page 0 and stop (API-17).

It does not need to know the page size, which is why it is safe without a large
account to test against: measured live 2026-09-16, a page past the end returns `[]`
rather than an error (page 0 → 2 rows; pages 1, 2, 5 → `[]`). A page shorter than the
one before it is treated as the last, so no confirming request is spent.

`max_pages` is a runaway guard and hitting it **raises** `IBKRAPIError`. Returning a
quietly truncated list would repeat API-02 — an incomplete answer that looks complete
— and this endpoint has no response envelope to carry a warning in.

**Endpoint:** `GET /portfolio/{accountId}/positions/{page}`

### `get_positions_by_conid(conid) -> list[dict]`
Position data for a specific contract across all accounts, flattened from the account-keyed
object the gateway sends (or the bare array its page documents) through the same helper as
`get_futures()`; an error object raises `IBKRAPIError`, any other non-list shape is `[]`.
**Endpoint:** `GET /portfolio/positions/{conid}`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/position-contract-info

### `get_position(account_id, conid) -> dict`
Position for a specific account + contract pair.
**Endpoint:** `GET /portfolio/{accountId}/position/{conid}`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/positions-by-conid

### `get_combo_positions(account_id) -> list[dict]`
Combo/spread positions. Returns `[]` if response is not a list.
**Endpoint:** `GET /portfolio/{accountId}/combo/positions`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/combination-positions

### `get_portfolio_allocation(account_ids) -> dict`
Aggregated allocation across multiple accounts.
**Endpoint:** `POST /portfolio/allocation`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/portfolio-allocation-all

### `invalidate_positions_cache(account_id) -> dict`
Force-refresh the IBKR position cache. Call before `get_positions()` if data looks stale.
**Endpoint:** `POST /portfolio/{accountId}/positions/invalidate`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/invalidate-backend-portfolio-cache

---

## Orders (Read-Only)

### `get_live_orders() -> list[Order | dict]`
Working orders — every order **except** those in `_TERMINAL_STATUSES`:
`{"Filled", "Cancelled", "ApiCancelled", "Expired"}`. In practice this surfaces orders in
`PreSubmitted`, `Submitted`, `ApiPending`, `PendingSubmit`, `PendingCancel`, or `Inactive`.

`Inactive` = order exists on IBKR but is stalled (e.g. failed risk check). These require
user action to resolve.
Not every `Inactive` row reads that way: for the two rows a refused bracket
leaves, IBKR answered "not found" to a status read and "doesn't exist" to a cancel (measured
2026-12-18; `docs/ibkr-api-behaviors-reference.md` § *A bracket's reply chain*).

**Warmup, once per session:** a fresh brokerage session's first read returns an empty array
until `?force=true` instantiates the order subscription. Since 2026-09-16 this method **reads
first and primes only when the read comes back empty** — it used to send the `force=true` pair
before every read, spending two slots of a 1-req/5-secs endpoint per question (measured: 5.17 s
→ 0.35 s on a warm session). This entry described the old per-call pair until 2026-09-17.

**Endpoint:** `GET /iserver/account/orders`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/live-orders
         https://www.interactivebrokers.com/campus/trading-lessons/request-modify-orders/

---

### `get_orders_raw() -> Any`
Raw, unfiltered `/iserver/account/orders` response, for diagnostics. Same read-first warmup as
`get_live_orders()`, but returns the response exactly as IBKR sent it — no status filtering, no
shape normalization. Used by `ClaudeToolkit`'s `diagnose_orders` to show what the server
actually returned when `get_live_orders()`'s filtered/normalized view isn't enough to debug a
missing or unexpected order.
**Endpoint:** `GET /iserver/account/orders`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/live-orders

---

### `get_order_status(order_id) -> dict`
Full order details for a specific order ID.
**Endpoint:** `GET /iserver/account/order/status/{orderId}`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/order-status

### `get_trades() -> list[Trade | dict]`
Trade executions for the current day plus up to 6 previous days (7-day window). **This is the
package's direct access point for TODAY's and recent fills** — the only REST source that can
contain same-day executions (Flex is T+1 and never contains today). Exposed to the LLM as
`get_trades(source='live')`.

**`?days=7` parameter (officially documented, re-verified 2026-07-02):** specifies the number
of days to receive executions for, up to a maximum of 7. Without it, IBKR returns only the
current day. This method always passes `days=7` for maximum lookback. The docs also advise
calling this endpoint once per session.

**Origin coverage (verified live 2026-07-06):** the official reference documents only "trades
for the currently selected account"; origin scope (API vs. mobile vs. TWS) is not stated.
Verified live: once the subscription is primed (see warmup below), mobile-placed fills DO
appear — origin coverage is complete.

**Two-call warmup (verified live 2026-07-06):** a fresh brokerage session returns an **empty**
list on the first call and the actual fills on a follow-up call — the same
subscription-instantiation behavior as `/iserver/account/orders`. This method retries once
after a 1s pause if the first response is empty; two empty responses mean genuinely no trades.

**When this is NOT the right tool:**
- Full history beyond 7 days → `FlexQueryClient.fetch_trades` (T+1, all origins) — see
  `docs/flex-query-reference.md`
- Real-time execution push → use the WebSocket `str` (trades) topic instead:
  `IBKRWebSocket.subscribe_executions(realtime_updates_only, days)` in `streaming.py`;
  `_parse_stream_execution` there turns a push into the ten-key live-fill record
  `SQLiteStore.upsert_flex_trades_from_live` takes

**Endpoint:** `GET /iserver/account/trades`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/trades

---

## Portfolio Analyst

### `get_pa_periods(account_ids) -> list[str]`
Available period strings for Portfolio Analyst queries. Verified live 2026-06-30: returns
`["1D", "7D", "MTD", "1M", "YTD", "1Y"]`.

**Response shape (live-verified) — the `"periods"` list is nested inside each account's
sub-dict, NOT at the top level:**

```python
{
  "pm": "TWR", "nd": 366, ...,
  "<accountId>": {
    "1D": {"nav": [...], "cps": [...], ...},
    ...
    "periods": ["1D", "7D", "MTD", "1M", "YTD", "1Y"],
    "baseCurrency": "USD", ...
  }
}
```

This method extracts `periods` from that nesting (falling back to top-level `periods` /
`Period` / `allPeriods` / `period` keys if present); returns `[]` if none of those shapes match.

**Endpoint:** `POST /pa/allperiods`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio-analyst/all-periods

### `get_pa_periods_raw(account_ids) -> Any`
Raw `/pa/allperiods` response, untouched — for diagnosing response shapes `get_pa_periods()`
doesn't recognize. `get_pa_periods()` returns `[]` when its documented-nesting extraction
finds nothing; this method exposes the raw payload so the caller can identify the actual
shape (used by `ClaudeToolkit`'s `get_pa_periods` fallback).
**Endpoint:** `POST /pa/allperiods`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio-analyst/all-periods

### `get_pa_performance(account_ids, period) -> dict`
NAV cumulative performance series for the given period.

**Valid periods (live-verified 2026-06-30 against `/pa/performance`):** `"1D"`, `"7D"`, `"MTD"`,
`"1M"`, `"YTD"`, `"1Y"` — all return HTTP 200. Strings like `"last7days"` / `"last30days"` /
`"ytd"` return **HTTP 400** — they are not valid for this endpoint even though they resemble
other IBKR APIs' period conventions. Use `get_pa_periods()` to retrieve the authoritative list
for the account rather than hardcoding these.
**Endpoint:** `POST /pa/performance`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio-analyst/account-performance

### `get_pa_transactions(account_ids, conids, currency, days) -> list[dict]`
Transaction history from Portfolio Analyst — dividends, buys, sells, transfers. Covers all
trade origins (CP API, mobile, TWS, web portal) — not session-scoped. Only **one conid per
call** is supported (IBKR limitation per official docs).

| Parameter | Type | Default |
|---|---|---|
| `account_ids` | list[str] | — |
| `conids` | list[int] | — |
| `currency` | str | `"USD"` |
| `days` | int \| None | `None` |

Bug fixed 2026-06-30: the previous signature took `period: str` and sent it as the request body
field `"period"` — both wrong. Required fields are `conids` (array of ints) and `currency`
(string); `days` is optional. Old calls returned HTTP 400 because `conids` and `currency` were
missing from the request body.

**Endpoint:** `POST /pa/transactions`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio-analyst/transaction-history

---

## Scanner

### `get_scanner_params() -> dict`
Available scanner types and filter parameters.
**Endpoint:** `GET /iserver/scanner/params`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/scanner/iserver-scanner-parameters

### `run_iserver_scanner(params) -> list[dict]`
Run a scanner with full parameter control. Returns `[]` if no contracts matched.
**Endpoint:** `POST /iserver/scanner/run`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/scanner/iserver-market-scanner

---

## FYI / Notifications

### `get_notifications(max_results) -> list[Notification | dict]`
Account notifications — order fills, margin calls, system messages. `max_results` is clamped
to `[1, 10]` — IBKR enforces a hard cap of 10 notifications per request.
**Endpoint:** `GET /fyi/notifications`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/fy-is-and-notifications/get-a-list-of-notifications

### `get_unread_count() -> int`
Number of unread FYI notifications.
**Endpoint:** `GET /fyi/unreadnumber`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/fy-is-and-notifications/unread-bulletins

### `get_delivery_options() -> dict`
Notification delivery channel configuration.
**Endpoint:** `GET /fyi/deliveryoptions`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/fy-is-and-notifications/get-delivery-options

### `get_mta_alert() -> MTAAlert | dict`
Mobile Trading Alerts — account-level watchdog alerts.
**Endpoint:** `GET /iserver/account/mta`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/alerts/get-mta-alert

### `mark_notification_read(notification_id) -> dict`
Mark **one** FYI notification as read — targeted, not global, and `R: 1` is the read flag
(both measured with the account holder's permission on 2026-09-16, API-20).
**Endpoint:** `PUT /fyi/notifications/{notificationId}` with an empty body — the verb and path
both IBKR documentation families publish. This entry said `POST …/{id}/read` until 2026-09-17,
the form corrected in `client.py` on 2026-09-16.
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/fy-is-and-notifications/mark-notification-read

### `update_delivery_option(device_id, option, enabled, device_name="", ui_name="") -> dict`
Enable/disable a notification delivery channel. `option` is `"device"` or `"email"` — the two
channels IBKR publishes, and they share neither verb nor parameter style (API-21, 2026-09-16):

| `option` | Request |
|---|---|
| `"device"` | `POST /fyi/deliveryoptions/device` with `{deviceId, devicename, uiName, enabled}` — `device_id` required; `device_name`/`ui_name` default to it |
| `"email"` | `PUT /fyi/deliveryoptions/email?enabled=true\|false` — no body, `device_id` ignored |

This entry gave one `POST /fyi/deliveryoptions/{option}` with a two-field body for both until
2026-09-17, which is what the method sent before the fix and could not have worked.
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/fy-is-and-notifications/enable-disable-device-option

---

## Alerts (IBKR Native)

### `get_alerts(account_id) -> list[Alert | dict]`
All price alerts configured on the account, as `Alert` rows. **The keys are snake_case** —
`order_id` is the alert ID (`Alert.order_id`, normalised to text), beside `alert_name`,
`alert_active` / `alert_repeatable` (IBKR enum ints, 0/1), `alert_triggered` (a real bool),
`account` and `order_time`; there is no `conditions` array on this endpoint (that is
`get_alert`). This entry said `orderId` until 2026-09-17. Returns `[]` if response is not a list.
**Endpoint:** `GET /iserver/account/{accountId}/alerts`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/alerts/get-a-list-of-available-alerts

### `get_alert(alert_id) -> dict`
Full details for a specific alert by ID. **Not** account-scoped in the URL — unlike
every other alert endpoint below, this one takes only the alert ID and a required
`type=Q` query parameter (same pattern as `get_order_status`); IBKR resolves the alert from the
session's logged-in account.
**Endpoint:** `GET /iserver/account/alert/{order_id}?type=Q`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/alerts/get-details-of-a-specific-alert

### `create_alert(account_id, alert) -> dict`
Create a price alert — or, with an existing alert's id in `orderId`, modify it ("omitted or 0
creates, an existing alert id modifies that alert"). The body below is what
`create_price_alert` sends, field for field, against IBKR's create-alert page:

```python
alert = {
    "orderId": 0,                 # 0 creates; an existing alert id MODIFIES that alert
    "alertName": "AAPL >= 200",
    "alertMessage": "",
    "alertRepeatable": 0,         # enum int 0/1, never a Python bool
    "expireTime": "",             # required when tif is "GTD": 'YYYYMMDD-HH:mm:ss'
    "tif": "GTC",                 # "GTC" or "GTD" — IBKR documents no "DAY"
    "outsideRth": 0,              # enum int 0/1
    "conditions": [{
        "type": 1,                # 1 = Price
        "conidex": "265598@SMART", # ONE field, "conid@exchange" — not conid + exchange
        "logicBind": "n",         # END: nothing follows a single condition
        "operator": ">=",         # the only two IBKR's engine accepts are >= and <=
        "triggerMethod": "0",     # "the string representation of zero"
        "value": "200.0",         # string, not number
    }],
}
```

**This block showed the pre-2026-09-16 body until 2026-09-17** — `conid` + `exchange` as two keys,
an invented `conditionType: "Price"`, an `isSizeCondition` IBKR documents nowhere, a Python bool
for `outsideRth`, and a note to "use the contract's actual exchange, not SMART for futures" that
contradicts what `create_price_alert` sends (always `@SMART`, because its resolver returns no
listing exchange). That is the body TOOL-02 replaced, surviving in the reference.

**Creating or modifying an alert is not possible through the Client Portal Gateway as published.**
The gateway answers an opaque HTTP 403 to any body carrying `>=` or `<=` before IBKR sees it,
and IBKR's engine refuses `>`, `<` and `==` (`can't recognize fix`) — measured 2026-09-16, every
workaround eliminated in `docs/ibkr-api-behaviors-reference.md` § Price alerts. A well-formed body
against a real alert still 403s, which is what rules the body shape out as the cause. Reading,
deleting and toggling existing alerts all work.

**Endpoint:** `POST /iserver/account/{accountId}/alert`
Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-alerts/create-alert.md

---

### `delete_alert(account_id, alert_id) -> dict`
Delete an alert permanently. If `alert_id` is `0`, deletes all alerts.
**Endpoint:** `DELETE /iserver/account/{accountId}/alert/{alertId}`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/alerts/delete-an-alert

### `activate_alert(account_id, alert_id, activate) -> dict`
Toggle alert on/off without deleting it. `activate=True` enables; `activate=False` disables.
**Endpoint:** `POST /iserver/account/{accountId}/alert/activate`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/alerts/activate-or-deactivate-an-alert

---

## Watchlists

### `get_watchlists() -> list[Watchlist | dict]`
All watchlists for the account. Returns `[]` if response is not a list.
**Endpoint:** `GET /iserver/watchlists` — query param `SC=USER_WATCHLIST`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/watchlists/get-all-watchlists

### `get_watchlist(watchlist_id) -> WatchlistDetail | dict`
Contents of a specific watchlist. `watchlist_id` is passed as query param `id`.
**Endpoint:** `GET /iserver/watchlist`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/watchlists/get-watchlist-information

### `create_watchlist(name, rows) -> dict`
Create a new watchlist. `rows` is a list of `{"C": conid}` objects.
**Endpoint:** `POST /iserver/watchlist`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/watchlists/create-a-watchlist

### `delete_watchlist(watchlist_id) -> dict`
Delete a watchlist. `watchlist_id` passed as query param `id`.
**Endpoint:** `DELETE /iserver/watchlist`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/watchlists/delete-a-watchlist

---

## Event Contracts

**Status: implemented against IBKR's documented endpoints, never executed against a live
gateway.** Event contracts (ForecastEx and CME event/forecast contracts, modelled on options)
are served under `/forecast/*`. Every path and query parameter below was read from the
endpoint's own API-reference page on 2026-09-17, retrieved with a deliberately fabricated
control URL in the same batch — it returned the 508-byte `# Page Not Found` body while the
five real pages returned 5.5–6.8 KB, so the retrieval could fail and did not.

**None of them has been run, and none is scheduled to be.** Event contracts need a
subscription the development account does not hold. The owner's position, 2026-09-17: a
subscription may be opened later for development purposes, it is **not a priority**, and until
then these endpoints are **expressly not validated**. That is a decision on record, not an
oversight — `test_the_event_contract_endpoints_stay_marked_unvalidated` holds it, and fails
the day a captured response appears, because that is the day they should be typed and moved
into the live suite. That is also why **none returns a model**: this package validates a model
against a captured response, never against a reading of the documentation — the rule that
exists because all six original models were wrong for the package's life behind tests built
to match them. These five return the decoded response and are annotated as such.
`tests/test_client_event_contracts.py` pins the request each one builds, which is knowable,
and asserts nothing about the response, which is not.

**What was here before.** `get_event_contracts()` and `get_event_contract()` called
`/events/contracts` and `/events/show` — paths that appear **zero times** in IBKR's complete
documentation index and never worked for any caller, entitled or not. They were removed
rather than repaired, as `get_regulatory_snapshot` was in `6a50f06`. The 404 they returned
was not the evidence for that: a 404 cannot distinguish an unknown path from an unentitled
product, and IBKR documents only 401/500/503 for these endpoints — **no 404 at all** (audit
finding API-R4).

### `get_forecast_categories() -> Any`
**Endpoint:** `GET /forecast/category/tree` — no parameters.
Category ids, parent ids and markets; the starting point for contract discovery.
Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-event-contracts/get-forecast-categories

### `get_forecast_contract(conid) -> Any`
**Endpoint:** `GET /forecast/contract/details` — `conid` required.
Instrument details including the Yes and No side identifiers, question, strike and expiration.
Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-event-contracts/get-forecast-contract

### `get_forecast_market(underlying_conid, exchange=None) -> Any`
**Endpoint:** `GET /forecast/contract/market` — `underlyingConid` required, `exchange` optional.
Every contract affiliated with one underlying market. `exchange` is omitted from the query
when not given, rather than sent empty — IBKR determines one internally.
Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-event-contracts/get-forecast-markets

### `get_forecast_rules(conid) -> Any`
**Endpoint:** `GET /forecast/contract/rules` — `conid` required.
Payout, price increment, source agency, release and payout times, exchange timezone.
Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-event-contracts/get-forecast-rules

### `get_forecast_schedules(conid) -> Any`
**Endpoint:** `GET /forecast/contract/schedules` — `conid` required.
Liquid and extended trading hours for the coming and prior trading days.
Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-event-contracts/get-forecast-schedule

---

## Order Management (Write — Human Auth Required)

Every method in this section enforces two sequential security gates before any API call is made:
1. **Gate 1:** macOS Touch ID / Face ID (`LAPolicyDeviceOwnerAuthentication`, falls back to the
   device's system password on a failed/cancelled biometric scan, 60s timeout).
2. **Gate 2:** a modal dialog carrying the full order details. On macOS the core's own AppKit
   modal window run in a subprocess (one layout for every dialog at every height since
   2026-11-07 — claudia_ui gap #111; an `NSAlert` until then), falling back to an AppleScript
   `display dialog` if that subprocess
   fails; a `tkinter` modal only off macOS — which an order write never reaches, because
   Gate 1 is macOS-only and raises first. Return confirms on none of the three; the
   per-renderer mechanisms are in `SECURITY.md` § Gate 2. This line named `tkinter` as *the*
   Gate 2 dialog until 2026-09-17 (audit finding SEC-R5).

If either gate fails or times out, `HumanAuthError` is raised and no HTTP call is made. See
CLAUDE.md's Security & Fingerprint Authentication section for the full policy rationale — the
gate uses `LAPolicyDeviceOwnerAuthentication`, **not** the biometrics-only
`LAPolicyDeviceOwnerAuthenticationWithBiometrics` (that stricter policy was evaluated and
rejected: a failed scan under it has no recovery path).

> **ClaudIA constraint:** `ClaudeToolkit` deliberately exposes no tools that call any method in
> this section. Order execution is a UI-layer action triggered by a physical button click, not
> an LLM tool call.

**GTC orders are not indefinite (verified live 2026-07-06, IBKR convention):** a GTC order
auto-cancels at the end of the calendar quarter *following* the current one, not simply
"year-end." Placed in Q3 → cancels end of Q4; placed in Q1 → cancels end of Q2. Confirmed live:
an order placed 2026-07-06 (Q3) returned a final reply message "will be automatically canceled
at 20261231 16:00:00 EST" (end of Q4), matching the rule exactly — the reply chain (below)
surfaces the exact cancellation timestamp for each GTC order placed.
Source: https://www.interactivebrokers.com/campus/trading-lessons/mosaic-good-till-cancelled-gtc-order-type/

**Order confirmation may require multiple chained replies (verified live 2026-07-06):**
`place_order()`'s response can include an `{"id", "message", "messageIds", ...}` entry requiring
`reply_order(id)`. Critically, `reply_order()`'s own response can *also* return another such
entry — confirmed live: a single AAPL limit order required **three** sequential replies
(price-band %, no-market-data, mandatory-cap-price) before returning a terminal
`{"order_status": "Submitted", ...}`. Callers must loop `reply_order()` until a response with no
`"id"`/`"message"` is returned — use `place_order_and_confirm()` / `modify_order_and_confirm()`
below rather than doing this manually. Official docs warn the reply must be answered
immediately — other requests interleaved in between risk invalidating it (HTTP 503 on the next
reply attempt).

**US Futures and Futures Options (FUT/FOP):** the order dict must include both
`manualIndicator=True` and `extOperator="<user>"`. Required since May 1, 2025 for CME Group
Rule 536-B compliance — IBKR returns HTTP 400 without them for FUT/FOP orders. **This package
does not add them**: claudia_ui's `order_flow.py` does, when `sec_type` is `"FUT"` or `"FOP"`,
before the dict reaches `place_order`. A direct caller of `IBKRClient` supplies both itself.
Source: https://www.interactivebrokers.com/docs/web-api/changelog

### `place_order(account_id, order) -> list[dict]`
Place a new order after both security gates pass. Strips display-only underscore-prefixed
fields (e.g. `_companyName`) from the order dict before sending — those carry Gate 2 dialog
metadata, not valid IBKR request fields (`ticker` *is* a valid, optional IBKR field and is not
stripped).
**Endpoint:** `POST /iserver/account/{accountId}/orders`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order
         https://www.interactivebrokers.com/campus/trading-lessons/request-modify-orders/

**The body's `tif` is sent exactly as given** — no list is applied and no default is added.
IBKR's enum is `DAY`, `IOC`, `GTC`, `OPG`, `PAX`; a contract's own rules can accept more
(`docs/order-management-examples.md` § Time in force).

**One ticket per call.** This method wraps the single `order` dict as `{"orders": [order]}`.
IBKR's endpoint takes an *array* — "Only one order ticket object may be submitted per request,
unless constructing a bracket" — where a bracket is a parent carrying `cOID` plus children
carrying `parentId` equal to it, held by IBKR until the parent fills. That shape is **not
reachable through this method** (nor through `get_order_preview()`, which wraps one dict the
same way); a bracket needs its own method that shows both legs on Gate 2. Documented
2026-09-06, tracked in claudia_ui as Known Gaps #36.
Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-orders/submit-new-order
        https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/bracket-orders-oca-groups

### `modify_order(account_id, order_id, order, *, authorization=None) -> list[dict] | dict`
Modify an existing order after both security gates pass. `order` is the **whole** order with the
fields to change, not a diff — IBKR: "The body content of the modify order endpoint will follow the
same structure as the standard /iserver/account/{accountId}/orders endpoint. The content should
mirror the content of the original order." A futures modify carries `manualIndicator`, which IBKR
requires "regardless of original submission". Measured 2026-11-12: whole bodies were accepted for
orders placed on IBKR Mobile, a stock and a CME future (`docs/ibkr-api-behaviors-reference.md`
§ An order placed on IBKR Mobile can be modified and cancelled through this API).
**Endpoint:** `POST /iserver/account/{accountId}/order/{orderId}`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/modify-order
         https://www.interactivebrokers.com/campus/trading-lessons/request-modify-orders/

### `cancel_order(account_id, order_id, order_details, *, manual_indicator=None) -> dict`
Cancel an order after both security gates pass. `order_details` is optional display-only info
(symbol/side/qty/price/TIF/etc.) shown in the Gate 2 dialog so the human can verify the correct
order before cancelling — mirrors `modify_order()`'s dialog, which already receives the full
order dict.

`manual_indicator` (keyword-only, 2.2.0) is the CME Rule 536-B tag IBKR documents as required
on a futures or futures-option cancel: `True` sends `?manualIndicator=true` (cancelled by a
person), `False` sends `?manualIndicator=false` (by an automated system), `None` — the default —
sends the bare `DELETE`. The caller states it, as on place and modify; a value that is not a
bool is refused before any gate. `extOperator` is never sent. IBKR accepts both forms (bare:
seventeen futures cancels, 2026-07-28 to 09-24; tagged: 2026-10-01, the query string witnessed in
the gateway's request log) and answers both with the same body, so only the method's log line
— `cancel:<id> manualIndicator=true` — records which was sent.

The answer is `{"msg": "Request was submitted", "order_id": <int>, "conid": -1, "account": null}`
on every cancel measured, a stock and a future on 2026-11-12 included. IBKR's page defines `conid`
`-1` and `account` `null` as "for orders that were immediately cancelled on request".

**An order id of `-1` is refused here, before Gate 1.** IBKR's page: "Submitting '-1' will cancel
all open orders", and IBKR itself returns `order_id` `"-1"` for a bracket child it failed to place
(measured; `tests/test_client.py`). `_validate_order_id` admits non-negative integers only, so the
id never reaches the `DELETE`. `test_cancel_order_refuses_ibkrs_cancel_all_id_before_any_gate` pins it
(register F51). Checked against a live session on 2026-11-12: `"-1"` and `-1` both raised `ConfigError`,
no gate was reached, and the order book read the same before and after.

**IBKR's claim was measured the same day, and it is true.** A probe sent one `DELETE …/order/-1`,
deliberately around this guard, on the operator's word. It ran behind Touch ID and the cancel dialog, with
only two stock test orders working, untagged. IBKR answered HTTP 200 `{"msg": "Request was submitted",
"order_id": null, "conid": -1, "account": null}`, and three seconds later **both** orders read `Cancelled`:
one placed through this package and one placed on IBKR Mobile. Nothing else in the book changed
(`docs/audits/live-test-log.md`, run 2026-11-12 (second)).
**Endpoint:** `DELETE /iserver/account/{accountId}/order/{orderId}[?manualIndicator=true|false]`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/cancel-order
         https://www.interactivebrokers.com/campus/trading-lessons/request-modify-orders/

### `reply_order(reply_id, ibkr_confirmed) -> list[dict]`
Confirm an order that requires an explicit IBKR reply (e.g. after a warning). Both gates
required. See "Order confirmation may require multiple chained replies" above — a single call
may not resolve the whole chain; prefer `place_order_and_confirm()` / `modify_order_and_confirm()`.
**Endpoint:** `POST /iserver/reply/{replyId}`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order-reply-confirmation

---

### `place_order_and_confirm(account_id, order, *, reply_log=None) -> list[dict]` — recommended entry point
Places an order and resolves its **full reply chain**, looping Gate 1 + Gate 2 + the confirm
POST for each reply until a terminal response, showing the human the actual IBKR warning text
at every step (not just a bare `reply_id`). Calls `place_order()` for the initial submission —
Gate 1 + Gate 2 already run correctly there.

Runs the loop back-to-back with no unrelated requests interleaved, per IBKR's reply-immediacy
warning (see above). If any reply in the chain is not confirmed — declined at the dialog, not
answered before it dismissed itself, or (since 2026-12-07) its own Touch ID not passed once the
chain's 300 s authorization has run out — `ReplyNotConfirmedError` (a `HumanAuthError`) is raised,
its message saying which and quoting IBKR's question
— but the decline is POSTed to IBKR (`{"confirmed": False}`) first, unlike the standalone
`reply_order()`, which raises without ever contacting IBKR and leaves the order ambiguous on
IBKR's side. This is a deliberate behavior difference, not a bug.

**Endpoint:** `POST /iserver/account/{accountId}/orders`, then `POST /iserver/reply/{replyId}` per chained reply
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order
         https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order-reply-confirmation

### `modify_order_and_confirm(account_id, order_id, order, *, reply_log=None) -> dict` — recommended entry point
Same loop/display/decline semantics as `place_order_and_confirm()`, applied to `modify_order()`
instead.

**This paragraph said `modify_order()` "returns a single dict (not a list), so this method
checks for `"id"`/`"message"` directly on that dict" until 2026-09-21, and that belief was
the entire defect.** IBKR documents this endpoint as returning an **array**, and a live
modify on 2026-09-21 returned one, matching their example to the field. `"id" in response`
is a key test on a dict and a *membership* test on a list, so it was `False` for every real
precaution: the warning was never shown, never answered, and the modification was never
applied, while the caller held an object that looked like a result. Every response in the
loop is now normalised through `_as_reply_dict` — including the first, which was the one it
had never been applied to — and `modify_order()`'s annotation is the union IBKR actually
sends rather than a `dict` that let mypy believe the narrowing was sound.

This method was added proactively to close the same never-loops-replies gap that `place_order()`
had before `place_order_and_confirm()` was added. Until 2026-11-12 this paragraph said the chain
had "not been live-verified for `modify_order` specifically". **It ran live on 2026-11-12:** a
modify of an ES order placed on IBKR Mobile drew the account's Total Value Limit precaution, which
was shown in its own dialog, confirmed, and resolved under the one Touch ID, IBKR answering
`{"order_id": "<id>", "order_status": "PreSubmitted", "encrypt_message": "1"}`
(`docs/audits/live-test-log.md`, run 2026-11-12, O1).

**Endpoint:** `POST /iserver/account/{accountId}/order/{orderId}`, then `POST /iserver/reply/{replyId}` per chained reply
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/modify-order
         https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order-reply-confirmation

---

### `get_order_preview(account_id, order) -> dict`
Whatif preview — cost, commission, margin impact. No order placed, no security gates. Same
underscore-field-stripping as `place_order()`. One ticket; a bracket has its own entry point
below. Both post through the private `_whatif`, which is the only function permitted to build
the whatif path. The body goes through as given — a fractional `quantity` included: IBKR's
whatif takes it as a float and accepts a fraction where the contract's rules permit one (EUR.USD
1000.5 priced; CHF.USD 1000.5 → IBKR's own HTTP 500, measured 2026-10-06), and the `preview_order`
tool no longer casts it to an int (register F37, 2026-11-07).
**Endpoint:** `POST /iserver/account/{accountId}/orders/whatif`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/preview-order-what-if-order

---

## Brackets

A bracket is a parent order plus its held children in **one** POST of a ticket array, linked
by `cOID` on the parent and `parentId` on each child. One request matters: the pair is atomic
at IBKR, so there is no window in which a child is live alone. Two independent orders are
never a substitute — a standalone opposite-side order is live immediately and can *open* the
wrong position rather than close one.

`place_order` / `place_order_and_confirm` are neither reused nor modified by any of this. They
are the live-proven single-order path, and the way to keep a proven path proven is not to
branch it.

### `place_bracket_and_confirm(account_id, parent, children, *, reply_log=None) -> list[dict]` — Touch ID gated
Places the whole bracket behind **one** Gate 1 and **one** Gate 2, then resolves **every**
ticket's reply chain.

- **Gate 1 is bound to the whole array.** The authorization scope hashes every leg, so a child
  altered between the fingerprint and the POST falls outside it and prompts again.
- **Gate 2 is one dialog showing every leg** (`confirm_bracket_dialog`). Two dialogs would
  permit the parent to be sent with the child declined, which is the one state a bracket
  exists to prevent: a resting position with no exit.
- **Every ticket's reply is answered, not just the first.** The single-order idiom
  `while response and "id" in response[0]` inspects the parent only, so a precaution raised
  against the *child* would never be shown and that leg would be silently dropped.
- Returns the terminal entries, accumulated and de-duplicated on exact equality, in the order
  first seen. A reply's response shape for a bracket is not yet measured live, and
  accumulating is what makes the method independent of which shape it turns out to be.

Refuses **before any gate** (`ValueError`, from `_bracket_tickets`) if the pair is not a
bracket: no parent `cOID`, no children, a child whose `parentId` does not name the parent, a
child carrying its own `cOID`, a child on a different contract, a child on the parent's own
side or carrying no side, or a child larger than the parent. Refused rather than corrected —
order parameters are immutable — and before Gate 1 rather than after, so the human is never
fingerprinted for a bracket that was never placeable.

**Endpoint:** `POST /iserver/account/{accountId}/orders`, then `POST /iserver/reply/{replyId}` per pending reply
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/bracket-orders-oca-groups

### `get_bracket_preview(account_id, parent, children) -> dict`
Whatif for a parent plus attached children. Read-only, **no security gates**, like
`get_order_preview()`. Both legs are sent so the ticket **array** is validated as one unit: it
runs the same `_bracket_tickets` validation as the write path, so a pair that could not be
placed is not priced either.

They are **not** sent for the price. This read "because a preview of the parent alone prices
something the user is not about to submit" until 2026-09-22; that rationale is refuted —
measured live that day, a whatif of the parent *alone* returns a response byte-identical
(sha256) to a whatif of the full bracket, so sending both legs changes the priced figures not
at all.

Note what a preview **cannot** tell you: measured live 2026-09-20, a child on a *different
instrument* returns a whatif response byte-identical to a valid one, because IBKR previews the
first ticket and discards the rest. A mismatched bracket previews clean. That is why the
contract check lives in the validation and not in a reading of the response.
**Endpoint:** `POST /iserver/account/{accountId}/orders/whatif`
Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-orders/preview-margin-impact

### `pair_bracket_response(tickets, entries) -> BracketPairing`
Pure, no network. Says which returned entry belongs to which submitted ticket.

**IBKR's response is not index-aligned with the submission** — two separate live sends on
2026-09-21 both returned `[child, parent]` for a `[parent, child]` array, so pairing
`entries[i]` with `tickets[i]` reads the parent's status off the child. Matching is by
identifier: the parent is the entry whose `local_order_id` echoes the `cOID` that was sent,
and a child is one whose `parent_order_id` is the parent's `order_id`.

`BracketPairing` carries `parent`, `children`, `unmatched`, `problems` and an `ok` property.
It deliberately does **not** claim a per-child mapping: IBKR echoes no identifier of ours on a
child, so `children` is the *set* of child entries. `place_bracket_and_confirm` runs this
itself and **logs** each problem rather than raising — by that point the orders exist, and
throwing would destroy the only account of what happened.

Accepts and returns `Mapping[str, Any]`, not `dict`: a typed IBKR row is a `Mapping` and is
not a `dict`, and a `dict` filter here would silently discard every row a caller supplied.

### `attach_order_and_confirm(account_id, parent_order_id, child, *, reply_log=None) -> list[dict]` — Touch ID gated
Attaches **one** child to an order already working at IBKR — the sequential bracket form
(2026-10-17, claudia_ui gap #36). In IBKR's model an attached order is a bracket child whose
parent already exists, and the method is exactly that:

- **The parent is read from IBKR** (`get_order_status`) **before Gate 1** and refused
  (`ValueError`) unless working — `PreSubmitted`, `Submitted`, `PendingSubmit`, `ApiPending`.
  No fingerprint is spent on a filled, cancelled or inactive order.
- **The child is completed from IBKR's record, never from the caller:** the parent's conid
  and size, the opposite side, the parent's TIF unless the child states one. The caller owns
  the order type, the prices, a stated `tif` and `outsideRTH`. `parentId` is IBKR's own order
  id, so `_bracket_tickets`' rules — link, opposite side, same contract, child ≤ parent — run
  unchanged.
- **One Touch ID**, scope kind `attach`, bound to the ticket **and** the parent's id: an
  authorization earned for one parent never covers a child of another; its label names the
  child being sent (`SELL 1 F (attached to order …)`), so every reply dialog of the write is
  titled for that order. **Gate 2 is `confirm_bracket_dialog`**, titled `LIVE ATTACHED ORDER
  CONFIRMATION`, its banner and Action row the child's side, its disclaimer saying the parent
  is already working and not sent again, with one added row in the Parent section, `At IBKR` (`order <id> ·
  <state> · <n> attached`), and the red `⚠ Partial fill` line when the parent is above one lot
  without `allOrNone: true`. Measured live 2026-10-18 on Ford.
- **On a futures parent the Parent section also names the contract** (2026-12-06): a row
  `Currently at IBKR` with IBKR's own sentence for the order and its state (`Buy 1 MES Dec18'26
  Limit 7070.00, Day (Submitted)`), and, when the child carries the display key `_multiplier`,
  the parent's size and notional (`1 (×5 per contract)`, `35,350.00 USD (×5 multiplier)`).
  Without `_multiplier`, or when the child names a `conid` other than the parent's, the
  parent reads `multiplier unknown`. The value is the caller's statement, a number, and is
  not checked. Display only; a stock or an option parent is unchanged. Not yet seen live.
- **The parent is read a second time, after the dialog, and the child is sent only if that
  read gives the parent the dialog showed** (2026-12-18; the 2.2.0 review of the order path,
  finding 4). Touch ID and the dialog can take about two minutes between them; a parent
  cancelled, filled in full or cut in that time used to have its child sent all the same. The
  two reads must agree on everything the child is derived from and everything the Parent
  section states: contract, side, size, order type, prices, time in force, state, the count of
  children already attached, and IBKR's sentence on a future. Otherwise `OrderValidationError`
  (a `ValueError` and an `IBKRCoreError`), after both gates and with nothing sent: the parent
  is no longer working, it differs (the message names each fact, `size: 2, now 1`), or it
  could not be read again (IBKR refuses the read, nothing answers, or the answer is no order
  record; that read's error is `__cause__`). Each message ends "The attached order was not
  sent." A move between two working states is refused too, since the dialog stated the state.
  Three limits stay. The moment between that read and the request. A fill of part of the
  parent between the two reads, which neither read looks at. And the time after the request:
  IBKR may still ask its questions before it submits the child, and the parent is not read
  during them or later (IBKR warns that other requests can cancel an order whose reply is
  pending). A parent that changes after its child is placed is the trader's to manage (the
  account holder's decision, 2026-12-18).
- One ticket is posted, as a one-element array, to the endpoint the bracket uses; its reply
  chain is resolved by the walker the bracket write uses. `place_order_and_confirm` is not
  reused and not modified.
- **One child per write.** Two children on a working order are two calls — IBKR documents the
  sequential form one order at a time, and one Touch ID covers one write.
- Returns the terminal entries. The one post-send check is `attached_entry`: a response with no
  entry whose `parent_order_id` is the parent is logged at ERROR and returned intact, never
  raised over (the order is placed by then) and never reported as success.

**Endpoint:** `GET /iserver/account/order/status/{orderId}` (before the gates, and again after the dialog), then `POST /iserver/account/{accountId}/orders`, then `POST /iserver/reply/{replyId}` per pending reply
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/bracket-orders-oca-groups

### `attached_entry(parent_order_id, entries) -> dict | None` — module-level, pure
The terminal entry IBKR reports as attached to `parent_order_id`, found by the
`parent_order_id` IBKR echoes and never by position (the response order is arbitrary,
measured 2026-09-21/22), else `None`. Imports from `ibkr_core_mcp` beside
`pair_bracket_response`, for the same reason: it encodes IBKR's wire shape.

---

## Account / Admin

### `get_pnl() -> dict`
Real-time partitioned P&L — daily and unrealized, one row per account partition
(`upnl.{account}.Core` → `dpl`, `upl`, `nl`, `el`, `mv`, `uel`). **No realized figure** — the
endpoint publishes none (this line said "realized" until 2026-09-17), and no per-position
detail: use `get_positions` for that.
**Endpoint:** `GET /iserver/account/pnl/partitioned`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/accounts/account-profit-and-loss

### `get_brokerage_accounts() -> BrokerageSession | dict`
List of accounts the user has trading access to, their aliases, the currently selected
account, and per-account capability flags (`supportsCashQty`, `supportsFractions`,
`allowCustomerTime`, etc). **Officially documented as required before modifying an order
or querying open orders.** `IBKRClient._ensure_accounts_initialized()` calls this once per
client instance (cached) and runs automatically at the top of every order read/write
method (`get_live_orders`, `get_orders_raw`, `get_order_status`, `place_order`, `modify_order`,
`cancel_order`, `reply_order`, `place_bracket_and_confirm`, `attach_order_and_confirm`, `get_order_preview`, `get_bracket_preview`) — callers do not need to call this
directly under normal use.

**Returns:** a `BrokerageSession` over the 12-key object IBKR sends — `accounts` (list of account ID strings), `selectedAccount`, `isPaper`, `isFT`, `sessionId`, `serverInfo`, `acctProps`, `aliases`, `allowFeatures`, `chartPeriods`, `groups`, `profiles` (measured 2026-09-17; verified live as an object, NOT a bare list, on 2026-06-30). `session.is_paper` and `session.selected_account` are the two a caller branches on; the account-keyed blocks stay mappings.

**Endpoint:** `GET /iserver/accounts`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/accounts/receive-brokerage-accounts

### `switch_account(account_id) -> dict`
Switch the active account (for advisors / family accounts).
**Endpoint:** `POST /iserver/account`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/accounts/switch-account

### `logout() -> dict`
End the current session.
**Endpoint:** `POST /logout`
Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/session/logout-of-the-current-session

---

## Error Handling

Every call takes the same path, an order write's own request with no retries, and the table
below is the set of places it can leave it.

```mermaid
flowchart TB
    classDef ok fill:#e3f5e8,stroke:#1a7f37,color:#111827
    classDef err fill:#fde3e1,stroke:#b42318,color:#111827
    classDef guard fill:#fff3d6,stroke:#b54708,color:#111827

    M["An IBKRClient method"] --> V{"_validate_account_id / _order_id /<br/>_reply_id / _conid / _page /<br/>_notification_id"}
    V -->|"malformed"| CE["ConfigError — raised before the id<br/>ever reaches an f-string URL"]
    V -->|"ok"| G{"An order write?"}
    G -->|"yes"| GATES["Gate 1 Touch ID, then Gate 2 dialog<br/>see Order Management below"]
    G -->|"no"| RT["with_retry — the first attempt<br/>and up to 3 retries"]
    GATES -->|"sent once: max_retries=0<br/>(not the chain's decline)"| RT
    RT --> REQ["self._session request, 30 s timeout.<br/>The session already carries the localhost<br/>cookie the auth strategy applied"]
    REQ --> S{"HTTP status"}
    S -->|"2xx"| OK["dict or list"]
    S -->|"401"| AE["IBKRAuthError — never retried;<br/>the session must be re-established"]
    S -->|"429, or 503 with no<br/>message of IBKR's"| B{"retries left?"}
    B -->|"yes"| SLEEP["sleep 1s, then 2s, then 4s"]
    SLEEP --> RT
    B -->|"no"| RE["IBKRRateLimitError"]
    S -->|"503 with IBKR's message"| RE
    S -->|"other 4xx / 5xx"| AP["IBKRAPIError<br/>.status_code + 400 chars of body"]

    PT["ping() and tickle() bypass all of this:<br/>a direct session call, 5 s, catch<br/>everything, return a bool"] -.-> REQ

    class OK ok
    class CE,AE,RE,AP err
    class V,G,GATES,B guard
```

| Exception | When raised |
|-----------|-------------|
| `IBKRAuthError` | HTTP 401 — session expired or not authenticated |
| `IBKRRateLimitError` | HTTP 429, or a 503 with no message of IBKR's, after 3 retries with exponential backoff; at once on a 503 that carries IBKR's message (kept as `.detail`), and at once on a gated order write's own request, which is sent once — its message says the outcome is not known and to read the live orders before sending anything again (`docs/consumers.md`); `.status_code` says which (0 when unknown). On a 429 the IP is in IBKR's fifteen-minute penalty box for every endpoint; the pacer budgets per process while IBKR counts per IP, so another process on this machine talking to the gateway is the usual cause, or this process sent a call the pacer warned was over its 65 s cap — the message says so. A 503 with no message may be the gateway unavailable; one with IBKR's message is IBKR's answer, such as an order it holds no information about |
| `IBKRAPIError` | Other HTTP 4xx/5xx errors (has `.status_code` attribute) |
| `ConfigError` | Invalid `gateway_url` (not localhost), or invalid `account_id`/`order_id`/`alert_id`/`reply_id` format caught by input validation before any request is sent — except a `reply_id` IBKR returns inside a reply chain: the write has been posted by then, and a question whose id fails the rule cannot be answered, since the reply URL would be built from it |
| `HumanAuthError` | Touch ID denied, timed out, or unavailable; or the user declined/cancelled the Gate 2 confirmation dialog; or Gate 2 refused or failed on its own — `ConfirmationFailedError`, a subclass (since 2026-12-07, feedback A6): the bracket dialog refused a pair that is not a bracket, no dialog backend is available (not macOS, no tkinter), osascript was not found, or the dialog answered something unreadable. Nothing is sent in any of them |

`ConfigError` here is a client-side guard, not an IBKR response — `_validate_account_id`,
`_validate_order_id`, and `_validate_reply_id` reject malformed IDs before they're interpolated
into a URL, preventing path traversal via f-string-built request paths.

All methods except `ping()` and `tickle()` use `with_retry()` internally (3 retries, 1s base
backoff, on a 429 and on a 503 with no message of IBKR's), and every attempt — the first and each retry — is paced against
the endpoint's published limit before it is sent (until 2026-09-17 only the first was, API-R8).
**A gated order write's own request is sent once** (since 2026-11-28, feedback A8): the
placement, the modify, the cancel, `reply_order`, the reply chain's confirm, the bracket and the
attach pass `max_retries=0`, so a 429 or a bodyless 503 is raised on the first answer. An empty
503 does not say whether IBKR took the order, and a second request after one Touch ID and one
dialog could be a second order. The chain's decline, `{"confirmed": false}` — sent for a question
not confirmed at its dialog, and since 2026-12-07 for one whose own Touch ID is not passed —
keeps its retries: a "no" can place, change or cancel nothing.
401 responses are not retried — they raise `IBKRAuthError`
immediately. `ping()` and `tickle()` bypass `with_retry()` entirely — they call the session
directly with a 5s timeout, catch any exception, and return a `bool`; see their own docstrings.
