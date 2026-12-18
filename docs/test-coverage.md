# Test Coverage — ibkr_core_mcp

**3,324 unit tests · 103 integration tests (3,427 total) · 92% line coverage (non-integration)** — counts and the total coverage taken 2026-11-12 on `release/2.2.0` with the commands below (the two tests of register F47's fix, the two of F51's and F4's continuous-contract line added); the counts were taken again the same day after the seven tests of the option-total fix on the Gate 2 dialogs, the ten of `scripts/check_env_drift.py` and the one that holds CI's weekly test run, and the coverage figure was not re-measured for those eighteen; the per-module figures further down were not re-measured that day (last measured 2026-11-07, and the package has changed since). The counts were taken again after the seven tests of the human-gate guard's first change (six in its own file, one that checks the security mark), and again after the seven of its second (three for its stand-ins answering a read and refusing a call or a class built on it, one for its setup, two for its dunder rule, one for what a conftest may import), and again after the three of its third (one that the doors are shut while the root conftest is imported, one that a second session in one process shuts them again, one that a stand-in made without its `__init__` still refuses a call); coverage was not re-measured for any of them. They were taken once more on 2026-11-17 after the 37 tests of `tests/security/test_sandbox_cold_path.py`, again without re-measuring coverage, then after the ten tests that freeze the sandbox's builtins and RestrictedPython's minimum, likewise, and after the 39 tests of the refusal of `import` statements, likewise. They were taken again on 2026-11-18 after the 16 tests of `tests/security/test_run_changing_environment.py` (register F59), likewise, and on 2026-11-27 after the four of feedback A9 (three in `tests/test_config.py`, one in `tests/test_gateway_cli.py`), likewise, and on 2026-11-28 after the 21 of feedback A8 (17 in `tests/test_client.py`, two in `tests/test_rate_limiter.py`, two in `tests/security/test_order_write_boundary.py`), likewise, and on 2026-11-29 after the 21 of `tests/security/test_image_scan_accepted_findings.py` (the gateway image scan's accepted findings), likewise, and again that day after the seven more in that file that hold the scan job blocking, likewise, and on 2026-11-30 after the 21 of the closed tool schemas (six in `tests/security/test_tool_input_validation.py`, 15 in the new `tests/security/test_tool_schema_strictness.py`), likewise, and again that day after the 25 of the sign-in and the protocol stream (16 in the new `tests/security/test_drive_sign_in.py`, nine in the new `tests/security/test_protocol_stream.py`), likewise, and on 2026-12-01 after the two of that change's review (the server's logger under `python -m`, the SSE token's line), both in `tests/security/test_protocol_stream.py`, likewise, then after six more of that review in `tests/security/test_drive_sign_in.py` (a token file that cannot be read as a token, four cases; the sign-in command over one; the command exporting nothing of the `.env`), likewise, and on 2026-12-02 after the 27 of `ClaudeToolkit.execute`'s schema step, all in `tests/security/test_tool_input_validation.py`, likewise, and again that day after the 65 of the string kinds, all in `tests/security/test_tool_schema_strictness.py`, likewise, and after the 42 of the review step, all in `tests/security/test_tool_review.py`, likewise, and after the 15 of offered tools, all in `tests/security/test_tool_subset.py`, likewise, and after the 11 of the tool-call limit, 10 in `tests/security/test_tool_call_limit.py` and 1 in `tests/security/test_documented_controls.py`, likewise, and after the 16 of the review's first fix, all in `tests/security/test_tool_schema_strictness.py`, likewise, and after the 2 of its fourth fix, in the same file, likewise, and on 2026-12-05 after the four of a restart Docker cannot do (feedback B6), all in `tests/test_gateway_session.py`, likewise, and on 2026-12-06 after the nine of the deferred-loss figure (feedback A4), all in `tests/test_flex_dataset.py`, likewise, and again that day after the twenty-nine of the front-month rule's public name (feedback A5), all in `tests/claude_tools/test_market_data.py`, likewise, and again that day after the twenty-one of the attach dialog on a future (feedback A2), seventeen in `tests/test_client.py` and four in `tests/test_order_confirm.py`, likewise, and on 2026-12-07 after the seven of a question whose own Touch ID is not passed (feedback A3), six in `tests/test_client.py` and one in `tests/test_audit.py`, likewise, and again that day after the seven of Gate 2's own failure type (feedback A6), six in `tests/test_order_confirm.py` and one in `tests/test_audit.py`, likewise, and on 2026-12-11 after the four of a Flex statement stored in the Flex dataset only, all in `tests/test_flex_query.py`, likewise, and again that day after the four of the refusal reason's redaction, all in `tests/security/test_error_redaction.py`, likewise, and again that day after the three of the Flex tools saying when a statement was not stored, two in `tests/claude_tools/test_flex.py` and one in `tests/test_flex_query.py`, likewise, and again that day after the three of `verify_flex_import` comparing every file and a refused pull left unverified, two in `tests/claude_tools/test_flex.py` and one in `tests/test_flex_query.py`, likewise, and again that day after the four of the guard on the legacy trades table, all in the new `tests/test_legacy_trades_table.py`, likewise, and again that day after the three of the legacy trades methods' deprecation (F-a), all in `tests/test_store.py`, likewise, and again that day after the one of a database refusal's traceback (review finding 10), in `tests/test_flex_query.py`, likewise, and again that day after the five of the "not a statement" kind (review finding 6), one in `tests/test_flex_import.py`, two in `tests/test_flex_query.py`, one in `tests/claude_tools/test_flex.py` and one in `tests/security/test_error_redaction.py`, likewise, and again that day after the two of `sync_flex_archive` naming the Drive file and giving its fix (review findings 7 and 8), one in `tests/test_flex_query.py` and one in `tests/claude_tools/test_flex.py`, likewise, and again that day after the three of a file refused at pull (review finding 1), two in `tests/test_flex_query.py` and one in `tests/claude_tools/test_flex.py`, likewise, and again that day after the eleven of the one Flex parse (review finding 2), ten in `tests/test_flex_query.py` and one in `tests/claude_tools/test_flex.py`, less the seven of the old parser that file no longer holds, likewise, and on 2026-12-12 after the one of a gateway image build pulling its base image and skipping the build cache, in `tests/test_gateway.py`, likewise, and again that day after the two of `--security-opt no-new-privileges` (the `docker run` command, and a container made without it recreated), both in `tests/test_gateway.py`, likewise, and again that day after the three of the image's own non-root user (the last `USER` before `ENTRYPOINT`, the account's explicit ids, the two folders it owns), all in `tests/test_gateway.py`, likewise, and on 2026-12-17 after the seventeen of a Touch ID refused on `place_order_and_confirm` or `modify_order_and_confirm` leaving its audit record (the review of the order path, finding 1; two of them hold what the review of that fix found unheld), nine in `tests/security/test_order_write_boundary.py` and eight in `tests/test_audit.py`, likewise, and again that day after the five of the Drive folder and manifest lookups in `tests/test_cache.py` (their first unit tests, which came with the type-check fix for mypy 2.5.0), likewise, and on 2026-12-18 after the twelve of the base image's unused service manager, which the `Dockerfile` now removes (the line itself, the check accepting an image that removes it, and ten planted faults, three of them from the change's own review), all in `tests/test_gateway.py`, likewise, and again that day after the twenty-three of an attach reading its parent a second time, after the dialog, and sending nothing when it stopped working, changed or could not be read (the review of the order path, finding 4; one of them holds what a deliberate break of the fix showed unheld, a change of order type alone, and eight what the review of that fix found unheld or wrong), twenty-two in `tests/test_client.py` and one in `tests/test_audit.py`, likewise. The history of this figure is in `git log` and the CHANGELOG, not here.

> **These numbers were 30% wrong for eight days.** The file read 1,008 / 93 / 1,101 / 85% from
> 2026-09-08 while the tree had grown to 1,459 unit tests across 26 commits, and **12 of 28
> per-module figures had drifted**. The file's own rule — "do not edit these numbers by hand;
> re-run the commands below" — was correct and nobody ran them. Two of the drifts were caused
> by the release-readiness audit itself: `indicators.py` fell out of the 100% table (its DATA-01
> fix added two early returns with no test) and `models.py` dropped 99% → 95% (`IBKRResponse`'s
> `items()`, `values()` and `.raw` had none either). Both are pinned now and both are back.
> Re-measured after that: `indicators.py` 100%, `models.py` 98%.
>
> **And they drifted again, in one day.** On 2026-09-17 the headline still read 1,459 / 100 /
> 1,559 while the tree held **1,523 / 102 / 1,625** — the audit's own sessions had added 64
> unit tests since. Coverage was the only one of the four that held, at 87%. The rule above
> was right twice and followed neither time, so the counts are now machine-checked:
> `tests/test_config_docs_consistency.py` collects the suite and fails if this headline
> disagrees — and the guard counts itself, so adding it moved the figure from 1,523 to
> **1,524** and the first run of it failed on exactly that. The file now counts a tree
> that includes the thing counting it. A number a human must remember to update is a number that will be wrong (DOCB-R1).
>
> **And then the guard did its job.** The API-11 typing work later the same day took the
> tree to **1,624 / 102 / 1,726** and coverage from 87% to **89%**, and the headline was
> red on the first run rather than eight days later. `models.py` went 98% → 99% and
> `client.py` 81% → 86%, both because 29 methods' return paths are now driven against
> captured live responses. `client.py`'s row had also been carrying two contradictory
> figures — "the tested 74%" inside a row headed 81% — from two different runs; one now.

Run: `pytest -m "not integration"` · Integration only: `pytest -m integration` (requires live gateway)

**How to re-measure.** `pytest-cov` is *not* installed in this venv, so `--cov` flags fail
with `unrecognized arguments`. The `coverage` package itself is present — drive it directly:

```bash
# The pipe into grep is a COUNT, not a gate: it returns grep's status, so a collection error
# would yield a quietly wrong number. Capture pytest's own status first (CLAUDE.md, "No gate
# command may be piped").
pytest --collect-only -q -m "not integration" -p no:cacheprovider > /tmp/u.txt; echo "exit=$?"
grep -cE '^tests/.*::' /tmp/u.txt                                        # unit count
pytest --collect-only -q -m integration -p no:cacheprovider > /tmp/i.txt; echo "exit=$?"
grep -cE '^tests/.*::' /tmp/i.txt                                        # integration count
coverage run --source=ibkr_core_mcp -m pytest -m "not integration" -q; echo "exit=$?"
coverage report -m
```

> **Note on the previous reading.** This file carried `~83%` from 2026-07-30 with an explicit
> caveat that it was a floor, never re-measured, because `pytest-cov` was missing. The direct
> `coverage run` above settles it at **85%** — so the floor held. The per-module figures below
> were re-measured in the same run; several had drifted by 1–9 points in both directions
> (`client.py` 64% → 74%, `cache.py` 59% → 51%).

Live integration test log: [`docs/audits/live-test-log.md`](audits/live-test-log.md)

---

## 100% Coverage (no gaps)

| Module | Notes |
|---|---|
| `analytics.py` | All metric functions including all zero/empty edge cases |
| `config.py` | Config dataclass and validation |
| `exceptions.py` | Exception hierarchy |
| `gateway/__init__.py` | Re-export only |
| `flex_schema.py` | **Generated** by `scripts/audit_flex_xml.py` — column definitions only, no logic |
| `gdrive_auth.py` | Google Drive OAuth token helper (27 statements) — pure logic, no live Drive call |
| `indicators.py` | All technical indicator functions |

---

## Near-complete (90%+) — remaining lines documented below

| Module | Coverage | Uncovered lines | Reason |
|---|---|---|---|
| `local_browser.py` | 95% | 161–162, 184, 486–487, 586, 792, 1083, 1190–1196, 1200 | Unparseable IP literal from DNS resolution (`ValueError` continue branch in `is_private_host`), and interactive `create_profile` / CLI paths that need a real TTY and a real browser — covered live, not by unit tests. |
| `flex_import.py` | 90% | 180, 232–236, 240–241, 269, 273–274, 279–283, 340 | Type-coercion failure branches (`INTEGER`/`REAL` attributes that IBKR has never emitted as non-numeric), the unparseable-date raise in `normalise_datetime`, the blank-`execId` skip and unparseable-timestamp warning in the live-fill path, and the `counts()` accessor. Every one is a defensive branch against IBKR changing a format — the raising behaviour is deliberate (see `flex_import.py`'s refusal-on-unknown-attribute contract), so these fire only on a schema change, which is exactly when you want them loud. |
| `flex_store.py` | 97% | 126, 134 |
| `models.py` | 99% | 100, 337, 1000 | Three defensive branches: the non-dict input path in `IBKRResponse._keep_raw_payload`, the `return data` fallback in `AccountSummary._reduce`, and `json_default`'s raise for an object that is neither a model nor JSON-native. IBKR sends a dict on every endpoint captured, so none has a known real-world trigger. |
| `human_auth.py` | 98% | 101 | macOS `LocalAuthentication` import — requires Touch ID hardware; not unit-testable |
| `store.py` | 95% | 449, 506–509, 513–516, 520–522, 537–540, 885 | Market-calendar exchange-loader edge branches and a catastrophic-exception fallback in `get_market_calendar_context` — exercised paths cover all known failure modes; the coverage report's `flex_trade` branch (A7) is covered in full |
| `flex_dataset.py` | 99% | 161–162, 581 | `_num`'s fallback for a value `float()` refuses (the writer stores numbers or NULL, never text) and `realised_series` skipping a NULL day, which `BETWEEN` never matches — both kept for the type, not for data the writer produces |
| `flex_sync.py` | 97% | 131, 133, 230–232, 287 | `DatasetValidity.summary` on an empty and on a passing dataset (no caller in this package reads either sentence), a `DatabaseError` after the fingerprint's open succeeded (a damaged file read as a table), and a naive `imported_at` — each a defensive branch of a never-raise reader |
| `redaction.py` | 91% | 99–100, 137 | Listed for the first time (2026-09-30): `collapse_home`'s fallback when no home directory resolves, and `redact_error`'s truncation of a message over the limit |
| `rate_limiter.py` | 98% | 368–369 | Non-429/503 HTTP error body-preview formatting inside `with_retry` — requires a live gateway response with a non-retryable status |
| `__init__.py` | 92% | 64–65 | Optional-dependency import guard (module absent from environment) |
| `auth.py` | 93% | 81, 142–143 | `browser_cookie3` import and cookie-apply path — requires a real installed browser's cookie store |
| `pinescript.py` | 90% | 143–144, 232, 234, 236, 239 | KeyError in template `.format()` (only triggers if a template variable is missing from a custom indicator dict — not reachable via public API); timeframe-inference edge cases for sub-1-minute and multi-day intervals |
| `web_scraper.py` | 95% | 88–89, 229, 427, 562–563, 584–585, 648–649 | Retry-After parse fallback, a 4xx branch in `_raise_for_status`, and Drive error paths in `WebDocsStore` (upload/manifest failures). The old `crawl()` pagination branches are gone with the method itself (2026-07-30). |
| `gateway/manager.py` | 96% | 193–194, 200, 558–559, 574, 580–581 | Moved up from the low-coverage table (73%) on 2026-10-13, when the login window's tests (register F44) reached `open_login_page()` and the login half of `startup()`; `container_exists` is reached since 2026-11-07, by the container-reuse tests (register F43). Left: Docker Desktop failing to launch and the poll's sleep in `ensure_docker_running`, and `startup()`'s fast path, container start and a gateway that never answers — each needs Docker, or a scenario no test drives. |

---

## Expected low coverage — live external dependencies or subprocess execution

These modules are fully functional but read as low-coverage for reasons other than missing tests: most
require live infrastructure to unit-test meaningfully; `backtest.py` is a different case — its logic runs
inside a spawned child process, invisible to single-process coverage instrumentation.

| Module | Coverage | Why low |
|---|---|---|
| `backtest.py` | 88% | Uncovered: 34–36, 50–55, 138–139, 159–186, 298. Most of this is *not* actually untested: `_write_guard`, `_sandboxed_getattr`, and all of `_execute_in_subprocess` (lines 34–36, 50–55, 159–186) run inside the sandboxed strategy's `multiprocessing.Process` child (see `docs/plans/archive/infrastructure/2026-07-15-backtest-sandbox-subprocess-isolation-design.md`) — `coverage.py`'s default single-process instrumentation can't see code executing in a different OS process, even though the same 20 tests that exercised this logic pre-rewrite still exercise it today. Verified with multiprocessing-aware coverage (`COVERAGE_PROCESS_START` + `concurrency=multiprocessing`, a one-off local check, not wired into CI): real line coverage is ~92%. The two lines that are genuinely untested even under that measurement: `_terminate_then_kill`'s SIGKILL-escalation branch (138–139 — reached only if a killed process is somehow still alive after the SIGTERM grace period) and the success-path reap safety net (298 — reached only if the child is somehow still alive moments after a successful `send()`), both rare defensive branches with no deterministic trigger. |
| `cache.py` | 76% | GDrive API operations (upload, download) require live OAuth tokens and Drive access; their error paths are exercised in integration tests only. The store backup (`upload_account_sqlite`: the WAL-consistent snapshot and the sweep of stranded ones) is unit-tested since 2026-10-01, with the Drive call replaced, and so are the two folder lookups and the manifest download since 2026-12-17 (63% before their five tests; measured that day with `coverage run` on the unit suite). |
| `mcp_server.py` | 82% | SSE transport wiring (`uvicorn`, `starlette` app/routes) and MCP protocol request handlers exercise the full tool chain — require a live IBKR gateway + MCP client. Tested integration-only. |
| `client.py` | 89% | IBKR Client Portal REST API endpoints — all require a running gateway at `localhost:5055`. Tested live via integration tests. The tested share covers shared infrastructure: auth, request signing, pagination math, error handling, retry logic — and, since the API-11 typing work, the return path of 29 methods driven against captured live responses. (This row carried a second, contradictory figure — "the tested 74%" beside a headline of 81% — from two different runs; one number now.) |
| `_order_dialog.py` | 96% | macOS AppKit modal dialog subprocess — the core's own `NSWindow` run with `runModalForWindow_`, one layout at every height since 2026-11-07 (claudia_ui #111; an `NSAlert` until then), its timer in `NSModalPanelRunLoopMode` (Gate 2's actual display code, split into its own process — see the pyobjc/Tahoe/Python 3.14 spurious-auto-confirm workaround) — the layout, the click → code chain and the tokens are unit-tested through a fake AppKit (buttons found by title); the real display is the live look |
| `order_confirm.py` | 97% | AppleScript `display dialog` fallback path and countdown-tick internals — require a running display/event loop; macOS only |
| `flex_query.py` | 85% | `import_from_file` (reads a real file), `sync_archive_from_drive`, and `_archive_and_log` (require live GDrive) are integration paths. All error-handling paths (`_send_request`, `_get_statement`) are 100% unit-tested; `_parse_trades`, listed here until 2.2.0, is removed (review finding 2). `_archive_and_log` verified live 2026-06-26 (see below). |
| `streaming.py` | 95% | The real `websockets.connect` open needs a live gateway; everything after it — `connect()`'s handshake wait, `listen()`'s handshake buffer, `disconnect`, the parsers — is driven against a socket double that drops any send before it has delivered `sts` (F5, 2026-09-29). The 16 uncovered lines are `subscribe`/`unsubscribe`'s `smd`/`umd` wire strings and the parsers' error branches (an unparseable price, volume, conid or record). |
| `claude_tools.py` | 93% | The untested 7% is live tool handlers that call `IBKRClient` methods and require a running IBKR gateway, plus a few defensive branches. Pure functions (`_parse_live_trades`, `_format_coverage`, tool definitions and routing) are fully tested. |

---

## What the unit tests specifically lock down

These are the load-bearing paths with regression tests. Editing any of them will fail specific named tests.
The counts in the tables below are collected test ids matching each name prefix, measured
2026-09-17 — four of them had drifted (10→9, 9→2, 3→2, 4→5) since they were last typed.

### Data integrity

| Path | Tests |
|---|---|
| `_parse_live_trades` — required fields, side normalization, commission sign | `test_parse_live_trades_*` (9 tests) |
| `_trade_list` — the list `fetch_trades`/`import_from_file` return, from the Flex import's own parse (review finding 2): the ten keys of each `<Trade>`; a trade with no buySell listed; one with no dateTime stored and left out, with a warning | `test_the_returned_list_carries_*`, `test_a_trade_the_old_parser_left_out_*`, `test_a_trade_with_no_dateTime_*` |
| `FlexArchiveResult.trade_count` — a statement the Flex import cannot parse lists nothing and keeps its count (3 tests); no count for a payload that is not a statement (2 tests); a statement read but not stored keeps its list; a broken file does not end the Drive sync; the sync line counts what IBKR sent | `test_a_statement_the_flex_import_refuses_*`, `test_a_payload_that_is_not_a_statement_has_no_trade_count`, `test_a_statement_read_but_not_stored_*`, `test_sync_archive_from_drive_reports_a_broken_file_*`, `test_sync_flex_trades_counts_what_ibkr_sent_*` |
| `get_trade_date_coverage` — gap detection boundary (45d = no flag, 46d = flagged) | `test_coverage_gap_*` (2 tests) |
| `get_trade_date_coverage` — `request_from/to` excludes trade dates themselves | `test_coverage_gap_request_range_excludes_trade_dates` |
| `get_trade_date_coverage` — the `stale` flag: IBKR's `toDate` against the weekday before today (ET); the empty store's full key set | `test_newest_statement_day_*`, `test_a_store_*`, `test_friday_s_statement_*`, `test_the_verdict_reads_the_statement_s_to_date_*`, `test_without_the_nav_table_*`, `test_an_empty_store_returns_the_full_key_set`, `test_day_counts_use_the_et_date_of_now` (19 collected) |
| `_format_coverage` — gap instructions rendered, stale note rendered | `test_format_coverage_*` (3 tests) |
| `extract_execution_ids` — returns (unique_ids, raw_count); blank tradeID counted in raw but not unique; within-file duplicate detected | `test_extract_execution_ids_*` (2 tests) |
| `verify_flex_import` — all present (hash match), missing records, the Flex dataset and not the legacy table, manual pre-validated, a manual archive the dataset does not hold, a refused statement whose hash matches, a file refused at pull, no Drive, no files | `test_verify_flex_import_*` (9 tests) |
| `log_flex_import` / `get_flex_import_entry` / `mark_flex_import_verified` — manifest CRUD | tested via `test_verify_flex_import_*` (mock store) |

### IBKR error handling (regression guard for real incidents)

| Path | Tests |
|---|---|
| Error 1001 (rate limit) — message includes "rate limit" and "5 minutes" | `test_send_request_error_1001_*` |
| Error 1025 (lockout) — message includes "1025" and "regenerate" | `test_send_request_warn_1025_*` |
| Unknown Fail/Warn error codes — not silently swallowed | `test_send_request_fail_unknown_*`, `test_send_request_warn_unknown_*` |
| URL allowlist — non-IBKR URL rejected | `test_send_request_rejects_non_ibkr_url` |

### Market calendar

| Path | Tests |
|---|---|
| All 20 exchanges load in `holidays_by_exchange` | `test_market_calendar_all_20_exchanges_loaded` |
| `cme_open_nyse_closed` non-empty, contains MLK Day | `test_market_calendar_cme_open_nyse_closed` |
| Futures block has note, maintenance_break_ct, all product groups | `test_market_calendar_futures_block_structure` |
| Process-level cache returns same object on second call | `test_market_calendar_process_cache_returns_same_object` |
| Cache key is `(date_str, exchanges)` — clearing forces recompute | `test_market_calendar_cache_key_is_date_and_exchanges` |
| Bad exchange code skipped, others still load | `test_market_calendar_bad_exchange_skipped_gracefully` |
| XSAU Friday is not a trading day (Sun–Thu week — 95 "holidays" is correct) | `test_xsau_friday_is_not_a_trading_day` |
| Grains close at 1:20 PM CT, not 4 PM (shorter than financial futures) | `test_futures_schedule_grains_shorter_hours` |

### Model alias normalization (IBKR API field name variants)

| Path | Tests |
|---|---|
| `Contract`: `secType`, `con_id`, `companyName` aliases | `test_contract_normalizes_*` |
| `Order`: `orderId`, `ticker`, `totalSize`, `orderType` aliases | `test_order_normalizes_ibkr_field_aliases` |
| `AccountSummary`: nested `{"amount": x}` dict and raw scalar both parse | `test_account_summary_parses_*` |

### Analytics edge cases

| Path | Tests |
|---|---|
| `sortino` with no negative bars → 0.0, not ZeroDivisionError | `test_sortino_no_negative_returns_is_zero` |
| `cagr` with empty series → 0.0 | `test_cagr_empty_series_returns_zero` |
| `calmar` with zero drawdown → 0.0 | `test_calmar_zero_drawdown_returns_zero` |
| `avg_win_loss_ratio` all-zero pnl → 0.0 (not inf) | `test_avg_win_loss_ratio_all_zero_returns_zero` |
| `avg_win_loss_ratio` with losses → correct ratio | `test_avg_win_loss_ratio_with_losses` |

### Backtest safety boundaries

| Path | Tests |
|---|---|
| Code exceeds `_MAX_CODE_LEN` → `BacktestSyntaxError` | `test_code_length_limit_raises` |
| Strategy omits `df['signal']` → `BacktestRuntimeError` | `test_missing_signal_column_raises` |
| An allowed operation whose C code asks for an import runs in a fresh child (18 kinds) | `test_an_allowed_operation_runs_in_a_fresh_child` |
| The numpy vocabulary, generated from the allowlists, runs in one fresh child | `test_the_numpy_vocabulary_runs_in_one_fresh_child_without_an_import_it_cannot_get` |
| A strategy that holds an `import` statement is refused before it is compiled, in a sentence (4 forms through the real child; `run_backtest`; the tool layer) | `test_a_strategy_that_holds_an_import_statement_is_refused_in_words_a_model_can_act_on`, `test_sandbox_cannot_import_os`, `test_run_backtest_import_refusal_reaches_llm_whole` |
| The child answers a refused strategy once and runs nothing of it; the check runs in the child and the parent parses nothing | `test_the_child_answers_once_and_runs_nothing_of_a_strategy_it_refuses`, `test_the_check_runs_in_the_child_and_the_parent_parses_nothing` |
| The first `import` statement is found wherever it stands (16 forms); source without one (8 forms) is none of the check's business | `test_the_first_import_statement_is_found_wherever_it_stands`, `test_source_without_an_import_statement_is_none_of_the_checks_business` |
| Source the parser rejects, whatever it raised, is left to `compile_restricted`, and a syntax error is still answered in its words; the check shows none of the parser's warnings | `test_the_check_has_no_line_to_report_for_source_the_parser_rejects`, `test_whatever_the_parser_raises_the_check_has_no_opinion`, `test_a_lone_surrogate_is_left_alone_like_any_other_objection_of_the_parser`, `test_an_import_beside_a_syntax_error_is_answered_by_compile_restricted`, `test_the_check_shows_none_of_the_parsers_warnings` |
| The names the refusal says are provided are the sandbox's own | `test_the_names_the_refusal_promises_are_in_the_sandbox` |
| An `import` statement that runs is still refused (5 forms); every builtin is RestrictedPython's own object | `test_an_import_statement_in_strategy_code_is_still_refused`, `test_strategy_frames_resolve_builtins_in_restrictedpythons_safe_set_and_nothing_else` |
| A module the sandbox has not loaded is refused by name | `test_a_module_the_sandbox_has_not_loaded_is_refused_in_words_that_explain_themselves` |
| Strategy code cannot reach the object that carries the import service (5 forms at compile time; the attribute guard) | `test_strategy_code_cannot_name_its_way_to_the_builtins_object`, `test_the_attribute_guard_refuses_the_service_even_on_the_builtins_object` |
| The builtins a strategy can name are a frozen list; a name RestrictedPython adds stays out, one it removes leaves, and either turns a test red | `test_sandbox_builtins_are_exactly_the_documented_set`, `test_restrictedpython_ships_no_builtin_this_project_has_not_reviewed`, `test_a_builtin_restrictedpython_adds_does_not_reach_strategy_code`, `test_a_builtin_restrictedpython_removes_leaves_the_sandbox_and_breaks_nothing` |
| `bytes`, `reversed`, `sorted`, `tuple` and `zip` are not available to a strategy | `test_the_builtins_that_iterate_in_c_are_not_available_to_a_strategy` |
| RestrictedPython's declared minimum is 9.0, with no ceiling | `test_the_declared_restrictedpython_floor_is_9_with_no_ceiling` |

---

## Live integration tests (verified against real IBKR + GDrive)

These paths cannot be exercised in unit tests. Verified manually against a live account.

| Path | Date | Result |
|---|---|---|
| `fetch_trades` → `_archive_and_log` → Drive upload → `log_flex_import` | 2026-06-26 | `flex_UXXXX699_2026-06-26_4997140278.xml`: trade_id_count=161, raw_trade_count=161, source=auto, verified_at set at import time |
| `verify_flex_import` — hash match path (auto file, hash unchanged) | pending | — |
| `verify_flex_import` — manual file pre-validated path | pending | — |
| `sync_archive_from_drive` — full Drive XML re-import | pending | — |

---

## Running coverage locally

```bash
# Unit tests only (no IBKR gateway needed)
pytest -m "not integration" --cov=ibkr_core_mcp --cov-report=term-missing

# Full suite (requires live IBKR gateway at localhost:5055)
pytest --cov=ibkr_core_mcp --cov-report=term-missing
```
