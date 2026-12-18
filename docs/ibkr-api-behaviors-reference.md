# Known IBKR API Behaviors (Documented, Not Assumed)

These are verified against official sources — not guesses:

- **`/iserver/account/orders`** — subscription warmup, but **once per session, not once per call**. A fresh brokerage session's first read returns an empty array; `force=true` clears cached state to instantiate the subscription ("Force the system to clear saved information and make a fresh request for orders. Submission will appear as a blank array"). Until 2026-09-16 `get_live_orders` and `get_orders_raw` sent that pair before **every** read, spending two slots of a 1-req/5-secs endpoint to answer one question. **Measured live 2026-09-16 on a warm session: three consecutive plain reads, with no `force=true` ahead of them, each returned the open order** (conid 265598). Both methods now read first and prime only when the read comes back empty — the same shape `get_trades` already used for the identical warmup on `/iserver/account/trades`. Effect with pacing enforced: `get_live_orders()` went from 5.17 s to 0.35 s, and from 10.07 s to ~5.0 s when called twice back to back (the remaining 5 s is the published limit itself). Sources: [live-orders](https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/live-orders), [IBKR Campus — Orders](https://www.interactivebrokers.com/campus/trading-lessons/request-modify-orders/)
- **`/iserver/marketdata/history`** — primary fetch endpoint, max 1000 data points per request. First-call warmup (404/500) auto-retried 3× with 2s delay in `claude_tools.py`. Pagination for large requests handled by `get_market_history_paginated()`. **`startTime` is the END of the returned window, not the start** — the spec calls it "a fixed UTC date-time reference point ... from which the specified period extends", and measurement settles the direction (conid 756733, anchor `20231109-00:00:00`, `period=100d`, 2026-08-05): `direction` omitted → 2023-06-20 → 2023-11-07; `direction=-1` → **identical**; `direction=1` → `{"error": "Chart data unavailable"}` on that conid, despite the spec documenting it as supported whenever `startTime` is included. So the default is backwards. **The claim that the forward direction "does not work" was generalised from one instrument and is wrong** — re-measured 2026-09-16 with `startTime=20260601-00:00:00`, `period=10d`, `bar=1d`: AAPL (265598), MSFT (272093), NVDA (4815747) and IWM (9579970) all returned proper forward windows (2026-06-03 → 2026-06-15), while **SPY (756733) and QQQ (320227571) returned HTTP 500 `Chart data unavailable`** in all four anchor/period combinations tried. It is neither security type nor exchange: IWM is an ARCA ETF that works and SPY is an ARCA ETF that does not. The original conid-756733 result reproduced exactly, so IBKR did not change anything — the rule was over-stated. **`direction=-1`, which `get_market_history_paginated` sends, worked on all six**, and end-to-end pagination returned identical results for all six (5d/5min: 299 bars, 5.2d span, 0 duplicates), so no code path is affected. **The newest chunk must send no `startTime` at all** ("if omitted, the current time is used"): on SPY `30d`/`1d`, omitted reached 2026-08-05, an explicit timestamp of that same moment reached 08-04, midnight-today reached 08-03. Reading `startTime` as the start cost a **silent 1,010-day-stale result** — SPY `5y`/`1w` returned 291 well-formed bars ending 2023-10-30 with no error — for every request wider than one chunk (`3y`/`5y` on most bars, `1y`/`2y` on `1h`). Fixed 2026-08-05. **A code fix is not sufficient: `_fetch_market_data` returns "Cache HIT" and serves the stored parquet without re-fetching**, so poisoned windows persist until purged with `GDriveCache.delete()`. Source (the reference that resolves — the old campus URL 404s): https://api.ibkr.com/gw/api/v3/api-docs
- **An empty WINDOW is not the end of the data, and reading it as one silently lost 5 days down to 11 hours.** IBKR answers a window it has nothing for with `points: 0` and a single **placeholder bar carrying no `t`** — `{"o": 0.0, "c": 0.0}` — so `data` is non-empty and a `if not bars` guard does not fire. `get_market_history_paginated` broke on the resulting empty timestamp list and returned what it had, with **no** truncation warning (the warning fires only on chunk-guard exhaustion). `points: 0` is IBKR's own documented shape, not an anomaly: `points` is defined as "the total number of data points in the bar", and the published example response on the endpoint page itself carries `"points": 0` alongside `outsideRth: true` and `timePeriod: "1d"`. **The failure is ONE cell of four, and mixing the cases hides it.** Measured live 2026-09-22, `5d`/`1min`, comparing pagination against a single capped call: AAPL `outside_rth=False` → 1501 bars, 0 lost; **AAPL `outside_rth=True` → 653 bars covering 10.9 h of a requested 5 days, 343 lost**; CL (future) `outside_rth=False` → 1681, 0 lost; CL `outside_rth=True` → 5018, 0 lost. The mechanism is the session boundary, which is why security type alone does not predict it: the first chunk sends no `startTime` and returns today's partial session, so the cursor anchors on its oldest bar — 08:04 UTC, the 04:00 ET **pre-market open** — and an equity "1 trading day" window *ending* at pre-market open contains nothing. A future trades nearly round the clock, so its cursor lands mid-session and every window is full. The data was never missing: the SAME anchor with `period=2d` returned 960 bars of the previous session, and an anchor of `20260921-23:59:00` returned 958. **Fixed by widening the window and retrying** (bounded, `_MAX_WIDENINGS = 4`), which was chosen by measurement over the obvious alternative: stepping the cursor back a chunk instead still lost all 343 bars on the broken cell **and lost one on futures**, while widening took the broken cell to 3,537 bars / 131 h and left the three already-correct cells byte-identical — same bars, same request count. Re-verified live after the fix: all four cells 0 lost. Caught by `test_paginated_history_recovers_what_the_point_cap_drops`, which had never run this combination. Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/historical-market-data.md (4,975 B; a fabricated control URL in the same batch returned 429 B)
- **An anchored history window ends BEFORE its `startTime`: two bars before it on intraday bars, one bar before it on daily and weekly bars.** Measured 2026-10-05 on a live gateway, read-only (`claudia_ui/docs/plans/2026-10-05-history-seams-probe/`): `bar=1min` with `startTime` 14:00:00 ET → newest bar 13:58, with 14:00:30 → 13:59 (the anchor is rounded to the bar); `1h` 14:00 → 12:00, 14:30 → 13:00; `1S` 14:00:00 → 13:59:58; `1d` any time on Friday → Thursday's bar, for SPY (regular hours, stamped 09:30 ET) and for ESZ6 (all hours, stamped at the 18:00 ET session open) alike; `1w` a bar's own stamp → the bar before. Consequence for paging: a next window anchored ON the oldest bar held never requests the bar before it — `get_market_history_paginated` anchors one bar later since 2.2.0 (register F23). Also seen: an un-anchored request's newest bar is the one in progress (a 1-minute bar appears about 6 s into its minute and is served without its last trades for one to four seconds after the minute ends — 8 bars watched; nothing changed later than that, and an anchored re-read agreed with every final value); and at one history request a second the gateway *held* the request sent at second :53 of each minute for about 10 s rather than refusing it (4 of 4 minutes), while 2-second and 10-a-minute cadences saw no hold.
- **A wide intraday request can exhaust the pagination guard and come back short.** IBKR's step table caps `1min` and `5min` requests at a 1-day period, so `get_market_history_paginated` needs roughly one chunk per *trading* day and `_MAX_CHUNKS = 120` is reached at about 120 trading days (~5.5 calendar months) for RTH equity data — sooner for a continuously-traded instrument, where a chunk covers one calendar day. Until 2026-09-16 the result was a well-formed short answer with only a `log.warning`, which reaches no caller, no model and no cache. **Verified live 2026-09-16** (conid 265598, AAPL, `outside_rth=False`): `1y`/`5min` hit the guard at exactly 120 chunks and returned **9,344 bars covering 174 of 365 days — 47.7%**, back to 2026-03-26. The same run measured 29.3 requests/min against the published 50/min ceiling, i.e. network-bound rather than pacer-bound, so proactive pacing costs nothing here. A control in the same session, `90d`/`1min`, finished in 62 chunks at 100.2% coverage and correctly carried no warning. The response now carries `ibkr_core_warning` naming the period asked for, the guard, and the date actually reached, and `fetch_market_data` **refuses to cache** a flagged result — a partial window stored under the requested period would answer every later request for that period, on every machine, exactly as the 2026-08-05 `startTime` poisoning did.
- **`trades.time` has two formats, written by two paths** — `flex_query` writes ISO (`2026-08-04T14:21:42`); the live CP API path and the WebSocket `str` path write IBKR's compact `20260804-14:21:42`. `upsert_trades`' `ON CONFLICT` deliberately does not update `time` (first observation of a fill is authoritative), so a live-captured row keeps the compact form permanently. Until 2026-08-05 `get_trade_date_coverage` matched the ISO shape only and could not see them: **38 of 1,206 rows (3%) on the live account**, with the newest reportable date 2026-08-04 while the table already held 2026-08-05. The sharp consequence was not the missing day but that a window holding *only* live-captured trades would read as a 45+ day gap — reported to the user as inactivity. Now: `time` is normalised to ISO on write, the **activity report** reads every row via `_TRADE_DATE_SQL` (both formats), and the **staleness flag** deliberately still reads settled `flex_trade` rows (`source='flex'`) only — Flex is T+1, so today's live fill is exactly the trade whose settled record has not arrived, and counting it would suppress the pull that brings it. **Since 2.2.0 this bullet is the history of the legacy `trades` table only, which is no longer written:** the activity report counts `flex_trade` (statement rows by IBKR's trade date, live placeholders by their fill date), `_TRADE_DATE_SQL` is gone, and nothing reads `trades` — `docs/flex-query-reference.md` § *The `trades` table is legacy*.
- **`/iserver/account/trades`** — **the direct access point for today's + recent fills**: `get_trades(source='live')` → `client.get_trades()` → `GET /iserver/account/trades?days=7`. It is the only REST source that can contain same-day executions (Flex is T+1). Official reference documents: "a list of trades for the currently selected account for current day and six previous days" (`?days=7` max), "advised to call this endpoint once per session." Origin coverage is not documented officially but **verified live 2026-07-06: all origins appear (mobile included) once the subscription is primed** — the endpoint has the same two-call warmup as `/iserver/account/orders` (fresh session's first call returns empty; `client.get_trades()` auto-retries once, 1 s apart). The 2026-07-02 empty observation was this warmup, not an origin filter. For real-time execution push, the WebSocket **`str` (trades) topic** is implemented in `streaming.py` (`IBKRWebSocket.subscribe_executions()`/`unsubscribe_executions()`, args: `realtimeUpdatesOnly`, `days`) and persists each execution, via `_parse_stream_execution()`, into `flex_trade` as a placeholder (`source='live'`); through 2.1.0 it went into the legacy `trades` table, which is no longer written. **Since 2.2.0 `get_trades(source='store')` and `ibkr://trades/recent` list statement executions only**, so a fill a `--stream` server captured appears there once its T+1 statement has arrived; until then `get_trades(source='live')` has it and the activity report counts it. (Through 2.1.0 both read the `trades` table and showed the fill at once; nothing reads that table now — `docs/flex-query-reference.md` § *The `trades` table is legacy*.) Beyond 7 days or for origin-complete history: the Flex store. Source: CP API reference "Trades" + WebSocket sections, scraped 2026-07-02, `str`/`spl` topics re-confirmed 2026-07-06.
- **Flex Web Service** — T+1 delay, back-office data. Captures all trades from all interfaces (mobile, TWS, API). Requires separate token + query ID, not CP API credentials.
- **Flex endpoint** — the initial `SendRequest` call goes to `ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/SendRequest`, matching official docs. The follow-up `GetStatement` URL that IBKR returns in the `SendRequest` response, however, is observed live pointing at **`gdcdyn`**, not `ndcdyn` — both are legitimate IBKR Flex subdomains and both are allowlisted by the SSRF guard in `flex_query.py` (`_ALLOWED_URL_PREFIXES`). Treating `gdcdyn` as categorically wrong was itself a past incident (see CLAUDE.md's Flex endpoint URL row) — the earlier bug was assuming the *wrong path* (`gdcdyn.../Universal/servlet/...`) for the *first* call, not that `gdcdyn` never legitimately appears. Requires a `User-Agent` header for programmatic access. Observed live 2026-06-26.
- **WebSocket: a topic sent before IBKR's `sts` frame is dropped without a word** (measured 2026-09-24 from claudia_ui: `str+{"realtimeUpdatesOnly": false, "days": 1}` sent the instant the socket opened → 0 frames, twice, with and without a cookie; sent after `sts authenticated: true` → 37 executions, ids identical to `/iserver/account/trades`). What IBKR documents (scraped 2026-09-29 via Firecrawl, control URL answering "Page Not Found"): [`sts`](https://www.interactivebrokers.com/docs/web-api/v1/ws/unsolicited-messages/authentication-status) — "When initially connecting to the websocket endpoint, the topic sts will relay back the current authentication status of the user", updates "for example those resulting from competing sessions" on the same topic, shape `{"topic": "sts", "args": {"authenticated": bool}}` and nothing else documented; [`system`](https://www.interactivebrokers.com/docs/web-api/v1/ws/unsolicited-messages/system-connection-messages) — on connect "a confirmation with the corresponding username" (`success`), then "every 10 seconds there after a heartbeat with corresponding unix time (in millisecond format)"; [`act`](https://www.interactivebrokers.com/docs/web-api/v1/ws/unsolicited-messages/account-updates) — an initial message on connect with the account properties, `sessionId` among them (so neither frame is ever logged in full); the [introduction](https://www.interactivebrokers.com/docs/web-api/v1/ws/introduction) lists the topics that need a brokerage session (`smd`, `smh`, `sbd`, `sor`, `str`, `act`, `sts`, `blt`, `ntf`) and those that do not (`spl`, `ssd`, `sld`, `system`); IBKR's own [example](https://www.interactivebrokers.com/docs/web-api/v1/ws/connection-guide/send-a-websocket-topic) sleeps 3 s after the open before its first topic; the documented upgrade cookie is `api=<session>` from `/tickle`, and the gateway authenticated the socket with and without it. `IBKRWebSocket.connect()` returns only after `sts authenticated: true` since 2026-09-29 (`release/2.2.0`, claudia_ui #68 / register F5).
- **`/iserver/account/orders` reports a DAY order's `timeInForce` as `CLOSE` — for a future as for a stock.** Documented as "Returns the time in force (tif) of the order"; `CLOSE` is in no IBKR TIF enum. Measured: three of three DAY stock orders on 2026-09-24 (GTC orders read `GTC`), and on 2026-10-02 a DAY ES stop — `timeInForce: "CLOSE"` while its `orderDesc` read "Buy 1 ES Dec18'26 Stop 8200.00, Day" and `/iserver/account/order/status` gives `tif: DAY`. **`CLOSE` here does not mean an order for the closing auction** (MOC / LOC): the ES order was a plain DAY stop, and the stock orders plain DAY limits — it is only how this endpoint labels a DAY order. So the row's field is not a TIF a consumer can show: since 2.2.0 `get_live_orders` quotes `orderDesc` instead (register F8, F14). Not translated to DAY anywhere — that would be an undocumented rule stated as fact.
- **Historical volume is FILTERED, and an exchange-sourced chart shows more where off-screen trade is large** (the convention table by asset class and source: `market-data-conventions.md`)**.** IBKR's own page: combo legs, block trades and derivative-priced trades are excluded from historical bars, which "will be lower than an unfiltered historical data feed" (https://www.interactivebrokers.com/docs/tws-api/doc/market-data-historical/historical-data-limitations/historical-data-filtering, https://interactivebrokers.github.io/tws-api/historical_bars.html; TWS's "native vs calculated" is a display preference, not a Web API one). Futures have no consolidated tape — CME's reported daily volume is Globex + Open Outcry + ClearPort/PNT, block trades are published in the exchange's daily volume (Rule 526 §A0) and EFRP futures legs are reported to it. Witnessed 2026-10-03: TradingView's CLX6 Friday bar carried 327.9K against IBKR's 242,152 for the same bar with identical prices; ESZ6 1.76M against 1,762,000 — the gap is the off-screen share, not an error, and the `fetch_market_data` description says so. US equities' consolidated figure is the SIPs' (CTA/UTP); IBKR's filtered history is not it, nor is any single exchange's site. Units: futures in contracts (witnessed 1:1); stocks `%v` = "actual volume/100" per IBKR's history page, unconverted here, unwitnessed. Scrape index: `claudia_ui/.firecrawl/market-data/SOURCES.md` (2026-09-23).
- **`outsideRth` on `/iserver/marketdata/history` changes the DAILY bar, and a futures all-hours bar is stamped at its session open.** Measured 2026-10-03, read-only, eight GETs on a closed market (`claudia_ui/docs/plans/2026-10-03-outside-rth-probe/`; IBKR's page documents the flag only as a response field, "defines if the market data returned was inside regular trading hours or not"). **Stocks (AAPL):** the daily bar differed on 20 of 20 days between `false` and `true` — open, close, often high/low, always volume — so a regular-session daily bar cannot be cut from an all-hours one; the regular bar is stamped 09:30 ET, the all-hours bar 04:00 ET, both on the session's own date; hourly "all" adds 04:00–09:00 and 16:00–19:00 ET. **Futures (ESZ6, CLX6):** regular hours = the day session stamped **09:30 ET on the session's own date**, hourly starts 09:30…16:00, and its close is **the same print as the all-hours close** (ES 19/19, CL 3/3 — IBKR's "regular hours" for both run to the 17:00 close); all hours = the full session stamped **at the open, 18:00 ET the evening before** (Thursday's stamp is Friday's session; Sunday's is Monday's), hourly 00:00…23:00 with no 17:00 bar (the maintenance break). **A CME holiday session is one bar:** Sunday 2026-09-06 18:00 through Tuesday 09-08 17:00 (Labor Day), no Monday bar in either series. IBKR puts no session date on a bar, and a calendar library gets the holiday bar wrong (`exchange_calendars` lists 2026-09-07 as a CME session) — so the stamp is kept as the source's fact and the reading rule is stated beside it (`claude_tools._span_text`, `_last_bar_text`); nothing computes a session date. Not measured: weekly/monthly stamps, other roots' open hours. Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/historical-market-data
- **A 503 from `/iserver/account/order/status/{id}` is IBKR's answer for an order it does not hold, not unavailability and not a rate limit.** Documented ([order-status](https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/order-status), scraped 2026-10-02): "If an order has been cancelled or filled prior to the active session and there is no cached information saved, querying the order status endpoint would be expected to result in a '503' error" — and the same for a linked account not switched to first. Measured 2026-10-02, one GET per listed order in the same seconds: a working order and a cancelled one answered 200; two orders listed `Inactive` (placements whose precaution question was answered no) answered 503 `{"error": "Order <id> is not found", "statusCode": 503}`, each after one 200 within 13 s of going inactive. Since 2.2.0 the client no longer reports it as "Rate limit exceeded" and carries IBKR's sentence on `IBKRRateLimitError.detail` (register F36). Seen live through the new code the same day, on a NEW gateway session: the same order still answered 503 "Order <id> is not found" (while the order cancelled that morning answered 200 with its full status), and the read took **28 s** — four paced attempts and the backoff — before the error was raised. That reading changed the rule (operator, 2026-10-02): **a 503 that carries IBKR's own sentence is raised on the first attempt, not retried** — the sentence is IBKR's answer and cannot change; a 503 with no message keeps its three retries, since it may be the gateway unavailable for a moment — except on a gated order write's own request, which since 2026-11-28 is sent once, an empty 503 not saying whether IBKR took the order (feedback A8; `docs/api-reference.md` § Error Handling). Not established: whether every `Inactive` order reads this way, and what the 2026-09-21 503s on this endpoint were. **Seen again 2026-12-18** (§ *A bracket's reply chain*, at the end of this file): eight `Inactive` rows left by four refused brackets each answered 503 "is not found" from the first status read on, made in the seconds after the refusal; unlike 2026-10-02, none answered a 200 first.
- **WebSocket `str`: what a subscription delivers at once — six measurements, no rule yet.** Documented ([request-trades-data](https://www.interactivebrokers.com/docs/web-api/v1/ws/order-position-operations/request-trades-data), scraped 2026-10-02 via Firecrawl): `realtimeUpdatesOnly` — "Decide whether you want to display any historical executions, or only the executions available in real time. Set to false by default"; `days` — "Returns the number of days of executions for data to be returned. Set to 1 by default". Measured, each read from the gateway's own log (`gw.<date>.log`: the message it received, the `str` frames it relayed), `days: 1` every time: **(1)** 2026-10-01, `false`, no other trades subscription in the session → ONE frame of 48 executions, each once, trade dates 09-25 → 10-01. **(2)** 2026-10-02, `true`, a brokerage session one minute old, its first trades subscription → 9 empty frames, then 138 frames of one execution each: 46 executions, each exactly three times, trade dates 09-28 → 10-01, all within 0.41 s. **(3)** and **(4)** the same session twelve minutes later, from a second socket while the first still held its subscription: `true` → no `str` frame in 12 s; `false` → no `str` frame in 8 s. **(5)** 2026-10-02, a new gateway container and a new login, the same message as (2) (`true`, the session's first trades subscription, about thirty seconds after the login; a REST `/iserver/account/trades` read reached the gateway 0.1 s before it) → no `str` frame at all in the first 65 s, not even an empty one. **(6)** the same gateway session 46 minutes later, the consumer process restarted and the gateway left up, the same message on a new socket with no other trades subscription → no `str` frame in the first 50 s. **Established:** the flag changes the shape (one batch frame against single-execution frames); `days: 1` bounded neither (1) nor (2) — both span the window `/iserver/account/trades` documents, the current day and six previous; a consumer that subscribes with `true` can still receive every execution of that window, several times, and must de-duplicate by `execution_id`. (5) repeated (2)'s conditions as far as they are known and did not repeat its result, and (6) did not either, so neither a fresh session nor a consumer restart is by itself what produces the replay; (2) stands as measured and unexplained. **Not established:** why (2) carried the week and (5) and (6) nothing — the raw log of (2) went with its container, so the order of its REST and WebSocket traffic can no longer be compared; why (3) and (4) were silent — the session's age, or the other socket's subscription; whether `utr` on one socket ends another socket's subscription. Each record carries `execution_id`, `trade_time` (UTC, `YYYYMMDD-HH:mm:ss`) and `trade_time_r` (epoch).
- **Flex: a statement day is the weekday before today (ET), holidays included.** IBKR publishes what a day's statement *includes* — "The statement cutoff time for commodities is generally 5:15 PM EST, and the statement cutoff time for securities is generally 8:20 PM EST. Any trades executed for those asset classes before the cutoff times will be reflected in your statement for the day"; "IB-JP clients have a statement cutoff time of around 6:00 AM ET" ([Client Portal statements guide](https://www.ibkrguides.com/clientportal/performanceandstatements/statements.htm), scraped 2026-09-29 via Firecrawl) — and no page states a time at which the finished statement can be retrieved (the Flex Web Service pages, the Campus glossary and the ibkrguides Flex pages were all read on 2026-09-25). Measured on the statements' own `<FlexStatement toDate>` (29 pulls, 2026-06-26 → 09-28, 08:17 → 22:09 ET): every pull came back through the weekday before its own ET date, never the same day; the Monday 07-06 pull through Friday 07-03, a US holiday — statement days are weekdays, not exchange days; a repeat request the same day returns IBKR's cached statement (same reference number and `whenGenerated`). `store.newest_statement_day(now)` is the rule and `get_trade_date_coverage`'s `stale` applies it (`release/2.2.0`, claudia_ui #72 / register F19); the rule needs no clock time and no exchange calendar.
- **`/md/regsnapshot` (Regulatory Snapshot) — permanently removed by IBKR.** Announced via the official [Web API Changelog](https://www.interactivebrokers.com/docs/web-api/changelog), dated **2026-02-11**, tagged `warning`: *"The /md/regsnapshot endpoint is no longer supported for users to query a regulatory snapshot via API."* Enforcement was not immediate — the endpoint still returned real live NBBO data (with the documented $0.01 charge) as recently as the 2026-07-08 integration baseline, and only started returning `HTTP 404: Resource not found` sometime between 2026-07-08 and 2026-07-22 (no separate changelog entry marks the exact cutover date). `get_regulatory_snapshot()` was removed from `client.py` accordingly (dead API surface, not an entitlement gap on the calling account) — see `docs/audits/live-test-log.md` run `2026-07-22-1` for the full investigation.
- **`/trsrv/secdef/schedule` — IBKR publishes three disagreeing "trading schedule" pages, and `exchange=SMART` returns an empty list.** Measured live 2026-09-16 on an authenticated gateway. **(1) The parameters.** The gateway enforces `{"error":"Bad Request: assetClass and exactly one of symbol/conid are required"}` — both together is a 400, neither is a 400. The **API Reference** ([get-trading-schedule](https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-contracts/get-trading-schedule)) documents `assetClass` + `symbol` required and **no `conid` parameter at all**, which matches the gateway; the older narrative page (`v1/endpoints/contract/trading-schedule-by-symbol`) lists **both** `conid` *and* `symbol` as *Required* — a combination that cannot succeed. A fix written from that page shipped a guaranteed 400 and was caught only by running it. `conid` does work as an undocumented **alternative** to `symbol` (265598 and `AAPL` returned the same 125 rows). **(2) A third page is a different endpoint**: `v1/endpoints/contract/trading-schedule-new` documents `GET /contract/trading-schedule`, keyed by `conid`, returning `exchange_time_zone` and a date-keyed `schedules` object — not implemented here. **(3) `exchange` decides whether you get anything, and omitting it returns the most.** Measured on AAPL: no exchange **141 rows**, `ISLAND` 125, `SMART` **0**. SMART is IBKR's smart-routing destination and the correct default nearly everywhere — `get_option_chain`, secdef strikes and the alert condition all pass it and all work, verified live the same day. This endpoint is the exception: its `exchange` means *a venue with published trading hours*, not a route, and SMART has none, so it returns an empty list rather than an error. The fixture's `trading_schedule` was that empty list until the 2026-09-17 re-capture, which dropped the `exchange` argument and recorded the 141 rows the endpoint really returns (this sentence described the empty fixture for a day after it stopped existing) — and the `get_trading_schedule` **tool** defaulted its `exchange` to SMART until 2026-09-16, so its minimal call (`symbol` is the only required input) answered `[]` for every equity (TOOL-R1). **(4) The response object.** The wire returns `id`, `tradeVenueId`, `exchange`, `description`, `timezone`, `schedules[]` — six keys, matching the API Reference exactly. The narrative page omits `exchange` and `description`. Neither page nor wire has `regularTradingHours` or `liquidHours`, which `docs/tools-reference.md` promised until 2026-09-16.
- **`PUT /fyi/notifications/{id}` marks ONE notification read, and `R: 1` is now observed.** Measured 2026-09-16 with the account holder's explicit permission — this is a write with no unmark in this package, so it had never been exercised. Three notifications all carried `R: 0`; marking one returned IBKR's documented acknowledgement `{"V": 1, "T": <ms>}`, and a re-read showed **that one at `R: 1` and the other two still at `R: 0`**. Both halves matter: `1` is the read flag (confirming IBKR's "0: Disabled; 1: Enabled"), and the write is **targeted, not global**. Until then `R: 1` had never been seen and the read branch in `claude_tools._get_notifications` rested on documentation alone (audit finding API-20). The verb and path were corrected from `POST /fyi/notifications` to `PUT /fyi/notifications/{id}` on the same audit; this run is the first confirmation that the corrected call works.

## Alerts: the detail response and the write body are different vocabularies

Measured against a live gateway (build 2023-04-24) on 2026-09-16, using a real alert created
on IBKR Mobile (`AAPL <= 1.00`, GTC; its order_id is deliberately not reproduced —
this repository is public and an order id is account data):

- `GET /iserver/account/alert/{order_id}` returns **26 top-level keys, none camelCase** —
  `order_id`, `alert_name`, `alert_message`, `condition_outside_rth`, and
  `conditions[].condition_operator` / `condition_value` / `condition_logic_bind` /
  `condition_trigger_method`. The live shape matches IBKR's documented example key for key.
- `POST /iserver/account/{accountId}/alert` documents **19 fields, none snake_case** —
  `orderId`, `alertName`, `alertMessage`, `outsideRth`, and `conditions[].operator` /
  `value` / `logicBind` / `triggerMethod`.
- **Exactly two top-level names appear in both: `conditions` and `tif`.**

`orderId` decides what the call means — "omitted or 0 creates, an existing alert id modifies
that alert" — and the detail response supplies `order_id`. Posting the detail response back
therefore reads as a *create*. `claude_tools._alert_detail_to_request` translates between the
two shapes; before it existed, `modify_price_alert` set three camelCase keys on the raw
detail response and sent the rest through untouched (audit finding TOOL-01).

### The 403 is the operator, not the body shape

This had been confounded. Alert writes were known to 403, and the explanation on record was
the `>=`/`<=` operator block — but "our body was malformed" was an equally live explanation
and nothing distinguished them.

Settled 2026-09-16: a **well-formed** body — documented shape, `orderId` present, every
required field supplied, verified against the live detail response — still returns
`HTTP 403 - Access Denied`. Body shape is eliminated as the cause. The operator block stands.

Note for anyone tempted by the obvious control (resend the same body with a non-blocked
operator, holding everything else constant): **do not run it against an alert you want to
keep.** The body carries `orderId`, so it modifies in place, and restoring the original
requires `<=` — which 403s. The alert cannot be put back.

## Response shape: several endpoints wrap the array in an object

Reading these as a bare list reports **"no data" for data that arrived** — silently, with no
error and no log. All verified 2026-09-16 against an authenticated gateway *and* against the
doc page that declares the endpoint.

**How the pages were identified.** Not by name. Every page under `v1/endpoints/` in
`llms.txt` (123) was fetched, each page's own endpoint declaration extracted, and the method
matched to the page declaring its endpoint. Matching by *name* is unsound and was caught doing
harm here: `positions-by-conid.md` and `position-contract-info.md` are both plausible names for
`get_positions_by_conid`, and the first documents `GET /portfolio/{acctId}/position/{conid}` —
a different endpoint. A fabricated control URL in the same batch returned `# Page Not Found`,
so the check could fail. Matched properly, **all 14 `Source:` URLs already in `client.py` are
correct**.

| Endpoint | Documented | Live | Effect before the fix |
|---|---|---|---|
| `GET /iserver/contract/{conid}/algos` | object, `algos: Array of objects` | `{"algos": [...]}` | 10 algos for GLD reported as none |
| `POST /pa/transactions` | object; **never a bare array** | `{"transactions": [...], "rpnl", "currency", "from", "to", "id", "nd"}` | `[]` for every account since the method was written, while IBKR returned 11 transactions |
| `GET /portfolio/positions/{conid}` | **array** (`position-contract-info.md`) | **account-keyed object**, `{"U1234567": [...], "U1234567C": [...]}` | open positions reported as none |

**The `/portfolio/positions/{conid}` divergence is real** — documented as an array, observed as
an object keyed by account id, one bucket per account holding the contract. The keys are
account ids, so no fixed key name finds them. Both shapes are accepted. *(This entry first
claimed the divergence on 2026-09-16 having checked `positions-by-conid.md` — the wrong page.
Re-checked against the page that declares the endpoint: the claim holds, the evidence did not.)*

**`POST /iserver/account/{accountId}/orders` publishes a third shape, and it is an object.**
Beside the normal array and the Alternate reply-required array, `place-order.md` documents a
bare `{"error": "We cannot accept an order at the limit price you selected…"}`. Read as a list
it became `[]`, so an order IBKR **refused for a stated reason** reached the caller as an empty
response — indistinguishable from "nothing happened", with IBKR's own words discarded, on the
one path where that matters most. `place_order` now returns it via `_as_reply_list`, the
one-element-list wrapper that already existed and was only ever applied a layer further out.
`reply_order` publishes only the array shape; `cancel_order` publishes two objects and already
returns them intact.

**Prior instances of the same class:** `get_currency_pairs` (2026-06-30, `{"currencyPairs": …}`),
`get_secdef` (2026-07-28, `{"secdef": …}`), `get_watchlists` (found live 2026-07-23, fixed
2026-08-11, `{"data": {"user_lists": …}}`). Three point-fixes and no sweep is what allowed the
next three. `tests/test_client.py::test_no_new_endpoint_silently_discards_an_object_response`
now requires any method using the bare-list fallback to name its endpoint and the evidence that
it really returns an array.

**Open:** `GET /events/contracts` returned HTTP 404 live and no page under `v1/endpoints/`
declares it. Absence from the index proves nothing on its own, so this is unverified rather
than dead; settling it needs `firecrawl_search`.

## Price alerts: the gateway rejects the two operators the API documents most

**Alerts had never been exercised end to end.** Reviewed and measured 2026-09-16 against a
live authenticated gateway.

**A body containing `>=`, `<=` or `!=` never reaches IBKR.** It comes back as an opaque
HTML `403 Error 403 - Access Denied`, with nothing in the gateway log. Measured, isolating
one field at a time:

| Body contains | Result |
|---|---|
| `>=`, `<=`, `!=` — in `operator` **or** in `alertName` | **403 HTML**, request never reaches the alert API |
| `>`, `<`, `=`, `==`, `=>`, `=<`, plain text | `500` + a real IBKR JSON validation error |

So the filter is **body-wide, not field-specific**, and it is not a permissions problem:
`DELETE /iserver/account/{acctId}/alert/{id}` — also a write — reaches IBKR and answers
`{"error":"failed to delete alert: Alert 999999999 doesn't exist"}`. Calling the documented
prerequisite `GET /iserver/accounts` first, or `tickle`, changes nothing.

**Whether the filter is the local gateway or IBKR's edge is undetermined.** `conf.yaml` sets
`proxyRemoteHost: https://api.ibkr.com`, and the gateway logs nothing for these requests.
Recorded as unknown rather than guessed.

**The consequence.** IBKR documents `operator` as an enum of `>=`, `<=`, `>`, `<`, `==`, and
its own sample body uses `"<="`. **None of the five can create an alert.** `>=` and `<=`
never arrive; `>`, `<` and `==` arrive and are refused by IBKR's own engine
(`can't recognize fix [>]`, the table below). This paragraph read "Three of the five are
usable through the gateway" until 2026-09-16 — contradicting that table twelve lines down,
and reading as though an alert could be created with `>`. It cannot. "Not blocked by the
403 filter" is not "usable".

**This is why alert writes have always "skipped".** `tests/test_client_live.py` and
`tests/test_alerts_live.py` recorded the 403 as "alert write requires trading session
permissions (CP API restriction)" and `docs/audits/live-test-log.md` carries "All 10 write
tests | SKIP (403)" on that basis. A write verb works, and the failure is payload-dependent,
so that attribution is wrong.

**The create/modify page is not where the other alert pages are.**
`v1/endpoints/alerts/create-or-modify-alert.md` returns "# Page Not Found", and no page under
`v1/endpoints/` declares `POST /iserver/account/{accountId}/alert`. The real page is
`api-reference/trading/trading-alerts/create-alert.md` (28,219 B) and is **absent from
`llms.txt`** — the case CLAUDE.md names, where the index's silence proves nothing and
`firecrawl_search` settles it. It also answers a question the archived capture could not:
`orderId` is "optional; used in case of modification and represent Alert Id", so it is the
create-vs-modify discriminator.

### Why this cannot be worked around

Measured 2026-09-16, in this order, each step ruling out the next-most-likely cause:

| Attempt | Result |
|---|---|
| Every value in IBKR's documented `operator` enum | `>` `<` `==` reach IBKR and are refused by its own engine: `{"error":"Condition #1:can't recognize fix [>]"}`. `>=` `<=` never arrive (403) |
| Other spellings — `&gt;=`, `gte`, `GE`, `5`, `A` | all "can't recognize fix" |
| JSON unicode escapes — `"\u003e="`, `"\u003e\u003d"` (no literal `>` or `=` in the raw bytes) | still 403, so the filter is not a naive byte scan of the body |
| `GET /iserver/accounts` prerequisite, then POST | 403 |
| `tickle`, then POST | 403 |
| Rebuilding the gateway image for a newer build | **pointless** — `HEAD` on `download2.interactivebrokers.com/portal/clientportal.gw.zip` returns `Last-Modified: Mon, 24 Apr 2023`. The running container reports that same build, so it is not stale: that IS IBKR's currently published gateway |

**Conclusion: the only two operators IBKR's alert engine accepts are the only two that
cannot reach it.** Price alert creation and modification are not possible through the Client Portal Gateway as published. This is an upstream defect, not a configuration
mistake, and no code change in this package can resolve it.

What this package should do about it is be honest: a `403` here means this, not "your
account lacks permission", and the alert write tools should say so rather than surfacing
an opaque gateway error.


## An order placed on IBKR Mobile can be modified and cancelled through this API

**Measured 2026-11-12** (the operator's account, gateway authenticated, register F47). The operator
placed two orders on IBKR Mobile, far from the market: a stock limit (F) and a CME future limit (ES).
Each was then **modified** (the limit moved further away) and **cancelled** through
`modify_order_and_confirm` and `cancel_order`, one Touch ID and one Gate 2 dialog per write. IBKR
accepted all four writes (`PreSubmitted` on each modify; `"Request was submitted"` on each cancel),
and its order list read each order back: the new limit, then `Cancelled`. Out of band, IBKR Mobile's
own order list showed both orders at the limit the API modify set, not working and never filled (the
operator's screenshots).

| What was read | Order placed on IBKR Mobile | Order placed through this package |
|---|---|---|
| `order_ref` on `/iserver/account/orders` | absent | `CLAUDIA-…` (the `cOID`) |
| `clientId` on `/iserver/account/orders` | **absent** | **absent** |
| `cannot_cancel_order` / `order_not_editable` on `/iserver/account/order/status/{id}`, working | `false` / `false` | `false` / `false` |
| the same, after the cancel | `true` / `true` | — (not cancelled) |
| after a modify made **on IBKR Mobile** | — | the same order id; `order_ref` still `CLAUDIA-…`; flags `false` / `false` |

- **The origin does not limit what this API can change** — at least for an order placed on IBKR
  Mobile. TWS was not in the run. The rule that an API client manages only its own orders is the
  **TWS API's**: a socket client cancels "if it was placed by you … the client ID should be the
  same", and an order made in TWS must be bound under client ID 0 (the IBridgePy article on IBKR
  Campus; IBKR's "ClientId 0 and the Master Client ID"). IBKR documents no such limit for the Web
  API.
- **`cannot_cancel_order` / `order_not_editable` follow the order's state**, `false` while it works
  and `true` once it is terminal. They are IBKR's per-order answer. Neither IBKR's Live Orders page
  nor its OpenAPI spec (v2.40.0) lists `clientId`, which is the TWS API's connection id.
  (2026-07-10 had recorded `clientId=0` on rows; on 2026-11-12 no row carried the key.)
- **A modify can raise a precaution:** the ES modify drew the account's Total Value Limit question,
  which was answered in its own dialog. A 2026-09-21 modify of an order placed through this API,
  its precaution already answered at placement, raised none. This is the difference observed, not a
  rule.
- **A futures cancel carried `manualIndicator=true`** (CME Rule 536-B), accepted. So did the
  futures modify, as IBKR's Modify Order page requires "regardless of original submission".
- **What IBKR answered.** Each modify returned `{"order_id": "<id>", "order_status": "PreSubmitted",
  "encrypt_message": "1"}`. The id was a **string**, the same id, and there was **no
  `local_order_id`**: these orders carry no `cOID`. A modify of an order placed through this
  package echoed it as `local_order_id` (claudia_ui, 2026-09-10). Each cancel returned
  `{"msg": "Request was submitted", "order_id": <int>, "conid": -1, "account": null}`, the id an
  **int**. IBKR's Cancel Order page defines `conid` `-1` and `account` `null` as "for orders that
  were immediately cancelled on request".
- **The reverse holds too.** Later the same day the operator moved, on IBKR Mobile, the limit of the
  order placed through this package. Read back through the API, it had the same order id and still
  carried its `order_ref`, so `_own_origin` still labels it ClaudIA-staged. For these two origins,
  each side changed the other's orders, and every order kept its id.

## `DELETE …/order/-1` cancels every open order, whoever placed it

**Measured 2026-11-12** (the operator's account, on the operator's word, register F51). IBKR's Cancel Order
page says "Submitting '-1' will cancel all open orders". The test:

- **Set-up:** exactly two orders working, both stocks far from the market. One was placed through this
  package (with a `CLAUDIA-` reference) and one on IBKR Mobile.
- **The request:** one `DELETE /iserver/account/{acct}/order/-1`, untagged, behind Touch ID and the cancel
  dialog. It was sent around this package's own guard, since `cancel_order` refuses `-1`.
- **IBKR answered** HTTP 200 `{"msg": "Request was submitted", "order_id": null, "conid": -1, "account":
  null}`. A single cancel answers with the order's id as an int; this one carries **`null`**.
- **Three seconds later both orders read `Cancelled`,** with `cannot_cancel_order` / `order_not_editable`
  `true`. The rows already cancelled were unchanged and no row appeared. A second read through the API
  48 s later found no working order. Out of band, IBKR Mobile's order list showed both orders not working
  and never filled (the ✕ status mark, "Filled: -- @ --"; the operator's screenshots).

So the page is right, across both origins, in one request. **This package never sends it:** `cancel_order`
refuses any id that is not a non-negative integer before Gate 1, and
`test_cancel_order_refuses_ibkrs_cancel_all_id_before_any_gate` pins that. IBKR itself returns `order_id`
`"-1"` for a bracket child it failed to place, which is why the guard matters. Not tested: `-1` with a
futures order working, which IBKR requires to carry `manualIndicator`. Record:
`docs/audits/live-test-log.md`, run 2026-11-12 (second).

## Order status carries prices IBKR does not document

`GET /iserver/account/order/status/{orderId}` returns `limit_price` on a limit order and
`stop_price` on a stop. **Neither appears in IBKR's documentation** — not in the field list,
not in the example response object, which for prices carries only `average_price` ("the
average price of execution") and `exit_strategy_display_price`.

They are real. Measured live 2026-09-04 on three resting orders: `limit_price` `'150.00'`
and `'7660.00'` on limit orders, `stop_price` `'7732.00'` on a stop with `limit_price` set
to the empty string. A STOP_LIMIT sets both. The measurement and the readback logic built on
it live in claudia_ui's `order_flow._price_readback_fields`; this entry exists because a
contributor reading only IBKR's page would find nothing and conclude the read was a mistake.

Two consumers in this package depend on it:

- `_cancel_dialog_details` reads `limit_price or stop_price` into the Gate 2 cancel dialog's
  `price` row. The empty string on a stop is why `or` is correct rather than a `None` check.
- `tests/test_readers_against_live_shapes.py` pins the endpoint's shape from IBKR's published
  example and allow-lists exactly these two keys, each entry carrying its measurement. A key
  added to that allow-list without one fails `test_every_allow_listed_key_carries_its_evidence`.

Verified 2026-09-21: the page was re-fetched (5,977 B, with a fabricated control URL in the
same batch returning 440 B `# Page Not Found`) and still documents neither field.

Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/order-status.md


## A bracket's children are auto-OCA'd onto the parent's own order id

`GET /iserver/account/order/status/{orderId}` on a bracket **child** returns **both**
`parent_order_id` and `oca_group_id`, holding the **same** value — and that value is the
**parent's own `order_id`**. `oca_group_type` reads `ReduceOnFillNonBlock`. The **parent**
carries neither field; it carries `children_order_ids` (a string — **semicolon-separated** when
there is more than one child: `"<id>;<id>"`, measured 2026-10-18 with two children attached to one
Ford parent; the 2026-09-22 reading had one child per parent, so the separator was unmeasured then).

**The live-orders feed carries the link too (measured 2026-10-18, Ford, a parent with two and
then three attached children):** each child's row in `GET /iserver/account/orders` carries
`parentId` (an **int**) equal to the parent's `orderId`, and `ocaGroupId` (an int) with the
same value; the parent's row carries neither, and `order_ref` (the `cOID` echo) sits on the
parent's row only. After the parent is cancelled its row leaves the feed; its held children were
seen both lingering as `Inactive` rows that still carry `parentId` (the first parent of the
session, ten minutes later) and gone within three seconds (the second parent) — so a reader must
accept a child whose parent is absent from the feed. Neither key is on any IBKR page. **Since
2026-10-19 the two order tools read a child's origin through `parentId`** (`claude_tools._order_origin`):
until then a ClaudIA-staged child, having no `order_ref` of its own, was labelled EXTERNAL and the model
refused to propose its cancel (claudia_ui #36 live acceptance, step 2).

**Measured live 2026-09-22** against the account holder's gateway: a read-only probe of
resting orders, no write of any kind, on **two independent brackets**, both CL futures.
Order ids, quantities and the account are deliberately not reproduced — this repository is
public, and an order id is account data.

So IBKR groups the legs for us, under an identifier this package never sends and cannot
choose. Nothing here asks for an OCA group: `_bracket_tickets` sends `cOID` on the parent and
`parentId` on each child, exactly as IBKR's bracket page documents, and `isSingleGroup` is
never set. The grouping is IBKR's own behaviour for a `parentId`-linked bracket.

### Documented after all (2026-10-18): the group's cancel rule, the child's size and TIF

Three passages of IBKR's TWS guide, read 2026-10-18, cover what this entry carried as measured
only (the field names stay on no page):

- **Order Types › One-Cancels-All:** "By default, once an order in the group fills, all other
  linked orders are canceled. If an order is partially filled, the remaining orders will be reduced
  proportionately … If an order is canceled by the client before execution, all remaining orders
  in the OCA group will automatically be canceled, but if one of the orders is rejected or
  canceled by the system, the remaining order(s) WILL NOT automatically be canceled."
  (https://www.ibkrguides.com/traderworkstation/order-types.htm). `ReduceOnFillNonBlock` is OCA
  type 3, "remaining orders are proportionately reduced in size with no block"
  (https://www.interactivebrokers.com/docs/general/order-types/complex-orders/oca-types).
- **Define Order Preset Value:** "Auto-cancel parent — for orders with a parent-child pair, check
  to have the parent order canceled when the child order is canceled" — off unless set, and no
  such field on the Web API ticket, so cancelling a child leaves the parent working
  (https://www.ibkrguides.com/traderworkstation/define-order-preset-value.htm).
- **Using the Orders Panel:** a child's "Order Quantity … can be modified to be equal to or less
  than the quantity in the Leaves status field" (H1's cousin on a working child), and "You must
  set the TIF for a child order equal to or shorter than that of the parent. Otherwise, the TIF
  of the parent order will override that of the child order" — enforced since 2026-10-18 by
  `order_confirm.child_tif_defect`, in `_bracket_tickets` and the bracket dialog
  (https://www.ibkrguides.com/traderworkstation/using-the-orders-panel.htm).

Still on no page found: what cancelling the PARENT does to its children (measured 2026-09-22
cancelled, 2026-10-18 left `Inactive`, 2026-11-06 gone from the feed with the one child read
`Cancelled` — next section), and what a PARTIAL fill of the parent does to them.

### On a CME future, market open (measured 2026-11-06)

One session on the front-month Micro E-mini S&P 500 in CME's regular hours, through claudia_ui's
bracket and attach paths (gap #36): one bracket placed 5 % below the market, one stop attached
to its working parent, the parent cancelled 4 min 44 s after placement. Nothing filled. Each
line is what IBKR returned, read out of band; order ids and the account are not reproduced.

- **A one-child bracket is accepted.** A two-ticket array — the parent with `cOID`, one profit
  taker with `parentId` — was taken as it stands. IBKR's bracket page shows the three-ticket
  form only.
- **A working parent reads `Submitted`; its held child `PreSubmitted`.** On the placement
  response, the feed and the status read alike. Every leg of the 2026-10-18/19 Ford sessions had
  read `PreSubmitted` because that market was closed, so this is the first parent placed through
  this package and read while working. The status read names the class and the root:
  `sec_type: "FUT"`, `symbol` the root, never the local symbol.
- **`outsideRTH` is reported for a futures order that set it — and `null` for one that did
  not.** The stop attached with `outsideRTH: true` read `outsideRTH: true` on its feed row and
  `outside_rth: true` on status while held. The futures parent and its profit taker, which never
  carried the attribute, read `null` on both; a stock order resting in the same book read
  `false` on its feed row. After the cancel the same stop's status read `outside_rth: null`. So
  on these futures rows `null` stood for "not set", and the cancelled order no longer reported
  what it had been set to.
- **After the parent's cancel both held children left the feed.** Status read `Cancelled` for
  the parent (`children_order_ids` empty) and for the one child read on status, the stop; the
  profit taker was not read there. Both were absent from the feed at the next read, 58 s after
  the cancel — no `Inactive` rows this time. The cancelled child's status still carries
  `parent_order_id` and `oca_group_id`.
- **One precaution reply per write.** The bracket placement drew `Confirm Mandatory Cap Price`
  (the preview had announced it in `warn`), the attached stop `Stop Variant Order Confirmation`.
- **The cancel was a bare `DELETE`** — that caller passes no `manual_indicator` yet — and was
  accepted, as every bare futures cancel counted before it (`cancel_order`). The gateway's
  request log shows the line without a query string.

Not reached that day: a fill — so a **released** child, the OCA cancel firing and a released
stop's `outsideRTH` were not measured in this session.

### Why this entry exists: H1 is per child, not a sum

*A bracket child is never larger than the parent* (H1) is enforced **per child** —
`client._bracket_tickets` compares each child with the parent and never sums them, and
`order_confirm.confirm_bracket_dialog` repeats the rule the same way. A parent of 1 with two
children of 1 therefore passes, aggregate 2 against a parent of 1. **That is deliberate. Do
not add an aggregate check.** Two independent reasons, of different standing:

- **DOCUMENTED.** IBKR's own published bracket sizes **both** children at the full parent
  quantity — 50 / 50 / 50, with no `isSingleGroup` — because that is what the shape is for: a
  full-size profit taker **and** a full-size stop on one position. `sum(children) <= parent`
  refuses IBKR's standard bracket.
- **MEASURED**, as above. The legs are mutually exclusive at the exchange, so the aggregate
  can never be working at once. That is *why* per child is the right granularity, rather than
  a convenience the code settled for.

### The standing of each field name

A contributor will check these against IBKR's documentation and find nothing, so it is
written down rather than left to be rediscovered:

| Field | Where it appears |
|---|---|
| `parent_order_id`, `oca_group_id`, `oca_group_type`, `all_or_none` | **No IBKR page.** Real but undocumented — the same class as `limit_price` / `stop_price` above |
| `allOrNone`, `isSingleGroup` | Documented, on the submit-new-order page, as **request body** fields |
| `ocaType` | Not in IBKR's Web API body spec at all |
| `minQty` | Does not exist anywhere in it |

`all_or_none` on order status is **UNVERIFIED, not disproved**: it was absent from every
response in this probe, every resting order was a CL future, and AON is not supported on
futures — so the stock case is untested. A whatif control the same day showed `allOrNone:
true` is *accepted* on a stock ticket, and the control without it was accepted too; that
proves the field is legal in the body and says nothing about whether it is retained or read
back.

### Fill quantities on order status

`cum_fill` and `total_size` are both present and both arrive as **strings**. `size` is present
too, and IBKR documents it as the **remaining unfilled** quantity — so `size` must never be
used for a fill comparison. `cum_fill` against `total_size` is the comparison that means what
it looks like. All three are in IBKR's own documented example for the endpoint, unlike the
four fields in the table above.

### What this measurement did NOT establish

Stated so neither is later cited as proven here:

- That a **full** fill of one leg cancels its sibling. The account holder reports this from
  their own trading; this probe did not reproduce it.
- What IBKR does to a sibling on a **partial** fill. Untested. `ReduceOnFillNonBlock` is
  suggestive, but reading a type name is not measuring a behaviour.

`parent_order_id` is already load-bearing in this package: `pair_bracket_response` matches a
returned child to its parent by it, because IBKR's response array is **not** index-aligned
with the submission. If that reader is ever added to `DOC_SHAPE_READERS` in
`tests/test_readers_against_live_shapes.py`, `parent_order_id` will need an entry in that
file's `_MEASURED_BUT_UNDOCUMENTED` map — this measurement is its evidence.

Sources: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/order-status.md,
https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/bracket-orders-oca-groups.md,
https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-orders/submit-new-order.md

## A bracket's reply chain: in five brackets measured, no leg was placed before the last yes

**Documented**, for one order ticket (no page read speaks of a bracket's two tickets):

- IBKR's API reference for `POST /iserver/reply/{replyId}`: `confirmed` is "Value of true
  answers the question in the affirmative and proceeds with order submission". The 200 answer
  is one of five shapes, among them another reply message ("An object containing order reply
  messages emitted against a single order ticket") and `orderSubmitError`, "Indicates that the
  order reply message or submission was not accepted", whose example body is
  `{"error": "Order not confirmed "}` (the trailing space is IBKR's).
  ([confirm-order-reply](https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-orders/confirm-order-reply),
  read 2026-12-18 through Firecrawl: 26,525 B, while a made-up address beside it answered 463 B
  of "Page Not Found".)
- The narrative page: "After sending your initial confirmation to the /iserver/reply/{replyId}
  endpoint, you may receive additional reply messages. These confirmation messages must also be
  responded to before the order will submit." It shows `{"confirmed":true}` only.
  ([place-order-reply-confirmation](https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order-reply-confirmation),
  read the same day: 1,879 B, its control 381 B.)
- IBKR's former single-page reference, kept in this repository as retrieved
  (`docs/audits/audit-evidence/scrapes/cpapi-v1.md`), said it outright: "true will agree to the
  message transmit the order. false will decline the message and discard the order." No current
  page read carries that sentence, and none says what a no does to a bracket.

**Measured live 2026-12-18**, on the account holder's gateway and by the account holder, through
this package's bracket placement behind both gates: five brackets of one parent and one child,
four on Ford (one before the open, three in regular hours) and one on the ES future (the March
2027 contract). Every parent was a BUY of 1, every order a DAY order. Order ids and the account
are not reproduced. The question was the 2.2.0 review's: when a question later in the chain is
answered no, has IBKR already placed the parent?

| Bracket | IBKR's questions in order, and the answer given | Held by IBKR afterwards |
|---|---|---|
| Ford: BUY limit 20% under the market, SELL stop child | one reply, opening with the stop's disclosure ("Stop Variant Order Confirmation"): **yes** | both legs, returned together in the answer to that yes: parent `Submitted`, child `PreSubmitted` |
| the same, market open | one reply, the stop's disclosure and "Confirm Mandatory Cap Price" together: **no** | nothing |
| Ford: BUY limit 4% above the ask, SELL stop child | the BUY's own question, alone ("… price exceeds the Percentage constraint of 3%."): **no** | nothing |
| the same | that question: **yes**; then a reply opening with the stop's disclosure: **no** | nothing |
| ES: BUY limit 5% under the market, SELL limit child 1% above | the BUY's own question ("… value estimate of 349,700 USD exceeds the Total Value Limit of 100,000 USD."): **yes**; "Confirm Mandatory Cap Price": **yes**; the SELL's own question (the same sentence, 371,800 USD): **no** | nothing |

What the table rests on:

- **A yes that was not the last was answered by the next question**: one entry carrying a reply
  `id` and no order id. The package's audit log keeps the key names of all eight questions: `id`,
  `isSuppressed`, `message`, `messageIds`, `messageOptions`, and on four of them
  `defaultSuppressionOption` and `isSuppressible`. Nothing in a reply says whether another
  question will follow it. And every answer that held a question held ONE entry for the two
  tickets together, not one entry per ticket.
- **A no was answered `{"error": "Order not confirmed "}`**, the body the API reference gives as
  its example, returned as a success body, whichever question the no was given on.
- **After a no, IBKR answered that no order exists.** Each refused bracket was read three times
  over 50 to 56 seconds. `/iserver/account/order/status/{id}` answered 503 "Order <id> is not
  found" for both legs from the first read on. A cancel of one such row, the morning's refused
  Ford parent, answered HTTP 400 `{"error":"OrderID <id> doesn't exist"}`. After the three
  afternoon refusals the look counted no execution on Ford or ES dated that day in
  `/iserver/account/trades`: zero each time, so that count had no positive case that day, and
  the morning's refusal was not read there. The fourth line is the strong case: a BUY limit above
  the ask in regular hours would have been executed at once had IBKR placed it at the yes. On
  the fifth, a placed parent would have read `Submitted` with a 200 status read, as the first
  line's parent did.
- **Both legs of a refused bracket stay listed.** `/iserver/account/orders` shows them as rows
  with status `Inactive`, each with an `orderId` of its own, the parent with its `order_ref`, the
  child with `parentId`; `filledQuantity` read 0.0 on each. The rows of the 09:37 ET refusal were
  still listed at 13:49 ET the same day.

So the reply dialog's sentence for a new order, "CANCEL: the order is not placed"
(`order_confirm`), held in these four refusals, at whichever question the no was given, and it
is unchanged. Its other sentence, "CONFIRM sends the order", describes the last question: on the
three earlier questions answered yes that day, the yes sent no order and IBKR asked again.

**What a consumer sees after a refused bracket:** `get_live_orders()` returns the two `Inactive`
rows, since that status is deliberately not among `IBKRClient._TERMINAL_STATUSES`: IBKR's own
definitions of `Inactive` include an order "not yet activated or transmitted", which can still
become working (the comment above that constant quotes both definitions). For these rows IBKR
answered "not found" to every status read and "doesn't exist" to the one cancel tried, and
`get_order_status` raises on that 503 with IBKR's sentence (the entry on that 503, near the top
of this file).

**Not established:**

- Whether such a row can be transmitted from another IBKR front end (TWS, IBKR Mobile, Client
  Portal), or changes status later. The rows were read through this API only.
- A reply that carries one leg already placed beside a question for the other. Not seen in these
  five.
- The legs' state while a question waits for its answer: nothing was read between a question and
  its answer. Both legs had an `orderId` by the first read after a no, also when the no was given
  on the first question.
- A question never answered (the process ending after a yes, or the no's own request failing),
  and a question answered late (the narrative page: "Submitting other orders or other requests
  will cancel the order and attempts to acknowledge the reply will result in a 503 error").
- A no with the market closed: every no was given in regular hours.
- A SELL parent, a quantity other than 1, a TIF other than DAY, more than one child, other order
  types and instruments. The cancel was tried on one row only.
- How long the `Inactive` rows stay listed.

Evidence, on the account holder's machine:
`claudia_ui/docs/plans/probes/2026-12-18-s1-finding-3-live-look/` (`READING.md`; the outputs of
the five runs and of the two cancels; the questions' key names from the audit log; the pages as
read).
