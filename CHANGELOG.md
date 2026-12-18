# Changelog

All notable changes to `ibkr_core_mcp` are documented here.

Format based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).
Versioning follows [Semantic Versioning](https://semver.org/).

---

## [Unreleased]

**Register F45, step 1 (2026-11-09) — the gateway session owner begins its move into this
package, reads only.** Seven commits, each with the four gates green: door 6 in the test
suite (no unit test starts `docker`, `open` or `caffeinate`), one loopback pin for every
certificate-exempt call held by test, `gateway/preflight.py` (the readings and the verdict rule),
`gateway/manager.read_login_events` (the gateway's own log, in-container, constants only),
invariant 13 (the model layer never reaches the gateway package), the command line
(`python -m ibkr_core_mcp.gateway preflight | diagnose`) and `startup()`'s gate, then the
documents. The entries live in their sections below — *Added* (the module, the log read, the
command line), *Changed* (`startup()`), *Security* (door 6, the pin, invariant 13). No session
write entered the package in step 1; step 2 brings the owner (`gateway/session.py`), the reset
guard inside `start()`, `up`, `reset`, `keepalive`, and the two deprecations. Design and review:
the consumer's `docs/plans/2026-11-09-f45-*` (local).

**Register F45, step 2 (2026-11-09) — the owner.** Seven more commits, each with the four gates
green and every guard proven by mutation: `gateway/session.py` with its 56 moved tests (the
lock private, a pid below 1 malformed, the liveness check platform-bound; `COMPETE: Final =
False`); the restart guard inside `start()` (`RestartRefusedError`, `restart_refusal`); `startup()`
through the owner, `up`, `reset`, `preflight --release`; the package's own keepalive (`KeepAwake`,
`keepalive_loop`, `keepalive`); the deprecations on `IBKRClient.logout` / `reauthenticate`; an
audit record for every session write; then the documents. The entries live in their sections
below. The consumer's half — importing the owner, deleting its own copies — waits for the pin.

### Added
- **`docs/ibkr-api-behaviors-reference.md` says what IBKR did with a bracket when a question in
  its reply chain was answered no (2026-12-18; documentation only, nothing installed changes).**
  New § "A bracket's reply chain: in five brackets measured, no leg was placed before the last
  yes". The 2.2.0 review asked whether a bracket's parent is already placed when a later
  question, the child's, is declined: the reply dialog says "CANCEL: the order is not placed",
  and it had not been measured here. Measured live on 2026-12-18 by the account holder, five
  brackets on Ford and on the ES future: a yes that was not the last was answered by the next
  question, with no order id; a no at any question was answered
  `{"error": "Order not confirmed "}`, the body IBKR's API reference gives as its example, and
  IBKR then answered "not found" for both legs. That includes a yes then a no on Ford with the
  BUY above the ask, and yes, yes, then no on the child's question on ES. Both legs stay listed
  as `Inactive` rows, which `get_live_orders()` returns; whether such a row can be transmitted
  from another IBKR front end was not looked at. The dialog's text is unchanged. The entry on
  the order-status 503 gains one sentence, and `docs/api-reference.md` points to the new section
  from its line on `Inactive`.
- **`front_month` and `FrontMonth`: the front-month rule has a public name (2026-12-06; the
  consumer's feedback of 2026-11-25, A5).** `front_month(rows, *, today=None)` takes the
  `/trsrv/futures` rows of one root, as `IBKRClient.get_futures([root])` returns them, and
  answers with the earliest dated row that can still be traded, or with no row and the reason.
  Both names are importable from `ibkr_core_mcp`; no module is added. The rule was private
  until now, so a host that resolves a bare futures root itself carried a copy, and the two
  drifted: claudia_ui's order path ordered by `expirationDate` alone, so a row with no date, or
  with `ltd` only, came first (its probe of 2026-11-24). Latent there: IBKR sent both dates for
  every root that host measured.
  - *The answer:* `FrontMonth.row` is the row that was passed in, typed or plain, or `None`.
    `reason` is `None` with a row, else `"nothing_listed"`, `"all_expired"` or
    `"no_dated_row"`. `last_trade_date` is the day the row stops trading, the earlier of its
    `ltd` and `expirationDate`; with `"all_expired"` it is the latest such day among the rows;
    otherwise 0.
  - *One choice a host should know:* when no row still tradeable carries a date, the answer is
    no row, and not the first one listed: `/trsrv/futures` returns its rows in no date order.
    This package's own quote path then takes the first row that carries no date, as it did
    before. That last resort is the resolver's and is not part of the public rule.
  - *Not changed:* what the `get_futures` tool flags, and what a bare root resolves to. Both
    now ask `front_month`, so the rule has one definition; every older test of the two passes
    unedited.
  - *Evidence:* twenty-nine new cases in `tests/claude_tools/test_market_data.py`. Twenty-seven
    were red first, for the missing name. Two pin what the resolver already did, on a chain
    with no dated row and on a chain wholly past; they passed before the change and each is
    held by a deliberate break. Twenty-two breaks are each caught and a no-op survives
    (`scripts/audit/mutation_battery.py`); 3,190 unit tests. For "not changed": the two paths
    as committed before this change were run beside the two as changed on 120,000 random
    chains (plain rows, typed rows, and chains holding an element that is not a row), with no
    difference in an answer or in an exception, and a control that must show differences
    showed them. An independent review found no wrong answer on a chain of rows. Applied from
    it: a filter that skipped an element that is not a row is gone, so the resolver raises on
    one as it did; "pure" is said only of a call that is given `today`; the sample and the
    consumer's note in `docs/consumers.md`; one test name. Not taken: the answer does not
    carry the first undated row (the choice above). Nothing was run against a gateway: the
    function reads no network.
- **`TypeBreakdown.wash_sale`: the loss IBKR deferred, so a class's row adds up (2026-12-06; the
  consumer's feedback of 2026-11-25, A4).** `FlexDataset.realised_by_type` now reads
  `flex_wash_sale` too, windowed by the row's own `trade_date` as the lots are, and each row
  carries the sum for its asset class. In IBKR's data
  `net == gross_win + gross_loss + wash_sale`; claudia_ui measured it on one real account's
  2026, month by month (its gap #92, 2026-10-06), where stocks were the only class with
  wash-sale rows. On a row it can differ by a cent, since each figure is rounded on its own.
  Until now the reader had no third term: a stock row with a wash sale did not add up, and a
  host reading only through this API could not show why.
  - *For a host:* the field is last and defaults to `0.0`, so a seven-argument
    `TypeBreakdown(...)` keeps working.
  - *One exception to "a figure that cannot be read is not a zero":* a store that has no
    `flex_wash_sale` table reads `0.0` here and raises nothing (the operator, 2026-12-06: zero
    rather than an error; the consumer's own reader did the same). This package's writer
    creates that table with the others, so it is a store from elsewhere.
  - *Not changed:* `net`, the gross figures, the counts, and every other reader.
  - *Evidence:* nine new cases in `tests/test_flex_dataset.py`. Seven were red first, for the
    missing field; a row with no figure and two classes in one window were added after, and
    each is held by a deliberate break. Thirteen breaks are each caught and a no-op survives
    (`scripts/audit/mutation_battery.py`); 3,161 unit tests. An independent review found no
    defect in the code; its points on four sentences and two tests are applied. Not run on a
    real store in this change: the query is the host's own, in use there since 2026-10-06, and
    the identity rests on a wash-sale row carrying its lot's trade date, which no test here
    can show.
- **`ClaudeToolkit(…, approver=…)` and `ClaudeToolkit.execute(…, actor=…)` (2.2.0; gap 25 of
  `docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`).** Both keyword-only, with
  defaults. `approver(name, shown, actor)` decides each call of a tool whose definition requires
  review, and the call runs only if it returns exactly `True`. `actor` is `"model"` (the default)
  or `"host"`, the caller's own label for the audit record, which the package does not verify.
  The approver's contract is in `docs/tools-reference.md` and `docs/consumers.md`; the review
  itself is under *Security*.
- **`ClaudeToolkit(…, tools=…)`: a host can offer a subset of the 44 tools (2.2.0; gap 5 of
  `docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`).** `None`, the default,
  offers all 44, as before; a set of names offers those, and `toolkit.tools` lists only them,
  computed once. A name that is not one of the 44 raises `ConfigError` at construction.
  `execute()` refuses a known tool it does not offer (`not_offered`, distinct from
  `unknown_tool`) before its schema, its review and its handler, and `build_server` lists only the
  toolkit's offered tools beside its own two (invariant 15; invariant 11 restated: with a subset,
  a routed name the server does not list reaches no handler). The mechanism only: every tool
  stays offered, by the operator's decision of 2026-12-01, and `main()` passes nothing, so nothing
  changes for a host that does not pass `tools=`. Tests: 15 new in
  `tests/security/test_tool_subset.py`; the `server` fixture of
  `tests/security/test_tool_input_validation.py` gives its mock toolkit every tool, since the
  server now lists what `toolkit.tools` names.
- **`python -m ibkr_core_mcp.gdrive_auth`, the one way to sign in to Google Drive, and
  `DriveSignInRequiredError` (2026-11-30).** The command runs Google's interactive flow with the
  client file in `GDRIVE_CREDENTIALS_FILE` and writes the token to `GDRIVE_TOKEN_FILE` with mode
  0600; it does nothing when that token is already usable (remove the file to sign in again, as
  another account or for another scope) and exits 2 when the client file is missing.
  `gdrive_auth` also gains `require_credentials`, `sign_in`, `DRIVE_SCOPES` (the scope, named
  once for the command and both Drive classes) and `SIGN_IN_COMMAND`. The exception is exported
  from the package. Why: the entry under *Security* below.
- **`docs/gateway-auth-reference.md` says what IBKR ships in the gateway zip (2026-11-29;
  documentation only, nothing installed changes).** New § "What IBKR ships in the gateway zip".
  IBKR has published no gateway build since 24 April 2023: its download server's `Last-Modified`
  for the standard zip, read 2026-11-29, with a made-up file name answering 404 as the control.
  The beta download is the same build, 47 of its 48 entries identical by checksum. And the 27
  third-party jars inside are older still: netty 4.1.15 and Vert.x 3.5.0 from 2017, Jackson 2.9.9
  from 2019, SnakeYAML 1.17 from 2016. So a rebuild of the image fetches nothing newer, and a
  known vulnerability in one of those jars stays until IBKR publishes a new gateway. Measured by
  listing and reading the two zips, never by running them. The paragraph "A rebuild is not
  automatic" now points at the new section.
- **`docs/flex-query-reference.md` says what a pull leaves on Drive, and what it costs in
  storage (2026-12-04; documentation only, nothing installed changes).** New § "What a pull leaves
  on Drive". It covers:
  - the two writes: a new statement file every pull, kept; `store.db` replaced in place when
    the trades changed;
  - what "changed" reads (trades only, so a pull with no new trade leaves Drive's copy as it
    was);
  - Google's rules for the versions a replacement leaves: not pinned, since the upload sets no
    `keepRevisionForever` and its default is `false`; purgeable after about 30 days; and only
    the current and the "Keep forever" versions named in `quotaBytesUsed`;
  - the 120.6 MB seen on 2026-12-03 for two versions, and the arithmetic: at most about 1.2 GiB
    of `store.db` versions in 30 days, against a Google account's 15 GB;
  - the operator's look of 2026-12-04: the first version, uploaded through Drive's web page on
    2026-12-01, is marked "Keep forever" (its menu offers Download and Delete only), so its
    60.1 MiB stay until deleted. The package's own uploads leave no such mark.

  Read with Firecrawl against two made-up control pages, both "not found". The section's earlier
  paragraph left out the backup 2.2.0 added and now names it. Asked for by the consumer's
  feedback of 2026-12-03, § 3(a).
- **`scripts/check_env_drift.py` — is this environment what a fresh install would give?
  (2026-11-12, development tooling; nothing in the installed package changes.)**
  - **Why:** the base dependencies float on purpose and CI resolves them fresh, while a `.venv`
    keeps what it had the day it was built, and nothing compared the two. On 2026-11-12 the
    release worktree's venv differed from CI's install in 56 of 115 packages, the gate tools
    among them, and the first CI run on the branch (run 43322834049) was red where this machine
    was green.
  - **What it does:** reads the dependencies and the named extras from `pyproject.toml`, asks pip
    for a fresh resolve (`pip install --dry-run --ignore-installed --report`, nothing installed,
    the project never built) and compares it with this environment. Exit 0 no drift, 1 drift
    with the line that aligns it, 2 could not check — and 2 is never reported as "no drift".
  - **What CI cannot do in its place:** see the macOS-only `pyobjc` packages behind both order
    gates. A Linux runner never installs them; that evening they were at 12.2.2 against 13.0.
  - **Tests:** ten, none touching the network; the report they read is three entries of a real
    pip report, sliced to the fields the script reads. When to run it: `CLAUDE.md` § Dev Setup.
  - Source: https://pip.pypa.io/en/stable/reference/installation-report/
- **Every session write leaves an audit record (MCP security checklist 8.1; register F45, step 2 —
  the `session_write` kind the audit entry below promised).** `gateway.session.release_session`
  (`action: logout` — `released` / `not_released` / `error`), `attempt_soft_recovery`
  (`action: ssodh_init`, `actor: owner` — `recovered` / `not_recovered` / `error`) and the
  owner's `_recover` (`action: restart`, `params: {force}` — `restarted`, or `refused` with the
  guard's code as `outcome`; since 2026-12-05 also `error`, the first entry under *Fixed*). A
  failed write records the exception's type, never its text. Held
  in source by `test_gateway_boundary.py::test_every_session_write_records_an_audit_entry`.
- **`python -m ibkr_core_mcp.gateway keepalive [--print-url] [--interval S]`, the package's own
  host-side tickler (register F45, step 2, commit 11/13).** `gateway.session.keepalive_loop`:
  `GET /tickle` every 55 s (IBKR's ~1 per minute), a line only on a state change (under launchd
  the loop runs for months), and the suspend lock honoured — an active lock means `SUSPENDED`
  and no request, since IBKR renews a session on any request and this is the one renewer a
  login or a recovery cannot silence in-process. `gateway.manager.KeepAwake` holds a
  `caffeinate -i` assertion on OK and releases it on WARN, so a 24/7 install does not keep the
  Mac awake for a gateway that is not up; one child at a time, terminated and waited for, `PATH`
  alone in its environment, a no-op said once at DEBUG where there is no `caffeinate`. The
  command installs a SIGTERM handler that raises `SystemExit`, so `launchctl bootout` reaches the
  `finally` that releases the assertion; every line is flushed. `--print-url` prints what it
  would tickle and contacts nothing; the URL comes through the one loader (`--env-file`), so the
  consumer's grep-and-sed reader of one `.env` line is replaced by python-dotenv's own grammar.
  A URL that is not loopback exits 1 before any request. Behaviour identical to the consumer's
  bash script, which it replaces, with its tests as Python.
- **`python -m ibkr_core_mcp.gateway up | reset`, and `preflight --release` (register F45, step
  2, commit 10/13).** `up [--wait-timeout S] [--allow-restart]` is the owner's whole sequence,
  rendered — exit 0 LIVE, 1 DOWN, 3 for everything that blocks a login, so "opened the page and
  it was never completed" cannot look like success; there is no `--no-wait`, because opening the
  page suspends every tickler and a suspension has to be bounded by whoever declared it. `reset
  [--force]` prints the verdict, asks the owner to clear the session by restarting the
  container, prints the verdict again and, on FREE, says to log in now at the gateway's own
  URL; the guard inside `start()` is what refuses a LIVE, REFUSED or VALIDATING session, and the
  command only prints its reason and exits 1. `preflight --release` posts `/logout` first — the
  one opt-in logout in the package, never without the flag, and possibly ending an IBKR Mobile
  session too (its scope is undocumented) — then re-reads. The command line constructs a
  `GatewayManager` and hands it to the owner; it drives none (`test_gateway_boundary.py`). The
  consumer's three launcher tests moved with the module names changed.
- **`ibkr_core_mcp.gateway.session` — the gateway session's one owner (register F45, step 2,
  commit 8/13).** Moved from the consumer with its 56 tests as the specification:
  `SessionPhase` (nine states), `SessionState`, `classify` / `observe` / `declare` /
  `describe`, `GatewaySession` (the holder, `read_now`, `establish`, `recover`, the 60 s poll
  with the one soft-recovery write), `SuspendLock`, `release_session`, `attempt_soft_recovery`,
  `get_session()`; `confirm_session` is `preflight`'s. Exported from `ibkr_core_mcp.gateway`.
  What changed in the move: the owner reads the gateway's own log itself (`_establish`'s
  `read_login` defaults to `manager.read_login_events`); the lock is written 0600 in a 0700
  directory and a lock naming a pid below 1 is malformed, never active, with the liveness check
  platform-bound (`os.kill(pid, 0)` on POSIX; `OpenProcess` on Windows, where `os.kill` would
  terminate the lock's owner) — condition E; `compete` is `COMPETE: Final = False`, spelled
  once and held in source — condition F; `release_session` and `attempt_soft_recovery` pin
  their URL before sending (C) and every exception rendered passes `redact_error` (G),
  including the lock's release warning. The two session writes are allowed in this module and
  `client.py`'s two deprecated methods only (`test_gateway_boundary.py`); the login page is
  opened from `manager.py` and this module only.
- **`ibkr_core_mcp.secret_store` — secrets at rest in the OS keychain, read before the `.env`
  file (MCP security checklist 7.1; the operator's 2026-10-16 deferral lifted 2026-11-09).**
  `keyring>=25` is a new base dependency. `Config.from_env` resolves a secret in one order — the
  environment the user set, the OS keychain (service `ibkr_core_mcp`, the variable name as the
  account), the `.env` file — for `SECRET_NAMES` and every name a host passes; `config.py` stays
  the one reader of the environment and `load_env_file` the one reader of files, and neither
  store is ever written back to the environment. A keychain that cannot be used reads as absent,
  with one DEBUG line. The command line never prints a value: `set NAME` (typed with `getpass`),
  `list [--env-file PATH]` (where each is held), `import-env PATH` (stores the file's secrets and
  names the lines to remove), `delete NAME`; `--names` for a host's own. Door 7 in the test
  suite: `pytest_configure` sets `keyring`'s null backend, and `keyring` is imported in
  `secret_store.py` alone (`test_no_live_io.py`). Tests in `tests/test_secret_store.py` plus the
  door; five mutations red one at a time (file before keychain; a stored value over the
  environment; a keychain failure propagating; the door removed; a second importer). See
  `docs/consumers.md`.
- **`ibkr_core_mcp.audit` — one redacted record per tool call and per gated order write (MCP
  security checklist 8.1; `docs/audits/mcp-security-checklist-2026-11-09.md`).** A JSON line
  appended to `~/.ibkr_core/audit.jsonl` (`Config.audit_log_path`, env `IBKR_AUDIT_LOG`; a host
  calls `audit.configure(path)` once — the MCP server's `main()` does) with `ts`, a correlation
  `id` (shared by every record inside one `audit.call()`), `kind`, `actor`, `client` and `agent`
  (a host's names through `audit.context(...)`; the MCP server fills `client` from the
  initialize handshake), the tool or the gated action, the parameters **redacted** — every
  string through the new `redaction.redact_text` (the same patterns as `redact_error`), account
  ids masked, values capped at 200 characters, nesting at three levels — the decision
  (`executed`, `unknown_tool`; for a write the gates' own outcome: `sent`, `denied`, `declined`,
  `timed_out`, `refused`, `error`), the exception's type as `outcome`, a result's **length** as
  `summary` and the duration. Never a response body, never a secret, never the home directory
  in clear. Written from `ClaudeToolkit.execute` (every call), `mcp_server._dispatch` (the two
  server-local tools) and `client._audited_write` on all seven `GATED_OWNERS`, held there by
  `test_every_gated_write_records_an_audit_entry`. Fail-open: one redacted warning per path,
  never an exception into the recorded path; the file is 0600 in a 0700 directory, one `.1`
  rotation at 20 MB. Supersedes the 2026-09-14 decision not to keep one, whose objection —
  unredacted parameters — this answers. Tests: 24 (fields, redaction, permissions, rotation,
  correlation, context, fail-open, the tool-call and order-write records); two mutations red
  (the decorator dropped from one write; the redaction dropped). `test_tool_input_validation`'s
  routed-names probe follows `_dispatch`'s helper, where the two local tools now live. See
  `docs/consumers.md`.
- **`ibkr_core_mcp.gateway.preflight` — the gateway session's readings and the rule that turns
  one into a verdict, read-only (register F45, step 1).** Moved from the consumer that wrote them,
  with their tests as the specification of the move: `GatewayState`, `read_state` (two GETs,
  `/tickle` and `/sso/validate`, never a write), `confirm_session` (`GET /portfolio/accounts`:
  the proof a session serves data, and IBKR's documented prerequisite for the portfolio
  endpoints), `verdict` with the seven `EXIT_*` codes (READY, UNREACHABLE, FREE, CONTESTED,
  BORROWED, and REFUSED / VALIDATING from the gateway's own log), `LOGIN_PHRASES`,
  `LoginEvent`, `login_events` (the log cut to time, event and code — the username, cookies
  and device ids it carries stop there), `last_login`, `refine_with_log`, and
  `gateway_api_url(env_file=None)` — the URL through `Config.from_env`, pinned to loopback.
  Three things changed on the way: every request is preceded by `require_loopback_url`
  (condition C); every exception that becomes a reading passes `redact_error` (condition G —
  a `requests` error carries its URL); and every string names this package's commands and
  documents, never a consumer's — the BORROWED guidance now ends with
  `python -m ibkr_core_mcp.gateway reset`, the restart that cleared a borrowed session on
  2026-08-05, where it named a `--release` that did not; the REFUSED and VALIDATING guidance
  point at `docs/gateway-auth-reference.md`. `tests/security/test_gateway_boundary.py` holds
  that no string literal under `ibkr_core_mcp/gateway/` names the consumer or its commands,
  and two docstrings in `manager.py` and `__init__.py` that did were rewritten. Nothing is
  exported from the package root yet; the command line arrives with step 1's sixth commit.
- **`ibkr_core_mcp.gateway.manager.read_login_events(timeout=15.0)` — the gateway's own log,
  read in-container, reduced to time, event and code (register F45, step 1, condition D).**
  Moved from the consumer with its tests; one change: **no container parameter** — the
  command is `docker exec <GatewayManager.CONTAINER_NAME> grep -rHF --include=gw.[0-9]*.log
  -e <phrase>… <GATEWAY_LOG_DIR>`, constants and the six fixed phrases only, so nothing a caller
  passes can reach `docker exec` (a value beginning with `-` is read as an option). The
  environment is `PATH`, `HOME` and `DOCKER_*` and nothing else of the host's; the exit rule is
  the measured one (0 → parse; 1 with empty stderr → no login recorded; else unreadable, the
  first line of stderr the reason); an `OSError` passes `redact_error`. Returns `(events, "")`
  or `(None, reason)`, never raises. `GATEWAY_LOG_DIR` and `_docker_env` move with it. The
  manager's six existing exception log lines pass `redact_error` too, and
  `test_error_redaction.py`'s raw-interpolation probe now covers `gateway/manager.py`.
- **`python -m ibkr_core_mcp.gateway preflight | diagnose [--env-file PATH]` — the operator's
  command line over the gateway session (register F45, step 1).** `preflight` prints the verdict
  block — `[WORD] headline`, the guidance, the flags of a reachable reading — refined by the
  gateway's own log after a FREE reading, and exits with the verdict's code (0 READY, 1 DOWN,
  2 FREE, 3 BUSY, 4 BORROWED, 5 REFUSED, 6 VALIDATING); `diagnose` prints the headline, the
  guidance, the flags and the login timeline (time, event and code per line, from the newest
  login) and exits 0 on READY or FREE, else 3. `--env-file` is the `.env` a host keeps
  elsewhere, read through `Config.from_env`; a non-loopback gateway URL is printed and exits 1
  before any request. The user id is never printed and the username only in a BORROWED
  verdict; every line is flushed; the module imports no `subprocess` (the one spawn stays in
  the manager). The consumer's `preflight` and `diagnose` commands, word for word, with the
  module names changed.
- **`ContractRules` carries IBKR's per-contract fractional rule: `fractional_order_types`
  (`fraqTypes`) and `fractional_digits` (`fraqInt`) (register F27; claudia_ui #18).** IBKR: "permitted
  order types for use with fractional trading" and "decimal places for fractional order size"
  (archived reference, `docs/audits/audit-evidence/scrapes/cpapi-v1.md`). Measured 2026-09-28 on
  IDEALPRO: EUR.USD and EUR.CHF list all nine order types with 2 decimals, CHF.USD `[]` with 0 — the
  rule is per contract, never per asset class — and the entries are IBKR's lowercase order-type
  NAMES, not the order body's codes (2026-10-06). Neither had a typed field until now — the raw
  mapping (`rules["fraqTypes"]`) always served them; the attributes and their defaults are new. The
  defaults (`[]`, `0`) read as "no fractions", so a reply without them fails closed. The rules do not
  reflect the account's own permission (AAPL lists eight types while this account's whatif says it
  "doesn't have permission to trade fractional shares") — a consumer still needs IBKR's answer.
- **The Gate 2 dialog has a default icon of its own: a generic exchange glyph
  (`ibkr_core_mcp/assets/exchange-icon.png`, with its SVG source beside it; claudia_ui gap
  #111, operator 2026-11-07: "generic and simple", a PNG that works on Windows too).** Solid
  black on a transparent 1024-px canvas, drawn as a *template* image, so AppKit tints it to the
  label colour in light and dark mode from the one file; a host's own icon
  (`order_confirm.set_dialog_icon`) is drawn as it is and keeps its colours; a file AppKit cannot
  read falls to the next, the application's icon last — an icon is never a reason to fail a
  confirmation. The glyph is looked for beside the module's **real** file
  (`_order_dialog._default_icon`, `Path(__file__).resolve()`): the first live dialog after it
  was added drew the application's icon, because a strict editable install runs the script
  through a symlink farm snapshotted at install time and the new `assets/` directory was not in
  the farm — a test through a real symlink holds it, and the wheel probe (`scripts/verify_wheel.py`
  `DATA_FILES`, `[tool.setuptools.package-data]` `assets/*`) ships both files. Seen live with
  the glyph on 2026-11-07.
- **A bracket child's TIF longer than the parent's is refused before any gate (claudia_ui
  gap #36, operator rule 2026-10-18).** IBKR's rule, TWS guide › Using the Orders Panel: "You
  must set the TIF for a child order equal to or shorter than that of the parent. Otherwise, the
  TIF of the parent order will override that of the child order" — so a GTC exit on a DAY parent
  would reach IBKR as DAY after the human approved GTC. `order_confirm.child_tif_defect` ranks
  IOC < OPG < DAY < GTC from the guide's own Times in Force; `_bracket_tickets` raises
  `ValueError` on it for the place, attach and preview paths alike, and `confirm_bracket_dialog`
  repeats it as `HumanAuthError`, the pattern of the link, side, contract and H1 rules. Only a
  stated pair is compared: a child with no TIF takes the parent's, and an unranked TIF (GTD,
  FOK) is shown on both legs' rows, not compared. The cancel dialog's `⚠ Linked orders` row
  now cites the same guide (Order Types › One-Cancels-All) for the OCA cancel rule it carried
  as measured only: a member the client cancels takes the rest of the group, one the system
  rejects or cancels does not; the field names stay undocumented
  (`docs/ibkr-api-behaviors-reference.md`).
- **`attach_order_and_confirm` — one child attached to an order already working at IBKR
  (claudia_ui gap #36, design 2026-10-17 § 1).** IBKR's sequential bracket form, built as
  exactly that: the parent is read from IBKR (`get_order_status`) **before Gate 1** and refused
  unless working, so no fingerprint is spent on a filled or cancelled order; the child is
  completed from IBKR's record — the parent's contract and size, the opposite side, the
  parent's TIF unless the child states one — never from the caller, whose conid, side and
  quantity are overridden; the bracket rules (`_bracket_tickets`: link, opposite side, same
  contract, child ≤ parent) run unchanged with `parentId` = IBKR's own order id; one Touch ID
  with the new scope kind `attach`, bound to the ticket **and** the parent's id, so an
  authorization earned for one parent never covers a child of another; `confirm_bracket_dialog`
  as Gate 2; one ticket posted through the array endpoint and the reply chain the bracket
  uses. **One child per write** — two children on a working order are two calls. A response
  that does not report the link is logged at ERROR and returned intact, never reported as
  success. `attached_entry(parent_order_id, entries)` — module-level, pure, exported beside
  `pair_bracket_response` — finds the child by the `parent_order_id` IBKR echoes, never by
  position. In every class-level control from day one: `GATED_OWNERS`, the documented-controls
  inventory, the denied-gate cases, the document enumerations; `get_order_status` is the second
  named pre-gate exemption of the transitive probe, beside `_ensure_accounts_initialized`.
  **Measured live 2026-10-18 on Ford** (a parent, three attached children, the parent cancel;
  then two children in one request as a probe): every response carried `parent_order_id`;
  each child's status read `parent_order_id` = `oca_group_id` = the parent's id, type
  `ReduceOnFillNonBlock`; the live-orders feed row of a child carries `parentId` (int) and
  `ocaGroupId` (int) equal to the parent's `orderId`. Three things the session corrected the
  same day: `children_order_ids` is **semicolon**-separated (a comma split counted two children
  as one); the authorization's label names the CHILD it sends — `SELL 1 F (attached to order …)`
  — never the parent, so the reply dialogs are titled for the order being sent; the parent's
  rows carry the company name and currency the status read reports. Tests: nine, six mutations
  red. The `get_order_status` tool already hands the model the whole status, links included;
  a test now holds it to that, so a typed reader that kept only documented keys would go red.
  See `docs/consumers.md`.
- **The bracket dialog names a parent already working at IBKR, and warns in red on a multi-lot
  parent without all-or-none (claudia_ui gap #36, operator 2026-10-17).** `Parent — At IBKR`
  (`order <id> · <state> · <n> attached`) when the parent carries `_working_at_ibkr`, which only
  the attach write sets; `⚠ Partial fill` — "Quantity N: a partial fill of the parent leaves
  each held child at N. Nothing here corrects that." — keyed on the attribute and the quantity,
  never on the instrument: IBKR offers all-or-none on stocks, ETFs, options, bonds and EFPs and
  never on futures (refused on CME, NYMEX and COMEX, measured 2026-09-21 and 2026-10-17), so a
  parent carrying `allOrNone: true` cannot partially fill and a parent of 1 cannot either. Every
  dialog row whose key starts with `⚠` now renders label and value bold in the banner's red —
  the cancel dialog's `⚠ Linked orders` and `⚠ Attached orders` rows included. On an attach
  the title reads `LIVE ATTACHED ORDER CONFIRMATION`, the Action row and the banner are the
  **child's** side — the order being sent — and the disclaimer says the parent is already
  working and not sent again (live 2026-10-18 the reused bracket wording read "The parent order
  is sent to Interactive Brokers now" under a green BUY banner while a SELL stop was sent).
  Tests: four; five mutations red.
- **`ConfirmationDeclinedError` — a declined Gate 2 dialog has its own type (register F6).** A
  subclass of `HumanAuthError`, exported, raised by all three renderers when the abandon button
  is pressed, with the dialog's own sentence for what the click leaves in place. See *Changed*.
- **`ReplyNotConfirmedError` — a reply IBKR was answered no to says what happened and why
  (register F34).** A subclass of `HumanAuthError`, exported, raised by the reply chain of
  `place_order_and_confirm`, `modify_order_and_confirm` and the bracket. See *Changed*.
- **`set_dialog_icon(path)` — a host's own mark on the Gate 2 dialogs.** Exported from the
  package; `None` clears it. The package ships no broker's logo: without a host's icon the
  dialog shows the package's own generic glyph (the entry on the default icon, above). The
  dialog reads the file when it opens; one that cannot be read leaves the default and never
  fails a confirmation. AppKit only; the icon is 56 pt, centred over the title. *(Corrected
  2026-12-07, the consumer's feedback of 2026-11-25, B5. This entry said that the package ships
  no icon, that without one the dialog shows the system's default, and that the icon keeps the
  system's size and position. All three stopped being true on 2026-11-07, `9937c0b`.)*
- **`ClaudeToolkit.store` and `ClaudeToolkit.config` — public, read-only, beside `client`
  (register F29; claudia_ui gap #87).** A host read the private `_store` and `_config` because
  there was nothing else to read; a private name carries no compatibility promise, and a host
  whose tests use `MagicMock` toolkits would have learned of a rename at startup. Each returns
  the collaborator the toolkit was built with. **The Drive cache is deliberately not exposed**
  (the operator's decision): an accessor would hand a consumer the whole Drive client — uploads,
  the store's backup, deletes — where the one consumer that touches it reads cached bars. The
  public surface is now exactly `client`, `store`, `config`, `tools`, `execute`, and a test
  holds it to that set. Tests: eleven; seven mutations red. See `docs/consumers.md`.
- **`flex_sync.last_pull(path)` and `PullOutcome` — what the last Flex pull did, typed (register
  F30; claudia_ui gap #86).** `sync_flex_trades` already writes one `session_log` row per pull:
  what was fetched, whether the archive took the statement, what became of the Drive backup,
  whether the dataset validates. A consumer could learn that the archive had refused a
  statement — or, since this release, that the backup had failed — only by finding "⚠" in the
  tool's text, and showed that text under a tick. `last_pull` reads the row back: `at`,
  `trades_fetched`, `archive_ok`, `archive_reason`, `backup`, `valid`, and `problems` — the names
  of what is known to have gone wrong, in a fixed order. A field the pull did not record is
  `None`: unknown, not a problem and not a success. A value of the wrong type is never coerced
  (the string "false" is truthy), so a malformed row is `None` with a warning. Never raises;
  opens the store read-only; the account the row names is not carried. Tests: thirty, one of
  them joining the writer and the reader through the real store, so a renamed key on either
  side is red; twenty-three mutations red after — the first run found that nothing pinned the
  archive key's name. See `docs/consumers.md`.
- **`IBKRClient.cancel_order(..., *, manual_indicator=None)` — the CME Rule 536-B tag on a
  futures cancel (claudia_ui gap #7).** IBKR's Cancel Order page lists `manualIndicator` as a
  query parameter "required when trading Futures and Futures Options contracts to remain in
  compliance with CME Group Rule 536-B" and says "the cancellation must also include the
  manualIndicator tag"; the place and modify bodies already carried it, the cancel was a bare
  `DELETE`. `True` sends `?manualIndicator=true`, `False` `?manualIndicator=false`, `None` — the
  default — the bare request as before, so no existing caller changes. The caller states it, as
  on place and modify; a value that is not a bool is refused with `OrderValidationError` before
  any gate (the string `"false"` is truthy); `extOperator` is never sent; an INFO line records
  what each cancel carried. Measured 2026-10-01 through both gates on a resting ES limit order:
  accepted, read back `Cancelled`, the query string in the gateway's own request log — and the
  response body identical to a bare cancel's, which is why the log line exists. Tests: fourteen,
  twelve red first; thirteen mutations red after. See `docs/consumers.md`.
- **`ibkr_core_mcp.flex_dataset` — a typed, read-only API over the Flex dataset (claudia_ui's
  Flex boundary, decided 2026-09-29: this package answers questions about the account; a host
  decides when to ask and how to show the answer).** `FlexDataset.open(path)` answers realised
  P&L over a window (`realised_window`), the daily curve (`realised_series`), closed-lot
  win/loss counts (`round_trip_stats`), per-asset-class performance (`realised_by_type`), how
  far the statements reach (`coverage`), which executions a statement already holds
  (`settled_execution_ids`), every statement execution of given contracts
  (`contract_executions`) or filtered by symbol and trade date (`executions`), and the
  statements' tradeIDs (`trade_ids`). Answers are frozen dataclasses (`RealisedWindow`,
  `RealisedPoint`, `RoundTripStats`, `TypeBreakdown`, `FlexCoverage`, `FlexExecution`), never
  rows. Every connection is opened read-only through `open_read_only`, which builds the SQLite
  URI with `Path.as_uri()`, refuses a path holding a NUL (`as_uri()` writes it `%00`, where
  SQLite ends the path and opens the prefix), and opens the path as `SQLiteStore` does —
  `~` is not expanded; `Config.from_env` already did. Its errors are `UNOPENABLE`, and
  `FlexDataset.open` turns each into `StoreError`, because a figure that cannot be read is not
  a zero. The queries are the ones claudia_ui's dashboard ran on these
  tables, moved here and proven equal on a real account's store — every day, week, month and
  year of its history, to the cent — with IBKR's annual statements agreeing 6/6 years.
  `FlexDataset` is exported from the package root.
- **`ibkr_core_mcp.flex_sync` — the dataset's state, relocated from claudia_ui:**
  `validate_dataset` (file integrity, `execution_key` unique and present, the realised identity
  `Trade == Lot + WashSale`), `dataset_fingerprint`, `last_import`, `statement_through`,
  `pull_due`, and `newest_statement_day` re-exported. None of them raises: an unreadable store
  — a missing file, a value that is no path, a NUL — is a failed validity, an unknown
  fingerprint, an unknown statement date; a `flex_import_log` count that is not an integer is
  an unknown last import, not an `int()` error (claudia_ui gap #89). claudia_ui's
  `validate_dataset_daily` (a verdict kept for the day in a `.validation.json` file beside the
  store) is **not** carried over: the checks take a quarter of a second on a real store, so a
  host runs `validate_dataset` at each start (operator, 2026-10-02).
- **`FlexQueryClient.last_backup_result` (`FlexBackupResult`: `uploaded`, `unchanged`, `failed`,
  `not-configured`).** `fetch_trades` backs `store.db` up to Drive `account_data/` after any
  pull that changed the dataset — the fingerprint is taken before the pull writes — so a pull
  started by the model, the MCP server or a script no longer leaves Drive's copy a version
  behind (claudia_ui made the backup after its own startup pull only; found 2026-08-05). With
  no Drive folder configured nothing is attempted: asking Drive anyway would start the OAuth
  flow on every pull.

- **`get_market_calendar_context` says when an exchange closes early today —
  `early_closes_today` (register F18).** `{code: {"close": "HH:MM", "tz": zone}}` for each
  exchange whose session today is a half day, in its own time; empty on an ordinary day, `None`
  on the failure marker. The calendar library already held the half days; the context did not
  carry them. Checked against eight exchanges' own pages on 2026-10-02 (the date agreed on 17
  of 17 checks; `scripts/calendar_half_days.py` lists what to compare, and records the result).
  CME is flagged, never timed: `futures["holiday_schedule_today"]`, with the note pointing at
  CME's holiday calendar — its hours differ by product group. `pandas_market_calendars` was
  measured for this and not adopted: its product calendars disagreed with CME's own page on
  Good Friday 2027 and on four of six closing times for 2026-11-27.
- **`fetch_market_data` says what it fetched, and the cache remembers it (market-data step 1,
  2026-10-02).** The cache key is the ticker, and a ticker is not a listing: IGV's Mexican bars
  in MXN were once served as IGV, with nothing on the result to show it, and served again from
  the cache until someone flushed it. The result now names the listing the resolver chose —
  IBKR's name, exchange, currency and conid, fields `/trsrv/stocks` and `/iserver/secdef/info`
  already returned to it, so no new read — and states the end date it used, `(as given)` or
  `(today, by default)`, since the indicator and backtest tools require that exact value.
  `GDriveCache.save(..., listing=)` keeps the listing on the manifest row and the new
  `GDriveCache.entry()` reads it back, so a cache hit names its listing too; a row saved before
  reads "listing not recorded for this entry". `list_cache` prints it after each entry that has
  one. The tool's description now says STK only — a futures root such as `ES` resolves to the
  stock with that ticker. **The cache miss on `add_indicators`, `run_backtest` and
  `get_analytics` lists the symbol's cached windows** and, with none, names the fetch's end
  default; "fetch it first" alone had sent the model back to repeat a fetch it had just made
  under another end date. `_Resolved` gains `name` and `exchange` (None = not read, never a
  default) and `listing()` / `describe()`.
- **`fetch_market_data` serves futures, pins one contract, and the hours are explicit and
  keyed (market-data step 2, operator decisions 2026-10-03).** `sec_type` in IB's own codes —
  `STK` (default, stated) or `FUT`, the enum listing only what the tool serves; `conid` pins
  one futures contract, expired ones included (the result says `expired <date>`). A root
  resolves to the front-month contract by the rule every tool uses (#58/#71) and the bars are
  that contract's own, thin before it was the front month; **no continuous series** (IBKR: TWS
  API only). **One contract, one key:** a future is cached under its own symbol (`ESZ6`), so
  ESU6 and ESZ6 never share an entry and a roll produces a new key by itself; a contract IBKR
  cannot describe is not fetched. **`outside_rth`** (`true`/`false`) on the fetch, the three
  cache readers, `check_cache` and `delete_cache`, default by type on the fetch — `STK` false,
  `FUT` true — and false on the readers, stated on every result; **it is part of the cache key**
  (`…_RTH` / `…_ALL`, both written): IBKR's daily stock bar changed on 20 of 20 days with the
  flag, so the two series are different data (probe 2026-10-03,
  `claudia_ui/docs/plans/2026-10-03-outside-rth-probe/`). The operator flushed the pre-2.2.0
  cache the same day; a row without the hours field is listed as legacy. **Stamps are IBKR's
  and are kept:** an all-hours futures bar is stamped at its session open (18:00 ET the evening
  before — Thursday 18:00 is Friday's session; a CME holiday session is one bar), so such a
  series prints its stamps as opens in ET with that rule, `add_indicators` says "last bar
  stamped … (its session open)", and nothing computes a session date (a calendar library dates
  the holiday bar wrong). `GDriveCache.check/load/save/entry/delete` take `outside_rth=`;
  `_Resolved` gains `root` and `local_symbol`; `_futures_identity` keeps the exchange. Live
  2026-10-03 through the real cache and gateway: ES → ESZ6, CL → CLX6 (NYMEX, both stamp rules
  the same), ESU6 by conid "expired 2026-09-18", the bare `ES` named Eversource, the readers'
  hours and misses. Witnessed on TradingView's ETH charts by the operator: the Friday bars of
  ES and CL equal IBKR's Thursday-18:00-stamped bars, four prices each; CL's volume differs
  (−26%) because IBKR's historical volume is filtered (no blocks, combos or derivative-priced
  trades) while CME's reported volume includes ClearPort, blocks and EFRP legs — stated in the
  tool description and documented under Volume in the tools reference. **New
  `docs/market-data-conventions.md`:** what a bar is, by asset class (STK, FUT) and source
  (IBKR, the exchange / the SIPs, TradingView) — stamps, hours, volume, keys, expiry — every
  convention with its dated proof and every official page linked.
- **Indicators take TradingView's settings, under TradingView's names, and print them on every
  line (market-data step 4, operator decisions 2026-10-05; register F4).** `add_indicators`
  computed everything on `close` at fixed lengths and no setting reached the model; a framework
  of averages and bands on (high + low)/2 could not be asked for at all. It now takes seven
  optional inputs, each one TradingView's own: **`source`** for the moving averages and the
  Bollinger bands — Pine's eight, `open` `high` `low` `close` `hl2` `hlc3` `ohlc4` `hlcc4`;
  **`oscillator_source`** for RSI and MACD; **`ma_type`** — `SMA`, `EMA`, `SMMA (RMA)`, `WMA`,
  `VWMA`, the type of the averages and the bands' *Basis MA Type*; **`ma_periods`** (a list);
  **`band_period`** and **`band_stds`** (a list — one band pair each, `[1, 2, 2.5]`); and
  **`offset`**. The result opens with the configuration, every setting marked `(by default)` or
  `(as given)`, and labels the averages and bands as TradingView's chart legend does — `SMA 200
  hl2`, `BB 200 SMA hl2 2.5` — followed by where the last bar's close sits against the bands'
  basis: `last close 15.00 = SMA 3 hl2 + 1.84 StdDev (1 StdDev = 1.63: population standard
  deviation of hl2 over 3 bars)`. **Defaults (the operator's decision): the averages and bands
  read `hl2`, stated; RSI and MACD read `close`, the price both are defined on.** A source or
  type outside TradingView's lists is refused with the list, never computed on `close` under
  the name that was asked for. **A line never prints `nan`:** too few bars reads `n/a — 126
  bars in the window, 200 needed; fetch a longer period`, an undefined value says so, and
  nothing is fetched behind the scenes — the description tells the model to ask for a period
  longer than its longest length. The bands' basis and deviation share one source (`ta.bb`);
  `ma_type` on the bands moves the basis line only, as TradingView's help text says, which John
  Bollinger's own rule 13 disagrees with — documented, and not yet held against a chart with a
  non-SMA basis. Offset reports what TradingView draws on the last bar. In
  `ibkr_core_mcp.indicators`: `SOURCES`, `MA_TYPES`, `price_source`, `moving_average`, and a
  `source` argument on `sma`, `ema`, `rsi`, `macd` and `bollinger_bands` (which also takes
  `ma_type`) — **every one defaulting to `close`, so existing callers are unchanged**. Not
  offered: MACD's MA types, RSI's smoothing and divergence, another timeframe. **New
  `docs/indicators-reference.md`:** every setting with its TradingView name, its default and
  whose default it is, each definition in its source's own words, the `n/a` rules, what is not
  offered, what is not yet established, and every official page. Tests: eleven, the figures
  worked by hand from Pine's definitions; 32 mutations red.
- **`LoginWindow` — the login window's handle (register F44; claudia_ui gap #102).** Exported from
  `ibkr_core_mcp.gateway`. `close()` ends the window's Chrome and returns whether it was its own to
  close: `False` when that process had already exited by itself — the operator quit it, or the launch
  was handed to a Chrome already running on the login profile (measured 2026-10-13: that second launch
  exits rc 0 and the running instance opens the window, out of the handle's reach).

### Changed
- **`docs/consumers.md`: three things `get_market_calendar_context` does that its entry did not
  say (2026-12-08; the consumer's feedback of 2026-11-25, § D; documents only, nothing installed
  changes).** An exchange whose calendar cannot be read is left out of `sessions_today` and
  `holidays_by_exchange`, with no `error` key and no list of what was asked. That partial
  answer is kept by the process cache for the day. And `sessions_today["CME"]` is `False` on a
  Sunday, although Globex ordinarily opens that evening: the calendar library files that
  trading under Monday's session. Each was run on 2026-12-08 beside a control. No behaviour
  changes; a key that names what could not be read is left for after the release.
- **`docs/consumers.md` and this file: the Gate 2 dialog's default icon is the package's own
  glyph (2026-12-07; the consumer's feedback of 2026-11-25, B5; documents only, nothing installed
  changes).** Two sentences written before 2026-11-07 still said the default icon is "the Python
  launcher's rocket" or "the system's default", that "The package ships no icon", and that the
  icon "keeps the system's size and position". Since `9937c0b` (2026-11-07) the package ships
  `assets/exchange-icon.png`, draws it as the default, falls back to it when a host's file
  cannot be read, and draws either icon at 56 pt, centred over the title. `docs/consumers.md`
  (the Gate 2 dialogs entry) and the `set_dialog_icon` entry under *Added* now say so; the
  latter keeps a dated note of what it said.
- **`docs/consumers.md`: `ibkr_core_mcp.redaction` gained one public name, not two (2026-12-07;
  the consumer's feedback of 2026-11-25, B3; documents only, nothing installed changes).** The
  audit record's entry said "The two new public names" and listed one, `redact_text(text,
  limit)`. It was written so on 2026-11-09 (`0d3186a`). At `v2.1.0` the module's public
  functions are `collapse_home` and `redact_error`; today they are those two and `redact_text`.
  The sentence now says one.
- **`docs/consumers.md`: the audit record's entry says what a host's test suite must do, and
  names `actor=` (2026-12-07; the consumer's feedback of 2026-11-25, B2; documents and one
  docstring sentence, no behaviour changes).** A host's test that executes a tool or a gated
  write appends a line to the operator's `~/.ibkr_core/audit.jsonl` unless a path was configured
  first, and no constructor configures one. The keychain entry and the session-owner entry each
  had a "Your test suite" paragraph; the audit record's had none. It now says to give each test
  its own path, `audit.configure(tmp_path / "audit.jsonl")` in an autouse fixture, as this
  package's suite does. Measured in a scratch home, no gateway: unconfigured, a refused tool
  call wrote its line to the default file; once configured, the default file gained nothing.
  The entry also said nothing of a tool a host runs for itself. Its "Name yourself" point now
  names `execute(..., actor="host")`, which was built after the feedback (2026-12-02, above).
  - With it, on the operator's word of 2026-12-07: one sentence of `confirm_bracket_dialog`'s
    Raises, written by the entry below, said `ConfirmationFailedError` is raised when "the
    dialog could not be completed". It now names the three cases (no dialog backend, osascript
    not found, an unreadable answer). Other dialogs that cannot be completed read as a decline
    or leave as themselves, as the type's own docstring says.
- **Gate 2's own refusals and failures have a type of their own, `ConfirmationFailedError`
  (2026-12-07; the consumer's feedback of 2026-11-25, A6).** A declined dialog and a dialog
  nobody answered already had theirs. In fifteen other places Gate 2 raised a bare
  `HumanAuthError`, which is what Touch ID (Gate 1) raises: the bracket dialog's eleven
  refusals of a pair that is not a bracket, no dialog backend available, osascript not found,
  and a dialog answering something unreadable. A host could not tell them from a Touch ID
  failure, and the audit record filed them `denied`, Gate 1's word, though on the client's
  gated writes Touch ID had been passed. They now raise `ConfirmationFailedError`, a
  `HumanAuthError` exported from `ibkr_core_mcp` beside the other two Gate 2 types. Every
  message is unchanged, and nothing is sent in any of them, as before. A bare `HumanAuthError`
  is now raised by Touch ID alone.
  - *What a consumer sees change:* a handler that matched the type exactly (`type(e) is
    HumanAuthError`, or its name) no longer matches these fifteen raises (`isinstance` and
    `except HumanAuthError` still catch them);
    the audit word is `error`, its outcome `ConfirmationFailedError`, where it was `denied`; and
    an osascript dialog process that does not return in 65 s is `ConfirmationTimeoutError`
    (`timed_out`) with the sentence the AppKit renderer already gave the same event, "… the
    order is as it was (the dialog process did not return)", where it was "Confirmation dialog
    failed: …" (`denied`). Inside a chain that last case reads "nobody answered the dialog in
    time" where it read "the dialog could not be completed (…)"; IBKR is answered no either
    way, and the audit word stays `declined`.
  - *Not changed:* the messages; what is sent; Gate 1; the declined and timed-out types; the
    rule that a `HumanAuthError` from the AppKit renderer never falls back to osascript; the
    timeouts (the dialog's 60 s, the process guards' 70 s and 65 s). `tests/security/` passes
    unedited.
  - *Not covered, as before:* not every dialog that fails to appear raises the new type. An
    osascript that exits non-zero having shown nothing reads as a decline
    (`ConfirmationDeclinedError`, `declined`); an error starting a process other than "not
    found", and tkinter with no display, leave as their own errors (`error`). Nothing is sent
    in any of them.
  - *Documents:* the new type is named in `SECURITY.md` (Gate 2's table, beside the timeout,
    and the audit `decision` row), `docs/security-architecture.md` § 6.1 (beside the timeout),
    `docs/api-reference.md` (the `HumanAuthError` row of the exceptions table) and
    `docs/consumers.md` (beside the other two); `CLAUDE.md`'s sentence on a failed gate now
    names the dialog code's own refusals.
  - *Evidence:* seven new tests. Four were red first, each for its reason: a guard that reads
    `order_confirm.py`'s syntax tree for a bare `HumanAuthError` (fifteen); a cancel whose
    dialog cannot be started, driven through the real dialog code, which the audit filed
    `denied`; the osascript process time-out; the public type. Three came from the independent
    review and pin lines that were already right: each Gate 2 type raised only with its own
    kind of sentence, read from the syntax tree (a site retyped to a decline or a timeout, or a
    bare raise through an alias or a variable, passed the first guard); an AppKit
    `ConfirmationFailedError` never falling back to a second, osascript dialog; an osascript
    answer that is neither button never passing as a confirmation. One existing test's
    assertion moves to the new type on purpose. Nine deliberate breaks of the change and the
    nine the review found surviving are each caught, and the no-ops survive
    (`scripts/audit/mutation_battery.py`). Not seen live: the cases need a broken install or a
    machine with no screen.
- **The attach dialog on a future names its contract (2026-12-06; the consumer's feedback of
  2026-11-25, A2).** Seen live on 2026-11-06 on one MES lot: the Parent section of
  `attach_order_and_confirm`'s dialog showed no contract month, `1 (multiplier unknown)` and no
  notional, so with two months of one root working only the order id and the price told the
  two parents apart. Two display facts are added, on a futures parent only.
  - *The month.* A new Parent row, `Currently at IBKR`, carries IBKR's own sentence for the
    working order with its state: `Buy 1 MES Dec18'26 Limit 7070.00, Day (Submitted)`. It is
    the field and the label the cancel and modify dialogs already show, taken from the
    order-status read the attach already makes. The row is absent when IBKR sends no sentence.
  - *The multiplier and the notional.* When the caller puts `_multiplier` on the child, the
    Parent section shows it too: `1 (×5 per contract)` and `35,350.00 USD (×5 multiplier)`.
    The ticket sent is the parent's contract by construction, so what a child states holds
    for the parent as long as the child names no other contract. A child that names another
    contract's `conid` states the multiplier for that one: its conid is overridden and never
    sent, as before, and the parent stays unknown. Without `_multiplier` both sections say
    `multiplier unknown`, as before. With `_multiplier_unknown` beside it on the child, the
    parent stays unknown.
  - *What a host should know.* The multiplier is the host's statement and nothing checks its
    value: a wrong one makes the parent's notional wrong on this screen, as on the place and
    bracket dialogs today. It must be a number (`5`, not `"5"`): a string raises while the
    rows are built, after Touch ID and before the dialog, with nothing sent, as it does on
    those dialogs. The parent's Symbol row keeps IBKR's company name; a host's `_companyName`
    stays on the child's rows.
  - *Not changed:* the ticket sent, the Gate 1 scope, the order of the gates and what runs
    before them (no new read); the attach dialog on a stock, as accepted live on 2026-10-18;
    an option parent, left to the options work; a bracket placed at entry, whose parent
    carries no `_working_at_ibkr`. `tests/security/test_order_write_boundary.py` passes
    unedited.
  - *Evidence:* 21 new cases in `tests/test_client.py` and `tests/test_order_confirm.py`,
    four red first and seventeen pinning what must not move; 29 deliberate breaks each
    caught, a no-op surviving. The committed package beside the changed one on 14,400 attach
    cases: 1,656 differ, every one on a futures parent and in those three Parent rows, and
    none otherwise (a control that hands the two facts to every parent class shows 4,704;
    one that hides the child's conid shows 240). The independent review found no way for the
    change to alter what is sent,
    the Gate 1 scope or the order of the gates. It found the other-contract case above,
    closed test-first, and five breaks no test caught, each caught now. Not seen live: the
    operator's look at a real futures attach is owed.
- **`jsonschema>=4.20.0` is a base dependency (2.2.0).** `ClaudeToolkit.execute` validates every
  call against the tool's input schema (*Security* below). The floor is the one `mcp` itself
  requires, so an install with the `[server]` extra already had it. **Breaking, narrowly:** a base
  install gains `jsonschema` and the packages it needs (`attrs`, `jsonschema-specifications`,
  `referencing`, `rpds-py`, the last one compiled).
- **Google Drive no longer signs in by itself: a Drive call without a usable token raises
  `DriveSignInRequiredError` (2026-11-30). BREAKING for a first sign-in.** Until now
  `GDriveCache` and `WebDocsStore` opened a browser at the first call that found no token, or a
  revoked one. They raise instead, and the message names the command to run once in a terminal:
  `python -m ibkr_core_mcp.gdrive_auth` (it reads `GDRIVE_CREDENTIALS_FILE` and
  `GDRIVE_TOKEN_FILE`, and takes `--env-file`). A machine that already holds a usable token sees
  no difference, and a refresh still happens by itself. `DriveSignInRequiredError` is a
  `CacheError`, so code that already catches Drive failures catches it. The entry is under
  *Security* below.
- **The stock MCP server writes the package's warnings and errors to standard error
  (2026-11-30).** Until then it discarded the package's records, and Python's last-resort
  handler printed the server's own (a fired price alert among them) unscrubbed. One line each,
  scrubbed; informational records stay off. While the stdio transport runs, anything other
  than a protocol message that is written to standard output is sent to standard error, with
  the exceptions the entry under *Security* lists. A host
  that builds its own server or calls `ClaudeToolkit` directly is not affected. The entry is
  under *Security* below.
- **An MCP client that sends an argument a tool does not declare is now refused (2026-11-30).**
  It used to be ignored. The answer is `Input validation error: Additional properties are not
  allowed ('<name>' was unexpected)`, and the handler does not run. Every tool schema now sets
  `additionalProperties` to false; the entry is under *Security* below. A client that adds keys
  of its own inside a call's arguments is refused too. A host that calls
  `ClaudeToolkit.execute` directly is not affected.
- **A backtest strategy that holds an `import` statement is refused before it runs, in a sentence
  (2026-11-17).**
  - **What a strategy sees:** `Strategy syntax error: Line 1: import statements are not available
    to strategy code; pd and np are already provided.` It used to see `Strategy runtime error:
    ImportError: __import__ not found`, CPython's own text, and a real backtest that began
    `import numpy as np` failed with it in July 2026.
  - **Breaking, in two narrow ways.** The exception is `BacktestSyntaxError`, where it was
    `BacktestRuntimeError` (both are `BacktestError`), so a caller that tells the two apart, or
    matches the text `__import__`, sees the difference. And the refusal is stricter: an `import`
    that did no harm used to let the strategy complete, whether it never executed (inside a
    function nobody calls, under `if False`) or failed where the strategy caught it (under
    `try/except ImportError`), and it is now refused like any other. The rule is the one the
    documents always stated: strategy code holds no `import`.
  - **What did not change:** what strategy code can reach. The sandbox's builtins still hold no
    `__import__`, so an `import` that ran would still fail: the check stands in front of that
    refusal, not in place of it. Source without an `import` statement is handled exactly as
    before, and source the check cannot parse is left to `compile_restricted`, as before.
  - **How:** the child parses the strategy and looks for the statement
    (`backtest._first_import_line`) before `compile_restricted` runs, so nothing of a refused
    strategy is compiled or run. It reads statements, not text: the word in a string, a comment
    or a name is not refused. A strategy with an `import` is told about the `import` only;
    anything else wrong with it is reported once the `import` is gone.
  - **Held by** 39 new tests (38 in `tests/security/test_sandbox_cold_path.py`, one at the tool
    layer) and by `tests/test_backtest.py::test_sandbox_cannot_import_os`, which now expects the
    sentence. 39 of the 40 were red before the change; the other holds something that must not
    change (an `import` beside a syntax error is still answered by `compile_restricted`) and was
    watched failing on a mutant.
- **The backtest sandbox's builtins are a list this project owns, and RestrictedPython's minimum is
  9.0 (2026-11-17).**
  - **What a strategy sees (breaking where an older RestrictedPython was installed):** `sorted`,
    `zip`, `tuple` and `bytes` are not available, on any install: `NameError: name 'sorted' is
    not defined`. RestrictedPython 9.0 (2026-11-04) had already removed them, so on a fresh
    install nothing changes; where an older RestrictedPython was installed they worked until
    now. `df['close'].sort_values()`, a tuple literal and column arithmetic do the same work.
    Where it was a 7.x, two more things go: the builtin `ExceptionGroup` and the
    `try`/`except*` statement, which RestrictedPython 8.0 removed together to close a sandbox
    escape (CVE-2025-22153). Where it was older than 8.3, one more form is refused: a
    positional-only parameter whose name starts with an underscore and is never read, such as
    `def f(_x, /): return 1`. An ordinary parameter of that name, and any read of it, were
    refused already; 8.3 closed a sandbox escape with this one.
  - **Why a list:** the sandbox copied whatever the installed RestrictedPython shipped, 81 names
    in 7.0, 8.4 and 8.5 and 77 in 9.0, and no test noticed the difference.
    `backtest._SANDBOX_BUILTIN_NAMES` is 9.0's set, written out. A name RestrictedPython adds no longer reaches strategy code until
    someone puts it on the list; a name it removes leaves the sandbox; either turns
    `test_restrictedpython_ships_no_builtin_this_project_has_not_reviewed` red.
  - **Why 9.0:** `RestrictedPython>=7.0` admitted releases whose own change log names sandbox
    escapes closed later: `try/except*` (8.0, CVE-2025-22153) and a positional-only parameter
    shadowing an injected guard such as `_getattr_` (8.3). Installing this release upgrades an
    older RestrictedPython. There is still no ceiling.
    Source: https://github.com/zopefoundation/RestrictedPython/blob/9.0/CHANGES.rst
  - **Why the four are not handed back:** not for RestrictedPython's reason (they iterate in C,
    past the `_getiter_` guard, which is plain `iter` here), but because strategy code is pandas
    and numpy expressions, literals and comprehensions; `list`, `min`, `max`, `sum` and
    `enumerate` were never available either.
  - **Held by** ten tests in `tests/security/test_sandbox_boundary.py`, four of them red before
    the change.
- **CI's test job runs on the weekly schedule too, not only on a push (2026-11-12).** The
  schedule ran the dependency audit alone: the test job carried `if: github.event_name !=
  'schedule'`. So a dependency release that broke the code was seen at the next push to `main` —
  and between 2026-09-22 and 2026-11-12 there was none, while pandas 3.1.1 broke a documented
  backtest strategy and pytest 9.2.0 began tripping the suite's own human-gate alarm. The
  condition is removed and `test_the_ci_test_job_runs_on_the_weekly_schedule_too` holds it (red
  before the change). A schedule runs on the default branch only, and GitHub pauses it after 60
  days without repository activity. The two defects it would have shown are **not fixed by this
  entry**.
- **`add_indicators`' result says how a continuous chart differs from the contract it computes on
  (register F4, 2026-11-12; the operator's wording, approved verbatim).**
  - **What changed:** under the first note, every result now reads: "A future contract is computed on its
    own contract's prices. A continuous chart (TradingView's ES1!, for example) joins contracts, so its
    bars before a contract switch are the earlier contract's, back-adjusted only if that chart setting is
    on. A line that reaches back across a switch can therefore read differently: window lines (SMA, WMA,
    VWMA, the bands' width, Stoch, %R) only while their window spans the switch, and recursive lines (EMA,
    SMMA, RSI, MACD, ATR) by an amount that shrinks with every bar after it. To compare, use the chart of
    the contract itself."
  - **Measured the same day, against TradingView:**
    - on ESZ2026's own chart, the EMA 200 hl2 equalled this package's to the cent, same bar, identical
      O/H/L/C;
    - so did ES1!'s, about two months after its 2026-09-15 switch;
    - on 2026-10-06, about three weeks after the switch, ES1! read 0.03 away;
    - TradingView's back-adjustment is off by default.
  - **Test:** `test_add_indicators_says_how_a_continuous_chart_differs_from_the_contract` pins the wording,
    red before the change and red against a one-word mutant.
  - **Corrected on the way:**
    - the tool's description now lists the recursive lines as EMA, SMMA, RSI, MACD and ATR (it read "EMA,
      RSI and MACD");
    - `docs/indicators-reference.md` no longer says the history "never matters" for RSI and MACD once their
      minimum bars are there. At those minimums the starting value still carries much of the result, and
      the reference now gives the arithmetic.
- **A session write made from the gateway's command line names it in the audit record
  (2026-11-11; a follow-up to register F45).** `python -m ibkr_core_mcp.gateway …` now runs its
  subcommand inside `audit.context(client="ibkr_core_mcp.gateway", agent="none")`, so
  `--release`'s logout and a restart or its refusal from `reset` / `up --allow-restart` say where
  they came from. Until now the record read `client: unknown, agent: unknown` — seen 2026-11-09
  on the operator's gateway, on a refused `reset`. `none`, not `unknown`: no agent acts on a
  command line, an operator typed it. The names end with the command (a record made after
  `main()` returns reads `unknown` again), and `GatewayManager.startup()` and a host calling
  `establish` are still the host's to name. Tests: the real `release_session` through
  `preflight --release` with its POST stood in, and `up` / `reset` with an owner that records;
  five mutations each red (the context removed; the agent or the client left out; the names
  never taken back; a client naming the consumer, which the existing consumer-name guard also
  refuses). Not seen live.
- **`GatewayManager.startup()` is the owner's sequence: `get_session().establish(self,
  url=…, allow_restart=False)`, True when the session is LIVE (register F45, step 2, commit
  10/13).** The command line's `up`, a host's button and this method now share one sequence and
  cannot drift. Gone with the old body: the two `input()` prompts (the owner polls until
  authenticated, connected and confirmed against a data endpoint, or its 300 s timeout) and
  step 1's gate inside the method. What that gate held is held by the owner's rules, with two
  differences a consumer should know: a login IBKR **refused** is named before the page opens
  and the page still opens — the operator's rule of 2026-10-12 (the remedy is a website login,
  then one gateway login; withholding the page would deadlock it), which step 1's gate had
  overridden; and a login IBKR is still **validating** gets no second page — the owner's one
  addition in the move, since its rule had no case for it and step 1's protection would have
  gone with the body it guarded (`test_a_login_ibkr_is_still_answering_gets_no_second_page`).
  A LIVE session is left alone; CONTESTED and BORROWED are reported and never resolved from
  here; a gateway that does not answer gets no page. The F44 window handling is the owner's:
  closed at the first authenticated-and-connected reading, left open and said otherwise.
- **`GatewayManager.start()` and `restart()` are guarded: a LIVE, REFUSED or VALIDATING
  session raises `RestartRefusedError` before any Docker command (register F45, step 2,
  commit 9/13; condition F).** A restart gives the gateway a fresh Java process and so ends
  whatever session the container holds. The guard is the consumer's reset rule as a function,
  `gateway.manager.restart_refusal(api_url) -> (code, reason) | None`: read the session; a
  gateway that does not answer has nothing to protect (None — `startup()`'s own path to
  `start()`); FREE is refined by the gateway's log; READY, REFUSED and VALIDATING refuse with
  the verdict's code and its headline and guidance (a working session must not be ended for
  nothing — a needless re-login is what escalates into the IB Key challenge; a restart did not
  clear IBKR's refusal on 2026-10-08; a login IBKR is still answering would be cut off); FREE,
  BORROWED and CONTESTED go ahead. `start(force=True)` / `restart(force=True)` skip it. The
  owner's `recover(..., force=False)` turns a refusal into a reading — the phase from the wire,
  the refusal as `detail` — and `establish()` never forces. `RestartRefusedError(GatewayError)`
  carries `.code` and `.reason`. Tests: the reset rule's cases on `start()`, the refusal
  function over eight readings, the owner's handling; five mutations red one at a time.
- **`GatewayManager.startup()` reads the session before opening any login page, and opens none
  on a reading that must not be logged into (register F45, step 1).** After `wait_for_gateway`
  it runs the pre-flight's rule — `preflight.read_state`, `verdict`, the gateway's own log after a
  FREE reading — and acts on the verdict: READY returns `True` at once; CONTESTED, BORROWED,
  REFUSED, VALIDATING, and a gateway that stopped answering between the wait and the read, print
  `[WORD] headline`, the guidance and "No login page opened." and return `False`; only FREE goes
  on to the login window as before. `is_authenticated` cannot tell those four from "nobody has
  logged in", and on three of them a login is the wrong move (the IB Key escalation, the
  tug-of-war, a refusal that needs a website login first). The log is read only after a FREE
  reading. See `docs/consumers.md`.
- **`GatewayManager.start()` restarts a current container in place instead of removing it, and
  `restart()` is `start()` (register F43; claudia_ui gap #93).** Every start removed the
  container and ran a new one, and the gateway's own log — kept in the container, the one place a
  login IBKR refused shows — went with it. A container that runs the image the tag names now and
  was made with the manager's own run options, recorded on it as the label
  `ibkr-core-mcp.run-options`, is `docker restart`ed instead: a stopped one starts, a running one
  gets a new Java process, so the session is as clean as before and the container's files are
  kept. Any other container — another image, other options, not this label — is removed and run
  anew as before, and so is one Docker will not restart. That is Docker Compose's rule: it recreates a
  container when "the service's configuration or image was changed after the container's
  creation" (https://docs.docker.com/reference/cli/docker/compose/up/). The label, not the port
  alone, because a container keeps the options it was made with: the `TICKLE_*` variables removed
  on 2026-08-07 would have stayed in a reused container. Measured 2026-11-07 on a throwaway
  container: `docker restart` started a stopped one and gave a running one a new pid, and a file
  written inside survived both. Containers made before this release do not carry this label, so the
  first start after upgrading recreates the container once. Seen live on the gateway's own container
  the same day, with no login: recreated once, then a stop and a start restarted it in place, its
  log kept and appended to.
- **`preview_order` previews a fractional quantity as given (register F37; claudia_ui #18).** The
  tool cast `quantity` to `int` and its schema typed it `integer`, so a 1000.5 ticket was previewed
  as 1000 and the preview did not describe the order about to be proposed. IBKR's whatif takes
  `quantity` as a float ("the total number of shares traded", archived reference) and accepts a
  fraction where the contract's rules permit it (measured 2026-10-06: EUR.USD SELL 1000.5 priced
  with IBKR's own arithmetic on the fraction; CHF.USD 1000.5 → IBKR's own HTTP 500). The schema is
  `number` and says a fraction is previewed as given; a whole number — `10` or JSON's `10.0` — still
  goes out as the int `10`, as every preview was sent until now, and the headline states the
  quantity priced (`SELL 1000.5 EUR.USD`); zero and negatives are refused as before ("a positive
  number"). ClaudIA's side (fractional proposals) was built and live-verified on FX 2026-10-06.
- **The Gate 2 dialog is the core's own modal window, one layout at every height (claudia_ui
  gap #111; operator 2026-11-06: "buttons CENTERED, same order blue-red AND side by side …
  always the same and expected").** `_order_dialog.py` drew an `NSAlert` until now, and NSAlert
  chooses among three layouts by its content's height and its labels' width (measured
  off-screen 2026-11-06, macOS 27 / PyObjC 12.2.2): the same bracket dialog came out with its
  buttons side by side at the bottom right one time and stacked and centred the next, and the
  swap that put the validating button first ran on one of the three. `_build_dialog` now lays
  out a titled `NSWindow` with no close, minimise or zoom button — the icon, the title, the
  typed rows, the disclaimer, the banner, and ONE row of two equal 150 × 32 pt buttons 12 pt
  apart, centred, the validating button blue on the LEFT and the abandon button red on the
  RIGHT — and `_run_alert` runs it with `runModalForWindow_` at `NSModalPanelWindowLevel`.
  Each button's target is a plain Python `_Decision` whose two methods stop the loop with 1000
  and 1001, the codes `outcome_token` already read, so the three stdout tokens, the JSON
  payload, the timer in `NSModalPanelRunLoopMode`, `order_confirm.py`, the AppleScript
  fallback and every caller are unchanged; Escape stays the abandon button's and Return is
  nobody's. The tests find each button by its TITLE and hold the frames (blue left of red,
  equal, 12 apart, centred in the window), the same frames at a 100-pt and a 2,000-pt body,
  the mask and level, the click → code → token chain and the icon fallback; ten mutants each
  killed by its own test; the three dialogs drawn off-screen from the shipped code. Sources:
  Apple, `runModal(for:)` — "returns the argument passed to stopModal(withCode:)", centres the
  window and makes it key itself, fires only the modal loop's timers; `NSButton.keyEquivalent`
  — none by default. **The validating button also refuses keyboard focus**
  (`refusesFirstResponder`): with Full Keyboard Access on, Space presses the focused button, and
  "explicit mouse click on the confirm button" (SECURITY.md § Gate 2; OWASP Transaction
  Authorization § 1.1, What You See Is What You Sign) must hold for the keyboard too — the
  abandon button may take focus, so Space can at most abandon (review finding, operator
  2026-11-07). **What keeps the button target alive** is PyObjC's outer autorelease pool, not
  the Python reference (`NSControl.target` is weak and points at the proxy; measured:
  `objc.recycleAutoreleasePool()` makes a target None, nothing in this one-shot script recycles
  it, and the live loop kept the target through a 49-second dialog; were it ever gone, a click
  would do nothing and the dialog would end TIMED_OUT, never CONFIRMED). Seen live 2026-11-07
  from ClaudIA: the place dialog three times, the cancel dialog, the bracket dialog — the one
  layout at every height, each ended with the red button; a dialog left alone timed out at 60 s
  (claudia_ui Live Test Log).
- **`add_indicators` tells the model how to report its lines (register F40, claudia_ui gap
  #95).** Live 2026-10-08 the tool returned `EMA 20 hl2: 332.05 (over 123 bars)` and the reply read
  `EMA 20 (hl2): 332.05`, "rising": the clause agreed on 2026-10-06 — the number of bars a
  recursive average was computed over, which is part of its value — was dropped, and a slope the
  result does not carry was added. The fix is in the tool's own text, not a host's prompt
  (operator 2026-10-08; Anthropic ranks the tool definition above prompt rules for how a model
  uses a result, https://www.anthropic.com/engineering/writing-tools-for-agents): the description
  now says to report each line as printed, `'(over N bars)'` included, and that no line carries a
  slope, trend or direction; and the result's own first body line repeats it on every call —
  `Quote each line as printed, '(over N bars)' included — the bar count is part of the value; no
  line carries a slope, trend or direction.` Verified on the live path by the host
  (claudia_ui's live list): the reply quotes the clause and adds no direction — left to that run.
- **The bracket dialog is three sections, each titled once (operator design 2026-10-19, after
  the first live bracket).** `Parent`, `Profit taker`, `Stop loss` — a blank line, the title once in
  bold, the leg's rows indented beneath it — instead of `Parent — Symbol`, `Stop loss — TIF` on every
  row; `Account` and the banner's `Action` stay above the sections, and the Parent section keeps the
  parent's own Action, which an attach dialog had shown nowhere (its top-level Action is the child's).
  A section is a dict value in `details`, drawn the same way by all three renderers
  (`_detail_lines` for osascript and tkinter, `_order_dialog._run_alert` in AppKit); a `⚠` row inside
  a section is red and bold like a top-level one. `At IBKR` and `Notional (est.)` are Parent rows;
  each child section opens with `Held by IBKR: until the parent fills`. **The `Children together`
  paragraph is withdrawn** ("too long text is NOT explicit and loses impact"): the one thing it had
  to say, the partial-fill risk, is the red `⚠ Partial fill` row, now one sentence — `Parent N lots
  without All-or-None: it can fill in part, and IBKR does not document what becomes of the N-lot
  children.` — shown exactly when the risk exists. Review item 2026-09-08 (the aggregate reading)
  is superseded by this.
- **`_resolve_reply_chain` extracted from `place_bracket_and_confirm` (2026-10-17).** The walk
  over every index of a multi-ticket reply chain is one private method, shared by the bracket
  and the attach writes. No behaviour change: the existing `test_place_bracket_*` tests pin it —
  a reply on the second ticket, a terminal leg kept while another still replies, a re-sent
  reply id refused, replies answered in index order back-to-back.
- **The indicators are witnessed against a TradingView chart (2026-10-06).** The operator's
  screenshots of ES1! 1h on the bar that opened 2026-10-05 16:00 ET against `add_indicators` on
  ESZ6: SMA 25 / 50 / 100 / 200 hl2 and the three `BB 200 SMA hl2` pairs (StdDev 1, 2, 3) agree
  to the cent, ten of ten figures; with Basis MA Type = EMA the band half-widths are unchanged to
  the cent — so the deviation does not follow the basis type, as `indicators-reference.md` §4
  read TradingView's help text — and the EMA basis is 0.10 apart (7,759.80 against 7,759.90),
  which is the EMA's dependence on its history: computed over 479 bars here, the whole chart
  there; measured over 1,000 or more bars it is within 0.03, the pre-roll difference between
  ES1! and ESZ6's own bars. §12 of the reference carries the table, the measurement and a rule
  of thumb (fetch at least five times an EMA's length for cent-level agreement); the one item
  left not established is the EMA basis against a chart with identical history. **Built on the
  operator's yes ("as text, not charting"): an `EMA` or `SMMA (RMA)` line, and a band line
  whose basis is one, adds `(over N bars)` — `EMA 200 hl2: 7759.90 (over 479 bars)` — the one
  piece of information that explains such a gap; SMA, WMA and VWMA lines are unchanged, as are
  RSI and MACD. Tests: the three types on the worked frame; two mutants red.**
- **A bar size outside IBKR's step table is refused before any request, second bars with
  their own reason (register F22).** `get_market_history`, `get_market_history_paginated` and
  `fetch_market_data` refuse `bar` values that are not one of the fifteen sizes IBKR's step
  table offers (`_bar_problem`), the way a period outside the grammar has been refused since
  `1165894`: IBKR answers a size it does not know with a size of its own. Second bars are the
  named case: `bar=1S` is real at IBKR (re-measured 2026-10-05 — 300 genuine one-second bars
  for five minutes, `barLength: 1`) but their `t` is 60 seconds apart, the last of them reading
  18:53:59 ET for a true 13:59:58; until now the client lowercased it to `1s`, which IBKR
  answers with HTTP 500, three attempts and an unhelpful error. The operator's decision: no
  stamp is ever changed in this package, so this package refuses second bars with that reason and the
  list of sizes offered, and remain a question for the study database's own design. The paging
  loop also sends `bar` lowercased now, as the single call has since 2026-07-06. Tests: four
  bars × two methods at the client, the tool's refusal (nothing resolved, read or cached), the
  lowercased loop; mutants red (seconds branch removed, single call unchecked).
- **`fetch_market_data` never keeps a half candle: a bar is stored only once its period has
  ended for a minute before the read, and every result says when IBKR was read (market-data
  step 5, operator 2026-10-05).** Measured that evening on the live gateway: an un-anchored
  history request's newest bar is the one IBKR is still writing (ES 1h at 18:04 ET: the 18:00
  bar, close 7,833.75 → 7,834.75 and volume 1,263 → 1,380 between two reads a minute apart;
  a 1-minute bar appears about 6 s into its minute), and IBKR publishes a bar's last trades one
  to four seconds after the bar ends (eight bars watched: short of its last trades at +0.5 s in
  three of five, final from +1.5 s in five of five, once still short at +3.5 s; nothing moved
  later, and an anchored re-read agreed with every final value). Until now the fetch stored
  that newest bar under today's key, a hit later the same day served it as it stood with no
  word on when it was read, and `add_indicators` reported its price as "last close". The
  operator's rule: "Do NOT attempt to make half candles" — a hard-coded delay, acknowledged;
  "accuracy and precision is number one priority, speed is not"; the tool is for analysis and
  backtesting, the live chart is TradingView's. So `_SETTLE_SECONDS = 60` (fifteen times the
  longest lag seen): at the fetch, a bar whose period — the requested bar size — had not ended
  a full minute before the read is not kept, the result names it (`Not kept: the bar stamped
  2026-10-05 18:00 ET — a bar counts once its period has ended for a minute before the read.`),
  a fetch whose every bar is still open saves nothing and says so, and the cache therefore
  holds completed bars only — `add_indicators`, `run_backtest` and `get_analytics` inherit the
  rule without a line of their own. A daily bar is kept from the next morning. Every fetch
  result carries `read from IBKR 2026-10-05 17:28 ET`; a cache hit carries it from the
  manifest's `cached_at` (`read time not recorded for this entry` on older rows). Tests: the
  rule at −30 min, +30 s and +60 s, the all-open fetch, the hit's read time; three mutants red
  (margin 0, strict boundary, bar length dropped). Entries saved before 2.2.0 may end with a
  bar that was open at their read; the cache is flushed at the pin move. Docs:
  `tools-reference.md`, `market-data-conventions.md`, `indicators-reference.md` (the "last bar
  in progress" item moves from not established to handled), `ibkr-api-behaviors-reference.md`.
- **Time in force is documented in one place, and two comments that misstated IBKR are
  corrected (register F11, F15).** New section in `docs/order-management-examples.md`: the
  three places IBKR states TIF values and how they disagree — the order body's enum (`DAY`,
  `IOC`, `GTC`, `OPG`, `PAX`), the overnight page (`OVT`, `OND`), and each contract's own rules
  (which also return `GTD`); what a stock and a future returned (2026-09-24); how a TIF reads
  back (`DAY` on the status endpoint, `CLOSE` on the live-orders one); what each surface of this
  package does — the client sends a body's `tif` as given, `preview_order` offers four values
  and cannot preview `GTD` / `OVT` / `OND`; auction orders; and what is not established (`PAX`,
  `MOC` / `LOC` on place, a `GTD` order's expiry). `preview_order`'s code said its four values
  were "IBKR's place-order enum" citing a page that carries no TIF list, and that `MOC` / `LOC`
  "are not in the documented type list" — IBKR's enum has five values, on another page, and
  `MOC` / `LOC` are documented for the Web API on IBKR's order-type pages. No behaviour changed.
- **The indicator study `generate_pinescript` writes lets the chart choose each price
  source.** Every call had `close` written into it, so a study on (high + low)/2 meant editing
  the script. Each indicator that takes a source — RSI, MACD, the bands, EMA, SMA — declares
  it as a TradingView input, `input.source(close, "… Source")`: the default is unchanged, and
  any source is one choice in the script's settings, per indicator (operator, 2026-10-05:
  keep the default, as long as hl2 is easy to specify). The tool still takes no lengths or
  sources; the strategy script generated from a backtest is unchanged. Not compiled in
  TradingView by this change — the syntax is the one in TradingView's v5 manual.
- **`add_indicators`' output with no settings given is not what it was.** The Bollinger bands
  are computed on `hl2` (they were on `close`), and are labelled `BB 20 SMA hl2 2: basis /
  upper / lower` where the line read `BB Upper/Mid/Low`; RSI and MACD name their source
  (`RSI(14) close`); the configuration is printed above the values; a value that does not exist
  reads `n/a` with the reason where it read `nan`. `source="close"` restores the previous bands.
- **The Gate 2 dialogs, reviewed with the operator on the rendered dialogs, one at a time
  (register F6; claudia_ui gap #67).**
  - *One colour rule:* on every dialog the button that validates is solid blue and the button
    that discards is solid red, each with a white title; the banner says what the action is. All
    buttons were neutral grey. The fill is the button's own layer, not `bezelColor`: AppKit
    draws a tinted bezel only while the window is active, and a dialog that opened while the
    operator was typing elsewhere showed white titles on grey. The red is the banner's, by one
    constant; `hasDestructiveAction` (pale pink, red text) was shown and rejected.
  - *The cancel dialog's buttons are `VALIDATE` and `DISCARD`* (were `CANCEL ORDER` and
    `KEEP ORDER`), and the validating button comes first whichever way the system lays the row
    out — side by side it used to come second. Moved, not re-added: the button that reports
    CONFIRMED is unchanged. **A consumer naming the Gate 2 cancel button must update.**
  - *An abandon says what it leaves:* "Not sent — nothing reached IBKR." (place, bracket), "Left
    unchanged — the order is as it was." (modify), "Kept — the order is still working."
    (cancel), "Not confirmed — the order was not placed." (reply), raised as
    `ConfirmationDeclinedError`. It was `HumanAuthError("Order cancelled by user")` on every
    dialog, the cancel dialog's `KEEP ORDER` included. **A consumer that matched those words
    must match the type.**
  - *The reply dialog reads `CONFIRM` / `CANCEL`* (were `CONFIRM REPLY` / `DO NOT REPLY`;
    register F35, reviewed on the rendered dialog for a new order and for a modify), and its
    sentence says what each button does for the write the question belongs to: "CONFIRM sends
    the order. CANCEL: the order is not placed.", or, on a modify, "CONFIRM applies the change.
    CANCEL: the order stays as it was." — with "Not confirmed — the order is as it was." as
    that case's abandon sentence. `confirm_reply_dialog` takes `modifies=`; the reply chain
    passes it from the write's authorization (`OrderWriteAuthorization.kind`).
  - The banner text is centred; the banner for an unstated side is a caution yellow
    (0.90, 0.72, 0.00), the amber before it "not a good color" on screen.
  - Each dialog must state its abandon sentence: the shared renderer has no default for it.
    The colours are one rule for every dialog, not a setting.
- **A reply that was not confirmed says what happened and why (register F34).** The reply chain
  raised `HumanAuthError("User declined IBKR order reply")` whenever the reply dialog did not
  end in a confirmation — a decline, a dialog nobody answered, and a dialog that failed alike.
  It now raises `ReplyNotConfirmedError`, still after answering IBKR no: "IBKR asked for a
  confirmation before accepting the request, and it was declined at the dialog — IBKR was
  answered no. IBKR's question: "…"", or "…and nobody answered the dialog in time…", or "…and
  the dialog could not be completed (…)…". The question is IBKR's text as the dialog showed it,
  on one line; `__cause__` is the dialog's own error. Deliberately not either Gate 2 type and
  never "nothing was sent": the write had been posted when IBKR asked. **A consumer that matched
  the words "declined IBKR order reply" must match the type.**
- **`get_trades(source='store')` reads the Flex dataset (register F20, claudia_ui gap #74).** It
  summed `realized_pnl` from the legacy `trades` table, which holds a fill captured live and
  its statement row under two ids and no realised figure for rows imported before 2026-05-26,
  so its total disagreed with the rule reconciled against IBKR's annual statements. It now
  lists `FlexDataset.executions` — the statement executions, each once — and its total is
  `realised_window`'s for the same dates, to the cent. The header names the statement's own
  `toDate`; the end date is inclusive (the legacy reader compared a date with a timestamp and
  dropped the end day); the symbol is IBKR's statement symbol, matched without regard to the
  case of its ASCII letters (a future's is its contract symbol, `ESU6`); fills since the last
  statement are named as absent — `source='live'` has them.
- **`verify_flex_import` compares the XML's tradeIDs with the Flex dataset's
  (`FlexDataset.trade_ids`)**, not the legacy table's. On a real store the two sets were equal;
  the legacy table's other ids were live-captured duplicates.
- **`ibkr://trades/recent` lists the 100 newest statement executions (T+1)** in the key set it
  has always served (`execution_id` is the tradeID, `size` signed, `commission` a positive
  cost), plus `trade_date`; each execution appears once.
- **`get_trade_date_coverage` counts the Flex dataset** — statement rows by IBKR's trade date,
  live placeholders by their fill date — instead of the legacy table. `total_trades` is now a
  count of executions, not rows (1,255 against 1,388 on a real store), and a gap that began
  with an FX fill on a Friday evening now begins on that fill's trade date, the Monday.
- **`sync_flex_trades` reports the Drive backup and re-validates the dataset after every pull,
  whoever started it:** "store.db backed up to Drive account_data/.", "store.db unchanged by
  this pull — Drive backup left as is.", or "⚠ store.db Drive backup failed: <reason>", and a
  warning line when the dataset fails validation.
- **The MCP server's `--stream` loop records each execution in the Flex dataset as a
  placeholder**, as `get_trades(source='live')` has since 2026-08-04, so the activity report
  sees the fill and its statement lands on the same row.
- **The legacy `trades` table is no longer written (register F20).** Nothing read it since the
  entries above, and four calls still wrote it: `FlexQueryClient.fetch_trades` and
  `import_from_file` (the tools `sync_flex_trades`, `sync_flex_archive` and `import_flex_file`),
  `get_trades(source='live')`, and the MCP server's `--stream` loop. Each wrote it before the
  write every reader uses, so a failed legacy write left a statement or a streamed fill out of
  `flex_trade` (measured on scratch stores with that write made to fail, 2026-12-09). The
  table and its rows stay in every store; no row is changed or removed. What a caller sees:
  - `fetch_trades` and `import_from_file` return the same list as before, built from the Flex
    import's own parse, and empty for a statement it cannot parse (review finding 2, under
    *Fixed*); the statement's rows go into the Flex dataset only;
  - a statement the Flex import refuses (IBKR added a field) has none of its rows stored, and
    the tools say so: `sync_flex_trades` leads with "⚠ Flex statement NOT stored (<kind>): …"
    and "None of its rows were stored" (it read "⚠ Flex archive NOT updated … The legacy
    trades table DID update …"); `import_flex_file` answers "⚠ <file> NOT stored (<kind>): …"
    instead of "Imported N trades"; `sync_flex_archive` gives the file its own "⚠ <file>: NOT
    stored (<reason>)" line with a "Fix:" line under it, and its first line counts only the
    stored files and their trades. `sync_archive_from_drive`'s entries carry `stored`,
    `reason` and `remedy`, and its
    `"trades"` total counts the stored statements only. On a pull the XML is still archived
    to Drive, and the session log and the manifest still get their rows.
    "Flex sync complete: N trades fetched …" is unchanged;
  - a store that cannot be opened during a pull no longer raises out of `fetch_trades`. It
    did, from the legacy write, before the XML was archived. The pull now returns its list,
    the failure is kept on `last_archive_result` (kind `database`), and the XML is still
    archived, so the statement can be imported once the store is back. The
    `sync_flex_trades` tool reads the store again after the pull, so with a store that
    cannot be opened at all it still answers with its error text;
  - `get_trades(source='live')` shows "⚠ Trade history could not be saved to local store." when
    the `flex_trade` write fails. It used to show it when the legacy write failed, and nothing
    when the write that matters failed;
  - the coverage line's "⚠ FLEX DATASET EMPTY" no longer says its counts come from the legacy
    table: they are live fills not yet on a statement.

  A new test file, `tests/test_legacy_trades_table.py`, keeps the table out. It fails when
  the package or `scripts/` uses one of the table's three methods again, or writes the table
  or changes its definition in SQL anywhere but `store.py`. It was watched failing on eight
  mutants, three of which only it catches.
- **`GatewayManager.open_login_page()` opens the login in a small Chrome window of its own and returns
  its `LoginWindow` (register F44; claudia_ui gap #102)** — its own profile `~/.ibkr_core/login-chrome`,
  app mode, 540×680, the gateway's login frame (operator: "smaller but still perfectly good"). The launch
  is list form, no shell, in a process session of its own, and Chrome receives only named environment
  variables (`PATH`, `HOME`, and those Windows and Linux need for a window), so a host's secrets stay in
  the host. No Chrome, or one that will not start → the default browser's tab, as before, and `None`.
  `startup()` closes the window once the session is verified; a failed login leaves it open. Nothing
  keeps a window on top — no browser or Chrome switch can. Measured 2026-10-13 against the live gateway:
  two logins through the window, each closed through its handle with no Chrome left behind; the
  gateway's certificate warning shown in a fresh profile and not again at the second login, six hours
  later; and `/portfolio/accounts` and `/iserver/accounts` answered with no cookie at all (12 reads, two
  sessions), so a login in the window's own profile takes nothing from a client that sends no cookie.
  Not measured: what a stale default-profile cookie does, for a client able to read Chrome's cookie
  file — on the Mac measured, `BrowserCookieAuth` was refused that file ("Operation not permitted") and
  sent none.

### Deprecated
- **`IBKRClient.logout()` and `IBKRClient.reauthenticate()` — removed in 3.0 (register F45,
  step 2, commit 12/13).** Each emits a `DeprecationWarning` naming the gateway session's one
  owner, `ibkr_core_mcp.gateway.session`, and still sends its request. The replacements: `python
  -m ibkr_core_mcp.gateway preflight --release` / `release_session(url)` for the one opt-in
  logout; `reset` / `recover()` for a session a restart can clear; nothing for a soft timeout,
  which the owner's poll recovers. `test_gateway_boundary.py` keeps both in the owner set until
  3.0. See `docs/consumers.md`.
- **`SQLiteStore.get_trades`, `get_all_execution_ids` and `upsert_trades` (the legacy `trades`
  table).** ibkr_core_mcp no longer writes or reads the table (Changed, above), so a reader's
  rows stop at the upgrade. Each method now emits a `DeprecationWarning` that says so; the two
  readers emitted none before (measured 2026-12-09). Use `FlexDataset.executions` and
  `FlexDataset.trade_ids`; a live fill is stored by `SQLiteStore.upsert_flex_trades_from_live`.
  The three keep working until 3.0, which removes them.

### Fixed
- **An attach reads its parent again after the dialog, and sends nothing if it no longer reads
  as the dialog showed (2026-12-18; the review of the order path, finding 4; never
  released).** `attach_order_and_confirm` read the parent once, before Touch ID, and never
  again. Touch ID and the dialog can take about two minutes between them: a parent cancelled,
  filled in full or cut from 5 to 1 in that time still had its child sent, after a dialog that
  had said "Submitted". The parent is now read a second time, after the dialog, and the child
  is sent only when the two reads agree on everything the child is derived from and everything
  the dialog stated about the parent: contract, side, size, order type, prices, time in force,
  state, the number of children already attached, and IBKR's own sentence on a future.
  Otherwise the method raises `OrderValidationError` (a `ValueError` and an `IBKRCoreError`;
  the audit record says `refused`) and nothing is sent. Three cases: the parent is no longer
  working; it differs, and the message names each fact with both values ("size: 2, now 1"); or
  it could not be read again (IBKR refuses the read, nothing answers, or the answer is no
  order record), that read's own error kept as `__cause__`. Every such message ends "The
  attached order was not sent." A move between two working states, `PreSubmitted` to
  `Submitted`, is refused as well, because the dialog stated the state. One more
  `GET /iserver/account/order/status/{orderId}` per attach, retried like any read. Decided by
  the account holder on 2026-12-18, with its scope: the check belongs to the placement; once
  the child is placed, a parent that changes is the trader's to manage, and nothing watches it.
  Three limits stay, and the docstring names them: the moment between the second read and the
  request; a fill of part of the parent between the two reads, which neither read looks at;
  and the time IBKR's own questions take once the request is sent, during which the parent is
  not read (IBKR warns that other requests can cancel an order whose reply is pending). The
  method is new in 2.2.0, so no caller of 2.1.0 is affected. Twenty-three tests, twenty-two in
  `tests/test_client.py` against the wire stand-in and one in `tests/test_audit.py`: fourteen
  seen failing before the change, one added when a deliberate break of the fix survived, and
  eight from the change's own review, three of them seen failing first (a read that nothing
  answers left as a `requests` error, which a host reads as a write that may have reached
  IBKR; an answer that is no order record left as a `TypeError` or an `AttributeError`). The
  stand-in of the "sent once" attach case now answers two reads, and `SECURITY.md` says what
  the audit word `refused` covers after a gate.
- **The type check passes again, now under mypy 2.5.0, and the two Drive folder lookups and the
  manifest download have their first unit tests (2026-12-17; CI run 50193546620; one package
  file, `cache.py`, and what it stores and returns is unchanged).** CI installs its tools fresh
  on every run, and on 2026-12-17 that brought mypy 2.5.0, which reports four errors 2.4.1 does
  not. Three are in `cache.py`: `_resolve_cache_folder`, `_resolve_account_folder` and
  `_load_manifest` each stored an untyped value on a declared attribute (Drive's answer, or
  `json.loads`'s for the manifest) and returned the attribute, which 2.5.0 reads back as `Any`.
  One is a list in `tests/test_client.py` whose item type it does not infer. In `cache.py` a
  `cast` now gives each of the five values its type where it is stored, the spelling
  `flex_sync.py` already uses, and `cast` returns its argument as it is when the code runs. In
  the test the list's last item is declared. Both versions accept both. A first spelling, a
  declared local in each function, passed too, and its independent review showed why not to
  keep it: 2.5.0 reads a declared local back as `Any` in the same way, and that spelling passed
  only because one branch of each `if` carried the annotation. The review measured the `cast`
  in its place. The lines had no unit test: `coverage run` on the unit suite executed nothing of
  what the three functions ask of Drive. No older test gets that far; those that go through
  Drive use a fixture that hands over a folder already found and a manifest already loaded. So
  five cases came with the change: a folder found, a folder created, the manifest downloaded,
  each returned, kept on the instance and not asked of Drive a second time, and the folder
  query sorted oldest first. They pass on the lines as they were and as they are. Thirteen
  deliberate breaks all survive the cache tests as they were and are each caught by a named
  test now, a comment-only change surviving. Still run by no unit test: the early return for a
  configured account folder, and a Drive that holds no `manifest.json`. `cache.py` goes from 63%
  to 76% under the unit suite. Why the pre-push hook let the errors through: this worktree's
  environment had mypy 2.4.1. `scripts/check_env_drift.py` names 39 of 117 packages behind a
  fresh resolve, and it was not run before the push of the entry below (`CLAUDE.md` § Dev Setup
  says when to). The four gates were run on a fresh resolve as well, on Python 3.11. mypy's
  notes for 2.5 name no change to assignment; their nearest entry is "Limit special treatment
  during narrowing to imprecise forms of `Any`"
  (https://mypy.readthedocs.io/en/stable/changelog.html, read 2026-12-17). So the cause given
  here is the measurement under both versions, not the notes.
- **A Touch ID refused on `place_order_and_confirm` or `modify_order_and_confirm` now leaves its
  audit record (2026-12-17; the review of the order path, finding 1; never released).** Those two
  ask for Touch ID themselves, once for the whole chain, and only then enter `place_order` or
  `modify_order`, which carry the record. So a Touch ID refused or timed out there raised
  `HumanAuthError` and left no line, on the two calls a host normally places and modifies
  through; the same refusal on the six other public writes was recorded `denied`. Nothing was
  sent in either case. The test that held the record reads a decorator on the seven
  `GATED_OWNERS`, and these two are not among them, so it could not see the gap. Each of the two
  now records a write that ends before its gated method is entered, under that method's name
  (`place_order`, `modify_order`), with the order's fields and the account masked as on every
  record. A Touch ID not passed is `denied`: the line the gated method writes for the same
  refusal when it is called directly. A body that cannot be read ends before any gate and is
  `error`, with the entry point's own exception type. A write that goes on is recorded once, by
  the gated method, as before: the decorator on the entry point as well would record every sent
  order twice. The gates, their order, the Touch ID scope and what is sent are unchanged. **What
  a host can notice:** one more line in the audit file when Touch ID is refused on those two
  calls, or when anything else ends the write in those first steps. The audit record is new in
  this release, so no released version had the gap. Tests: seventeen new cases, six red first.
  The list of cases is checked against the public methods of `client.py` that call
  `require_touch_id` or `_authorize_order_write` themselves, so a ninth that asks that way fails
  until it has a case; one that asks through another helper, or from another module, is not
  seen. Fifteen deliberate breaks each caught by a named test, a comment-only change
  surviving. The independent review of the change found it doing what it says and changing
  nothing else, on 21 cases run before and after. It found one thing the design rests on held
  by no test: with the gated call moved into the recorded steps, an order declined at Gate 2
  was written twice and the whole suite stayed green. Two of the seventeen cases now hold it,
  watched failing on that break. Still held by no test: the exception object a caller
  receives, and an interrupt at the prompt. One package file, `client.py`, and one sentence in
  `audit.py`'s docstring. `SECURITY.md` § Audit Record and its rule 15,
  `docs/security-architecture.md` § 4 and `CLAUDE.md` say where the record is now written from.
- **`verify_flex_import` could end "all source tradeIDs confirmed present" above a count of
  missing ones (found 2026-12-10; never released).** Since the tool began to compare with the
  Flex dataset, earlier in this release, two kinds of file skipped the comparison: a manual
  archive, and an auto-synced file whose hash matched its manifest row. And a pull marked its
  manifest row verified whether or not the statement was stored. So a statement the import
  had refused read "✓ hash verified", and the last line contradicted the count above it.
  Every file is now compared with the dataset before anything is reported complete: one with
  a tradeID the dataset does not hold is listed "✗ N missing …", with what the manifest says
  of it, and counted under "Action: re-import". A refused pull leaves `verified_at` empty in
  `flex_import_log`. No existing manifest row is rewritten.
- **A statement the database refused is logged with its traceback, as its fix line says (review
  finding 10, 2026-12-11).** When the store refuses a statement (kind `database`, such as
  "database is locked"), the tool's fix line reads "check the ibkr_core_mcp logs for the full
  traceback", but the log line held the message only. `sync_flex_trades` has shown that line
  since 2.1.0, and this release adds it to `import_flex_file`. The line now carries the
  traceback, as the `unexpected` kind's already did. One test in `tests/test_flex_query.py`,
  seen failing first.
- **A test added in this release could fail on a run that crossed midnight (review finding 11,
  2026-12-11; test only, nothing installed changes).**
  `test_a_refused_pull_is_not_marked_verified_in_the_manifest` pulls twice and reads one
  manifest row. The archive's name carries the pull's local date, so pulls on either side of
  midnight wrote two rows, and the test read the refused one. Reproduced with the clock moved
  past midnight between the two pulls. The test now freezes the date, and still fails when a
  refused pull is marked verified. Archive files are still named by the day of the pull, not
  by the statement's period.
- **A file that is not a Flex statement is reported as one, with the fix that applies (review
  finding 6, 2026-12-11).** Since this release `import_flex_file` and `sync_flex_archive` say
  when a file was refused (Changed, above). Given IBKR's 1019 answer ("Statement generation
  in progress") or XML that is not well-formed, they said "NOT stored (schema-drift)" and
  sent the reader to `scripts/audit_flex_xml.py`, which cannot help; before this release
  `import_flex_file` answered "No trades found". `parse_statement` now raises
  `FlexNotAStatementError` for such a payload. It is a subclass of `FlexImportError`, so
  every caller of the parent still catches it. The refusal's kind is `not-a-statement`
  (it was `schema-drift` on `last_archive_result` since 2.1.0), and its fix line reads "this
  file is not a Flex statement: download the statement again and import that in its place".
  A pull never meets one: `_get_statement` retries the 1019 answer. Four new tests, each
  seen failing first: one in `tests/test_flex_import.py`, two in `tests/test_flex_query.py`,
  one in `tests/claude_tools/test_flex.py`. `tests/security/test_error_redaction.py` now
  drives the new kind, and a wrongly typed value through the real parser as schema drift. A
  deliberate break of that redaction is caught.
- **`sync_flex_archive` names the Drive file, and gives a refused one its fix (review findings
  7 and 8, 2026-12-11).** `sync_archive_from_drive` wrote each Drive file to a temporary copy
  and imported that, so a refusal's reason and its log line named `tmp….xml` beside the Drive
  file's name. Every row the sync stored carried that temporary name in `src_file`, since
  the Flex tables began (2026-08-04, released in 2.0.0 and 2.1.0). Each file is now imported
  from its bytes under its Drive name, and no temporary copy is written. A refused file's
  entry carries `remedy`, and the tool prints it under the file's line, as `sync_flex_trades`
  and `import_flex_file` do. When the sync stores a statement again, its `<Trade>` rows take
  the Drive name in `src_file`, under the import's existing rule that a statement generated
  at the same time or later updates the row; rows of other tables keep the name they have.
  Two new tests, each seen failing first; a break of the fix line and one of the remedy are
  each caught.
- **`verify_flex_import` lists a refused pull "refused at pull, re-import" until its file is
  stored (review finding 1, 2026-12-11).** A refused pull leaves `verified_at` empty (above),
  but the tool's tradeID check then marked the row verified whenever the dataset held the
  file's tradeIDs: when the statement had no trade, or when other statements held all of its
  trades. The daily query returns a 30-day window, so that is any pull whose newest day had
  no fill: 11 of the 50 archived pulls (measured 2026-12-11). Reproduced on scratch stores;
  no refusal is on record in the operator's store. A row the pull left empty is now listed
  "✗ refused at pull, re-import  <file>  (N tradeIDs)", or "(…, refused at pull)" beside its
  missing tradeIDs, counted under "Action: re-import", and never set by the check. Storing
  that file through `sync_flex_archive` or `import_flex_file` sets it, through the new
  `SQLiteStore.mark_refused_flex_import_stored`, which fills an empty `verified_at` only. No
  earlier version wrote an empty `verified_at`, so no existing row reads as refused. Three
  new tests, each seen failing first, and three breaks caught. One existing test handed in a
  row no version writes (an auto row with a matching hash and no `verified_at`); it now
  carries the time every stored pull wrote.
- **A statement is parsed once: the second Flex parser is gone (review finding 2,
  2026-12-11).** The list `fetch_trades` and `import_from_file` return was built by a parser
  of its own, `FlexQueryClient._parse_trades`, before the statement was stored. It left out
  a trade missing tradeID, symbol, buySell or a readable dateTime, and raised "Data
  integrity failure" when more than a fifth were left out, so it could block a statement the
  Flex import accepts; and it raised on a file that is not XML, which ended
  `sync_flex_archive` at that file, the files after it unread. The list is now built from the
  rows the Flex import parsed (`_trade_list`), with the same ten keys and values: identical
  on all 57 archived statements, 6,055 trades, every `<Trade>` the Flex import parsed
  (measured 2026-12-11), so neither happened to any archived statement. Every `<Trade>` is
  listed except one with no dateTime, which is stored and left out with a warning. A
  statement the Flex import cannot parse (an attribute it does not know, a value it cannot
  read, a payload that is not a statement) returns an empty list, where the old parser listed
  trades that were not stored; one parsed but not stored, by a locked store say, still
  returns its list. `FlexArchiveResult.trade_count` keeps the `<Trade>` count, `None` when
  the payload is not a statement, so "Flex sync complete: N trades fetched" and the session
  log's `trades_fetched` still say how many trades IBKR sent. In `sync_archive_from_drive` a
  file that cannot be parsed has `trades` 0 and range "no trades". Eleven new tests;
  ten were seen failing first, and the eleventh pins the ten keys, which the old parser gave
  too. Seven tests of the old parser are removed, and nine breaks are each caught.
- **Four sentences in the living docs still sent a reader to the legacy `trades` table
  (documentation only; nothing installed changes).** The usage example of
  `docs/flex-query-reference.md` called the deprecated `store.get_trades`; the `get_trades`
  entry of `docs/tools-reference.md` named the same method on its **Store** line; and two
  bullets of `docs/ibkr-api-behaviors-reference.md`: one named `_TRADE_DATE_SQL`, which is
  gone, and one said a stream-captured fill shows at once in `get_trades(source='store')`
  and `ibkr://trades/recent`, which list statement executions only since this release. Each
  now says what the code does.
- **`docs/api-usage-examples.md`, Portfolio Analytics, computed a win rate of 0.** It passed
  `store.get_trades()` rows to `analytics.full_report`, which reads `pnl` or `realizedPnl`;
  the legacy rows carry `realized_pnl`, so every trade read as 0: measured on two rows, win
  rate and profit factor 0 where the same rows keyed `pnl` give 0.5 and 2.5. The example now
  takes the account's figures from the Flex dataset (`realised_window`, `round_trip_stats`)
  and keeps `full_report` for the return series. Documentation only; nothing installed
  changes.
- **A question whose own Touch ID is not passed answers IBKR no (2026-12-07; the consumer's
  feedback of 2026-11-25, A3; register F34).** Inside an order chain IBKR can ask a question
  before it accepts the write. Once the 300 s of the chain's one Touch ID have run out, the
  question asks for Touch ID again. When that was not passed (refused, no answer in 60 s, or
  unavailable), IBKR's question stayed unanswered and the caller got Touch ID's bare
  `HumanAuthError`, which reads like "nothing was sent" although the write had been posted.
  Now IBKR is answered no first (`{"confirmed": false}`, from the decline's own call site, with
  its retries), then `ReplyNotConfirmedError` is raised with a fourth reason: "IBKR asked for a
  confirmation before accepting the request, and Touch ID was not passed for it — IBKR was
  answered no. IBKR's question: "…"". One sentence for the three ways Touch ID fails;
  `__cause__` is Touch ID's own error. The audit record reads `declined`, as for every question
  answered no, where it read `denied`.
  - *When it can happen:* only past the 300 s, which takes about five dialogs each left near
    its 60 s, the write's own and four questions'; the longest chain seen on one order is three
    questions. Not seen live, and not reachable live without shortening the lifetime: the tests
    are the evidence.
  - *If the no cannot be delivered:* that request's error is raised in place of
    `ReplyNotConfirmedError`, as for a declined dialog: `IBKRRateLimitError` after its retries,
    or `requests`' own `ConnectionError`. Touch ID's error is then only `__context__`, and the
    audit word is `error`.
  - *Not changed:* Gate 1 and Gate 2 of the write itself (a refusal there still sends
    nothing); the standalone `reply_order()`, which still posts nothing when a gate refuses;
    what is sent on a yes; the order of the gates. No new type, parameter, timeout or retry
    rule. `tests/security/test_order_write_boundary.py` passes unedited.
  - *Documents:* the one exception `CLAUDE.md`, `SECURITY.md` and
    `docs/security-architecture.md` § 6.1 state (a reply not confirmed inside a chain answers
    IBKR no, and only then raises) gains this case, as do `docs/api-reference.md`,
    `docs/consumers.md` and `docs/order-management-examples.md`. And `docs/api-reference.md`'s
    `ConfigError` row no longer says a bad `reply_id` is always caught before any request:
    inside a chain the write has been posted, and a question whose id fails the rule cannot be
    answered. `SECURITY.md`'s Gate 1 *Timeout* row described Gate 2's timeout; it now says
    Touch ID's own, a plain `HumanAuthError` handled as a denial. Its audit `decision` row now
    files every question answered no as `declined`.
  - *Evidence:* seven new cases, six in `tests/test_client.py` and one in `tests/test_audit.py`.
    Five were red first, each for its reason; two came from the independent review. Twelve
    deliberate breaks are each caught and a no-op survives (`scripts/audit/mutation_battery.py`),
    as does one equivalent break: a second call site sending the same no with the same retries.
    3,218 unit tests. The independent review found no defect in the code against the design.
    Three breaks it found no test caught (the flag set before the check, a no of its own sent
    once, Touch ID asked twice) are caught now; its points on five sentences are applied.
- **A restart Docker cannot do leaves an audit record and a reading, not an exception
  (2026-12-05; the consumer's feedback of 2026-11-25, B6).** `gateway.session._recover` caught
  only the guard's refusal. When `GatewayManager.restart()` failed any other way (Docker not
  running, `docker run` failing: `GatewayError`), the exception left `GatewaySession.recover()`,
  no `session_write` record was written, and the published phase stayed `RECOVERING`. That was
  against the function's own docstring ("never an exception to a button, and never a session left
  in RECOVERING") and against "every session write leaves a `session_write` audit record"
  (`SECURITY.md` § The gateway session's owner). Now any failure but the refusal is recorded as
  `action: restart`, `decision: error`, with the exception's type as `outcome` and never its
  text; the session is then read off the wire, and that reading is published and returned with
  the redacted failure as its `detail`, as a refusal already was.
  - **`python -m ibkr_core_mcp.gateway reset`**, the one caller in this package, used to end in
    a traceback. By reading, not run: it now prints `✕ Restart failed: …` and goes on to its
    "After" verdict, whose code it exits with (1 when the gateway is down, as the traceback's
    was). Its closing "Still not free …" line is the generic one and says nothing of Docker.
  - **For a host:** `recover()` no longer raises when the restart fails; read the returned
    state's `phase` and `detail`. An `except GatewayError` around it still compiles and no longer
    runs for this case.
  - **Evidence.** Not seen live: the operator recalls no failed Docker start. Reproduced offline
    with a stand-in manager, then fixed test-first: four new cases in
    `tests/test_gateway_session.py`, red before the change because the exception escaped. Each of
    seven deliberate breaks of the new branch is caught by them, and a no-op survives
    (`scripts/audit/mutation_battery.py`). The headline of `docs/test-coverage.md` is taken
    again: 3,152 unit tests.
- **A copy of `.env` is never committed, and the example Drive file names are the dedicated
  account's (2026-12-01; nothing installed changes).** After the operator moved Google Drive to an
  account used for nothing else (the README, `3aa2e37`):
  - **`.gitignore` ignored `.env` alone**, so a backup beside it (`.env.bak-2026-12-01`) was an
    untracked file one `git add -A` from this public repository. `.env.*` is ignored too now, the
    tracked template `.env.example` excepted. The operator: ".env backup should only live
    locally, never on git".
  - **The example paths for the Drive token and client** in `CLAUDE.md`,
    `docs/mcp-server-reference.md`, `docs/windows-setup.md` and the docstring of
    `tests/test_web_scraper_dev_cache_live.py` named the operator's former files
    (`token_ibkr_core_mcp.json`, `credentials_ibkr_core_mcp.json`), revoked and deleted on
    2026-12-01. They now name `token_core_dedicated.json` and `credentials_core_dedicated.json`.
    They are examples: the package reads whatever `GDRIVE_TOKEN_FILE` and
    `GDRIVE_CREDENTIALS_FILE` name.
- **The link list at the foot of this file is brought up to date (found 2026-11-19, reviewing
  the 2.2.0 release checklist).** It had stopped at 2.0.0: `[Unreleased]` still compared from
  `v2.0.0`, and `## [2.0.1]` and `## [2.1.0]` had no line of their own, so neither heading
  rendered as a link, though both tags exist. Both releases shipped that way.
  - **Now:** `[Unreleased]` compares from `v2.1.0`, and 2.1.0 and 2.0.1 each have their line.
  - **Why it was missed twice:** no step of `CLAUDE.md` § Publishing a New Version named the
    list, and nothing checks it. Step 1 names it now; still nothing checks it.
  - Documentation only: nothing installed changes.
- **The backtest sandbox no longer fails on allowed operations whose C code asks for an import
  (checklist B2a; found 2026-11-12 by CI's first run in seven weeks; both published releases,
  2.0.1 and 2.1.0, have it).**
  - **What failed:** in the freshly spawned child every backtest runs in, `arr.max()` and the
    other array reductions (`min`, `mean`, `std`, `var`, `prod`, `any`, `all`, `clip`; `sum` on
    Linux), `str(arr)` and f-strings of an array, `str(arr.dtype)`, `ts.strftime(...)` and
    `f'{ts:%Y}'`, an array times a `Timedelta`, a strategy `lambda` called by `rolling.apply`,
    large-integer division on Python 3.12+, and any numpy floating-point warning on Python
    3.13 raised `KeyError: '__import__'` (or numpy's `Unable to configure default
    ndarray.__str__`); `np.maximum.outer` killed the child with SIGSEGV; and a genuine numpy
    `TypeError` was replaced by the `KeyError`. The same computations written with `np.mean(...)`
    or kept in pandas worked. It failed closed.
  - **Why:** CPython's `PyImport_Import` looks `__import__` up in the builtins of the innermost
    Python frame. C code called directly by a strategy has the strategy's frame above it, and
    the sandbox's builtins hold no `__import__` on purpose.
    Source: https://github.com/python/cpython/blob/v3.11.18/Python/import.c#L1988-L2051
  - **Why no test saw it:** one strategy in the suite called a method on a numpy array in a
    child, and it passed because an earlier pandas line of it happened to make numpy's call
    first; pandas 3.1.0 stopped doing that. The strategies the suite runs in the pytest process
    could not show it at all: there the calls had already been made from ordinary frames.
  - **What changed:** the sandbox's `__builtins__` is a module object whose dict holds the
    sandbox's builtins only, and whose class answers `PyImport_Import` and
    nothing else. The answer loads nothing and returns nothing. A strategy's own `import` is still
    refused (in a sentence, before it runs: the entry under *Changed*). A module C code asks for that the sandbox
    has not loaded is refused in a message that names it.
  - **Held by** `tests/security/test_sandbox_cold_path.py` (37 tests): each kind of operation in
    a fresh child, the numpy vocabulary generated from the allowlists in one, the refusals, and that
    strategy code cannot reach the object that carries the service.
  - **Documents corrected on the way:** `SECURITY.md` and `docs/security-architecture.md` § 6.3
    said `import` is blocked by the compiler. `compile_restricted` allows the statement (it
    checks only the names after the word `import`, and their aliases, and refuses a `*`): an
    ordinary `import` was refused only when it ran, until the check described under *Changed*.
- **The Gate 2 dialogs no longer print price × quantity as an option's total (found 2026-11-12,
  while the README's order paragraph was being checked against the code).**
  - **What it printed:** for ten option contracts at 2.50 USD, `Total (est.): 25.00 USD`. IBKR's
    own worked example of `/iserver/secdef/info` is an AAPL put with `"secType": "OPT"` and
    `"multiplier": "100"`, so the figure was 100 times too small, on the last screen before the
    write. Futures and futures options have been refused since 2026-09-21; `OPT` was not in the
    list. Measured on the dialog's row builder, with no gateway. No option order has been placed
    live through this package.
  - **What changed:** `order_confirm.MULTIPLIER_ASSET_CLASSES` (`FUT`, `FOP`, `OPT`) is the one
    list. An order whose `secType` names one of them, in any of IBKR's spellings, and carries no
    `_multiplier` shows `— (contract multiplier unknown; not price × quantity)`. With `_multiplier`
    the total is price × quantity × multiplier, as before. The cancel dialog and the attach
    dialog, both built from an order-status read, set the same flag for an option;
    `manualIndicator` (CME Rule 536-B) stays on futures and futures options only.
  - **Not established:** that the order-status endpoint spells an option's `sec_type` as `OPT` —
    IBKR's page types the field as a string and shows `STK` only. If it is spelled otherwise those
    two dialogs behave as they did. A body with no `secType` and no multiplier key still prints
    price × quantity, as it must for a stock. Warrants, bonds and every other class are not in
    the list and nothing is claimed for them.
  - **Tests:** six red before the change; three mutants red after it (`OPT` dropped from the
    list, every option refused whatever its multiplier, 536-B widened to options).
  - Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-sec-def-information-by-conid.md
- **`get_live_orders` no longer tells the model that an order placed on IBKR Mobile or TWS cannot be
  modified or cancelled through the API — measured false (register F47, live 2026-11-12).**
  - **What it said:** since 2026-06-25 the description said "orders placed via mobile or TWS
    CANNOT be modified or cancelled by the API" and told the model to send the user to the phone.
    Every external row ended "read-only via API". Neither had a source; it is the TWS API's rule (a
    socket client manages its own orders) carried over to the Web API, which documents no such
    limit.
  - **What IBKR did on 2026-11-12:** it accepted a modify and a cancel, through this package's
    gated writes, of a stock order and a CME future order placed on IBKR Mobile, each read back
    from IBKR's order list. Its per-order `cannot_cancel_order` / `order_not_editable` read `false`
    while the orders worked and `true` once cancelled.
  - **What changed:** the description now sends the model to those two flags on `get_order_status`
    and forbids inferring "cannot be changed" from the origin. The external label reads
    `EXTERNAL (mobile/TWS/web portal)`.
  - **Two notes corrected:** `clientId` is not a Live Orders field, and no row carried it that day
    (the 2026-07-10 note recorded `0`). `modify_order_and_confirm`'s "the modify reply chain remains
    un-exercised live" is wrong now: a modify drew IBKR's Total Value Limit precaution, which was
    answered in its dialog and resolved under one Touch ID.
  - **Tests:** `test_get_live_orders_sends_the_model_to_ibkrs_per_order_flags_not_to_origin` and
    `test_get_live_orders_labels_an_order_placed_elsewhere_by_origin_only`, each red against the old
    text; three mutants each red.
  - **References:** `docs/audits/live-test-log.md` (run 2026-11-12) and
    `docs/ibkr-api-behaviors-reference.md` (a new section). An order placed in TWS was not tested.
- **The `bar` description and the second-bar refusal name who refuses and who returns (register
  F39, seen live 2026-10-08).** "Second bars (1S) are refused with the reason: IBKR stamps them 60
  seconds apart" — passive, no subject — let the model tell the user "IBKR refuses them" without
  calling the tool. IBKR does return `bar=1S`; this package refuses it because the stamps are 60
  seconds apart and no stamp is changed here. Both texts now say exactly that: "This tool refuses
  second bars (1S): IBKR does return them, but stamps them 60 seconds apart, and no stamp is
  changed here" and "this package does not offer second bars — IBKR does return them, but with
  stamps 60 seconds apart (…), and this package never changes a stamp". Behaviour unchanged.
- **`get_live_orders` and `diagnose_orders` called a bracket child EXTERNAL, "read-only via
  API" (claudia_ui #36 live acceptance, 2026-10-19).** IBKR puts `order_ref` on the parent only
  and `parentId` on the child (measured 2026-10-18), so a ClaudIA-staged child had no reference of
  its own and fell through to the external label — and the model, following its instructions,
  told the user a ClaudIA-staged stop loss could not be cancelled. One rule now, `_order_origin`,
  for both views: a child's origin is its parent's, read through `parentId` from the same
  response, its line saying `(attached child of order N; IBKR puts the reference on the parent
  only)`; a child whose parent is not in the list reads "origin not determinable from this row"
  and points at `get_order_status`'s `cannot_cancel_order`, never EXTERNAL. The two views had
  also tested `clientId` differently (`"0"` was another API client in one, external in the
  other); the stricter test is the one kept. The tool description says so.
- **`get_market_history_paginated` lost one bar at every page seam cut inside a session
  (register F23).** IBKR ends an anchored history window *before* the anchor — two bars
  before it on intraday bars, one on daily and weekly bars (measured 2026-10-05 against the
  live gateway: `1min` anchor 14:00:00 → newest bar 13:58; `1h` 14:00 → 12:00; `1d` any
  time on Friday → Thursday; `1w` a bar's own stamp → the bar before). The loop anchored each
  next page ON the oldest bar it held, so the bar just before that one was never requested.
  Only a page cut by the 1000-point cap inside a session has such a bar: 1-minute bars on a
  future (1,380 a session). ESZ6 `5d`/`1min` came back as 7 pages and 5,137 bars with 3
  missing — 00:19 ET on three days — and each of the three, asked for alone, exists at IBKR
  with volume. Stocks lose nothing (960 extended-hours bars a day, so every page ends at the
  04:00 ET open and the unrequested bar lies in the closure); nor do hourly or daily bars,
  whose pages IBKR ends at a session's first bar (SPY `5y`/`1d`, ESZ6 `6m`/`1h`, measured).
  Now the next page is anchored one bar after the oldest bar held (`_BAR_SECONDS`): on
  intraday bars the window then ends exactly on the bar that was lost, with the same number
  of requests; on daily bars it ends on the oldest bar itself, a repeat the de-duplication
  removes. The alternative — two bars later, so consecutive pages share a bar — was measured
  too and costs one extra request at every session boundary, where IBKR then answers with a
  single bar. The unit double for the endpoint ended its window ON the anchor until this
  fix, which is how the no-gap test stayed green; it now ends it where IBKR does, and that
  test, the anchor test and a new live test on the front ES contract (one anchored request
  straddling each seam, its bars all in the paged result; red on the old code, naming the
  04:19 UTC bar) go red on the old anchoring. The stop for a window that does not move back
  gained its own test: a mutant deleting it survived the whole paging suite. Measurements:
  `claudia_ui/docs/plans/2026-10-05-history-seams-probe/` (git-ignored).
- **189 documentation links point at a host that answers, and ten of them at pages that
  exist.** IBKR serves its Web API documentation on two hosts with the same paths; on
  2026-10-05 `ibkrcampus.com/docs/…` answered HTTP 403 with a Cloudflare error 1000 on every
  page tried while `www.interactivebrokers.com/docs/…` served them. Every link in the
  package's docstrings, the living docs and the tests that used the first host now uses the
  second, by path — each of the 84 target pages checked by its `.md` variant, against IBKR's
  `llms.txt`, and beside a fabricated control. **Ten `Source:` lines in `models.py` named
  pages that had never existed** (`contract/contract-rules` for `contract/search-contract-rules`,
  `session/auth-status` for `session/authentication-status`, and eight more); they are
  corrected from the index and each replacement confirmed to name the model's endpoint. The
  documentation MCP server the docs mentioned is unavailable on both hosts and is marked so.
  Every other documentation link in the living files was fetched as well (344 URLs): all
  resolve. Released CHANGELOG sections and `docs/audits/` keep the URLs they were written
  with.
- **`add_indicators` no longer prints a VWAP for an all-hours series.** The VWAP restarts on
  the UTC day, which a regular US or European session sits inside and an all-hours one does
  not: a CME session opens at 18:00 New York and crosses midnight UTC (measured 2026-09-17 on
  ES minute bars — the figure restarted mid-session), and a US stock's post-market runs past
  midnight UTC while New York is on standard time. The code's own comment said this could not
  arise because "`fetch_market_data` never asks for `outsideRth`"; since this release it does,
  for every future by default. An all-hours series reads `n/a` with the reason; the tool does
  not guess a session (`indicators.vwap` still takes `tz` and `session_open`).
- **A period IBKR does not know is refused instead of sent.** `fetch_market_data` with
  `period="ytd"` — sent twice by the model — reached the endpoint as written; IBKR does not
  reject a period outside its grammar, it answers with a window of its own (measured
  2026-07-06 for an uppercase unit), and the result and the cache key both said `ytd`. The
  tool refuses with the grammar before anything is resolved, read or cached, and
  `IBKRClient.get_market_history` / `get_market_history_paginated` raise `ValueError` before
  any request (the paginated method used to hand an unparseable period to the single call).
  The shape is checked — a whole number of at least one and a unit — not the per-request
  ranges, which the paginated method reaches past by design.
- **The README's quick start and the order walkthrough no longer take the first match of
  `search_contract`.** Both examples did `contracts[0]["conid"]` — the second to build an
  order body — the pick every read path left behind in 2026-08 because the endpoint has no
  `isUS` flag and no documented order (for IGV the first match is the Mexican listing, in
  MXN). They resolve through `get_stocks` and `isUS` and stop when the listing is not unique;
  three sentences that pointed a reader at `search_contract` for a conid say the same, and a
  docs test fails any tracked example that indexes its result.
- **`indicators.sma` returns the Series its docstring promised.** It said "a Series named
  'sma_{period}'" and returned one named `close`. It is named for what it is — type, length,
  source: `sma_200_hl2`.
- **`preview_order` previews the time in force it is asked for, and states it (register F7).**
  Every what-if was sent with `tif: "DAY"` and the output said nothing, so a GTC order was
  previewed as a different order than the one proposed. The tool takes `tif` (`DAY`, `GTC`,
  `IOC`, `OPG` — IBKR's place-order enum; anything else is refused before the request), sends
  it, names it in the headline (`Order Preview: BUY 1 ES (STP, GTC)`) and on a `Time in force`
  line. With none given the preview is for a DAY order and says "none was given, so this
  preview is for a DAY order".
- **`preview_order` names the contract it priced, with its conid (claudia_ui gap #96).** The
  tool resolved a contract — for a futures root, the front month — and printed only the symbol it
  was asked for, so a model that previewed `MES` and then proposed had no conid to give: live
  2026-10-08, the one futures proposal in 38 that lacked one, and the one whose session no result
  had shown it. A `Contract` line under the headline now names the listing in the form the
  market-data tools use (`_Resolved.describe()`; a future through `_futures_listing`); a future
  IBKR cannot describe reads `name unknown, exchange unknown, USD, conid <n>`, never a guess, and
  the preview still runs. The tool's description says so. Anthropic: an agent needs a technical
  identifier "if only to trigger downstream tool calls"
  (https://www.anthropic.com/engineering/writing-tools-for-agents).
- **`get_live_orders` no longer tells the model a DAY order is `TIF=CLOSE` (register F8).** The
  order row's `timeInForce` reads `CLOSE` for a DAY order — a value in no IBKR enum, measured on
  stocks (2026-09-24) and on a future (2026-10-02) — and the tool printed it as the TIF, which
  reads as an at-the-close order. Each line now quotes IBKR's own description of the order
  (`orderDesc`, "Buy 1 ES Dec18'26 Stop 8200.00, Day"); the raw field appears under its own name
  only when the row has no description. Nothing is translated. (`CLOSE` there never meant an
  order for the closing auction: the measured orders were plain DAY orders.)
- **Gate 2 no longer shows `DAY` for a time in force that was not sent (register F10).** A body
  without `tif` rendered `TIF: DAY` on the last screen before the write; it reads
  `— (not sent)`, as an absent order type already did.
- **A 503 is no longer reported as "Rate limit exceeded", and IBKR's own message is kept
  (register F36).** `with_retry` raised `IBKRRateLimitError("Rate limit exceeded after 3 retries
  (HTTP 503)")` for every 503. Found live: the status read of an order IBKR listed as `Inactive`
  answered 503 `{"error": "Order … is not found"}` — the answer IBKR documents for an order it
  holds no cached information about — and a host logged a rate limit once a minute per order.
  The message now reads "IBKR answered HTTP 503 on all N attempts — not a pacing violation",
  followed by IBKR's sentence when the body carried one, or by "the gateway may be unavailable"
  when it did not; `IBKRRateLimitError.detail` holds that sentence ("" when none), and the tool
  error the model reads quotes it instead of telling it to check the gateway container. The
  type is unchanged. **A 503 carrying IBKR's sentence is not retried** (measured live the same
  day: the read of an order IBKR did not hold took 28 s to fail — three paced retries of an
  answer that cannot change): it is raised on the first attempt and its message reads "IBKR
  answered HTTP 503 — not a pacing violation, not retried." A bodyless 503 keeps the three
  retries, since it may be the gateway down for a moment.
- **Every Drive request has its own connection (register F17).** `GDriveCache` and the web
  scraper's Drive client each built one shared connection; httplib2 is not thread-safe, and a
  host calling them from worker threads could crash the process (claudia_ui's own client did,
  2026-09-23). Both now build through `gdrive_auth.build_drive_service`, Google's documented
  one-`Http`-per-request pattern.
- **The store's Drive backup no longer leaves a copy of the trade store behind when the process
  dies mid-upload (register F31; claudia_ui gap #90 found six of its own twin's).**
  `GDriveCache.upload_account_sqlite` writes a full snapshot of the database beside it and
  removes it in a `finally`, which a killed or crashed process cannot run — and since this
  release the upload runs inside every pull that changes the dataset. Each upload now first
  removes the snapshots an earlier process left: its own names only (and a SQLite `-journal`,
  `-wal` or `-shm` beside one), regular files only, and only those older than the running
  process, since a newer one may be another thread's upload in flight. It never raises — a file
  that cannot be removed is logged and the backup is still made — and one WARNING names what
  went. Tests: twelve, the first to run the method at all (every caller's test replaced it):
  four pin what it already did — the snapshot holds rows still in the WAL, and is removed on
  success and on failure — and the sweep's were red first; sixteen mutations red after.
- **`scripts/rebuild_flex_dataset.py` and `scripts/audit_flex_dataset.py` opened the store with a
  hand-formatted `file:{path}?mode=ro`.** SQLite reads a URI's query after the first `?`, its
  fragment after `#`, and decodes `%HH` escapes (https://www.sqlite.org/uri.html § 3.1–3.2),
  so over a path holding any of the three the check that stops a rebuild destroying live fills
  opened — and created — a different, empty file, counted no live row, and let the rebuild drop
  the real tables (measured 2026-09-30). Both now open through `flex_dataset.open_read_only`,
  and a structural test forbids a hand-built `mode=` URI anywhere else in the package or its
  scripts.
- **A bare futures root no longer resolves to an expired NYMEX contract after each monthly roll
  (claudia_ui gap #71, register F16).** `_last_trade_key` — the one rule behind `get_futures`'
  `front_month` flag, its ordering, and the FUT branch of `_resolve_snapshot_conid` that
  `get_market_snapshot` and `preview_order` take — read `ltd` first, falling back to
  `expirationDate`, a rule generalised from ES alone (Dec-26: `expirationDate` 20261218, `ltd`
  20261217). For CL, IBKR's `ltd` is the first day of the contract month, after trading has
  stopped: CLV6 reported `expirationDate` 20260922 and `ltd` 20261001, so on 2026-09-24 a bare
  `CL` resolved to the expired October contract, its quote a prior close with no bid or ask
  (measured live in claudia_ui, whose model caught it before any code did) — and it stayed the
  front month for as long as IBKR still listed it: two days after expiry it did, by day seven
  (2026-09-29) it no longer did; `ltd` alone would have allowed nine. The key is now the
  **earlier** of the two dates — right for ES, CL, NG and DX as measured that day, and unable by
  construction to keep a contract past either date. IBKR's definitions (`ltd` "Last trade date
  of the future contract", `expirationDate` "Expiration date of the specific future contract")
  were read 2026-09-28. Tests: the rule table-driven over seven shapes, the CL shape through
  `get_futures` and through the resolver, and the ordering mirror where `expirationDate` is the
  earlier field — four red before, `max` for `min` red after. claudia_ui carries the same rule
  in `order_flow._last_trade_key` until its pin moves here; `docs/tools-reference.md` says so.
- **`IBKRWebSocket.connect()` completes IBKR's handshake before it returns, so a topic
  subscribed the moment it returns is delivered (claudia_ui gap #68, register F5).** IBKR drops
  a topic sent before its `sts` frame — the unsolicited "Authentication Status" it sends "when
  initially connecting" — and says nothing: the socket stays open, heartbeats flow, no frame
  ever answers. Measured live 2026-09-24 from claudia_ui: `str+{"realtimeUpdatesOnly": false,
  "days": 1}` sent the instant `connect()` returned produced **zero** frames, twice (with and
  without a cookie); the same subscription sent after `sts authenticated: true` produced 37
  executions carrying the exact ids the REST trades endpoint returned. Every consumer of this
  class subscribed the instant `connect()` returned — the MCP server's `--stream` loop, the
  README example, claudia_ui's execution listener — so claudia_ui's automatic fill report had
  never delivered once in production, invisible because `_parse_message` dropped `sts` and
  every other unlisted topic in silence. `connect()` now reads frames until `sts` reports
  `authenticated: true` — frames read on the way are queued for `listen()`, so nothing is lost
  — and raises `StreamingError`, the socket closed first, after `auth_timeout` seconds without
  one (10 by default; one deadline over the whole wait, a heartbeat does not reset it) or on an
  `sts` reporting the brokerage session as not authenticated, since `str`, `smd` and `act` all
  need one (IBKR, ws/introduction). Folded into `connect()` rather than added as a method a
  caller must remember to call: the early subscribe is now impossible, not merely avoidable. A
  frame with no parser is logged at DEBUG by topic only (`system` carries the username, `act`
  the session id) and an `sts` reporting unauthenticated mid-stream — "for example those
  resulting from competing sessions" — at WARNING. Tests drive `connect()` against a socket
  double that drops any send before it has delivered `sts`, the gateway's own rule; a double
  that delivered regardless of ordering is how the consumer's listener tests stayed green for
  three weeks. Eight mutations red (the wait removed, the buffer dropped or never cleared, a
  per-frame timeout, the warning demoted, the payload logged, the socket left open, the flag
  read as key presence). The constructor's docstring now names IBKR's documented cookie form,
  `api=<session>` from `POST /tickle`; the gateway authenticated the socket with and without
  it that day, so no code changed there. Sources: IBKR
  ws/unsolicited-messages/authentication-status, ws/connection-guide/send-a-websocket-topic
  (IBKR's example sleeps 3 s before its first topic), ws/introduction. `docs/consumers.md`
  carries what a caller should expect from the changed `connect()`.
- **`get_trade_date_coverage`'s `stale` flag no longer calls a store two trading days old
  current, and the empty store returns the full key set (claudia_ui gap #72, register F19;
  register F1).** The flag compared the newest settled *trade* date with the NYSE session before
  the last one: on day D a store through D-2 read `stale: False` all day — measured 2026-09-24
  at 13:01Z and 16:33Z with the store through 09-22 — and the consumer that trusted it pulled
  nothing for a day; a weekday with no fills read as behind although its statement was held. It
  now applies the operator's one sentence (claudia_ui, 2026-09-28): **a store is current when it
  holds the statement for the weekday before today (ET)**. "Holds" is IBKR's own `toDate` from
  the Flex archive (`flex_change_in_nav`, one row per statement; the settled `flex_trade` rows
  as fallback) — never a trade date. "The weekday before today" is the new
  `store.newest_statement_day(now)`, public so a consumer can stop carrying its own copy: no
  clock time — IBKR publishes the day's inclusion cutoffs ("generally 5:15 PM EST" commodities,
  "8:20 PM EST" securities, Client Portal statements guide, scraped 2026-09-29) and no retrieval
  time — and no exchange calendar, because statement days are weekdays, holidays included (29
  statements' `toDate` measured 2026-06-26 → 09-28; the Monday 07-06 pull came back through
  Friday 07-03). The dict gains `statement_through` and `newest_statement_day`, loses
  `last_trading_day` (the NYSE date the old rule needed), counts both day figures on the ET date
  of `now`, and `get_trade_date_coverage(now=...)` takes the instant, aware. The empty path
  returns every key with `stale: True` — it used to return four, so a consumer's
  `cov.get("stale")` could not tell "no verdict" from "current", which is how claudia_ui's
  first-ever Flex sync was skipped (F1; fixed consumer-side 2026-09-23, at the source now).
  `check_flex_coverage`'s note reads `⚠ DATA STALE (statement through 2026-09-22; the newest
  that can exist is through 2026-09-23)` — the verdict's own evidence, in the words claudia_ui's
  startup line uses. `FlexQueryClient`'s "IBKR does not publish a specific cutoff time" is
  corrected to what IBKR publishes and what it does not. Tests: the day rule over eight instants
  (a weekday evening whose UTC date is already tomorrow, the weekend, Monday, the measured
  holiday), the D-1 and D-2 verdicts at three hours, Friday's statement through the weekend and
  Monday, the no-fill weekday that only the `toDate` gets right, the fallback without the NAV
  table, a legacy-only store, the empty store's key set, the ET day count; the four tests that
  pinned the NYSE rule went with it. Nine mutations red: `<` for `<=`, the weekend step removed,
  the UTC date, the naive check removed, the trade date read instead of `toDate`, the fallback
  removed, a missing statement read as current, day counts on the local clock, the formatter
  dropping the expected day. `docs/flex-query-reference.md` § When a day's statement exists and
  `docs/ibkr-api-behaviors-reference.md` carry the measurement and the sources.
- **A Gate 2 timeout is its own outcome — `ConfirmationTimeoutError` — and is worded by what it
  leaves, never as a cancellation (claudia_ui gap #67, register F21).** The dialog's auto-dismiss
  raised the abandon button's `HumanAuthError("Order cancelled by user")` on all three renderers,
  so a consumer could not tell a declined dialog from one nobody answered — and on 2026-09-25 told
  its user "Order was cancelled at the confirmation dialog" for a CANCEL ORDER dialog the timeout
  had **kept** (the order was still there to cancel a minute later). Now `_order_dialog.py`
  prints a third word, `TIMED_OUT`, beside `CONFIRMED` and `CANCELLED` — `order_confirm` imports
  the three from the script, so the reader cannot drift from the writer — and every renderer (the
  AppKit subprocess, its process overrun, the osascript `gave up`, the tkinter countdown) raises
  `ConfirmationTimeoutError`, a subclass of `HumanAuthError` exported from the package, whose
  message is "Confirmation dialog timed out after 60 s with no decision — nothing was sent to
  IBKR; the order is as it was" (operator rule, claudia_ui 2026-09-24: a timeout is described by
  what it leaves). Existing `except HumanAuthError` handlers keep catching it; the dispatch still
  never retries a timeout through the osascript fallback. The abandon button's own message is
  unchanged — its rewording per dialog and the button colours are register F6, decided with the
  operator. **The live re-read caught a defect eight green tests and eight red mutations could
  not:** the first build keyed the timeout on `runModal()` returning −1000, the value a comment in
  the script had asserted for `NSModalResponseAbort`, and the real dialog printed CANCELLED after
  its timer. A probe printing the raw response measured **−1001** (−1000 is
  `NSModalResponseStop`); Apple documents the constant by name only ("Modal session was broken
  with abortModal()", scraped via Firecrawl). The script now records that its own timer fired and
  decides `TIMED_OUT` from that fact first, with the measured value as the second signal; three
  more mutations red (flag and code both removed, flag ignored, −1000 restored); the real dialog
  then printed TIMED_OUT. README, SECURITY.md and `docs/security-architecture.md` no longer call
  the timeout an "auto-cancel"; `docs/consumers.md` says what a caller should catch.
- **`get_market_calendar_context` says who holds a session today, per exchange —
  `sessions_today` (claudia_ui gap #78, register F24).** `is_trading_day` is the primary
  exchange's flag (NYSE by default) and `holidays_by_exchange` is built from weekdays, so a
  consumer asking "who is open today?" on a Saturday found nobody in any holiday list and read
  every exchange as open — claudia_ui's startup briefing printed "All tracked exchanges open
  today" on Saturday 2026-09-26 and had to carry a weekday rule of its own to stop it. The
  calendars were already loaded; the answer was not in the dict. Now every exchange's own
  calendar answers `is_session(today)` in the loop that builds its holiday list, the two
  assigned together so a failure on either leaves the exchange out of both maps: a Saturday is
  `False` everywhere, a Friday is `False` for Tadawul (Sun–Thu), a NYSE holiday says nothing
  about CME or London. On the failure marker the key is `None` — unknown, never an empty map
  that reads as "nobody open". New optional `today=` (a `date`): the verdicts for that day; the
  process cache keys on it; `last_trading_day` / `next_trading_day` are then relative to that
  day's midnight UTC. Operator rule (claudia_ui 2026-09-26): the regular weekly schedule decides
  first, holidays only subtract, no exchange opens on its weekend — which is what a calendar's
  session set encodes. Tests compute their dates — the next Saturday, the next Friday, the next
  NYSE holiday read from the calendar itself — rather than pin one: one verdict per exchange
  keyed like the holidays, the primary's equal to `is_trading_day`, nobody open on a Saturday,
  Tadawul closed on a Friday while the others follow their holiday lists, a NYSE holiday decided
  per exchange, the failure marker's `None`. Seven mutations red (a weekday rule for the
  calendar, everyone open, the primary's verdict copied to all, the key missing or an empty map
  on failure, the cache or the seam ignoring the day asked about). README and
  `docs/api-usage-examples.md` print the key; `docs/consumers.md` says what a consumer can now
  delete.

### Security
- **A container of the gateway image no longer has the base image's unused service manager
  (2026-12-18; six advisories the image scan rated HIGH).** On 2026-12-17 the scan stopped on one
  file of the image, `usr/bin/pebble` (CVE-2026-97044, -97047, -97048, -97049, -97050 and
  -97053), each advisory in the standard library of the Go release the program was built with and
  fixed in Go 1.27.5 of 2026-12-08. The file is Pebble, Canonical's service manager. Ubuntu ships
  it inside its 26.04 image and outside any system package ("For the time being, Pebble isn't
  delivered via a deb", https://bugs.launchpad.net/bugs/2153133), so the `apt-get upgrade` of the
  entries below cannot reach it, and no build of the base image carried the fixed Go. Nothing in
  the image starts it: the `Dockerfile`, its two scripts, `conf.yaml` and the base image's entry
  script do not name it, and no file of IBKR's zip does, the 4,879 class files in its 29 jars
  included. A `RUN` of the `Dockerfile` now removes the file and its state folder
  (`rm -f /usr/bin/pebble && rm -rf /var/lib/pebble`), and nothing is added to
  `security/trivy-ignores.txt`. It was tried in CI before it was written: with the line the scan
  has no row for the file (run 50227721645: 28 rows; run 50193546620, on the same base image: 29).
  `tests/test_gateway.py::TestTheBaseImagesUnusedServiceManager` fails if the line is dropped,
  stands in an earlier build stage or comes after `USER`, or if the `Dockerfile` or a script the
  image runs comes to name the program (ten planted faults, each reported; three of them came from
  the change's own review). The `Dockerfile` is installed with the package, so an image already
  built keeps the file until it is rebuilt: `docker rmi -f ibkr-core-gateway`, then start the
  gateway. What it does not do: the file stays in the base image the gateway image is built on;
  only CI's linux/amd64 build was read and scanned; and CI builds and scans the image without
  starting a container from it. `SECURITY.md` § Supply Chain — the libraries inside IBKR's zip and
  `docs/security-architecture.md` § 7, § 8 and § 10 say the same.
- **The test that holds the gateway account's ownership read only part of the `Dockerfile`
  (review of 2026-12-14; test and documents only, nothing installed changes).** The third test of
  `tests/test_gateway.py::TestTheImageUser` said nothing but the two folders is handed to
  `ibkrgw`, yet it read only the `chown` and `chmod` that begin a `RUN` command. A
  `COPY --chown=ibkrgw` of `conf.yaml` would have handed the gateway its own configuration with
  all three tests green. It now also refuses `--chown` and `--chmod` on `COPY` and `ADD`;
  `chown`, `chgrp`, `chmod` and `setfacl` anywhere else in a `RUN` line, after `xargs` or inside
  `sh -c` included; and `install`, or a `mkdir` given a mode, as a command. Ten mutations of the
  `Dockerfile` that the old test passed are each caught, each by the assertion written for it,
  and two that hand nothing over (a comment, a `mkdir -p` with no mode) pass. The five mutations
  of the entry below are still caught. What it cannot read: a script the image runs.
  `SECURITY.md` § Container Isolation Model says the same.
- **The gateway runs as a non-root account of its own, `ibkrgw` (2026-12-12).** The `Dockerfile`
  makes the account with uid and gid 10001 and ends with `USER ibkrgw` before its `ENTRYPOINT`, so
  IBKR's gateway, its launch script and the health check run as `ibkrgw`, not root (OWASP's Docker
  Security Cheat Sheet, Rule #2; Docker's building best practices, `USER`: "Consider an explicit
  UID/GID", https://docs.docker.com/build/building/best-practices/). The id is used by nothing in
  the base image and is not 1000, the base image's `ubuntu`. The account owns `logs/` and
  `.vertx/` under `/app/api_gateway` and nothing else: what the running gateway was seen writing
  there (`docker diff`, 2026-12-12), IBKR's logs and Vert.x's file cache. The JVM writes in `/tmp`,
  mode 1777 in the base image. Every other file stays root's. The user is set in the image, not
  with `docker run -u`, which would also reach an image built before it, where neither folder
  exists. **What it does not do:** a non-root user does not protect the session, because a
  foothold in the gateway is inside the process that holds it. It limits what a foothold can
  change in the container, and its reach toward the Docker VM; with `no-new-privileges` (the
  entry below) the image's setuid programs cannot raise it back to root. **An installed file
  changes** (the `Dockerfile`, which ships in the wheel), and the image changes when it is built.
  **An image already built keeps running the gateway as root until it is rebuilt**
  (`docker rmi -f ibkr-core-gateway`, then start the gateway; `docs/gateway-auth-reference.md`),
  and the rebuild recreates the container, its log with it, because its image changes. No run
  option changes. Tests first, each seen failing before the change:
  `tests/test_gateway.py::TestTheImageUser`, three tests that read the `Dockerfile` (the last
  `USER` is not root and comes before `ENTRYPOINT`; the account is made there with explicit ids,
  neither 0 nor 1000; it owns exactly the two folders, and the one `chmod` is the scripts'
  `+x`). Five mutations of the `Dockerfile` are each caught (`USER root`, `USER` after
  `ENTRYPOINT`, uid 1000, `chown -R` of the tree, a world-writable `chmod`), and a change to a
  comment is not. Corrected in the same change: the entry below said every process in the
  container still runs as root, and `GatewayManager.start()`'s comment on the option said the
  same. `SECURITY.md` § Container Isolation Model (a dated paragraph) and the defense-in-depth
  row on container compromise; `docs/gateway-auth-reference.md` § What a rebuild does;
  `docs/security-architecture.md` § 8 (2026-12-12). The proof that the gateway starts, logs and
  takes a login as `ibkrgw` is the operator's rebuild, not a unit test.
- **The gateway container runs with `--security-opt no-new-privileges` (2026-12-12).** It is one
  of `GatewayManager.start()`'s run options, so it reaches `docker run` and the label
  `ibkr-core-mcp.run-options` from the one list. OWASP's Docker Security Cheat Sheet, Rule #4:
  "Always run your docker images with `--security-opt=no-new-privileges`"; Docker: "commands that
  raise privileges such as `su` or `sudo` no longer work"
  (https://docs.docker.com/reference/cli/docker/container/run/#security-opt). The image's Ubuntu
  layers hold seven setuid-root programs, and CVE-2026-136270 (the entries below) escalated
  through such programs. **What it gives, exactly:** the option closes the setuid and setgid route
  for a process that is not root, which the gateway is in an image built after the entry above; in
  an image built before it every process runs as root, and a root process keeps root's power.
  **What follows from it:** the first start after this change recreates
  the gateway container, because no container made before it carries the option in its label, and
  the old container's own files, the gateway's log among them, go with it (register F43's restart
  in place applies only when the options are unchanged). **An installed file changes**
  (`gateway/manager.py`); no image changes. Documents: `SECURITY.md` § Container Isolation Model
  (a dated paragraph), § Shell Scripts (the recorded options), the defense-in-depth row on
  container compromise; `docs/gateway-auth-reference.md` § Restarted in place, or recreated;
  `docs/security-architecture.md` § 8 (2026-12-12). Tests first, each seen failing before the
  change: `test_docker_run_forbids_new_privileges`, and a `made-without-no-new-privileges` case of
  `test_a_container_that_is_not_current_is_removed_and_run_anew`. With the pair moved out of the
  list and beside it, that case and the label test fail.
- **A gateway image build pulls its base image and skips the build cache (2026-12-12).**
  `GatewayManager.build_image()` runs `docker build --pull --no-cache`, where it ran `docker build`.
  Without the flags a rebuild reused the cached `eclipse-temurin:21` and every cached layer, the
  `apt-get upgrade` of the entry below among them, so an image rebuilt after an Ubuntu fix could
  keep the old package. Docker's building best practices: "Use both together to get a fresh base
  image and re-execute all build steps" (https://docs.docker.com/build/building/best-practices/).
  `start()` still builds only when no image is under the tag; nothing rebuilds on its own.
  **What follows from it.** Every build downloads IBKR's zip again, so the accepted risk that a
  local build does not verify the zip's checksum (`SECURITY.md` § Supply Chain — Dockerfile) now
  applies to every rebuild, and CI's checksum watch stays the only check. A rebuild needs Docker
  Hub, Ubuntu's archive and IBKR's download server to answer, where one with unchanged
  `Dockerfile` lines could finish from the cache. A build that `start()` runs happens while no
  gateway container exists, because `start()` removes the container first. **An installed file
  changes** (`gateway/manager.py`); an image already built is not changed until it is rebuilt.
  Corrected in the same change: `build_image()`'s docstring ("Subsequent builds use the Docker
  layer cache and are instant"), `SECURITY.md` § Supply Chain — Dockerfile ("the download only
  occurs on the first `docker build`"), and `docs/gateway-auth-reference.md`'s rebuild paragraph,
  which now says what a rebuild does and when one is needed. CI's `gateway-image-scan` job builds
  with the same two flags, so the five sentences that say it builds the image as `GatewayManager`
  does stay true; on its runner they change nothing (run 49032456389 downloaded the base image and
  took no step from the cache). Test:
  `test_a_build_pulls_the_base_image_and_skips_the_build_cache`, seen failing before the change,
  and failing again with `--no-cache` alone taken out. `docs/security-architecture.md` § 8
  (2026-12-12).
- **The gateway image upgrades its system packages when it is built (2026-12-12; CVE-2026-136270,
  glibc, HIGH).** CI's image scan went red on run 48931104304 (`f77a6c2`) for one advisory in four
  packages of the image's Ubuntu layer: `libc6`, `libc-bin`, `libc-gconv-modules-extra` and
  `locales`, installed `2.43-2ubuntu2.7`, fixed `2.43-2ubuntu2.8`. Nothing in this repository
  caused it: Ubuntu published the fix on 2026-12-08 (USN-9730-1), the base image
  `eclipse-temurin:21` was last built on 2026-12-02, and the `Dockerfile` installed `unzip` and
  `curl` without upgrading the rest (apt in that build: "0 upgraded, 1 newly installed, 0 to remove
  and 36 not upgraded"). Its `RUN` line now runs `DEBIAN_FRONTEND=noninteractive apt-get upgrade
  -y` before the install, the form the base image's own `Dockerfile` uses. `apt-get upgrade` never
  installs or removes a package (apt-get(8)); the new version of each of the 36 pending packages
  was checked offline against Ubuntu's signed indexes and needs nothing the image lacks. The four
  glibc packages come from the security pocket and are not phased; nine of the 36 are under
  Ubuntu's phased rollout and may be deferred, so a build raises between 27 and 36. Read against
  the gateway as it shipped that day, where every process ran as root (until the first entry of
  this section), the advisory gave a foothold nothing it lacked; it is fixed because the package
  can fix it, as `docs/security-architecture.md` § 10's
  recipe says first. **No entry in `security/trivy-ignores.txt`**: one would keep the scan green if
  the upgrade stopped working, and every id in that file is in a jar IBKR ships. **An installed
  file changes**: the `Dockerfile` ships in the wheel. **An image already built is not changed**:
  it keeps the old glibc until it is rebuilt (`docker rmi -f ibkr-core-gateway`, then `start()`;
  `docs/gateway-auth-reference.md`). No new unit test: the proof is the `gateway-image-scan` job
  on the commit that carries this entry, which was red on this finding; no local build was run.
  `SECURITY.md` § Supply Chain — the libraries inside IBKR's zip, `docs/security-architecture.md`
  § 7 (the scan's row) and § 8 (2026-12-12).
- **The reason a Flex statement was refused is redacted where it is built (2026-12-10).**
  `FlexArchiveResult.reason` was the import's exception text, whole. `sync_flex_trades`
  printed it and kept it in the session log: one line of 1,703 characters for a statement
  with sixty attributes the schema does not know (measured). It now passes `redact_text` in
  `flex_query`, so every tool that prints it gets one line of at most 300 characters with
  secret shapes scrubbed, the rule of `SECURITY.md` § *Error text and raw payloads reach the
  model only through redaction*. This release makes `import_flex_file` and
  `sync_flex_archive` print the reason too (Changed, above), and a file that is not a
  statement would have carried its own text there. Four cases in
  `tests/security/test_error_redaction.py` drive the four ways the write can refuse, with a
  canary.
- **`SECURITY.md`, `docs/security-architecture.md`: the sentences that said the IBKR session rests
  on the browser's cookie are corrected, and the OWASP guide was checked again (2026-12-08; the
  consumer's feedback of 2026-11-25, B4; documents only, nothing installed changes).** Five
  sentences and one table row said, in different words, that the session "is read from that
  user's browser cookie store" and that a failed cookie read leaves the session unauthenticated.
  The gateway process holds the session and serves a caller that sends no cookie (measured
  2026-10-13, 2026-11-09 and 2026-11-29), and `SECURITY.md` itself listed four of them as
  "Still stale elsewhere in this file". Each now says what the code and the measurements say. The
  row "Unauthenticated session on cookie failure" leaves the defense-in-depth table, because the
  threat it named does not arise. One note, "Corrected 2026-12-08" under § Residual risk — Docker
  bridge-network sibling containers, gives for each what it said and why that was wrong. A sixth
  sentence had a plain error of fact: the cookie warning carries the exception's type, not its
  text. Not changed: the warning's own text in `auth.py` ("Session will be unauthenticated"),
  parked with register F46.
  - **The OWASP guide** (https://genai.owasp.org/resource/a-practical-guide-for-secure-mcp-server-development/)
    was checked again on 2026-12-08, with Firecrawl and a made-up address as the control: still
    version 1.0, the same text. `docs/audits/owasp-mcp-guide-applicability-2026-09-14.md` has a
    dated addendum: the check; two labels that do not match the guide (a line of the Minimum Bar
    filed under line 4 belongs to line 5, and one row's label leaves out the guide's words on
    external networks, which stay unanswered); and the three rows that named the cookie, with no
    verdict changed. `docs/external-docs-reference.md` now holds every check so far and the steps
    to make the next one; `SECURITY.md` § External Baselines says when the guide was last checked.
- **`ClaudeToolkit.execute` validates every call against the tool's input schema (2.2.0; gap 4
  of `docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`).** Until now only the
  MCP transport did (invariant 11): a host such as ClaudIA could hand a handler arguments the MCP
  server refuses, an undeclared argument among them. One validator per tool is built once at
  import, the way the MCP SDK builds one (`validator_for(schema)(schema)`, no format checker), and
  a call that fails is refused before its handler runs, with the SDK's own text
  (`Input validation error: ` and the best-matching error's message, through `redact_text`), and
  recorded `invalid_input`. The arguments are copied once on entry and the handler runs on the
  copy. MCP specification, "Servers MUST: Validate all tool inputs". **Breaking, narrowly:** a
  malformed call is refused on a host's path as it already was over MCP, and a handler's own
  refusal of a schema-invalid value (a `sec_type` outside `fetch_market_data`'s enum, a `tif` IBKR
  does not list, an indicator source outside TradingView's list) is no longer reached through
  `execute()`: the schema's sentence answers instead. ClaudIA's recorded calls were checked: of
  471 core-tool rows, the same 2 are refused before and after (`get_market_snapshot` with an
  older argument shape). Tests: 27 new in `tests/security/test_tool_input_validation.py`; five
  existing tests that sent a schema-invalid value now send a valid one or expect the schema's
  sentence.
- **Every string parameter of the 46 tools carries a format (2.2.0; the open half of gap 4:
  OWASP *MCP Security Cheat Sheet*, practice 2, "`pattern` (or similar) on string fields").**
  74 fields take one of 15 kinds defined once in `claude_tools.py` (`_STRING_KINDS`, an anchored
  `pattern` and a `maxLength`), 12 keep their `enum`, and 7 free-text and code fields carry a
  `maxLength` alone (the queries 1,000, the names 256, `code` the sandbox's 4,096). A kind is the
  format, never the policy: it accepts every value the handler-side check accepts, case variants
  included, and a value a handler refuses in its own words still reaches it (`ytd`, `1S`,
  `TRAIL`, `localhost`, a path outside `~/.ibkr_core`). Every pattern is anchored
  `^…(?![\s\S])`, so a trailing newline is refused, and is ECMA-262 (compiled in Node, with and
  without `u`). **Breaking, narrowly:** narrower than the handlers where the operator decided it
  on 2026-12-02 (whitespace around a value, non-ASCII outside URLs and paths, a date other than
  `YYYY-MM-DD`, an id over 19 digits), refused with the schema's sentence. ClaudIA's 471
  recorded calls: no new refusal, no value near a limit. **The tools must be sent to the
  Messages API non-strict**: Anthropic's strict tool use supports neither `maxLength` nor
  lookahead (`docs/consumers.md`). The tool list grows by 5,084 characters (11.6%). SECURITY.md
  § Tool inputs and outputs, *String kinds*. Tests: 65 new in
  `tests/security/test_tool_schema_strictness.py`.
- **`delete_cache` runs only on the approval of the host's approver (2.2.0; gap 25; invariant 14).**
  Every tool definition declares `review`: `"required"` on `delete_cache`, `"not_required"` on the
  other 45 by name (the operator's decision of 2026-12-01: the alert writes, `sync_flex_trades` and
  the web tools among them, each with its reason in SECURITY.md § Capability declarations). Any
  other value, or none, requires review: the declaration fails closed. After the schema check,
  `execute()` shows the approver a copy of the arguments and runs the handler with its own copy only
  if the answer is exactly `True`; nothing is kept. Refusals are recorded `review_no_approver`,
  `review_denied` or `review_error`, an approved call `review: approved`. `public_tool_schema` strips
  `review` as it strips `capabilities`. The audit record's `actor` is the caller's `actor`; a value
  other than `model` or `host` is refused (`refused_invalid_actor`) and recorded `invalid`, never by
  its value. Until now every record said `model`, a host's own calls included. **Breaking,
  narrowly:** `delete_cache` is refused without an approver, in ClaudIA until it passes one and over
  MCP, where `main()` passes none. OWASP *AI Agent Security Cheat Sheet* ("Only explicitly low-risk
  tools skip review"); OWASP MCP guide § 4 (an approval checkpoint for "deleting data"). Not met, by
  design: "Fail closed when … audit logging fails" (the record is evidence, not a gate;
  `docs/security-architecture.md` § 9). Tests: 42 new in `tests/security/test_tool_review.py`; the
  published-schema test now also checks `review`; the two `delete_cache` tests of
  `tests/claude_tools/test_market_data.py` build their toolkit with an approver. Also corrected:
  `invalid_input`, Part 1's decision, was missing from `audit.record`'s list and from SECURITY.md
  § Audit Record.
- **60 tool calls a minute per toolkit, refused at once above it (2.2.0; gap 8, first half;
  invariant 16).** The MCP specification: "Servers **MUST**: … Rate limit tool invocations".
  `rate_limiter.TOOL_CALL_LIMIT = 60` and `TOOL_CALL_WINDOW_S = 60.0` are the one place to change
  it, with SECURITY.md's figure, which a test reads. `rate_limiter.ToolCallLimit` is a sliding
  window that never waits: a wait inside a tool call holds the whole MCP server (measured
  2026-12-01). Each `ClaudeToolkit` holds one; `execute()` asks it right after the actor check,
  and the MCP server's two local tools count through the same one, so a server has one budget. A
  call over the limit runs nothing, returns a sentence naming the limit and saying to wait, and is
  recorded `rate_limited`; it is not counted, so refusals do not push the next admission back.
  An admitted call counts whatever happens to it next. On MCP a call that fails its schema is
  refused by the SDK first and is not counted. Why 60: ClaudIA's busiest minute was 10 core calls
  and its busiest second 4 (471 rows, pre-production), and the operator's word of 2026-12-01. No
  change in normal use. Tests: 10 new in `tests/security/test_tool_call_limit.py`, and one in
  `tests/security/test_documented_controls.py` that SECURITY.md's figure equals the constant.
- **Three audit documents read again against the 2.2.0 tool-layer change (2026-12-02; documents
  only; nothing installed changes).** Dated addenda; the text above each is left as written.
  `docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`: gap 4 closed, both halves on
  both paths; gap 5's mechanism built and its offering unchanged by decision; gap 8's first half
  closed, the page cap open; gap 25 closed for `delete_cache`, with the alert writes and
  `sync_flex_trades` low-risk by decision, for the reasons given.
  `docs/audits/owasp-mcp-guide-applicability-2026-09-14.md`, four rows: § 4's human-in-the-loop
  answer had been YES for orders while the guide's first example is "deleting data"; § 3's input
  schemas, now checked on both paths; § 3's resource limits, now with the tool-call limit; § 2's
  minimal fields, `review` stripped as `capabilities` is.
  `docs/audits/mcp-security-checklist-2026-11-09.md`: items 6.1, 6.2 and 6.3.
- **Corrected after the independent review of the 2.2.0 tool-layer change (2026-12-02).** The
  review read `c413f52..df8e2d4`; each finding was reproduced before any edit.
  - **A value outside its format is refused with the format named whole.** `_input_refusal` ran
    the whole message through `redact_text`, whose query-string rule took the `?` of every
    pattern's end anchor for a query string and cut the pattern there: `get_trades` with
    `start="2026/01/01"` was refused with `does not match '^(?[redacted]'`, which leaves the
    model nothing to retry with. The quoted value still passes the redaction; the pattern, the
    package's own text, no longer does, so the text is again the MCP SDK's. Held by two new tests
    in `tests/security/test_tool_schema_strictness.py`. `SECURITY.md` § Tool inputs and outputs
    says the same since a commit of its own: the fix's commit left its sentence as it was.
  - **A blank `symbol` is accepted again.** `get_trades` reads a blank symbol as no filter, on
    both its sources, and the agreed rule is that a kind takes blank where a handler reads it as
    absent; the `symbol` kind refused it. It now takes blank, as `date`, `exchange` and four
    other kinds do; every other handler receives it as before 2.2.0.
  - **A dotted exchange code is accepted.** The `exchange` kind took letters, digits and `_`,
    the characters of the 166 codes in the live capture, and so refused `ENEXT.BE`, a code IBKR
    names on its own European fee page and one `search_contract` can hand back for the model to
    re-call with. It now takes `.` too. The value reaches IBKR only as a query parameter.
  - **A symbol may not end in a space.** The operator decided that whitespace around a value is
    refused, and `docs/consumers.md` says so; the `symbol` kind, which takes a space inside for
    share classes, took one at the end too (`"AAPL "` passed). A space is now accepted only
    between two other characters. ClaudIA's 471 recorded core-tool calls give no new refusal.
  - **Stated: a host's own calls share the tool-call budget** (documents only; nothing installed
    changes). One budget per toolkit is the decision of 2026-12-01, and a host's calls are counted
    with the model's, whatever their `actor`; neither `SECURITY.md` nor `docs/consumers.md` said
    that the model can spend a budget the host's own calls then meet. Both do now.
  - **Stated: an input that cannot be copied raises before any record** (a docstring; no
    behaviour changes). `execute()` copies its arguments before the audited block, so a value
    that cannot be deep-copied, such as a lock, raises from the copy and leaves no record, while
    the docstring said every call leaves one. Inputs are JSON values, as the model and the MCP
    SDK send them, and no caller in this package or in ClaudIA passes anything else; the
    docstring now names the limit instead of code being added for a case no caller has.
- **The 2026-12-01 corrections below, corrected after their own independent review
  (2026-12-01). The wording of the two "not signed in" messages is the one installed change;
  the rest is documents, docstrings and comments.**
  - **The messages** said to add `--env-file` when the application reads its own `.env`. A
    server set up in a client's `env` block, as `docs/mcp-server-reference.md` shows, has no
    `.env`, so that advice sent its operator to sign in to another token file. They now say to
    run the command with the application's own `GDRIVE_*` settings, `--env-file` naming a
    `.env` that holds them. The library's still fits the 300-character cap whole.
  - **Sentences:** the standard-output ones each name their exceptions, a server started with
    standard error closed among them (measured); "each was run before the change and failed"
    is replaced by the record (23 of 26 red, three controls passed; which test caught each
    planted break was not recorded); what Google answers for a token granted for another
    scope is no longer stated (not measured); token files that still raise `AttributeError`
    are named; the full read's addendum lists every limit left and says which findings were
    run and which read; the security-suite table rows and the logging sentences follow.
- **The records of the 2026-11-30 sign-in and protocol-stream change, corrected after its
  independent review (2026-12-01; documents, docstrings and comments only; nothing installed
  behaves differently).** On the operator's word: "fixing the sentence rather than building
  code to make it true".
  - **Standard output** was said to be reserved for the protocol "by construction and by
    test". It is while the stdio transport runs. Start-up before it and shutdown after it are
    not covered, nor output buffered before it started, nor a write to `sys.__stdout__` that is
    flushed after it ends (those two measured); the tests run in-process. A new addendum to
    the full read answers its stdio line **PARTIAL**, not YES, and lists what is left as limits.
  - **Also corrected:** which tools say "not signed in" (`firecrawl_search` does not); which
    warning and error lines carry account data; "each test seen failing first"; a comment that
    said the readers refuse a token granted for another scope (such a token loads as usable;
    what Google then answers was not measured);
    the Crawl4AI fact in the decision log, now attributed to its docstring; stale texts in
    `docs/windows-setup.md` and in the `cache.py` and `web_scraper.py` docstrings.
  - **Added:** the `RuntimeWarning` Python prints before the sign-in command starts is named as
    harmless in `docs/mcp-server-reference.md`; `docs/consumers.md` has the entry for the
    sign-in change.
- **The Drive sign-in command reads only its two settings and signs in over a broken token
  file; the "not signed in" messages name `--env-file` (2026-12-01).** From the same
  independent review of the 2026-11-30 change, each reproduced first.
  - `python -m ibkr_core_mcp.gdrive_auth` built a whole `Config`, whose loader exports every
    line of the `.env` but this package's secret names into the process, and so into the
    browser the command starts: with `--env-file` naming a host's `.env`, the host's own
    secrets. That is what feedback A9 removed from every one-setting read on 2026-11-27. It now
    reads `GDRIVE_TOKEN_FILE` and `GDRIVE_CREDENTIALS_FILE` one by one (`config._setting`).
  - A token file that is empty, not JSON or missing a field raised `ValueError` through
    `gdrive_auth.load_or_refresh_credentials`: the command crashed and a tool gave its generic
    sentence. Such a file now counts as no usable token, which that function's docstring had
    always promised ("never raises", corrected: it still raises when a refresh cannot reach
    Google). The command signs in over it. **A consumer that calls the function gets `None`
    for such a file** where it got the exception. Other malformed files (JSON that is not an
    object; an `expiry` that is not a string) still raise google-auth's `AttributeError`.
  - Both messages now say to run the command with the application's own `GDRIVE_*` settings,
    `--env-file` naming a `.env` that holds them; run with other settings, it signs in to
    another token file.
  - Held by `tests/security/test_drive_sign_in.py`. Package files changed: `gdrive_auth.py`,
    and one sentence in `claude_tools.py`.
- **The MCP server's own warnings reach its standard-error handler when it runs as
  `python -m` (2026-12-01).** The independent review of the 2026-11-30 change below found it,
  and a fresh interpreter showed it: run as `python -m ibkr_core_mcp.mcp_server`, the server's
  logger was named `__main__`, outside the package, so the new handler never saw a fired price
  alert, the SSE token's line or a stream error; Python's last-resort handler printed them,
  unscrubbed. The logger is now named `ibkr_core_mcp.mcp_server`, held by
  `tests/security/test_protocol_stream.py`. The SSE token's line is reworded so that the scrub
  keeps how a client sends the token (it read `clients must send '[redacted]`). And the
  sentences that said these lines were discarded until 2026-11-30 are corrected: only the
  package's own records were.
- **The Google Drive grant stays the whole Drive, and an account used for nothing else is
  recommended for it (2026-12-01; documents only; nothing installed changes).** Gap 3 of the full
  read of 2026-11-30 (`docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`),
  decided by the operator: "I want to migrate out of my personla Goog drive to a dedicated on with
  more space and no contraints. We will add also to a readme that is is recommended to use a
  dedicated good acc for it."
  - **Why the scope is not narrowed.** Google publishes no OAuth scope limited to one folder.
    `drive.file` reaches only files the application created or was given, so it cannot see the
    Flex statements the operator places in Drive by hand; that is why `f036b9b` widened it on
    2026-06-23. A service account cannot own files on a personal Google account. With the grant
    wide, what it reaches is made small by the account instead. Researched 2026-11-30 against
    Google's own pages and nine open-source projects.
  - **What changed:** the README (a paragraph above the settings table, and the two Drive
    credential rows); `SECURITY.md` § Google Drive Parquet Cache; `docs/security-architecture.md`
    (a decision-log row; the known limit says the grant is kept and why); a dated addendum to the
    full read.
  - **Not changed:** the scope in the code (`auth/drive`, in `cache.py` and `web_scraper.py`).
    Nothing makes a user take a dedicated account: it is a recommendation.
  - Sources: https://developers.google.com/workspace/drive/api/guides/api-specific-auth and
    https://support.google.com/cloud/answer/15549945
- **A tool call can no longer start Google's sign-in; in the stdio transport standard output is
  reserved for the protocol; and the server's warnings reach standard error (2026-11-30).** The
  second fix after the full read of that day
  (`docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`, gaps 14 and 18, both
  found by reading), on the operator's word: "I propose we adress these and resolve".
  - **What is asked.** MCP specification, revision `2026-07-28`, stdio transport: "The server
    **MUST NOT** write anything to its `stdout` that is not a valid MCP message." And: "The
    server **MAY** write UTF-8 strings to `stderr` for any logging purposes including
    informational, debug, and error messages."
    https://modelcontextprotocol.io/specification/2026-07-28
  - **The sign-in.** With no usable token, `GDriveCache._get_service` and
    `WebDocsStore._get_service` ran Google's interactive flow where the call stood. Tool handlers
    reach both, so a model's tool call could open a browser on the operator's machine, start a
    listener on a local port and block until somebody signed in; by its source
    (google-auth-oauthlib 1.5.0, `flow.py`) the flow also prints its prompt to standard output.
    Read, not run. Both classes now raise `DriveSignInRequiredError`, and a tool that reads the
    Drive cache answers `Tool '<name>' failed: Google Drive is not signed in on this machine.
    The operator runs `python -m ibkr_core_mcp.gdrive_auth` in a terminal with this
    application's GDRIVE_* settings (`--env-file <path>` reads them from a .env) and signs in;
    then retry.`
    (`crawl_site` and the Flex sync's backup line carry the error's own text, which names the
    command; `firecrawl_search` notes only that its Drive snapshot failed.) That command is
    new: it opens the browser, writes the token with mode 0600 and never prints it.
    `gdrive_auth.sign_in` is the one function of the package that starts the flow, and the
    command is its one caller.
  - **Standard output.** For as long as the stdio transport runs, file descriptor 1 and
    `sys.stdout` point where standard error points, and the transport writes through a duplicate
    of the real standard output taken first (`mcp_server._stdout_reserved_for_the_protocol`). A
    stray `print`, a library's banner and a child process that inherits the descriptor land on
    standard error. Checking this package's own `print` calls would not have held the sentence
    above: libraries print too, and by version. Crawl4AI 0.9.2's logger defaults to standard
    error "so that log output does not pollute stdout-based transports such as MCP stdio", the
    default before that being standard output, and the floor here is 0.5.0. **Not covered:**
    start-up before the transport and shutdown after it (by reading, nothing of this package
    prints there), output a library had buffered before the transport started, a write to
    `sys.__stdout__` during it, which reaches the real standard output when the process ends,
    and a server started with standard error closed, where nothing is redirected (those three
    measured 2026-12-01). The tests run in-process; none drives a real client.
  - **The log records.** The package attaches only a `NullHandler` to its logger and the server
    attached nothing else, so the stock server discarded the package's records, a failed write
    of the audit record among them. The server's own lines (a fired price alert, the line
    saying where the HTTP transport's token was written, a stream error) were printed instead,
    unscrubbed, by Python's last-resort handler: run as `python -m`, the server's logger was
    `__main__`, outside the package. Both measured in a fresh interpreter on 2026-12-01.
    `mcp_server.main` now puts one handler on the package's logger before it reads the
    configuration, and the server logs as `ibkr_core_mcp.mcp_server`: warnings and errors, one
    line each, the message through `redact_text` and an attached exception through
    `redact_error`, no traceback.
    **Informational records stay off**; they were never read for what they hold.
  - **Held by tests:** `tests/security/test_drive_sign_in.py` (16) and
    `tests/security/test_protocol_stream.py` (9). Before the change 23 of the 26 new or
    rewritten tests went red (19 failed, 4 errors) and the three that passed are controls; most
    of the tracebacks the saved run keeps show a name that did not exist yet rather than the
    behaviour. Sixteen planted breaks were each caught by the suite; which test caught each was
    not recorded (this said "each seen failing first" until 2026-12-01). The test that required
    a revoked token to send
    the operator through the browser (audit finding WEB-03, 2026-09-16) now requires the
    sign-in error instead; what WEB-03 was about, that the refusal is caught and not
    propagated, is kept.
  - **Not held.** Whether each library keeps quiet on standard error. And the warning lines are
    not reviewed one by one; among them, a warning carries an account id, an error carries
    IBKR's answer to an order that did not attach, and a warning carries up to five skipped
    Flex trade records. They go to the operator's own standard error.
  - Package files changed: `gdrive_auth.py`, `cache.py`, `web_scraper.py`, `mcp_server.py`,
    `claude_tools.py` (one sentence in `_safe_error`), `exceptions.py`, `__init__.py`, and a
    comment in `flex_query.py`. No module added.
- **Every tool's input schema is closed: on the MCP transport an argument a tool does not declare
  is refused before a handler runs (2026-11-30).** The first fix after the full read of that day
  (`docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`, gap 4), on the operator's
  word: "I propose we adress these and resolve".
  - **What a client of the server sees:** a call that carries an argument the tool's schema does
    not name is answered `Input validation error: Additional properties are not allowed ('<name>'
    was unexpected)`, and the handler does not run. Until now the argument passed validation and
    was ignored: `fetch_market_data` validated with an argument nobody had declared (measured
    in-process that day).
  - **What is asked.** OWASP, *MCP Security Cheat Sheet*, practice 2: "Use strict JSON Schema for
    tool parameters: set `additionalProperties: false` and use `pattern` (or similar) on string
    fields so only declared parameters and valid formats are accepted."
    https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet.html
  - **What changed:** `"additionalProperties": False`, written out in each of the 46 schemas: the
    44 of `claude_tools.TOOL_DEFINITIONS` and the server's own two in `mcp_server.py`. Schema
    literals only; no handler changed.
  - **Held by tests.** `tests/security/test_tool_input_validation.py` drives three more
    malformed sets through the server's real request handler: an undeclared argument on a tool
    with properties, on one with none, and on a server-local one. Its existing probe shows each
    reaches the handler once validation is off. New `tests/security/test_tool_schema_strictness.py`
    holds two properties. Every object in every schema is closed, at any depth. And no handler
    reads an argument its schema does not declare, followed into the helpers it hands its
    arguments to, because with the schemas closed such an argument could no longer arrive over
    MCP; none was found, and a use of the arguments the probe cannot follow fails the test
    rather than passing it.
  - **How the tests were checked.** Four of the 21 new tests were seen failing before the
    change, for the behaviour: the three undeclared-argument sets and the test that every
    schema is closed. The test that no handler reads an undeclared argument passes on the code
    as it is, because none does; it is held by six planted breaks, run through
    `scripts/audit/mutation_battery.py` and each caught, three of them a planted read or a use
    the probe cannot follow. The other new tests check the two probes themselves. The probes'
    limits, none of which occurs in the code today, are listed in the test's docstring.
  - **Not done here: the `pattern` half.** No string field carries a `pattern`. A wrong pattern
    refuses a real symbol or a real date, and the formats differ by instrument, so it is a pass
    of its own, field by field. It followed later in 2.2.0 (*Every string parameter of the 46
    tools carries a format*, above).
  - **Who is affected:** a client of the MCP server that sends an argument a tool does not
    declare, including one that adds keys of its own inside a call's arguments; it is now
    refused where it was ignored. The MCP SDK carries `_meta` beside a call's arguments, not
    inside them, so that key is not affected.
  - **Who is not affected:** a host that calls `ClaudeToolkit.execute` directly. That path has no
    schema step, before or after. The schema such a host shows a model now carries the key.
  - Package files changed: `ibkr_core_mcp/claude_tools.py` and `ibkr_core_mcp/mcp_server.py`.
- **The gateway image scan's findings are decided one by one, and the scan stops for anything new
  (2026-11-29; CI, documents and one test file — nothing installed changes).** The
  `gateway-image-scan` job had been red on every run since its first: 85 findings (15 critical,
  70 high, under 83 advisory ids), every one in a library jar IBKR ships inside its Client Portal
  Gateway zip. IBKR has published no build since 24 April 2023 and this package cannot patch
  IBKR's jars, so a job that was always red could report nothing new.
  - **Each finding was read and placed.** Against its advisory's own words (NVD's record for each
    id) and against the gateway as shipped: the names every class file refers to, IBKR's launch
    script and logging configuration, Vert.x 3.5.0's source for its defaults. 56 name a condition
    this image does not meet (44 of them need Jackson's "Default Typing", which nothing in the zip
    switches on; two critical ones apply on Windows only). 24 are in code nothing in the zip refers
    to, or in a feature left off (HTTP/2, SNI, decompression, the DNS resolver). 5 are in code the
    gateway uses and are an accepted risk: CVE-2019-20444 and CVE-2026-33870 in netty's HTTP/1.1
    decoder, CVE-2025-52999, CVE-2020-36518 and CVE-2026-89425 in Jackson's JSON parsing. None was
    tried against a running gateway, and the reading does not see a class loaded by name at run
    time.
  - **`security/trivy-ignores.txt`** lists every accepted id on a line of its own, under its
    reason, and the job reads it. A finding that is not listed stops the job.
  - **`security/gateway-zip.sha256`** records the build the list was made for, and the same job
    checks IBKR's zip against it. A new build stops the job, and every entry is then placed again.
  - **No entry expires by date.** A new advisory and a new build are what change an answer, and
    each stops the job on the weekly run or at the next push; 25 of the 83 advisories were
    published after IBKR's build date. The operator, 2026-11-29: "This blocking type seems much
    better imo that using an arbitrary number of days".
  - **Blocking came in two stages.** The job stayed informational until a green run and one
    deliberate red run had both been seen, which they were the same day; then
    `continue-on-error` went, in a commit of its own, and a CRITICAL or HIGH finding that has a
    fix now fails the run (both below).
  - **Leaving the jars' folder out of the scan was considered and rejected.** The operator,
    after the standards were read: "avoiding the folder was not a good call". NIST SP 800-218
    (RV.2.1, RV.2.2) asks that each vulnerability be analysed and its risk response recorded;
    OWASP's Vulnerable Dependency Management Cheat Sheet that an ignore "must only cover the CVE";
    this package's baseline, the OWASP MCP guide, to "monitor for new CVEs" and to "Break any build
    which exceeds your risk tolerance".
  - **Held by** `tests/security/test_image_scan_accepted_findings.py`, 21 tests: an id without a
    reason, listed twice or carrying a date; a job that no longer reads the list or checks the
    build; a listener that is no longer TLS, or a gateway no longer started by IBKR's own script,
    which five and three accepted findings rest on. Each rule has a planted case that must be
    reported. Seen red before the two files existed.
  - **Documents:** `SECURITY.md` gains § "Supply Chain — the libraries inside IBKR's zip" and its
    sentence on the scan is corrected; `docs/security-architecture.md` § 7's row, a decision-log
    row and a recipe; `CLAUDE.md`; `docs/gateway-auth-reference.md`; `docs/test-coverage.md`
    (2,909 unit tests).
  - **Seen in CI the same day, both ways.** The scan passed on the list for the first time (run
    46342096518). Then, with one id, CVE-2019-20444, taken off the list on a scratch branch, it
    failed with that one finding and named it, while the check of IBKR's zip still passed (run
    46343105597); that branch's pull request was closed unmerged. The job was still informational
    then: the failing scan turned the job red, and the run concluded "success".
  - **Blocking since 2026-11-29 (the second stage, a commit of its own).** `continue-on-error` is
    removed from the job, so a failed scan, or a failed check of IBKR's zip, fails the run. The
    operator had asked whether this was still needed once the red run had been seen ("is this
    really necessary since we have evidence it turns red"); that run is what showed it: the job
    failed and the run concluded "success", so while the job was informational a red scan stopped
    nothing. The test file gains two rules, each seen failing first and each with planted cases:
    neither the job nor one of its steps is `continue-on-error`, and the scan step exits 1 on a
    finding. It is 28 tests now, and the suite 2,916. In `docs/security-architecture.md` the
    job's row says blocking, and in the CI diagram the job is drawn as a gate. Not seen: a whole
    run failed by the scan. That a job's failure fails its run once the setting is gone is
    GitHub's documented behaviour: the setting "Prevents a workflow run from failing when a job
    fails"
    (https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#jobsjob_idcontinue-on-error).
  - **Corrected after a line-by-line check of the documents (2026-11-29).** The README and
    `GatewayManager.build_image`'s docstring gave IBKR's zip as about 60 MB; it is 10,542,956
    bytes, about 10 MB. The README's sentence on what CI adds named two jobs of four and now names
    the SBOM and the image scan. `SECURITY.md` now says the 85 are the critical and high findings
    that have a fix, the only ones the job asks for; gives all five kinds of group A and all of
    group B; says three of the five HTTP/2 findings, not all, would be in reach on a cleartext
    listener; counts eight accepted findings resting on the listener and the launch, not nine;
    and has a row in its audit history. The security architecture's recipe said a finding outside
    IBKR's jars "is fixed"; it now says fixed where this package can, and otherwise read, placed
    and listed, as the rule is. An earlier wording of this entry said six where it now says five.
  - Sources: https://cheatsheetseries.owasp.org/cheatsheets/Vulnerable_Dependency_Management_Cheat_Sheet.html ,
    https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-218.pdf ,
    https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-40r4.pdf ,
    https://www.fedramp.gov/legacy/playbook/csp/authorization/poam/ ,
    https://trivy.dev/docs/v0.70/guide/configuration/filtering/
- **`SECURITY.md` no longer says a neighbouring container needs a session cookie (feedback B4
  from the ClaudIA side, 2026-11-25; corrected 2026-11-29 — documents only, nothing installed
  changes).** § "Residual risk — Docker bridge-network sibling containers" had accepted that
  risk since 2026-07-12 for two reasons. The first, "exploiting this still requires a valid IBKR
  session cookie", is false: the gateway serves a request with no cookie on its authenticated
  session (measured 2026-10-13 and 2026-11-09, both already in that file), and on 2026-11-12 IBKR
  accepted two order modifications and two cancellations from clients that had been given no
  cookie. So, by reading and not measured from a container, a container on Docker's default
  bridge can use the gateway's API while a session lives, order writes included, and such a
  request passes neither of this package's gates. The second, "It also only matters if the host
  is also running unrelated Docker workloads", is a condition nothing checks, and it was not met
  on the development machine between 2026-11-12 and 2026-11-19. The section then said the risk is
  not closed, and that a network of its own for the gateway was not built and not decided; the
  entry below records the measurement and the decision of the same day.
  `docs/security-architecture.md` § 9's line agrees with it, and so does the new section on
  IBKR's jars, which said the reach of such a container "was not measured" when it had been seen
  live in July 2026. Not corrected here: the other sentences on the cookie that the same feedback
  names.
- **A container on the same machine that has a network is answered by the gateway while a session
  lives: measured (2026-11-29; documents, and a comment in the scan's accepted list; nothing
  installed changes).** The entry above
  corrected the reason "by reading". The same day the operator ran a look on Docker Desktop
  (engine 29.9.3) with a session held: the package's reachability probe, `GET /tickle` with no
  cookie, once from the host and seven times from throwaway containers made from the gateway's
  own image, HTTP statuses only. A container on the default bridge and one on a Docker network of
  its own were both answered 200, at the gateway container's address and through
  `host.docker.internal:5055`; a port nothing listens on gave no answer (the control); a container
  with `--network none` got none. Only the probe was sent from a container, and no order write.
  - **What it means.** By reading, such a container can use the gateway's API while a session
    lives, and its requests pass neither gate: the gates are in `IBKRClient`, and the gateway
    cannot tell whether one ran. A network of its own for the other container kept nothing out,
    which is not what Docker's port-publishing page leads one to expect of a port published on
    the localhost address ("only the Docker host can access the published container port"); why
    is not established. A network of its own for the gateway, which `SECURITY.md` once called
    cheap, was not measured; by reading it would not close the way in through the host, and it is
    not built.
  - **Against the guidance.** The OWASP MCP guide asks a local MCP server on HTTP to "still
    utilize explicit authorization/authentication"; the MCP security best practices give "Require
    an authorization token" as an example. This package's own server does (invariant 10). The
    gateway is not an MCP server, but it is the local HTTP service that holds the session. It is
    IBKR's, it asks a caller for no credential, and its shipped settings name nothing that
    identifies one. `SECURITY.md` says so, and that nothing is built in front of it.
  - **What holds meanwhile is a rule, not a control** (the operator, 2026-11-29): a container
    that needs no network runs with `--network none`; one that needs the network runs only while
    the gateway holds no session. NIST SP 800-190 § 4.3.4 asks for more than that, one
    sensitivity level for a host, and `SECURITY.md` says so.
  - **Documents:** `SECURITY.md` § "Residual risk — Docker bridge-network sibling containers"
    (what was measured, what follows by reading, the guidance, the rule, what is not built and
    not measured); a paragraph under § "Order Execution Security — Two-Gate System" saying what
    "all" and "no bypass" cover; a row in its audit history; the sentence in the section on
    IBKR's jars; and five sentences elsewhere in the file that the measurement qualifies (network
    policy as "not applicable", the §6 row, "local machine access", the SSE row's "whatever the
    caller", the gateway container's "no access to … other containers").
    `docs/security-architecture.md`: a principal added to § 1, a scope note above the invariants,
    § 9's line and a decision-log row. A dated addendum in each of
    `docs/audits/owasp-mcp-guide-applicability-2026-09-14.md` and
    `docs/audits/mcp-security-checklist-2026-11-09.md`, whose rows are left as written.
    `security/trivy-ignores.txt`: one sentence in the note above group C, written by the
    generator as before; no id changes. Seven retrievals recorded in
    `docs/audits/audit-evidence/scrapes/manifest.json`. Two lines of the entry above.
  - **Read by a second reader before it was committed, twice.** A first version stated inferences
    as measured (among them that such a container "can use the gateway's API", and that a network
    of its own for the gateway "closes nothing"), used one sentence of Docker's page for more
    than the page supports and left out two, and cited for helper containers an OWASP sentence
    that speaks of the server's own processes. Those are corrected above. Every quotation, in the
    first version and in this one, was found verbatim.
  - **Not corrected here:** the sentences of `SECURITY.md` that still describe the session as
    resting on the cookie (§ Gateway Session, and one row of the defense-in-depth table); the
    file now says they are stale. And two sentences of the README, on the gates and on the
    gateway's binding.
  - Sources: https://docs.docker.com/engine/network/port-publishing/ ,
    https://docs.docker.com/desktop/features/networking/networking-how-tos/ ,
    https://genai.owasp.org/resource/a-practical-guide-for-secure-mcp-server-development/ ,
    https://modelcontextprotocol.io/docs/tutorials/security/security_best_practices ,
    https://owasp.org/www-project-mcp-top-10/ ,
    https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-190.pdf
- **The gateway asks its callers for no credential: read again before any fix, and it is wider
  than a container (2026-11-30; documents only; nothing installed changes).** The entry above
  records the measurement. The operator asked for the issue to be read against OWASP and the MCP
  guidance once more, and then that nothing be patched before the guidelines a fix is held to are
  settled. The read is a new dated document, `docs/audits/gateway-caller-exposure-2026-11-30.md`.
  Nothing was run against a gateway for it, and nothing is built.
  - **What it finds.** The weakness is more than one of networks. The two gates are enforced in
    `IBKRClient`, and the gateway, the last program before IBKR, authenticates nobody: CWE-306,
    and CWE-602, a server that relies on the client for a protection meant to protect the
    server. By reading, a program on the machine itself is answered too, not only a container:
    the first row of the measurement is the host with no cookie, one request typed by the
    operator. The package does not see such a caller: it lists no other container, reads the
    gateway's log for the lines of a login only, and its audit record holds the tool calls it
    served and the order and session writes it made, not every request.
  - **Who could be shut out, by reading; nothing is built.** A caller without the operator's
    identity, by a credential it cannot obtain, provided the gateway's own listener can be
    confined to its container's loopback, which is not known. A program running as the operator
    that merely finds the port could be held to what the SSE server already asks: a secret to
    find. A program running as the operator and aimed at this setup could not be shut out by
    this package on one account, and the documents say why.
  - **IBKR.** Of the Web API's three authentication methods, its pages list the gateway alone
    for an individual account ("OAuth 2.0 is not available to Individual account structures").
    IBKR's other APIs were not read. The same pages describe a restriction set at IBKR that
    blocks a user from placing orders; whether an individual account has it is not settled
    there, and whether it blocks modifying and cancelling is not stated.
  - **The guidance.** The package's two baselines and the OWASP MCP Top 10 are unchanged; the
    other standards it cites were not checked. Four sources it has never been read against were
    found: OWASP's *MCP Security Cheat Sheet*, *Securing Agentic Applications V2* and *A
    Practical Guide for Securely Using Third-Party MCP Servers*, and the OpenSSF baseline for
    open-source projects. They are read on this issue only. Nothing in the repository watches
    such sources for a change; a watch is proposed and not built.
  - **Found by the reader who reviewed the text, by reading and not run:** a second local
    listener of the same kind. For a site with a saved login profile the scraper starts its
    browser through Crawl4AI's managed mode, and Crawl4AI 0.9.2 launches that browser with a
    remote-debugging port (9222 unless set). It concerns the web tools' saved logins, not the
    brokerage session. Recorded in the audit document's § 9 and in the architecture's known
    limits; nothing is changed for it.
  - **Corrected in passing.** `SECURITY.md` and `docs/external-docs-reference.md` cited the MCP
    transports specification at `2025-06-18`, two revisions back; they cite the current page,
    whose three rules are the same. A cell of `SECURITY.md` § External Baselines still called the
    client transcript the audit trail, three weeks after the package began keeping its own
    record.
  - **Noted, not changed.** `--transport sse` is the HTTP+SSE transport, which the MCP
    specification lists as deprecated since protocol version `2025-03-26`, saying existing
    implementations "SHOULD migrate to" Streamable HTTP. That is not done and no replacement is
    decided. Its controls are unchanged and it is off by default.
  - **Not built, and not adopted.** The document proposes eight requirements for a fix and
    judges six designs against them: a front door for the gateway that asks every request for a
    secret; the gates enforced at that front door; sessions under an IBKR user that cannot
    trade; a comparison of the gateway's log with the package's own record; a separate machine
    or account for the session; and doing without the gateway, which IBKR's pages do not list
    for an individual account. By that read a narrower address list or another Docker network
    would not close the finding alone, since an address is not by itself a credential
    (CWE-291; NIST SP 800-207, by analogy); the sources still count such measures as a useful
    part.
  - **Checked before it was offered for a commit.** An independent reader was given the change
    and the saved sources and asked to find what does not hold. It reported thirty points:
    inferences written as facts ("can be shut out completely", "the audit record holds what
    this package sent"), a regulation quoted short of the words that limit it, three sources
    said to ask for more than they do, and the second listener above. All are applied; the
    corrections were not read a second time.
  - **Documents:** the new audit document; `SECURITY.md` (§ External Baselines, the paragraph
    under § Two-Gate System, § MCP Transports, § Residual risk — Docker bridge-network sibling
    containers, § Audit Record, the audit history); `docs/security-architecture.md` (§ 7, a
    decision-log row, four lines of § 9, § 11); a dated addendum in
    `docs/audits/owasp-mcp-guide-applicability-2026-09-14.md` and a dated follow-up in
    `docs/audits/mcp-security-checklist-2026-11-09.md`, whose rows are left as written;
    `docs/external-docs-reference.md`; the catalog row in `docs/README.md`; a paragraph in
    `CLAUDE.md` saying what "There is no bypass" covers; 32 retrievals in
    `docs/audits/audit-evidence/scrapes/manifest.json`.
  - **Not corrected here:** the README's two sentences on the gates and on the gateway's binding,
    and the sentences of `SECURITY.md` that still rest the session on the cookie, which that file
    lists.
  - Sources: https://cwe.mitre.org/data/definitions/306.html ,
    https://cwe.mitre.org/data/definitions/602.html ,
    https://github.com/OWASP/ASVS/tree/master/5.0/en ,
    https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-207.pdf ,
    https://pages.nist.gov/800-63-4/sp800-63b.html ,
    https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet.html ,
    https://genai.owasp.org/resource/securing-agentic-applications-v2/ ,
    https://baseline.openssf.org/versions/2026-08-28 ,
    https://modelcontextprotocol.io/specification/2026-07-28/deprecated ,
    https://www.interactivebrokers.com/docs/web-api/authentication/introduction
- **OWASP's MCP Security Cheat Sheet and the MCP specification's current revision, read against
  the whole package (2026-11-30; documents only; nothing installed changes).** The entry above
  followed one issue and met two sources the package had never been read against as a whole.
  The operator asked for the full assessment before any plan of fixes: "we are risking overkill
  for not actually solving the issue : IBKR's gateway itself". It is a new dated document,
  `docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`. Nothing is built and
  nothing was run against a server or a gateway.
  - **The count.** The cheat sheet's 69 bullets: 10 held, 19 in part, 8 not held, 32 not
    applicable, most of those because they are asked of the program that uses a server. Sixteen
    lines selected from the specification at revision `2026-07-28`: 6 held, 2 in part, 5 not
    held, 3 not applicable. The totals are counted from the document's tables by a script.
  - **Twenty-five gaps, each listed once, with whose it is.** Two bear directly on an order, and
    both rest on IBKR: the gateway authenticates no caller, and the session it serves has every
    right of the login. The others are the package's own or shared with the host or the
    operator.
  - **In no document before this read.** When a tool needs Google Drive and finds no usable
    token, the package runs Google's interactive sign-in from inside the server's process: by
    its source it prints to standard output, which in stdio mode is the protocol stream, opens a
    browser and listens on a local port (read, not run). The stock server discards the package's
    own log records, because the package's logger has only a `NullHandler` and `main()`
    configures none: a fired price alert and a failed audit write reach nobody (corrected
    2026-12-01: only the audit write did; the alert was printed unscrubbed). No tool schema
    sets `additionalProperties` to false or a `pattern`: measured in-process on the 44
    definitions, an argument a schema does not declare passes validation, while a missing
    required argument is refused. The server is what the specification calls a legacy one, at
    revision `2025-11-25` at most by the installed SDK. And an unknown resource address is
    answered as a success, where the specification asks for a JSON-RPC error.
  - **On record only as a commit message.** The Google Drive grant is `auth/drive`, the whole
    Drive. It was `drive.file` until commit `f036b9b` (2026-06-23), widened because that scope
    "couldn't see user folders"; `docs/audits/security-audit-2026-05-26.md` still records the
    narrow scope as a pass.
  - **Named against a practice for the first time:** the brokerage tools and the web tools are
    one server, where the cheat sheet asks that sensitive servers be kept apart from
    general-purpose ones. The risk itself has been in `SECURITY.md` since 2026-09-14, and by
    reading, two servers would not close it alone.
  - **The operator's direction on the first report,** recorded in the decision log: for the two
    gaps that rest on IBKR, understand them exactly and put a record and an alert around them,
    and build nothing around the gateway; for the Drive grant, the tool schemas and standard
    output, "I propose we adress these and resolve". Nothing is fixed in this entry.
  - **Checked before it was offered for a commit.** An independent reader reported twenty-eight
    points on the first text. Each held. Among them: the first text said nothing in the
    server's path writes to standard output, which the sign-in path disproves; it said no
    document discusses the Drive scope, where one does and says the opposite; eight answers
    were too generous; three references named a test or an invariant that does not hold what
    was said. All are applied, and the document's last section says what changed. The
    corrections were not read a second time.
  - **Documents:** the new audit document; a paragraph in `SECURITY.md` § External Baselines
    and a row in its audit history; one bullet of `docs/security-architecture.md` § 9, a
    decision-log row and one line of § 11; the catalog row in `docs/README.md`; one row of
    `docs/external-docs-reference.md`; eleven retrievals in
    `docs/audits/audit-evidence/scrapes/manifest.json`.
  - Sources: https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet.html ,
    https://modelcontextprotocol.io/specification/2026-07-28 ,
    https://modelcontextprotocol.io/specification/2026-07-28/changelog
- **A gated write's own request is sent once (feedback A8 from the ClaudIA side, 2026-11-25;
  the operator, 2026-11-28: "yes agree to the fix, it is safer as well").** After one Touch ID
  and one dialog, every gated write's POST and the cancel's DELETE went through `with_retry`,
  which sends a request again on a 429 and on a 503 with no message of IBKR's: up to four
  identical requests, 1, 2 and 4 s apart, and the accepted answer of a later one returned. An
  empty 503 does not say whether IBKR took the order, so the second request could be a second
  order nobody authorised. Measured by the feedback with a stand-in on 2.1.0 and 2.2.0; never
  seen live. IBKR documents a 503 on its place, modify, cancel and reply endpoints as "service
  is unavailable. For example if request takes more than 10s due to some internal service
  unavailability, request aborted and this status returned", and not whether the order was
  taken (https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-orders/submit-new-order,
  and the same sentence on `modify-open-order`, `cancel-open-order` and `confirm-order-reply`);
  a 429 is documented on its pacing page, and what it leaves is not
  (https://www.interactivebrokers.com/docs/web-api/v1/pacing-limitations). For the six POSTs,
  RFC 9110 § 9.2.2: "A client SHOULD NOT automatically retry a request with a non-idempotent
  method unless it has some means to know that the request semantics are actually idempotent,
  regardless of the method, or some means to detect that the original request was never
  applied." The cancel's DELETE is idempotent by the same section's definition; it is sent once
  by the rule that one Touch ID and one dialog authorise one request (the operator, 2026-11-28,
  on the review's question: "Keep sent once").
  `IBKRClient._post` gains a keyword-only `max_retries`, its default unchanged, and seven
  order-write requests pass 0: `place_order`, `modify_order`, `cancel_order`'s DELETE (to
  `with_retry` itself), `reply_order` whatever `ibkr_confirmed` is, the chain's confirm in
  `_resolve_one_reply`, `place_bracket_and_confirm` and `attach_order_and_confirm`. **The
  chain's decline, `{"confirmed": false}`, keeps its retries:** a "no" can place, change or
  cancel nothing, and sent once, a declined question that met an empty 503 would stay
  unanswered at IBKR, with nobody left to answer it. Reads, the preview and every other request
  are unchanged. At one attempt `IBKRRateLimitError`'s message no longer reads "on all 1
  attempts" or "after 0 retries": it says the request was sent once and was not sent again,
  that its outcome is not known, and to read the live orders before sending anything again; it
  says neither placed nor not placed. The messages a read gets are unchanged (compared byte for
  byte). **What a host can notice:** a gated write answered with a 429 or an empty 503 now
  raises `IBKRRateLimitError` at once, where it used to be sent again and could return the
  accepted answer. The type is the same; `status_code` says which. `docs/consumers.md` says
  after which answers a host must not say "not placed" — these, a 503 that carries IBKR's
  message unless that message says what became of the order, an `IBKRAPIError` from a 500 or
  an HTML page, and a `requests` exception from the write's own request — and that it reads the
  live orders first. **Breaking, narrowly:** a gated write answered with a 429 or a 503 with no
  message of IBKR's raises `IBKRRateLimitError` on that first answer; 2.1.0 sent the same
  request again, up to three more times, and could return the accepted answer of a later one.
  The type is unchanged, so an `except IBKRRateLimitError` or `except IBKRCoreError` still
  catches it. For a gated write's own request this supersedes "A bodyless 503 keeps the
  three retries, since it may be the gateway down for a moment" (the F36 entry under *Fixed*).
  Reworded with the change, because it makes them untrue: `docs/api-reference.md` § Error
  Handling (its opening sentence, the diagram, the `IBKRRateLimitError` row and the paragraph
  under the table, which were also behind F36 and said "up to 3 attempts" where four are made),
  `SECURITY.md` § Rate Limiting and Retry Safety, item 2, `docs/gateway-auth-reference.md`
  § Rate limits (where "over 3 attempts" was also three retries over four),
  `docs/ibkr-api-behaviors-reference.md`'s order-status 503 entry, the module docstrings of
  `client.py` and `rate_limiter.py`, `_rate_limit_message`'s and `IBKRRateLimitError`'s
  docstrings, `with_retry`'s `max_retries`,
  and one test docstring in `tests/test_rate_limiter.py`. Tests: fourteen in
  `tests/test_client.py`, each of the seven requests answered an empty 503 and a 429, all red
  before the change with the request sent twice; three controls there, a read, the preview and
  the decline, still sent twice; the two messages at one attempt in `tests/test_rate_limiter.py`;
  and in `tests/security/test_order_write_boundary.py`, a guard that every request primitive a
  gated method calls passes `max_retries=0`, the decline its one exemption, named and reasoned,
  beside the probe test showing the guard sees a call site without it. Under the mutation
  battery 15 mutants were caught and two no-ops survived: `max_retries=0` removed at each of the
  seven call sites, each caught by its two tests and by the guard; `with_retry` ignoring
  `max_retries`; `_post` dropping it; the decline sent once, caught by its control alone; the
  message at one attempt reverting to a read's; a mutant of its own for each of the read's and
  the preview's controls; and two on the guard's own probe.
- **A host's `.env` is no longer exported by the two reads that need one line of it (feedback
  A9 from the ClaudIA side, 2026-11-25; built 2026-11-27).** `gateway.preflight.gateway_api_url`
  — every `python -m ibkr_core_mcp.gateway` command through `--env-file`, and the session owner
  when it is given no `url` — read `IBKR_GATEWAY_URL` through `Config.from_env`; and
  `crawl4ai_profiles_dir_from_env` — the `local_browser` profile commands, and the default of
  `Config.crawl4ai_profiles_dir`, so any `Config` built by hand without that field — read
  `CRAWL4AI_PROFILES_DIR` through `load_env_file`. That loader exports every line of the file
  but this package's two secret names, and a host's `.env` holds the host's own secrets: ClaudIA
  keeps its model key there, and after `keepalive --print-url --env-file` on an invented file,
  `docker info` and `docker inspect` inherited it (ClaudIA's probe, with a stand-in `docker`).
  Each now reads its one line through `config._setting` — the environment where the name is set,
  an empty value included, then that line of the file, then the default: the order
  `load_env_file` gave them — and writes nothing to the environment. The gateway URL's default is
  one constant beside the profiles one. `Config.from_env` and `load_env_file` are unchanged.
  **What a host can notice:** after these calls the file's other settings are not in
  `os.environ`; printing the URL resolves no secret, so it no longer reads the OS keychain; a
  `.env` open to others is no longer warned about on these paths, since no secret is taken from
  it; and the session owner, given no `url`, reads the file again at each call, where the first
  call's export used to stand for the life of the process. **Breaking, narrowly:** after
  `crawl4ai_profiles_dir_from_env()`, or a `Config` built without `crawl4ai_profiles_dir`, no
  setting of the `.env` is in `os.environ`; 2.1.0 exported the whole file. The gateway half
  breaks nothing released: `gateway.preflight` and the command line are new in this release.
  Nine sentences that said these reads go through the loader are reworded with the change: the
  `--env-file` help text and `main`'s docstring, `secret_store`'s module docstring, `SECURITY.md`
  § API Keys and Tokens in Config, invariant 12's row in `docs/security-architecture.md`, and
  four comments and docstrings in `tests/test_gateway_preflight.py` and
  `tests/test_gateway_cli.py`. For these two functions this
  supersedes "the URL through `Config.from_env`" and "read through `Config.from_env`" (the
  `gateway.preflight` and command-line entries under *Added*), "the URL comes through the one
  loader" (the `keepalive` entry), and "`load_env_file` the one reader of files" (the
  `secret_store` entry): `config.py` now holds two readers of a `.env`, and the second exports
  nothing. Tests: three that were red with the key in `os.environ` (`tests/test_gateway_cli.py`,
  `tests/test_config.py`), and one holding the order, which
  `test_load_env_file_does_not_override_a_setting_the_user_set` held while both reads went
  through the loader; under the mutation battery seven mutants were caught and a no-op survived.
  `test_env_example_gateway_url_matches_the_code_default` now reads the default as the two
  readers resolve it, not out of `from_env`'s source, which holds a name now (four drifts caught,
  a no-op survived). Not in this change: an `env=` on the docker starts and on `open`.
- **The security documents said the sandbox caps every error in the child, and the decision log
  still held two CI decisions that `3e3a09c` had reversed (2026-11-19; documentation and one code
  comment, no behaviour changes).**
  - **The cap.** `docs/security-architecture.md` § 6.3, `SECURITY.md`, the OWASP applicability
    record and a comment in `claude_tools.py` said the child sends every sandbox error as one line
    of at most 300 characters. That holds for a runtime error. A strategy that does not compile is
    answered with RestrictedPython's messages, which the child does not cap: 3,890 characters of
    source came back as one line of 30,182 (measured for the 2.2.0 sandbox plan). The tool layer's
    cap of 1,000 is their only one, so the model sees at most that much; a direct caller of
    `run_backtest` receives them whole. None of the strategy has run when they are sent, so they
    carry nothing it computed, which is what the cap is for. The four places now say what is capped
    where; the applicability record gets a dated addendum, and its row is left as written.
  - **The CI.** On 2026-09-19 `3e3a09c` pinned every GitHub Action by SHA and added Dependabot
    version updates for Actions and pip, and the § 8 decision log kept the two rows it reversed:
    "GitHub Actions stay tag-pinned" (2026-09-14) and "no `dependabot.yml` version-update PRs"
    (2026-09-13). Both are now marked superseded, and a 2026-09-19 row, written from the commit,
    records what was done. The § 7 diagram's test job said "3.11 and 3.12"; it has run 3.13 too
    since the same commit.
  - **What changed:** four files, 35 lines in and 11 out, besides this entry. The § 7 diagram was
    rendered through Mermaid's own renderer, and a copy with one bracket deleted was refused. No
    test read the old phrases.
- **No test of the suite is collected, and the pre-push hook runs no gate, while the environment
  would change what they check (register F59, checklist B2g, 2026-11-18; the test suite and the
  pre-push hook only, nothing in the installed package changes).**
  - **The risk:** pytest prepends `PYTEST_ADDOPTS` to every command line, loads the plugins
    `PYTEST_PLUGINS` names and honours `PYTEST_DISABLE_PLUGIN_AUTOLOAD`, and the command shows none
    of it. Measured before the change, in scratch clones:
    - a `-k` left in a shell made `.githooks/pre-push` print "all four gates green" after 9 tests
      of 2,950;
    - `--force-enable-socket` let a unit test create a socket;
    - `--noconftest` switched off every guard of `tests/conftest.py` at once: the human-gate doors,
      the socket block, the operator-data and desktop hooks, the null keychain, the secret scrub.
  - **Not set anywhere:** checked 2026-11-18, nothing on the development machine or in CI sets any
    of the three.
  - **What changed:** three layers refuse them, each with a message that names the variable, never
    its value.
    - `tests/__init__.py` refuses to be imported while any is set. pytest imports it for every
      module of the suite, conftest or not. It leaves `sys.modules` before refusing, because pytest's
      importlib mode keeps a package whose `__init__` raised: without that, 2,814 tests collected
      under `--import-mode=importlib --continue-on-collection-errors`.
    - The root conftest's `pytest_configure` refuses a second session in one process.
    - `.githooks/pre-push` refuses them in shell, before any gate, a value made only of newlines
      included. It is the layer that holds for a value that makes pytest collect nothing of the
      suite, `--help` or `--ignore=tests`, which meets no package to refuse it.
  - **Held by** `tests/security/test_run_changing_environment.py`: 16 tests, 14 red before the
    change, each safe on a broken guard. It also asks pytest's own `resolve_package_path` that
    every test module resolves to the `tests` package, and that no `test*.txt` doctest file exists.
    Fourteen mutants of the change were caught, and a no-op survived.
  - **Left on purpose:** a `--noconftest`, `-p no:…` or `-o addopts=` typed on the command line
    still runs without the guards, like `git push --no-verify`; so does a run the environment
    steers away from the suite, outside the hook; `PYTEST_TIMEOUT` and `PYTEST_DEBUG_TEMPROOT` are
    not refused, since neither changes which tests run (`docs/security-architecture.md` § 9).
- **`docs/security-architecture.md` said no class is ever reachable from strategy code, which was
  false as written (register F60, 2026-11-18; documentation only, nothing in the installed package
  changes).**
  - **What it said:** § 6.3, since 2026-09-13: `pd.DataFrame` and `pd.Series` are constructor
    functions, "so no class — and no unbound method — is ever reachable". The sandbox diagram's box
    and the § 8 decision row said the same, shorter.
  - **What is true:** strategy code can name the exception classes, which are among its builtins,
    and `ValueError.mro()` returns `[ValueError, Exception, BaseException, object]` (measured at
    `5cfa1e3`). What the design meant holds by construction: the two pandas classes are handed out
    as functions, so no unbound method of either reaches strategy code. `SECURITY.md` already said
    that ("exposed as constructor functions, not classes").
  - **What changed:** the four places now say it in those words, seven lines in and seven out. The
    diagram was rendered through Mermaid's own renderer, and a copy with one bracket deleted was
    refused. No code changed; no test read the old phrase.
- **No unit test can reach a person — a Touch ID prompt, a Gate 2 dialog or the login window — and
  pytest 9.2.0 no longer trips the guard that holds it (register F32, 2026-10-01; door 5, register F44,
  2026-10-13; repaired as checklist B2d, 2026-11-16 and 17; the test suite only, nothing in the
  installed package changes; neither the guard nor its false alarm was in a released version).**
  - **Why the guard exists:** on 2026-10-01 a mutant skipped Gate 1 in `cancel_order`. A test had
    replaced Touch ID alone, so the mutant walked on to the real Gate 2 dialog, which opened on the
    operator's screen during a live session, for a fake order. Nothing reached IBKR: the DELETE was a
    mock and sockets were blocked. Five older tests had the same shape.
  - **What it does:** `tests/conftest.py` shuts the five doors a gate has to a person. Apple's
    `LocalAuthentication` and `AppKit` are replaced in `sys.modules` by stand-ins that answer a read and
    refuse a call; `tkinter.Tk` is replaced where tkinter exists; an audit hook refuses a child process
    that would run `_order_dialog.py` or `osascript`, or open the Chrome login window. The refusal is a
    `BaseException`, recorded, and the run fails at its end if one was swallowed. Nothing is exempt: a
    test of a gate places its own double. `tests/security/test_no_human_reached.py` holds it, every test
    safe on a broken guard.
  - **What B2d repaired:** under pytest 9.2.0 every run exited 1 with the guard's own alarm, whatever
    tests ran. pytest's fixture scan reads `_mock_name` off the objects it scans, and the stand-ins
    counted that read as reaching a person; no test reached one.
    - `ea86c10` ended the false alarm: the stand-ins are held in a dict, out of the namespaces pytest
      scans. The guard's own test file gained the `security` mark it lacked, so `-m security` had never
      run it.
    - `00f9ea4` closed what the operator chose to close from the review of `ea86c10`, and `13d88c0`
      what was chosen from the review of `00f9ea4`. Among them: a stand-in answers a read and refuses a
      call; what `-m security` selects is measured by collecting `tests/security/`; and the doors are
      shut while pytest imports the root conftest, before any other conftest of the suite. Until then a
      folder named on the command line ran its conftest before the doors were shut, and
      `tests/scripts/conftest.py` imports the package, so a GUI framework imported there, or at the top
      of a module of the package, would have been the real one; none was. That gap was latent and
      unrelated to pytest 9.2.0.
  - **Held by** the tests of `tests/security/test_no_human_reached.py`; B2d's three commits had mutation
    batteries of 14, 29 and 36 mutants, every one caught; CI run `44182225166`.
  - **What it cannot see** is stated in `tests/conftest.py`, including: a framework it does not stand
    in for (`Foundation`, `Security`, `objc`), a dialog shown by a child of a child under another name,
    a browser opened through `webbrowser` on Linux (`xdg-open`), and anything that disables it on
    purpose. It catches accidents.
- **A test now names IBKR's cancel-all order id, `-1` (register F51, 2026-11-12).**
  - **The risk:** IBKR's Cancel Order page says "Submitting '-1' will cancel all open orders". IBKR also
    returns `order_id` `"-1"` itself, for a bracket child it failed to place, so a caller can read the
    value straight out of a response.
  - **What stopped it:** `cancel_order` already refused it before Gate 1, but only as a side effect of
    the path-traversal rule (`^[0-9]+$`). Loosening that rule to admit a sign, in the code and in
    SECURITY.md's quote together, passed the whole suite (2,723 passed).
  - **What changed:** `test_cancel_order_refuses_ibkrs_cancel_all_id_before_any_gate` (`"-1"` and `-1`)
    asserts a `ConfigError` with no gate reached and no `DELETE` sent. It is red against that mutant
    ("Gate 1 reached"). `_validate_order_id`'s docstring names the reason. No behaviour changed.
  - **Live, the same day:** the guard refused `"-1"` and `-1` on a live session with no gate reached.
    IBKR's claim was then measured on the operator's word with one `DELETE …/order/-1` (sent around the
    guard, behind both gates, two stock test orders working). It answered `{"msg": "Request was
    submitted", "order_id": null, "conid": -1, "account": null}` and cancelled **both**: one placed through
    this package, one on IBKR Mobile (`docs/ibkr-api-behaviors-reference.md`).
- **The MCP security checklist's own text is in the repository, in full; the spreadsheet stays out
  (2026-11-11; documentation only).** `docs/audits/mcp-security-checklist-2026-11-09.md` gains an
  appendix generated from the operator's sheet, cell for cell — the four framing questions and
  the 29 items with their best practice, expected risk, deployment pattern, provenance and
  score — where the document had carried condensed questions and summarised columns. The item
  IDs are restored from each row's section and position (the file stores them as dates) and
  checked against those dates; the scores agree with the document's for all 29 items; where
  one item's wording names an organisation the appendix reads "the project's", the checklist
  being generic. `security/*.xlsx` and an office
  suite's lock file beside it are ignored. `docs/security-architecture.md` § 11 points at it.
- **The login window's Chrome profile is documented as a store at rest, with what its Chrome
  sends to Google (2026-11-11; documentation only, no code).** `SECURITY.md` gains § The login
  window's profile: what `~/.ibkr_core/login-chrome` holds after a login (the gateway's seven
  `localhost` cookies, encrypted by Chrome, `0600` in a `0700` profile whose modes are Chrome's
  and not enforced here; no saved password, autofill entry or card; a three-URL history), the
  singleton lock Chrome leaves when the owner closes the window (no credential in it; Chromium
  removes an orphaned lock at the next launch — cleaning it up was judged overkill and is not
  built), and Google's own account of the traffic that Chrome makes by itself (the `NID` cookie,
  the search-engine preconnect, Safe Browsing, the updater, usage statistics and crash reports),
  with the switches that exist and the decision not to pass any. Not determined, and said so:
  which request sets `NID`, and whether crash reports are enabled in that profile. The OWASP
  decision gains a dated addendum re-answering §1's lifecycle row (NO-D → PARTIAL: "nothing is
  cached per session" stopped being true when the login window got a profile of its own); the
  MCP checklist a follow-up with a line under 3.2, 4.3 and 7.1; `docs/security-architecture.md`
  a decision-log row and a known limit. Sources retrieved with Firecrawl beside a fabricated
  control, recorded with their SHA-256 in the evidence manifest.
- **The gateway's CORS origin is its own, not IBKR's wildcard (MCP security checklist 5.4,
  2026-11-09).** `gateway/conf.yaml` `cors.origin.allowed` `"*"` → `"https://localhost:5055"`;
  `allowCredentials` stays `false`. Nothing legitimate is cross-origin — the login page is the
  gateway's own origin and every client here is a process without an `Origin` header. Held in
  source by `test_documented_controls.py` (no wildcard, an https loopback origin, `SECURITY.md`
  quoting the same value). The image must be rebuilt: `docker rmi -f ibkr-core-gateway`, then
  `startup()`. **The wildcard was not mitigated**, as `SECURITY.md` had said: measured 2026-11-09
  before the rebuild, a foreign origin's preflight was approved for `POST`/`DELETE`/`PUT` with
  `Content-Type`, and a request with no cookie and that origin was served on the authenticated
  session — the session is the gateway process's, so `allowCredentials: false` protected nothing.
  After the rebuild (measured 13:07 EST, fresh login authenticated): the foreign origin's
  preflight and its plain `GET` are refused by the gateway itself, `403 CORS Rejected - Invalid
  origin`; the gateway's own origin is approved; a request with no `Origin`, as every client
  here sends, is served.
- **Door 7: no unit test can reach the operator's keychain (2026-11-09).** `pytest_configure`
  sets `keyring`'s null backend for the whole run, before any test imports `secret_store`; a test
  of the store sets an in-memory stand-in for its own duration; `test_no_live_io.py` holds that
  the backend under pytest is null and that `keyring` has one importer. Mutation: the door
  removed → red.
- **CI publishes an SBOM and scans the gateway image; the release attestations are verified
  (MCP security checklist 1.2, 1.3, 2.2 — 2026-11-09).** `ci.yml` gains `sbom` — a CycloneDX 1.6
  JSON of what a user installs (`.[server,scraper]` resolved on the runner, the package itself
  included), an artifact per push and per week — and `gateway-image-scan` — the gateway image
  built from `ibkr_core_mcp/gateway/` as `GatewayManager` builds it, scanned by `trivy` for
  CRITICAL and HIGH findings in its OS packages and Java libraries, unfixed ignored;
  **informational until its first run has been seen**, then blocking on CRITICAL (changed
  2026-11-29: the entry "The gateway image scan's findings are decided one by one", above). PEP 740:
  `pypi-attestations verify pypi --repository https://github.com/stephus182/ibkr_core_mcp` answered
  `OK` for the 2.1.0 wheel and sdist, and `docs/consumers.md` gives a consumer the recipe to
  verify the release it pins. Dependencies stay floors, not hashes (the 2026-09-13 decision; the
  attestation covers the integrity gap a lock would).
- **`IBKRWebSocket.connect` pins TLS 1.2 as the minimum on its own context (MCP security
  checklist 5.1, 2026-11-09).** The one `SSLContext` the package builds now says
  `minimum_version = TLSVersion.TLSv1_2` itself, held in source by `test_tls_policy.py`; the
  interpreter's default was already TLS 1.2 when measured (Python 3.11.18, OpenSSL 3.5.9), so
  the change makes the floor the package's statement rather than the host's OpenSSL
  configuration. Every other connection is `requests` over urllib3 ≥ 2.2.2, whose documented
  default minimum is TLS 1.2 (`SECURITY.md` § TLS Policy).
- **Invariant 13 — the model layer never reaches the gateway package (register F45, condition
  A).** `tests/security/test_gateway_boundary.py` holds that `claude_tools.py` and
  `mcp_server.py` import nothing from `ibkr_core_mcp.gateway` (either statement form, any
  depth) and name no session write — `logout`, `reauthenticate`, `release_session`,
  `attempt_soft_recovery`, `GatewaySession`, `SuspendLock`, `GatewayManager`, `get_session`,
  `read_login_events`, `KeepAwake`, `restart_refusal`; that the three session endpoints
  (`ssodh/init`, `/logout`, `reauthenticate`) are *called* only in the owner set
  (`IBKRClient.logout` and `reauthenticate` until step 2); and that a `GatewayManager` is
  *driven* (`start`, `restart`, `stop`, `startup`) and the login page opened only inside the
  gateway package — a host constructs a manager and hands it to the owner. The two owner-set
  checks are the consumer's AST tests, ported. Why: the review's probe M1 — a READ_ONLY handler
  importing `GatewayManager` under `if False:` and calling `.restart()` — passed the whole
  security suite on 2026-11-08, and M2 showed a handler that declared `ACCOUNT_STATE` could call
  `logout`; the tree was clean, nothing held it so. Proven by applying M1 to `_get_positions`:
  three checks red, nothing else.
- **Every function that disables certificate verification pins its URL to loopback first, through
  one helper, and the set of such functions is held by test (register F45, condition C).**
  `config.LOOPBACK_HOSTS`, `config.is_loopback_url(url)` and `config.require_loopback_url(url)`
  (returns the URL; raises `ConfigError` naming the host, never the URL) replace the two inline
  tuples of `IBKRClient.__init__` and `IBKRWebSocket.connect`, and the manager's two polls —
  `is_gateway_reachable`, `is_authenticated` — pin before their `verify=False` for the first
  time. `SECURITY.md` had said "exactly three code paths … every one pinned to loopback" since
  2026-07 and nothing held either half (F45 security review, probe M6).
  `tests/security/test_tls_policy.py` now holds both: an AST scan over the package finds every
  function with a `verify=False` keyword, a `.verify = False`, a `check_hostname = False` or a
  `verify_mode = ssl.CERT_NONE`, requires the set to equal a declared allowlist, and requires the
  first call to a pin helper to sit on a line before the first disabling line in each. The
  client's and the socket's errors and messages are unchanged (`ConfigError`, `StreamingError`).
- **No unit test can start `docker`, `open` or `caffeinate` (register F45, door 6 — the first
  commit of the gateway session owner's move into the core).** An audit hook in
  `tests/conftest.py`, armed from `pytest_configure`, refuses a child process by the name of what
  would run — each word's last path component — with a `BaseException` that `except Exception`
  cannot swallow and a record that turns the run red at its end; integration tests alone are
  exempt, from setup to teardown, because the live gateway test reads the gateway's own log
  through `docker exec` by design. Why now: the gateway package is about to hold the session
  owner, whose recovery path restarts the container holding the live IBKR session, and every
  manager test patched the spawn by name — a test that patched one call and not another, or a
  mutant that moved the call, could have restarted the operator's live gateway from a unit run
  (register F32's class, on the machine instead of the screen). Inventoried first, with a
  recording hook over one full run: 16 starts, all `git`, `python3.11` or `ruff` — and one
  `security find-generic-password … "Chrome Safe Storage"`: a unit test building
  `IBKRClient(cfg)` with the default `BrowserCookieAuth`, so browser_cookie3 asked the operator's
  keychain for Chrome's cookie-encryption password on every run. **That test now passes
  `auth=NoAuth()`** as every other client in the suite does (OWASP least privilege; invariant 7),
  and the start is gone (measured after: 16 starts, none `security`).
  `tests/security/test_no_desktop_reached.py`: eight tests, every one safe on a broken guard.
- **A secret read from `.env` never enters the process environment (register F48; claudia_ui
  gaps #100/#103; CWE-526).** `Config.from_env()` and `crawl4ai_profiles_dir_from_env()` ran
  `load_dotenv(override=False)`, which copied the whole file — `IBKR_FLEX_TOKEN` and
  `FIRECRAWL_API_KEY` included — into this process's environment, and so into every child it
  starts: the Gate 2 dialog, `osascript`, the docker CLI, none of which needs a token. One
  loader, `load_env_file`, now reads the file with `dotenv_values`: a setting is exported where
  the environment does not already hold it (unchanged), a secret comes back as a
  `pydantic.SecretStr` in `EnvFile.secrets` and is written nowhere. **`Config.flex_token` and
  `Config.firecrawl_api_key` are `SecretStr`** (a plain string given to the constructor is
  coerced at runtime; typed code passes a `SecretStr`; a consumer that reads the value calls
  `.get_secret_value()`; truthiness is unchanged). On POSIX a `.env` accessible to group or
  others (any bit of `0o077`) has its secrets **refused**, with `chmod 600 <path>` in the
  message and the settings still loaded, as OpenSSH ignores a key file that is accessible by
  others; that warning is the fifth `collapse_home` surface. A secret the user set in the real
  environment is still read — the MCP server's and README's contract — and never written
  back. Exported: `load_env_file`, `EnvFile`, `SECRET_NAMES`. `scripts/fetch_flex_archive.py`,
  `scripts/audit/count_tool_tokens.py` and `scripts/audit/sortino_calmar_worked_example.py`
  read the file the same way; no `load_dotenv` remains in the package or `scripts/`
  (`test_the_package_and_scripts_read_env_through_the_one_loader`). Encryption at rest is a
  stated limit, not built. Design: claudia_ui `docs/plans/2026-10-16-secrets-out-of-environment-design.md`.

## [2.1.0] — 2026-09-22

### Fixed
- **The release was verified against a live gateway before it shipped — 88 pass · 14 skip ·
  0 fail across all 102 integration tests — and two of the defects below are ones no unit test
  could have seen.** `get_bracket_preview` is live-proven for the first time: no live *test*
  had ever referenced the new preview, and although it had been driven by hand during the
  2026-09-20 bracket probes, its only coverage in the suite was unit tests against responses
  written to match it, which this repo already treats as no evidence. Run as a `whatif` against
  AAPL (simulates, places nothing), it returned the same nine-key object as the single-order
  whatif, with a key set **identical** to the captured `order_preview` fixture — so the reader
  control is pinned to a current shape. Full record: `docs/audits/live-test-log.md`
  § Run 2026-09-21.

  - **The live response settles this release's `preview_order` warning fix with measurement.**
    It carries both fields and they are **not** equivalent: `warns[0]` is byte-identical to
    `warn`, and `warns[1]` is a "Mandatory Cap Price" warning **absent from `warn`**. So
    reading `warns` and de-duplicating are proven live. But the live payload has
    `warns ⊇ {warn}`, so it **cannot** prove that reading `warn` is necessary — a
    `warns`-only reader would look correct against it. That half was executed separately
    against IBKR's *documented* response object, where `warns` does not appear and a
    `warns`-only reader surfaces **zero** warnings. Each half now carries its own evidence,
    because a control that passes for the wrong reason is exactly what this release was
    reviewed for.

  - **`docs/consumers.md` documented a method that does not exist.** Its "New public API"
    table listed two rows as `IBKRClient.place_bracket_and_confirm(...)` and
    `IBKRClient.get_bracket_preview(...)`, and the third as
    `client.pair_bracket_response(tickets, entries)` — but that is a **module-level function**
    in `ibkr_core_mcp.client`, and `IBKRClient` has no such attribute, so a consumer following
    the table written for them gets `AttributeError`. `docs/api-reference.md` and
    `docs/order-management-examples.md` both spell it correctly; one document out of step with
    its siblings, in the document that drives the consumer migration. Nothing checked that a
    documented method call resolves, so
    `test_every_documented_client_method_actually_exists_on_IBKRClient` now does, across 28
    call sites in the living docs, skipping fenced blocks that rebind `client` to something
    else (`FirecrawlClient` is a legitimate rebinding). Watched failing on the real defect
    before the fix, and on a renamed method.

  - **Two live skip messages named a cause the status never established.**
    `IBKRRateLimitError` is raised for 429 **and** 503, and its own docstring says a 503 "is
    the gateway being unavailable and means neither" — yet `test_watchlist_roundtrip` and
    `test_alert_crud_roundtrip` both reported "rate limited" without reading `.status_code`.
    Measured: the watchlist path is 503 every time, never 429; the alert path is 503 inside a
    full run but **403 in isolation**, which is the real, already-documented cause its own
    message had been hiding. Both now report the status they saw. No product code changed.

  - **`pair_bracket_response` has no automated live test and cannot be given one.** Covering it
    means placing a real bracket, and the two human gates exist so that no unattended run can.
    The behaviour it encodes *was* measured — two operator-driven sends on 2026-09-21, both of
    which returned `[child, parent]` for a `[parent, child]` submission — but a measurement
    taken by hand once is not a control that fails again tomorrow. Its two sibling gaps in the
    live-test log each carry a guard that fails the day the gap closes; this one did not.
    `test_the_bracket_submission_pairing_stays_marked_unvalidated` holds three properties, each
    mutation-verified failing with the unmutated control green.

- **Three defects outside the bracket seam — in `claude_tools.py`, in the reader control that
  should have caught the first of them, and in the two futures date functions.** One of the
  three was reproduced against IBKR's own published payload, not against a fixture.

  - **`preview_order` never read `warn`, the field IBKR documents.** The whatif response
    object publishes `warn` (String, singular) and `error`; **`warns` appears zero times**
    across the v1 endpoint page and the api-reference page, both re-fetched 2026-09-21 with
    a fabricated control URL in the same batch. The reader took `warns` and ignored `warn`.
    Fed IBKR's documented response object verbatim, its only warning — *"you are trying to
    submit an order without having market data for this instrument … may result in erroneous
    or unexpected trades"* — was dropped and the model saw a clean preview. That is the same
    defect the `error`/`warns` fix in this release was written for, one field over, on the
    field IBKR actually publishes. Both are read now and de-duplicated on the normalised
    text, so the live shape (where `warn` repeats `warns[0]`) still shows one warning and a
    `warn` carrying something of its own is never lost.

  - **The reader control was one-directional, which is why an unread field survived it.**
    `tests/test_readers_against_live_shapes.py` records key lookups that **missed**, so it
    catches a reader indexing a key IBKR does not send and is structurally blind to a key
    IBKR *does* send that nothing reads — a key nobody reads produces no lookup and so no
    record. Every control was green while `warn` went unread. `KeyWatcher` now records hits
    as well, and a second control requires every key in a captured shape to be read or
    declared in `_IGNORED_BY_DESIGN` with a reason (`accruedInterest` and `amount.total`,
    each with one). Watched failing against the real pre-fix reader, not a synthetic one.

  - **The two futures date functions disagreed about what "has a date" means.**
    `_last_trade_key` reads `ltd` then `expirationDate` and decided tradeability;
    `_expiration_key` read `expirationDate` alone and decided ordering and flagging. So a
    tradeable row reporting only `ltd` was never flagged front month; where the two fields
    rank differently the front month was chosen by the field the docstring says does **not**
    decide; and `min(tradeable, key=_expiration_key)` keyed an undated row to 0, so a row
    with no date at all beat every dated one and a bare root resolved to the contract we know
    least about. Not observed live — IBKR sends both fields for ES — so this is a latent
    inconsistency, fixed because one rule cannot have two definitions. `_expiration_key` is
    deleted; `_last_trade_key` decides everywhere, and only dated rows compete for "earliest".

  - **Nothing held the README's version pin against `[project].version`.** The PEP 440
    guard's own failure message names "the tag check, the CHANGELOG heading, the README pin
    and docs/consumers.md" as comparing literally, and only the first two were enforced.
    Measured during this release: bumping `[project].version` to 2.1.0 left `README.md`
    saying `pip install "ibkr-core-mcp==2.0.1"` with all four gates green — and the README is
    the PyPI **long description**, so the 2.1.0 project page would have opened telling
    readers to pin the previous version. A guard now holds the `==` example against
    `pyproject.toml`, watched failing against exactly that mutation. `docs/consumers.md`'s
    `>=2.0.1,<3` is deliberately not checked: it is a compatibility floor, and moving it each
    release would tell consumers to raise a bound that has not changed.

  `docs/consumers.md` gained its 2.1.0 entry — the publishing checklist's step 8, which had
  no entry at all for this release: the new public names, `BracketPairing`'s `Mapping` field
  types, the three classes of bracket that are now refused, and `reply_order` no longer
  discarding a non-list body.

  Also done in this pass, and not previously: `scripts/verify_wheel.py` was **rehearsed
  locally** against a real built artifact for the first time — `python -m build` from outside
  the repo, then the verifier — and passed end to end, including the `[server]` extra install
  and the isolated `python -I` probe. The security regression suite (294 tests) was run on its
  own. `IBKRRateLimitError`'s new `status_code` was checked against `IBKRAPIError`'s contract
  (both default 0; they are siblings, not parent and child, so there is no override hazard).

- **Seven bracket rules held on one of the two paths that can reach them, and a rule enforced
  on one of two reachable paths is enforced on neither.** `_bracket_tickets` and
  `confirm_bracket_dialog` are both public, and each is reachable without the other. None of
  the seven was a logic error and every gate was green throughout: each was found by asking
  what a rule's twin does, never by a failing test.

  1. **`is_future` could not recognise IBKR's own `secType`.** The check compared the whole
     string to `FUT`/`FOP`, and IBKR spells this field conid-first — `"265598@STK"` in its
     Python example, `"265598:STK"` in its JSON one, the only two worked examples the
     endpoint publishes. So the signal matched **no documented body at all**: measured, an
     ES order carrying `secType: "649180671:FUT"` printed `Total (est.): 7,300.00` for a
     contract standing for 365,000 — the same 50x-wrong notional the signal had been added
     days earlier to prevent, reached through the door the fix's own citation names. Parsed
     through `_asset_class` now; the bare form is still accepted. The single test behind the
     signal fed `"FUT"` and called it "the documented `secType` field" — a value invented to
     match the reader, the pattern this changelog warns about three times elsewhere. Three
     equity spellings hold the widened parse from swallowing stocks, whose price really is
     money. Source:
     https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order.md

  2. **The opposite-side rule was enforced only at Gate 2.** `_bracket_tickets` checked the
     link, the contract and H1; the parent-has-a-side and child-is-opposite rules lived only
     in `confirm_bracket_dialog`. Measured: `get_bracket_preview` accepted a BUY parent with
     a BUY child and POSTed both tickets, and on the place path **Touch ID was taken and only
     then was the pair refused** — verbatim what moving the contract rule into the ticket
     builder had been done to stop, left behind for the third and fourth members of the same
     class. A same-side child is the most direct form of the harm H1 exists to prevent:
     released, it opens exposure instead of closing it. `side` is *required*, not
     checked-when-stated, and that follows from the convention rather than departing from it
     — `conid` and `quantity` are legitimately derived from the parent, whereas IBKR
     documents `side` as required with exactly two allowed values, and a child's side is the
     parent's inverse, which nothing derives. The comparison is case-insensitive because
     IBKR's two pages disagree: the field table says `BUY`/`SELL`, the bracket example writes
     `"Buy"`/`"Sell"`.

     The refusal table in `test_preview_is_not_execution.py` is now pinned to each row's own
     **message**. Every fixture in it omitted `side`, so when the rule arrived all eight rows
     kept passing while raising for the *new* reason — eight tests measuring one thing, and a
     table that had silently stopped testing what it said.

  3. **README named four of the five public gated order writes — and so did five more
     documents.** `place_bracket_and_confirm` had been in the code's own `GATED_OWNERS` set
     and in `SECURITY.md` since it shipped, and was absent from **both** of README's
     enumerations: the macOS requirement and the security section, each of which lists the
     methods Touch ID gates. That is wrong in the more dangerous direction, and README is the
     PyPI long description, so many readers see no other file. The guard written for that
     omission read exactly two files, so the same defect was still live in
     `CLAUDE.md` (whose "Gated endpoints" table listed six rows and whose opening sentence
     named four writes), `docs/security-architecture.md` (the trust-boundary table, the
     diagram and § 6.1), `docs/api-reference.md`, `docs/order-management-examples.md` and
     `docs/windows-setup.md`. A reader of any of them concludes the bracket path is ungated.
     `test_every_document_that_enumerates_the_gated_writes_enumerates_them_ALL` now derives
     the list from `GATED_OWNERS` and checks **every tracked markdown file** that names most
     of them, with two reasoned exclusions: `CHANGELOG.md`, whose dated entries are correct
     history, and `docs/audits/`, evidence committed as run. The fifth document was found by
     the guard, not by the review. Its first threshold was calibrated against the wrong set —
     the seven names a reader thinks of, rather than the five `GATED_OWNERS` holds — and
     inspected nothing at all; its own vacuity check caught that, which is why that test
     exists. Both guards were verified discriminating — the name deleted from a document in a
     scratch copy, the check watched failing — and both state their limit in the test: they
     assert that the name appears, not that the sentence around it is true.

     `docs/api-reference.md` also gained the bracket seam and lost a paragraph still
     asserting that `modify_order` "returns a single dict (not a list)", the belief the
     modify-loop fix removed from the code and not from the docs. The new usage example in
     `docs/order-management-examples.md` is executed verbatim by a probe against the real
     dialog logic, not just written.

  4. **Three of `confirm_bracket_dialog`'s documented refusals had an escape clause its twin
     does not.** `and parent.get("quantity") is not None` meant a parent stating no quantity
     turned H1 **off** rather than making the pair unverifiable — a child of 5, or of
     `"abc"`, was accepted — which is exactly what `_bracket_tickets` forbids in words: "a
     quantity that cannot be compared is refused rather than assumed compliant, so the rule
     cannot be walked through by a malformed value". And `if parent_coid and link !=
     parent_coid` meant a parent carrying no `cOID` silently disabled the dialog's own
     "a child linked to some other order" refusal, which its docstring lists. A child
     carrying its own `cOID`, which IBKR forbids and the ticket builder refuses, was accepted
     too. All are unreachable through `place_bracket_and_confirm` — and that is the point,
     since the only reason to repeat these rules in the dialog is that it is public API
     callable without the ticket builder, which is the one path on which they did not hold.

  5. **A futures bracket printed its two legs in different units.** `secType` and
     `manualIndicator` reach `is_future` but were not in `_CONTRACT_DISPLAY_KEYS`, so a
     parent recognised as a future only through them passed no class to its child: measured,
     one ES bracket rendered `Parent — Price 7,300.00` beside
     `Profit taker — Price 7,400.00 USD` — index points labelled as dollars on the leg the
     human has never seen before, and 7,400 points is 370,000 USD. That is the divergence the
     inheritance list exists to prevent, and whose comment says a `USD` suffix on the child's
     price "was wrong, and the measurement above is what replaced it" — a measurement taken
     with `_multiplier` set, before these two doors existed. Inherited through a separate
     `_CONTRACT_CLASS_KEYS`, because unlike the other four these are real IBKR body fields
     rather than display keys: they are merged into a local copy used only to build rows, and
     a test verified discriminating by `child.update(inherited)` holds that Gate 2 never
     edits the tickets it is shown. Not reachable from claudia_ui, which always sets a
     multiplier key — the same caveat as the two Gate 2 display defects elsewhere in this
     release.

  6. **Two new readers narrowed IBKR data with `isinstance(..., dict)`.** A typed
     `IBKRResponse` is a `collections.abc.Mapping` and is **not** a `dict`; CLAUDE.md records
     that pattern turning 21 futures rows into 0 and instructs callers to widen. The bracket
     seam added four such filters while its own new preview reader used `Mapping` — two
     conventions in one release. Both failures are silent: `pair_bracket_response` is public
     API and would discard every row a caller supplied, then report the whole bracket
     missing; `_cancel_dialog_details` returns None the day `get_order_status` is typed, as
     29 of the client's methods already are, degrading every Gate 2 cancel dialog to "Order
     detail: NOT AVAILABLE" with the unit suite green, because its mocks are dicts. Both now take
     `Mapping`, and `BracketPairing` declares `Mapping` fields in the release that first
     publishes the type, since widening later is what breaks a consumer. The two filters
     reading `_post` output directly keep `dict` and say why: that data is JSON decoded a
     moment earlier and can never be a model.

  7. **`reply_order` was the one caller of `/iserver/reply/{id}` not normalising through
     `_as_reply_list`** — the helper named for that endpoint in its own docstring. It did
     `data if isinstance(data, list) else []`, discarding whatever IBKR said in a non-list
     body, which is the discard `place_order` was fixed for on 2026-09-16. Stated plainly:
     IBKR publishes only the array shape here, so unlike the place-order case there is no
     documented object to point at. This closes a difference between three call sites of one
     endpoint; its worst case is that it never fires.

  **Fixing those seven produced four more, three of them in the opposite-side-rule fix
  itself.** A parity harness drives `_bracket_tickets` and `confirm_bracket_dialog` with
  malformed brackets, to falsify rather than restate the claim that the two now hold the same
  rules.

  - The dialog normalised the parent link with `str(...).strip()` where the builder compares
    raw, so `parentId=" C-1 "` against `cOID="C-1"`, and a str `"1"` against an int `1`, were
    refused before Gate 1 and **approved at Gate 2**. That is the standalone path, which is
    the only reason the dialog repeats these rules; and IBKR matches `parentId` to `cOID`
    literally, so a difference that survives to the wire is a child that will not attach.
    Gate 2 must not be more permissive than the check before Gate 1.
  - The builder accepted a whitespace-only `cOID` on a bare truthiness test, which the dialog
    refuses — so the builder passed a pair the dialog would reject, and `get_bracket_preview`,
    having no dialog, priced it.
  - **`NaN` walked through H1 on both paths at once.** `float("nan")` parses, so it arrived as
    a number, and `nan > 1.0` is `False`: the one quantity that literally cannot be compared
    defeated the rule whose comment — added in the same diff — says an uncomparable quantity
    is refused rather than assumed compliant. Both docstrings claimed it; neither did it.
    Non-finite quantities are now refused on both paths.

  The parity table is a test now, and each row asserts the **right** verdict rather than only
  that the two agree: a parity check on its own agrees perfectly about a rule both sides get
  wrong, which is exactly what NaN was. That is the general lesson of this pass — a control
  comparing two implementations cannot see a shared blind spot, so it needs an absolute
  assertion beside it.

  Also recorded rather than left to be rediscovered: `GET /iserver/account/order/status/{id}`
  returns `limit_price` and `stop_price`, **neither of which IBKR documents** — measured live
  2026-09-04 on three resting orders, evidence that until now lived only in claudia_ui.
  `_cancel_dialog_details` depends on both, and a contributor checking the docs would have
  found nothing and removed the read. Now in `docs/ibkr-api-behaviors-reference.md`, in the
  method's docstring, and as an allow-list in the reader control whose entries are each
  required to carry a measurement.

  `_cancel_dialog_details` also joins `tests/test_readers_against_live_shapes.py`, whose
  `READERS` list held one row while this release added a reader indexing fourteen keys. Its
  endpoint **cannot** be live-captured — the capture script is read-only and the response
  needs a resting order — so the shape is pinned from IBKR's published example, the same
  fallback already used for `modify_order`, and labelled as the weaker evidence it is. The
  control was watched failing twice: against a reader indexing `limitPrice`, and against the
  `isinstance(..., dict)` narrowing in `_cancel_dialog_details`, which it catches
  independently.

### Added
- **`pair_bracket_response` and `BracketPairing` are exported from the package.**
  `from ibkr_core_mcp import pair_bracket_response, BracketPairing` — previously they were
  public by decision and documented as such, but reachable only by importing the
  `ibkr_core_mcp.client` submodule. `client.py` has exactly three public module-level names
  and `__all__` carried one of them, while `CLAUDE.md` states that `__init__.py` is the
  package's public API and everything is imported from there. That sentence was false for the
  two names this release introduces — the same one-of-two-paths asymmetry the release was
  reviewed for, in the package's own front door.

  The rule is specific to `client.py` and the reason is structural rather than stylistic:
  `indicators`, `analytics` and `pinescript` are exported as **module namespaces**, so their
  public functions are reachable without being in `__all__`. `client` is not, so a public name
  there is unreachable from the package unless `__all__` carries it.
  `test_every_public_name_in_client_py_is_exported_from_the_package` derives the list from the
  module rather than restating it, so a future public name joins the check automatically; it
  was watched failing on exactly these two.

  `docs/consumers.md` and `docs/order-management-examples.md` were updated in the same change
  so there is **one** canonical spelling. The submodule path still works and is not deprecated
  — nothing breaks — but the docs now name a single way to import these, because two spellings
  for one name is the ambiguity that produced the defect above.

- **Why `Inactive` is not a terminal status, written down with its source.** The
  `_TERMINAL_STATUSES` comment explained `Filled`/`Cancelled` and was silent on `Inactive`,
  which is exactly the kind of omission a later reader "fixes". **IBKR publishes two
  definitions of the status that disagree** (both re-fetched 2026-09-22 with fabricated
  control URLs): the TWS API page lists four possible reasons — invalid/errored, held while
  shares are located, placed manually while the exchange is closed, or blocked untransmitted
  by a precautionary setting — while the Web API page gives a different single definition
  matching only the last of those. No count is asserted, because none can be: the status
  carries no reason code, so no test can say which reason produced a given `Inactive`, and no
  experiment shows an enumeration is complete. The conclusion does not depend on it — under
  every published reason at least one state can still become working, so filtering the status
  would hide a live order. A test pins it.

  Measured the same day: the dead branch really is dead — a bracket parent left `Inactive` when
  its child was refused answers HTTP 400 saying the order id does not exist, while still
  listing in the live book. It is shown because it exists and excluded from `_CONFIRMED["place"]`
  because existing is not working. Both are right, and neither is a reason to filter it.

  Source: https://interactivebrokers.github.io/tws-api/order_submission.html — scraped, after
  the reasoning had first been asserted from memory.

### Fixed
- **H1 was enforced in only one of the two reachable paths.** `_bracket_tickets` refused a child
  larger than its parent; `confirm_bracket_dialog` did not. That dialog already repeats the link
  and contract rules, and its own docstring says why — it is public API, callable without the
  ticket builder, and it is the last screen before an irreversible write. A rule enforced in one
  of two reachable paths is enforced in neither when the other is taken. Caught by asking why the
  dialog repeated two structural rules and not the third, in the same review that found
  README's own enumeration of the gated writes one name short.

### Added
- **`modify_order` states the H1 boundary.** `_bracket_tickets` refuses a bracket child larger
  than its parent at submission; nothing stops a later modify raising a child's quantity above
  the parent's. Enforcing it in `modify_order` would cost two reads before every modify, on a
  rate-limited endpoint, and a failed read would either block modifies or skip the check in
  silence — and a control with a silent skip is not a control. The caller that already holds the
  order status is the one that should enforce it. Documented rather than half-built, so nobody
  reads the placement-time rule as covering the whole lifecycle. The same docstring records that
  modifying a held child does **not** detach it (measured live 2026-09-21, price-only, `parentId`
  deliberately omitted) and that a TIF or quantity modify of a held child is still untested.

- **The cancel dialog names the order's STATE.** An `Inactive` order shows in the live book,
  presents as cancellable through both gates, and then answers HTTP 400 saying the order id does
  not exist — observed live 2026-09-21, after the human had already authorised it. IBKR's own
  description names the order but not whether it is working, held or inactive, which is the fact
  someone about to cancel most needs. Showing it does not prevent the refusal; it stops it being
  a surprise.
- **`pair_bracket_response()` / `BracketPairing` — which terminal entry belongs to which
  bracket ticket.** Closes three gaps found live on 2026-09-21, any one of which a read-back
  would otherwise have carried:
  - **The terminal response is not index-aligned with the submission.** Two separate live sends
    both returned `[child, parent]` for a `[parent, child]` array, so pairing `entries[i]` with
    `tickets[i]` reads the parent's status off the child. Matching is by identifier instead: the
    parent is the entry whose `local_order_id` echoes our `cOID`; a child is one whose
    `parent_order_id` is the parent's `order_id`.
  - **Nothing confirmed IBKR had ATTACHED the child.** The `cOID`↔`parentId` link was validated
    twice *before* the POST and never checked afterwards — so an accepted-but-unattached child
    would be a live independent opposite-side order that every existing check called success.
  - **Nothing asserted one entry per ticket**, so a dropped leg was invisible.

  It deliberately does **not** claim a per-child mapping: IBKR echoes no identifier of ours on a
  child (the parent carries `local_order_id`; a child carries only its own `order_id` and
  `parent_order_id`, and a `cOID` on a child is forbidden), so `children` is the *set* of child
  entries. With one child the distinction is invisible; with two it is a fact versus a guess.

  `place_bracket_and_confirm` runs it and **logs** each problem rather than raising — by that
  point the orders exist, and throwing would destroy the only account of what happened. The
  caller decides what to tell a human; this decides that nobody can fail to be told.

### Changed
- **A bracket child may never be larger than the parent (user hard rule, 2026-09-21), enforced
  in `_bracket_tickets`.** A child of 2 against a parent of 1 would, once released, close 1 and
  *open* 1 the other way — the same harm the link rule prevents, reached through quantity. It
  sits with the link and contract rules, so a violating bracket is refused **before Gate 1**
  rather than after the human has been fingerprinted, and `get_bracket_preview` inherits the
  check because it validates through the same helper. Refused, never clamped: silently shrinking
  a leg would break order-parameter immutability. A ceiling, not an equality — a *smaller* child
  is legitimate (scaling out) and an equal one is the standard shape: IBKR's own published
  bracket sizes **both** children at the full parent quantity (50/50/50, no `isSingleGroup`).
  Enforced **per child**, never as `sum(children) <= parent` — an aggregate rule would refuse
  that standard bracket, and IBKR was measured on 2026-09-22 to auto-OCA a bracket's children
  onto the parent's own order id, so the legs are mutually exclusive at the exchange
  (`docs/ibkr-api-behaviors-reference.md`). Only a
  **stated** violation is refused, as with `conid`: a child carrying no quantity is derived from
  the parent and is normal. A quantity that cannot be compared is refused rather than assumed
  compliant, so the rule cannot be walked through by a malformed value.

### Fixed
- **Gate 2 could degrade silently when a caller omitted display-only keys — in one case to
  less information, in the other to a WRONG number presented as fact.** Both were reproduced
  live on 2026-09-21 by scripts calling this package directly. Neither is reachable from
  claudia_ui, whose order path always supplies the keys; but `order_confirm` is public API and
  the guarantee cannot rest on every caller remembering.

  1. **A futures order without either multiplier key printed `price × quantity` as its
     notional.** `is_future` was derived *only* from `_multiplier` / `_multiplier_unknown`, so
     an ES order that set neither was not recognised as a future at all: it printed
     `Total (est.): 7,300.00` for one contract standing for 365,000, and appended a currency
     to a price quoted in index points. That is the same wrong number the 2026-09-04 fix was
     written for, reached through a door that fix did not cover. `is_future` now also accepts
     IBKR's own `secType` (`FUT`/`FOP`) and `manualIndicator` (CME Rule 536-B, futures-only),
     and a future whose multiplier is unknown by *any* of those routes now prints the honest
     "contract multiplier unknown" line. **Narrowed, not closed:** a futures body carrying none
     of the four signals is still unrecognised, and the code says so rather than implying
     otherwise. A stock without the keys still prints its total, since its multiplier is 1 —
     pinned by its own test, because a blanket refusal would blank every equity dialog.

  2. **A cancel with no `order_details` showed an order id and an account number, and nothing
     else.** An order id is not something a human can verify against the order they mean; with
     several orders resting, that screen cannot distinguish a disposable test order from the
     stop protecting a real position, and a cancel cannot be undone. `cancel_order` now fetches
     the detail itself when the caller supplies none, mirroring what claudia_ui already does,
     and a caller's own details are never overwritten. The read sits **after Gate 1 and before
     Gate 2**: no network call may precede the fingerprint on a gated write (security invariant
     SEC-02), and an earlier placement of this read broke that — caught by
     `tests/security/test_order_write_boundary.py` and reordered rather than exempted. Gate 1
     proves the human is present; Gate 2 is the screen that needs the facts. When the read
     fails the dialog **names the gap** ("Order detail: NOT AVAILABLE") instead of degrading in
     silence. The read is failure-tolerant on purpose: display is not permission, and
     `/iserver/account/order/status` is rate-limited (measured HTTP 503 the same day).

  A passing test asserted the id-only dialog as correct behaviour, which is why it read as
  intentional; it is replaced by one that keeps the shape and requires the gap to be stated.

### Added
- **A control for the class the `preview_order` defect belonged to: a reader may not index a
  key IBKR does not send.** The defect was possible because the whatif's shape was missing
  from `tests/fixtures/ibkr_live_shapes.json`, so every test invented one — and an invented
  shape matches whatever the reader already does.

  The omission was deliberate and documented: the capture script is read-only and records
  that `get_order_preview` "simulates but still POSTs an order body, so it is captured only
  with the owner present and asking for it". That condition was met on 2026-09-21, so it is
  now captured through `scripts/audit/redact_live_payload.py` and registered (41 endpoints),
  with a price deliberately far from the market.

  `tests/test_readers_against_live_shapes.py` runs a reader against that captured shape
  through a mapping that records every key lookup which **missed**, then asserts there were
  none. Values are irrelevant — the fixture's are all `REDACTED` / `1111.11` — because the
  defect was never about values, so a redacted shape proves it exactly as well as a live one.

  `modify_order` is deliberately **not** registered: it is a real write against a resting
  order, a capture script that writes is not a capture script, and the registry's own guard
  (`test_every_captured_endpoint_is_typed_or_reasoned`) enforces that every entry be
  reproducible by the capture script. Its shape is pinned from IBKR's documented example in
  `tests/test_client.py` instead.

### Security
- **The redaction guard covered one file while real account balances were committed in
  another.** `tests/security/test_published_identifiers.py` holds a redactor and two
  allow-lists against `tests/fixtures/ibkr_live_shapes.json` — and only that file. On
  2026-09-21 equity with loan value, Commodities net liquidation value and margin
  requirements were committed to this public repository inside a hand-written test constant
  named `LIVE_PREVIEW_ACCEPTED`, two directories away, with every guard green. The control
  covered the instance, not the class.

  A `LIVE_*` payload written as a dict/list **literal** must now be declared synthetic with
  a reason. A constant built from the redacted fixture is a function call, not a literal, so
  it is never flagged — no exemption is needed and none is offered.

  The first version of this test had one, `"ibkr_live_shapes" not in path.read_text()`, and
  it made the control **vacuous**: the file mentions that name in a comment, so the very
  mistake being guarded walked through it. Proven by re-running the check with the
  declaration removed — it reported nothing — and the clause was deleted rather than
  patched. A control that cannot fail is worse than none: it also spends the attention that
  would have noticed the gap.

  Limits are stated in the test: it keys on the constant's NAME and does not inspect values.

### Fixed
- **A modify that raised an IBKR precaution silently did nothing.** `modify_order_and_confirm`
  fed `modify_order`'s response straight into `while "id" in response`. On a dict that is a
  key test; on a **list it is a membership test** — `"id" in [{"id": ...}]` is `False`.

  IBKR documents this endpoint as returning an array, for both the terminal response and a
  precaution, and a live modify on 2026-09-21 returned
  `[{"order_id": "…", "local_order_id": "CLAUDIA-…", "order_status": "Submitted",
  "encrypt_message": "1"}]` — matching their example to the field. So the loop never ran on a
  precaution: it was returned **as though it were the result**. The human was never shown it,
  never answered it, and the modification was never applied, while the caller held an object
  that looked like a result.

  `_as_reply_dict` already existed for exactly this — its docstring says "modify_order's
  shape" — and was applied to every response in the loop **except the first one**. It now
  normalises the first one too. `modify_order`'s annotation claimed `dict[str, Any]` while
  `_post` returns `Any`, so mypy could not see the narrowing was false; it is now the union
  IBKR actually sends.

  **One belief was the whole blind spot.** The docs had been read, both normalizers written,
  and the list-shaped *reply* case tested end-to-end. Only "modify_order's own return type in
  this codebase is a bare dict" was wrong, and every test encoded it by mocking the initial
  response as a dict IBKR never sends. Two tests now use the real array shape, and they are
  verified to fail against the old behaviour by neutralising the normaliser in memory rather
  than editing the source.

  Impact is bounded where a caller verifies: claudia_ui's read-back compares requested against
  observed fields, so an unapplied modify is reported "not confirmed" rather than as success.
  For a caller without that backstop — this is public API of a published package — it was a
  false-success risk. The modify reply chain is still **un-exercised live**: the 2026-09-21
  modify raised no precaution at all, though the place of the same order did.

- **Every futures preview was rejected, because `preview_order` sent `extOperator`.** The tool
  set `extOperator="ClaudIA"` on FUT/FOP bodies. That is the exact non-empty value IBKR rejects
  on this account class as undocumented field 8089 — the 2026-07-23 finding that had already
  made `place_order` stop sending it — and this path kept sending it, so the preview failed for
  every futures order whose placement worked. Measured live 2026-09-20 against the gateway: two
  whatifs on ES Dec-26 identical but for this one field returned, without it, an acceptance
  carrying the full margin impact and `"error": null`, and with it
  `HTTP 500 {"error":"Can not contain field # 8089"}`. `manualIndicator` alone is accepted, so
  CME Rule 536-B compliance is unaffected and it is still sent.

  Two prose copies of the reversed conclusion went with it, each instructing the opposite of
  what the code does: `place_order`'s docstring told callers to include `extOperator="<user>"`
  and claimed IBKR answers HTTP 400 without it — the measurement contradicts both — and the
  display-key comment said the caller adds `extOperator` for futures. The test is a FUT preview
  that must carry `manualIndicator` and must not carry `extOperator`; it was red before the
  change on the `extOperator` assertion alone, with `manualIndicator` already passing, so it
  pins the defect and not merely the path. Source:
  https://ibkrcampus.com/docs/web-api/v1/endpoints/orders/place-order.md

- **`preview_order` read four keys the whatif does not send, and discarded IBKR's refusal.**
  A preview exists to answer "can this account support this order". It answered `N/A`, and
  when IBKR said no it did not say so at all.

  The tool read `result["commission"]`, `result["equity"]["amount"]`,
  `result["initMarginChange"]` and `result["maintMarginChange"]`. The response carries
  `amount.commission`, `equity.current`, `initial.change` and `maintenance.change`. So four of
  the five rendered lines were `N/A` on **every real call**, while the numbers sat in the
  response — measured live 2026-09-21 on ESZ6, where `initial.change` and
  `maintenance.change` were both present and both discarded. Only `equity.change` was read
  correctly. (The figures themselves are account balances and are deliberately not
  reproduced here; the defect is which keys were read, not what they held.)

  Worse, `error` and `warns` were never read. A preview IBKR **refused** rendered identically
  to one it accepted. Measured live the same day on a `BUY 2 ES` this account cannot support:
  IBKR returned *"The Available Funds in your Commodities segment are insufficient … your
  Commodities Net Liquidation Value [99999.00 USD] must exceed the new total initial Margin of
  [111111.00 USD]"* plus three warnings, and the model saw a clean five-line preview with a
  `-4` buying-power effect. This is a read tool — it places nothing, and both gates plus
  IBKR's own placement-time check still stand behind any order — but it reported something
  false about account capacity, in the direction of over-confidence.

  Now: the refusal is printed **before any figure**, warnings are listed with HTML stripped
  (`reply_message_text`, the helper the reply dialogs already use) one per line, and each
  figure comes from the key IBKR uses, rendered as `current → after (change …)`. A block IBKR
  omits is named absent rather than rendered as a number — the same rule the Gate 2 rows
  follow. IBKR's own `"—"` for a commission it will not quote passes through as IBKR's value.

  **The tests could not have caught this.** The mock was invented to match the reader —
  `{"commission": "1.05", "equity": {"amount": 99000}, "initMarginChange": "500",
  "maintMarginChange": "300"}` — and the assertions checked the *request* payload and that the
  text contained `"Order Preview"`, never a rendered figure. A double easier than the real
  thing keeps a broken path green forever. Every preview mock in the suite is now the shape
  captured live, and five tests pin the rendering, the refusal ordering, the discriminating
  case (an accepted preview must not claim a refusal), the warning format and the
  absent-block rule.

- **A bare futures root resolved to an EXPIRED contract for days after each roll.** Measured
  live 2026-09-20, two days after the September roll: `/trsrv/futures` still returned ESU6
  (`ltd` 20260918) among 22 ES rows, and every resolution site took the lowest expiry with no
  comparison against today — `_resolve_snapshot_conid` and `_sorted_with_front_month` here,
  and `order_flow.py` in claudia_ui. So "ES" meant a contract that had stopped trading.

  Two impacts, and the quiet one was worse. An **order** failed safe but late: IBKR answers
  `{"error":"Order is already expired."}` only *after* the proposal is built, Touch ID is taken
  and Gate 2 is approved, so a human authenticated an order that could never work. **Market
  data** failed silently: `get_market_snapshot("ES")` returned the dead contract's stale price,
  81 points from the tradeable one, with no error and no warning — a market fact the model
  states and a user may act on.

  The front month is now the earliest row **still tradeable**, decided by `ltd` (they differ:
  ES Dec-26 reports `expirationDate` 20261218 and `ltd` 20261217, and trading stops at `ltd`).
  A row with **no usable date is kept** — an unknown date is not a claim that a contract
  expired, and dropping it would hide a tradeable contract. Expired rows are still **listed**
  by `get_futures`; they are merely never flagged `front_month`. If every row has passed, the
  resolver returns an honest error naming the latest date rather than resolving a dead contract.

  Live-verified after the fix: of 22 ES rows IBKR returned, the one expired row is no longer
  the front month, `515416632` (ltd 20261217) is, and all 22 remain listed.

  This also de-rots six test fixtures that hardcoded real 2026-09 expiries. They were correct
  when written and silently changed meaning at the roll — the same defect as the code's. Dates
  in fixtures are now computed relative to today. The captured live fixture redacts its date
  fields to `1111111`, which is not a valid `YYYYMMDD`; that was harmless while nothing read
  them and is now given plausible dates so the file keeps testing typed rows rather than
  failing on redaction. The `_resolve_snapshot_conid` docstring claiming `/trsrv/futures`
  "returns all non-expired contracts" is corrected — it was measured false.

  claudia_ui resolves the front month in its own order path and needs the same rule; it is
  tracked there.

### Added
- **`place_bracket_and_confirm` — a bracket placed in ONE request, behind one Gate 1 and one
  Gate 2, with EVERY ticket's reply answered.** `place_order` / `place_order_and_confirm` are
  neither reused nor modified: they are the live-proven single-order path, and the way to keep a
  proven path proven is not to branch it. One request also means the pair is atomic at IBKR —
  there is no window in which the child is live alone, which is why two independent orders are
  never a substitute.

  **Gate 1 is bound to the whole ticket array, not to the parent.** The scope hashes every leg,
  so a child altered between Touch ID and the POST falls outside the authorization and prompts
  again. That is the defect audit finding SEC-07 closed for the account id, pointed at the child.

  **Every ticket's reply is answered.** IBKR's reply array is index-aligned with the submitted
  ticket array, so the single-order idiom `while response and "id" in response[0]` inspects the
  parent only: a precaution raised against the CHILD would never be shown, never answered, and
  that leg silently dropped — leaving a resting position with no exit, the one outcome a bracket
  exists to prevent. Every entry carrying an `id` is resolved, in index order, back-to-back (IBKR
  503s a reply left pending while other requests are made). A reply id IBKR re-sends after it was
  answered raises rather than looping: each round costs a human dialog, so an unguarded loop would
  prompt forever.

  **It returns the terminal entries — everything IBKR said that was not a question — accumulated
  rather than replaced.** The composition of a *reply's* response for a bracket is **not yet
  measured**: Phase 0 could not settle it, because the whatif previews only the first ticket and
  discards the rest. Both plausible shapes are handled without loss — a reply response repeating
  the whole array does not duplicate a leg, and one covering only its own ticket does not drop the
  other's terminal entry, whose order id the read-back needs. Accumulating is what makes this
  shape-independent; it should not be "simplified" back to replacing the response until a live
  send has settled the question.

  Registered in the security controls rather than left to be noticed: it is the sixth function
  permitted to build an order-write URL, it joins the Gate 2 dialog table and the never-move-the-gates
  rule in `SECURITY.md`, and `tests/security/test_order_write_boundary.py` now reads it from the
  source like the other five — including the transitive probe, whose expected set it joins because
  it opens with `_ensure_accounts_initialized()` exactly as every other write does.

  Two of those controls did **not** fail when the method appeared, because each was parametrized
  over a list written by hand, and a review found the new write silently exempt from both: the
  behavioural half of SEC-02 (a denied Gate 1 sends no order write, over four methods) and the
  body-the-dialog-showed-is-the-body-sent check (over two). Both now exercise the bracket — the
  second with a case of its own, since a bracket's body is an array and the mutation can land on
  the child — and SEC-02's case list is itself asserted to cover every public gated write, so the
  next write cannot be added without either joining the control or failing the suite. This is the
  same hand-written-list gap that let a fifth Gate 2 dialog escape its class-level checks the same
  day; the lists are what keep failing, not the properties.

- **`confirm_bracket_dialog` — Gate 2 for a bracket: ONE dialog carrying the parent and every
  child.** One dialog, not one per leg, is the whole point: two dialogs would permit the parent
  to be sent with the child declined, which is precisely the state a bracket exists to prevent —
  a resting position with no exit. The human approves the pair as one instruction or sends
  nothing. `place_order` / `place_order_and_confirm` / `confirm_order_dialog` are untouched; the
  live-proven single-order path gains no branch.

  **It formats nothing.** Every value on screen comes from `_order_rows`, the same typed row
  builder the place, modify and cancel dialogs use, so the currency rule (ISO code or nothing),
  the price-precision rule, the futures-notional rule and the missing-price wording cannot drift
  between a single order and a bracket leg. This function composes and labels only.

  **The child is shown as held, never as working.** `PreSubmitted` is a working state for a
  single order and a held one for a bracket child, and that difference is the one thing the
  human needs to understand about the second leg.

  **Exactly one notional row, and it names whose it is** — `Parent notional (est.)`. A bracket's
  legs are opposite, so a row called `Total` would be read as their sum; the child's notional is
  left off rather than printed beside the parent's and mentally added.

  **Five refusals, each a refusal and never a correction** (the contract one shared with
  `_bracket_tickets`, see above): no child; a parent carrying no side
  (the opposite-side rule is unverifiable without it, and the banner is the pre-attentive cue);
  a child on the parent's own side; a child carrying no `parentId` (it would reach IBKR as a
  standalone order, live immediately); and a child naming a **different contract** from the
  parent.

  That last one is checked in **two** places, and neither is redundant. `_bracket_tickets` checks
  it with the other structural rules, so the place path refuses before Touch ID rather than after
  it; this dialog checks it again because it is public API callable without that method, and
  because the check has to run before the display keys are inherited. Neither can be replaced by
  a preview: measured live 2026-09-20, a child on a *different instrument* returns a whatif
  response byte-identical to a valid one, because the preview reads the first ticket and discards
  the rest. **A mismatched bracket previews clean.**

  **Display keys are inherited from the parent, and only after that check.** A bracket child is
  the same contract by construction, so a child carrying no `_companyName` / `_multiplier` /
  `_currency` of its own takes the parent's. Measured 2026-09-21 by rendering one ES bracket both
  ways: without inheritance the child's `Symbol` row drops to `ES` where the parent reads
  `ES — ESU6 · SEP26 · expires 2026-09-18`, and its `Quantity` to `1` where the parent reads
  `1 (×50 per contract)` — one instrument, one dialog, two descriptions, with the month and the
  multiplier missing from the leg the human has never seen before. Inheritance fills gaps only, a
  key the child carries always wins, and it runs *after* the contract check so it can never print
  the parent's own name over a mismatched child. (The price rows do not diverge: a bare child
  carries no `_currency` either. An earlier draft of this claimed a `USD` suffix on the child's
  price; that was wrong, and the measurement above replaced it.)

  Two legs of one kind — a scale-out — are kept distinct (`Profit taker`, `Profit taker 2`)
  rather than collapsing onto one set of rows, which would have the human authorise two live
  children having been shown one.

- **`get_bracket_preview` — whatif for a parent + attached children, read-only and ungated.**
  A bracket is one request carrying an *array* of tickets, so it cannot go through
  `get_order_preview`, which posts a single one. `_bracket_tickets` validates IBKR's stated
  link rules first — `cOID` on the parent, `parentId == cOID` on every child, no `cOID` on a
  child — and refuses anything else, because two unlinked tickets are two INDEPENDENT live
  orders and a standalone opposite-side order can open a position rather than close one.
  Display-only `_`-prefixed keys are stripped, as on every order path.

  **The whatif literal still has exactly one builder.** Rather than let a second method spell
  `/orders/whatif` for itself — the copy-paste `test_preview_is_not_execution.py` exists to
  catch — both entry points delegate to a private `_whatif`. So the structural assertion
  stayed a set of size one while the previewable surface grew; it now names `_whatif`.
  Security invariant 2 and its four references in `docs/security-architecture.md`, plus
  `SECURITY.md`'s control inventory, were updated in the same commit. No new *tool*:
  `ClaudeToolkit` exposes nothing that writes, and this adds nothing the model can call.
  Seven tests, including both entry points asserted gate-free.

  **Both legs are sent to validate the ARRAY, not to price it — and the docstring claimed
  otherwise until 2026-09-22.** It read "because a preview of the parent alone prices something
  the user is not about to submit"; measured live on 2026-09-22, a whatif of the parent ALONE
  returns a response byte-identical (sha256) to a whatif of the full bracket, so sending both
  legs changes the priced figures not at all. What it buys is that `_bracket_tickets` validates
  the same array the write path would build. The same run re-confirms, by a second route, the
  2026-09-20 finding that IBKR previews the FIRST ticket and discards the rest — a clean preview
  is never evidence about the child. Corrected in `client.py`, `docs/api-reference.md`,
  `docs/consumers.md`, the assertion message in `tests/security/test_preview_is_not_execution.py`
  and `docs/order-management-examples.md`, where it sat inside a copy-pasteable code block. No
  refusal changed: `_bracket_tickets` and `confirm_bracket_dialog` never relied on the preview,
  which is the whole reason they repeat the structural rules themselves.

  Groundwork for claudia_ui's attached-profit-taker work (its Known Gaps #36), Phase 0 —
  the measurement that answers what IBKR's docs leave unsaid about brackets. The write half
  (`place_bracket_and_confirm`, `confirm_bracket_dialog`) is deliberately **not** here.

- **The built wheel is installed and probed before it can be published.** `publish.yml`'s build
  job now runs `scripts/verify_wheel.py` between `twine check` and the artifact upload: a fresh
  venv under `$RUNNER_TEMP`, `pip install dist/*.whl`, `pip check`, then a probe under `python -I`
  from outside the checkout — `ibkr_core_mcp.__file__` must be in the venv, `__version__` and the
  installed metadata must equal `pyproject.toml`'s version, every `__all__` name must resolve, the
  gateway's Dockerfile, `conf.yaml` and shell scripts plus `py.typed` and `_order_dialog.py` must
  be present, and `ibkr_core_mcp.mcp_server` must import once `[server]` is installed from the same
  wheel. Every earlier gate runs against `pip install -e .`, which cannot see a file dropped from
  `package-data`, and an import probe from the repo root resolves to the checkout (measured: the
  dev venv's interpreter reported 2.0.1 from the repo root, via the checkout's `egg-info`, and
  1.2.2 from anywhere else). Watched failing against a wheel with `conf.yaml` deleted and against
  a wrong expected version; passing on the 2.0.1 wheel. The expected version is PEP 440-normalised
  the way setuptools writes it, so a `2.1.0-rc1` in `pyproject.toml` matches the wheel's `2.1.0rc1`.
  No sdist step: `python -m build` already builds the wheel from the sdist. Unit tests:
  `tests/scripts/test_verify_wheel.py`.

- **`[project].version` must be PEP 440 canonical, enforced by a unit test.** setuptools
  normalises when it builds — a pyproject `2.1.0-rc1` ships as `2.1.0rc1` in the wheel filename
  and METADATA, and so in `__version__` and on PyPI (measured with setuptools 83.0.0) — while
  `publish.yml`'s tag step compares `${TAG#v}` to `[project].version` literally and greps
  `CHANGELOG.md` for `^## [$ver]`, and the README pin and `docs/consumers.md` are literal text.
  Measured against that step's own shell: with a pyproject `2.1.0-rc1`, tag `v2.1.0rc1` — the form
  PyPI displays and consumers pin — fails the tag step, and tag `v2.1.0-rc1` passes it and would
  release a wheel spelled differently from its own tag. `scripts/verify_wheel.py` normalises its
  side and runs after the tag step, so it cannot catch this.
  `test_pyproject_version_is_already_pep440_canonical` now refuses a non-canonical version in the
  four gates — at commit time, and in the `gates` job before `build` — which makes every literal
  comparison agree by construction; the tag step keeps its literal comparison and gains a comment
  saying why that is safe. Watched failing against a pyproject saying `2.0.1-rc1`, with a vacuity
  guard for the check itself. Never fired to date: every release so far has been a plain `X.Y.Z`.
  PEP 440 § Normalization:
  https://packaging.python.org/en/latest/specifications/version-specifiers/#normalization

### Changed
- **The "every Gate 2 dialog" controls now enumerate the dialogs structurally.**
  `test_every_gate2_dialog_passes_an_explicit_abandon_label` and
  `test_no_gate2_dialog_offers_two_buttons_sharing_a_first_word` assert over a list written by
  hand, under a comment warning that a control of this kind "has to cover the class or it will
  pass again the next time a dialog is added". Adding a fifth dialog is exactly that moment: it
  would have been silently exempt from both. The list is now itself asserted against the module —
  every public `confirm_*_dialog` must appear in it — so the next dialog cannot be added without
  either joining the controls or failing the suite.

- **The per-process pacing limitation is stated where a user will actually meet it.**
  `EndpointPacer` budgets per process while IBKR's limit is per IP — documented since 2.0.0 in
  `rate_limiter.py`, `docs/gateway-auth-reference.md` and this changelog, none of which the PyPI
  page shows. The README's Quick start now says so; `IBKRRateLimitError`'s message on a 429 names
  the fifteen-minute penalty box and the per-process budget (a 503 claims neither); the tool
  layer's text no longer advises "retry in a few seconds" against a fifteen-minute box; the
  exception's docstring, `docs/mcp-server-reference.md` (the server is one of the processes) and
  `docs/api-reference.md`'s exception table carry the same fact. The fresh-eye review of this
  change then caught two over-statements, both fixed: `IBKRRateLimitError` now carries
  `.status_code` (429 or 503; 0 when unknown — `IBKRAPIError`'s contract) and the tool layer
  branches on it, so a 503 is reported as the gateway being unavailable rather than a penalty
  box; and the README says the pacer *warns* when it cannot pace (it never holds a call past
  65 s) instead of promising that one process never breaks a limit — the 429 texts name that
  in-process cause too. Held by a README guard in `tests/test_config_docs_consistency.py`, two
  `with_retry` message tests, three `_safe_error` tests and one constructor test.

## [2.0.1] — 2026-09-19

First PyPI release: `pip install ibkr-core-mcp`. Packaging and documentation only — no package
code changed since 2.0.0.

### Changed
- `[build-system]` now requires `setuptools>=77`, the real floor for the PEP 639 `license = "MIT"`
  string — first supported in setuptools 77.0.1 (68 and 76.1 both refused to build; the old floor only worked because isolated builds
  resolve the newest setuptools).
- README links are absolute so the PyPI project page renders them; the header states what the
  package is and is not; the install section leads with PyPI; the MCP section names the `[server]`
  extra; the Quick start names Chrome / `IBKR_AUTH_BROWSER` and the session keepalive.
- `.env.example` no longer lists `ANTHROPIC_API_KEY` and states the five-browser allow-list.
- `pyproject.toml`: `Development Status :: 5 - Production/Stable`; Documentation / Source /
  Changelog / Issues / Security URLs; explicit `license-files`.
- sdist no longer ships a partial `tests/` tree (`MANIFEST.in`).
- Releases are published by `.github/workflows/publish.yml` through PyPI Trusted Publishing
  (TestPyPI rehearsal, reviewed `pypi` environment, PEP 740 attestations).
- CI: top-level `permissions: contents: read`, actions pinned by SHA, Python 3.13 lane, Dependabot.
- CONTRIBUTING, CODE_OF_CONDUCT, issue and PR templates added.
- Tracked documents no longer link into the gitignored `docs/plans/` folder (dead links in clones);
  five new documentation guards in `tests/test_config_docs_consistency.py`.

## [2.0.0] — 2026-09-17

The release-readiness audit release: everything since v1.2.2 was audited as one package
(`docs/audits/release-readiness-audit-2026-09-16.md` — 175 findings, 125 closed, 50 written
off, none open; the pre-tag security audit found nothing above the bar). **Major version
because five changes are incompatible**, each marked breaking in its entry below: 29
`IBKRClient` methods return models rather than dicts; `Config.anthropic_api_key` is gone and
`Config.from_env()` no longer requires the key; SSE clients must send the bearer token; a
price alert's `tif` is GTC or GTD only; and `update_delivery_option` takes `device_name` and
`ui_name`.

### Security
Findings of the 2026-09-17 fresh-eye review of the release-readiness branch
(`docs/audits/release-readiness-audit-2026-09-16.md`, Phase 4), each test-first:
- **The committed-file account-number guard covered one length of the class the redactor
  masks (SEC-R6, Medium).** `tests/security/test_published_identifiers.py` scanned every
  tracked file for `U` + exactly seven digits, while `scripts/audit/redact_live_payload.py`
  rewrites `U` + six to nine before the fixture is written — so a six- or eight-digit account
  number would have passed the guard the capture script refuses. Its comment attributed the
  seven-digit shape to `client.py`, whose `_ACCOUNT_ID_RE` is a path-safety allow-list and
  says nothing about length. The guard now matches the redactor's class byte-for-byte, held
  by `test_the_guard_covers_exactly_the_class_the_redactor_masks` (pattern identity plus
  per-length probes) and by fire tests at six, seven, eight and nine digits, each watched
  failing first; the redactor's `\d` became `[0-9]` to match the codebase's rule for every
  digit class. No exposure: the tree was re-scanned under the widened pattern and the only
  new matches are two six-digit test placeholders, now listed as such.
- **One numeric path rule compiled under two names (SEC-R7, Nit).** `client.py` had
  `_ORDER_ID_RE` and `_NUMERIC_PATH_SEGMENT_RE` as the same `^[0-9]+$`, six lines apart, each
  behind its own validator with its own message — the shape by which a fix reaches one copy
  and not the other. `_ORDER_ID_RE` is gone; `_validate_order_id` goes through
  `_require_numeric` like the conid, page and notification-id validators, and
  `test_documented_controls.py` fails if two names in `client.py` compile one pattern or a
  numeric validator stops sharing the rule. Measured side effect: an `int` order id, which
  used to escape as a raw `TypeError` from `re.fullmatch`, is now accepted as its digits, and
  `True` is refused with the `ConfigError` every other bad value gets. The H-2 strings,
  Unicode digits, `-1`, `1.0`, `None` and `""` are refused as before. `SECURITY.md`'s
  mitigation block and `docs/security-architecture.md`'s invariant-9 row name three regexes
  now, not four.
- **A quoted secret severed before its closing quote passed through redaction whole (SEC-R8,
  Low).** Raised by the pre-tag diff review and reproduced: `{"access_token": "abc123` — the
  shape an error body has when `with_retry`'s or `_decode`'s 400-character preview cuts inside
  the value — matched neither the quoted branch of the identifier rule (no closing quote) nor
  the unquoted one (the opening quote is outside its class), for the JSON and the repr
  spelling alike; the whole forms were scrubbed. No surface in this package is known to
  produce such a body, and the pre-branch pattern had the same gap. The closing quote is now
  optional, so a severed value is consumed to the end of the line — over-redaction, the safe
  direction; ordinary error text is unchanged. Two shapes added to `test_error_redaction.py`'s
  table (20 now), watched failing first.
- **The redirect walker forwarded `Authorization` across origins (SEC-R9, Low).** Raised by the
  same review. `_reject_private_requests` follows each 3xx by hand so that every hop is checked
  (2026-09-16), and `route.fetch` forwards the intercepted request's headers to whatever URL it
  is given — measured with real Chromium against two loopback echo servers: a header a page's
  own script set arrived at the other origin whole. The Fetch standard deletes `Authorization`
  on a cross-origin redirect and Chromium does when it follows the hop itself. From the first
  cross-origin hop on, the walker now passes the request's headers without `Authorization` and
  `Proxy-Authorization` and never restores them; same-origin hops are unchanged, and a
  default-port spelling counts as the same origin. The credential at stake is the crawled
  site's own, sent where that site redirected; the operator's saved logins are cookies, which
  are applied per hop from the context's jar and were never in the forwarded set. Three tests
  in `tests/test_local_browser.py`, the first watched failing; the live suite re-run after.

Findings of the 2026-09-14 recalibration against the OWASP GenAI Security Project's
*A Practical Guide for Secure MCP Server Development* v1.0
(`docs/audits/owasp-mcp-guide-applicability-2026-09-14.md`), each test-first:
- **SSE transport: no client authentication (Medium, local).** `--transport sse` bound loopback
  and validated `Host`/`Origin`, which stops the browser and the LAN but not another process on
  the machine — it needs no DNS trick, just the port, and could open a session and call every
  tool (never an order write, never a credential). Every request must now present this launch's
  bearer token: a fresh `secrets.token_urlsafe(32)` written 0600 to `~/.ibkr_core/mcp_sse_token`
  and never printed, checked with `hmac.compare_digest` before `Host`/`Origin`, on `/sse` as
  well as `/messages/`. `build_sse_app(server, token)` takes the token as a **required**
  argument. **Breaking for SSE clients**, which must now send `Authorization: Bearer <token>`
  (`docs/mcp-server-reference.md` § SSE bearer token); stdio is unaffected. Invariant 10 widened.
- **The operator's home directory appeared in model-facing messages.** `_import_flex_file`'s
  refusal named `/Users/<name>/.ibkr_core` in full, and `redact_error` passed absolute paths
  through — a disclosure the 2026-07-11 audit had noted and left. `redaction.collapse_home`
  rewrites the home directory as `~`, and both surfaces use it; OWASP §6 lists filesystem paths
  beside tokens and stack traces.
- **MCP argument validation was an SDK default with no test (invariant 11, new).** An argument
  set failing a tool's `inputSchema` never reaches a handler, but nothing in this package said
  so and no test sent a malformed argument — while `mcp<2` is capped precisely because 2.0
  removes the decorator carrying that default. `build_server` now states `validate_input=True`,
  and the suite holds that malformed sets never reach `_dispatch`, that no call passes
  `validate_input=False`, and that every name the dispatcher routes is a listed tool (the SDK
  validates no others).

Findings of the 2026-09-13 security architecture audit
(`docs/audits/security-architecture-audit-2026-09-13.md`), each with the regression test that
failed before its fix:
- **Backtest sandbox: arbitrary file read and write from strategy code (A1/A2, High).**
  `df.style.from_custom_template(dir, file)` rendered any file into the un-redacted error
  channel; `df.to_csv(path, header=False)` wrote attacker-chosen bytes to any path as the
  operator; `df.apply("to_csv", …)` and `df.pipe(pd.DataFrame.to_csv, …)` reached the writer by
  name. `_sandboxed_getattr` now applies an **attribute allowlist** to every pandas/numpy object
  and class, the string-function argument of `apply`/`agg`/`transform` faces the same list, and
  the runtime-error text is one line capped at 300 chars. `build_sandbox()` is public so the
  namespace is a testable value (`tests/security/test_sandbox_boundary.py`, 21 tests).
- **SSE transport accepted DNS-rebinding and cross-origin requests (A3).** The MCP SDK disables
  Host/Origin validation when no settings are passed; `build_sse_app` now passes
  `TransportSecuritySettings` allowing loopback only (`test_transport_security.py`).
- **SSRF guard**: parses decimal/hex/octal/short IPv4 literals locally with `inet_aton` before
  DNS (octal `0177.0.0.1` resolved as public while Chromium reads 127.0.0.1) and blocks the RFC
  6598 range `100.64.0.0/10` (Tailscale) and the IPv4 inside an IPv4-mapped IPv6 address
  (`test_ssrf_boundary.py`).
- **One redaction function** (`redaction.redact_error`) for every exception the model layer
  shows or logs; a `requests` exception carries the Flex token in its URL, and three channels
  bypassed `_safe_error` (`test_error_redaction.py`, structural).
- **Unit tests no longer load the operator's `.env`**: `Config()` ran `load_dotenv()` through a
  default factory; an autouse fixture stubs it and removes secret-named variables, and the
  socket block is armed from session start (`test_no_live_io.py`).
- **The body Gate 2 shows is the body sent**: `place_order`/`modify_order`/`get_order_preview`
  copy the order dict at entry (`test_order_write_boundary.py`).
- **Fresh-eye review of the above, same day (six angles), each finding fixed test-first:** the
  sandbox still reached writers through the exposed classes (`pd.Series.apply(series, 'to_csv',
  …)`) and through dict views/generators — `pd.DataFrame`/`pd.Series` are now constructor
  functions and every list-like function spec is checked; the first named-aggregation fix had
  broken `df.close` and `agg(avg=('close', 'mean'))` — column labels pass as data and only the
  function half of a named-aggregation pair is checked; numpy ufunc methods
  (`np.maximum.accumulate`) and `Timestamp.isoformat` are allowed; a missing attribute raises
  `AttributeError` instead of evaluating to `None`; the SSE allowlists accept a port-less `Host`/
  `Origin`; `redact_error` scrubs by shape (`refresh_token=`, `client_secret=`, userinfo, whole
  query strings) and the structural probe also catches `%`/`.format`/`.args`/`log.exception`/
  `exc_info`; `search_site`'s seeder gets an httpx request hook — the browser paths' layer 2 in
  httpx form; the unit-test socket block moved to pytest-socket's own markers applied at
  collection (the session block had left the first live module's fixtures blocked and skipping
  silently); the secret scrub is by prefix and the checked variable set is derived from source;
  the `mcp` floor is 1.10 (`transport_security` did not exist before); the audit scripts parse
  the definitions again; the CI audit uses pip-audit's requirements mode and installs nothing.

### Changed
- **`EndpointPacer` keeps one budget per path and pools every listed verb's limits**
  (API-R11). `ENDPOINT_LIMITS` is keyed by (path, method) as IBKR's table is; the pacer
  keyed by path and silently kept only the first verb's limits. Pooling is deliberate — the
  conservative direction against the fifteen-minute penalty box — and the stricter window
  binds. One matcher scan per request instead of two.
- **BREAKING for consumers — 29 `IBKRClient` methods return models, not dicts** (API-11; the
  detail and the full list are under *Fixed* below). A model is a mapping over exactly what
  IBKR sent — `row["mktValue"]`, `.get`, `in`, `len`, iteration and `dict(row)` are unchanged —
  and it is **not a `dict`**: `isinstance(row, dict)` is False, `json.dumps(row)` needs
  `default=json_default`, and `row == {...}` is False. Measured in ClaudIA on 2026-09-17 with
  rows built from the live fixture, its `parse_orders` kept 0 of 1 orders and
  `parse_contract_info` answered None on `isinstance(row, dict)`, and `parse_positions` and
  `parse_fills` kept 0 of 2 and 0 of 4 on `isinstance(row, Mapping)` — `collections.abc.Mapping`
  has no structural hook, so serving the protocol was not being one — with both suites green
  because every mock is a dict (API-R6). `IBKRResponse` now **derives from
  `collections.abc.Mapping[str, Any]`** — a base class, not a `register()`, because a
  registration is invisible to mypy and ClaudIA's mypy gate was red too, six errors against
  Protocols declared `-> dict[str, Any]` — which repairs every `Mapping` check and every
  `Mapping[str, Any]` annotation without a consumer change; a `dict` check or a `dict`
  annotation is the consumer's to widen. `json_default` and every model are exported from the package root.
  Migration: `docs/consumers.md`.
- **Event Contracts are implemented against IBKR's real endpoints.** `get_event_contracts()`
  and `get_event_contract()` called `/events/contracts` and `/events/show` — paths absent from
  IBKR's entire documentation index, which never worked for any caller, entitled or not. They
  are **removed**, and five methods added against the documented `/forecast/*` endpoints:
  `get_forecast_categories`, `get_forecast_contract`, `get_forecast_market`,
  `get_forecast_rules`, `get_forecast_schedules`. Every path and query parameter was read from
  that endpoint's API-reference page, retrieved with a fabricated control URL in the same batch.

  **None returns a model and none has been executed against a live gateway** — event contracts
  need a subscription the development account does not hold, and this package validates a model
  against a captured response rather than against documentation. The tests pin the request each
  method builds and assert nothing about the response. Audit finding API-R4.

### Removed
- **`anthropic` is no longer a base dependency** — moved to the `dev` extra. **No shipped
  module ever imported it**: the only importer in the repository is
  `scripts/audit/count_tool_tokens.py`, an audit artifact, and `mypy` type-checks `scripts/`,
  so `dev` is where it belongs. Every consumer was installing an SDK this package never calls,
  and `pyproject.toml` therefore claimed this library talks to Anthropic. It does not —
  `ClaudeToolkit` defines tools and the host application owns the model client. Verified by
  blocking the import at the finder level and loading the whole package: it imports cleanly
  and all 44 tools are defined. Audit finding TOOL-R2.

  Only affects consumers that relied on `anthropic` arriving transitively; they should
  declare it themselves, as they already declare every other library they import.

- **BREAKING — `Config.anthropic_api_key` is gone, and `Config.from_env()` no longer requires
  `ANTHROPIC_API_KEY`.** The field was required from the first `Config` commit (`182e483`,
  2026-05-23) and **never had a reader**: zero attribute accesses anywhere in the package, and
  `anthropic` never entered `sys.modules` even with `claude_tools` and `mcp_server` imported.
  `config.py`'s own docstring justified it as "a toolkit with no key cannot do anything at all",
  which was false — `ClaudeToolkit` reads `flex_token`, `gateway_url`, `firecrawl_api_key` and
  `crawl4ai_profiles_dir` and never this one. The cost was real: `mcp_server.main()` calls
  `from_env()`, so **the MCP server refused to start without a key no part of it uses**, and the
  requirement had been routed around three times in two repositories
  (`crawl4ai_profiles_dir_from_env` here; `gateway_preflight.gateway_url` in claudia_ui) rather
  than removed. `docs/mcp-server-reference.md` also told operators to put a real `sk-ant-…` into
  Claude Desktop's plaintext config for that process. Audit finding TOOL-07.

  **The rule this establishes is not Anthropic-specific.** This package makes no model calls —
  `ClaudeToolkit` defines tools and the host application owns the model client — so it carries
  no model credentials from any vendor. `test_config_carries_no_model_vendor_credential` states
  that as a property, so adding `openai_api_key` or `gemini_api_key` later fails the same way.

  **Migration.** Callers using `Config.from_env()` need no change beyond being able to drop the
  variable. Callers constructing `Config(...)` by keyword must delete `anthropic_api_key=`;
  positional constructions shift by one. Anything reading `config.anthropic_api_key` should read
  `os.environ["ANTHROPIC_API_KEY"]`, or simply construct the SDK client with no argument —
  `anthropic.Anthropic()` reads the variable itself, which is what the one known consumer
  already does. `ANTHROPIC_` remains in `tests/conftest.py`'s scrubbed prefixes on purpose: it
  is still the operator's most valuable secret even though this package no longer reads it.

### Added
- **`indicators.vwap(df, anchor, *, tz=None, session_open=None)`** (DATA-R6). The session
  was the calendar day of the frame's index, which for `bars_to_dataframe`'s naive-UTC index
  is the UTC day — the middle of a CME session, measured on ES bars: 4800.00 at 23:59 UTC,
  5000.00 at 00:00 UTC, the earlier prints discarded at 19:00 New York. `tz` names the
  exchange's clock (a naive index is read as UTC, an aware one converted) and `session_open`
  the "HH:MM" a session begins, so `tz="America/New_York", session_open="18:00"` is the CME
  day. The default is unchanged and now documented as the UTC day; `add_indicators` holds
  regular-hours bars only, for which that is the exchange day.
- **Tool capability registry**: every `TOOL_DEFINITIONS` entry and both server-local tools carry
  a `capabilities` frozenset from `claude_tools.CAPABILITIES`; `ClaudeToolkit.tools` strips it
  before schemas reach the API; `tool_capabilities()` returns the map. The suite asserts the set
  declaring `ORDER_EXECUTION` is empty and that every sink a handler's source touches is
  declared — which reclassified `verify_flex_import` (it writes the import manifest).
- **`tests/security/`** — ten files, `security` marker, structural (AST) and canary tests for
  the eleven properties in `SECURITY.md` § Security Regression Suite; each structural checker is
  proven able to fire on a violating snippet.
- **CI gates 5 and 6**: `pip-audit` over `[dev,server,scraper]` (per push and weekly; ignores
  only from `security/pip-audit-ignores.txt`) and `gitleaks` over the pushed range
  (`.gitleaks.toml`). `pip-audit` joins the `dev` extra.
- **MCP `ToolAnnotations`** on every listed tool, derived from its capabilities
  (`mcp_server.tool_annotations`), and `claude_tools.PUBLIC_TOOL_DEFINITIONS` /
  `TOOL_CAPABILITIES` as precomputed constants.
- **`docs/security-architecture.md`** — the living design; `SECURITY.md` corrected against the
  code (Gate 2 mechanism, endpoint path, the `_safe_error` and OAuth snippets, the Flex
  allowlist constant, the `verify=False` inventory, a false Pydantic-validation claim).
- `get_futures`: the front-month row carries `_contract` (local symbol, month, expiry, name,
  multiplier) from the per-conid identity cache — one contract-info call for the row the
  model quotes. Closes claudia_ui gap #37 residual (a): the model had derived `ESU6` from
  the month code and called it confirmed (2026-09-11).
- **One Touch ID per order write** (claudia_ui gap #47, user rule 2026-09-11, as IBKR Mobile
  and TWS ask once per placement, modification or cancellation): `place_order_and_confirm`
  and `modify_order_and_confirm` run Gate 1 once and pass a `human_auth.OrderWriteAuthorization`
  down the chain — bound to the exact body about to be sent (`client._order_write_scope`,
  hashed), 300 s, verified identically at the write and at every precaution reply, fails
  closed, never persisted. Every dialog stays; the reply dialog's title now names its order
  (`confirm_reply_dialog(..., order_label=)`). `place_order` / `modify_order` /
  `_resolve_one_reply` accept `authorization=` (and `scope=`) and behave exactly as before
  without them. Researched against OWASP, NIST SP 800-63B-4, CISA, EU RTS 2018/389 and Apple
  LocalAuthentication — sources in claudia_ui `docs/api-reference.md`.
- `get_futures` rows sorted by expiry per root symbol with `front_month: true` on the
  earliest; `get_market_snapshot` FUT quotes carry `_contract` (local symbol, month token,
  expiry, name, multiplier) from a per-conid cache of `/iserver/contract/{conid}/info`
  (claudia_ui gap #37, 2026-09-10).
- `order_confirm.reply_message_text()` — IBKR reply text with tags stripped, then entities
  unescaped (claudia_ui gap #39, 2026-09-10).
- `IBKRClient.place_order_and_confirm` / `modify_order_and_confirm` accept `reply_log=`, a
  caller-owned list that receives one record per IBKR reply (raw + cleaned text,
  `message_options`, `confirmed`, UTC `at`), including a declined one (claudia_ui gap #38).

### Fixed
The last ten findings of the release-readiness register, closed 2026-09-17 (session 15;
`docs/audits/release-readiness-audit-2026-09-16.md`, Phase 6), each reproduced first and fixed
behind a test watched failing:
- **`_alert_write_error` read the digits `403`, not the status (TOOL-R4, Medium).** A 500
  whose reference number contained them, or a 400 for alert 1403, told the model the alert
  write was permanently blocked upstream and not to retry. Only an `IBKRAPIError` with
  `status_code == 403` gets that text now.
- **`modify_price_alert` sent `outsideRth` as a JSON bool (TOOL-R5).** IBKR documents an
  enum of 0 and 1; create cast it (TOOL-02) and modify overwrote the translated int with the
  caller's bool. Both cast.
- **Three test guards depended on the working directory (API-R7).** Two `client.py` guards
  raised `FileNotFoundError` from outside the repo root, and the assertion-strength scan
  walked `Path("tests")` — from anywhere else it scanned nothing, found nothing, and passed.
  All three are anchored on the module or file they belong to, with a vacuity guard on the
  scan.
- **`with_retry` paced the first attempt only (API-R8).** A 429/503 retry went out after the
  backoff unpaced and unrecorded. Every attempt goes through the pacer.
- **The bar-size grammar was written twice (DATA-R7).** `is_intraday_timeframe` claimed to
  share `periods_for_timeframe`'s parsing while holding its own copy of the pattern. One
  compiled pattern, read by both, held to one copy by a test.
- **Two alert-vocabulary counts disagreed inside one file (TOOL-R6).** "26 keys, two shared"
  and "34 keys, three shared" counted different levels of the same object: 26 top-level plus
  8 inside `conditions[]`, sharing `conditions` and `tif` at the top and `conidex` inside.
  Stated once, held by a test against the live capture and the translation maps.
- **The model oracle had five copies, two matching by substring (API-R9).** `Alert` is inside
  `MTAAlert`; the first non-model class containing a model's name would have split the
  guards. One derivation and one whole-word matcher in `tests/security/structural.py`.
- **A 2xx `{"error": …}` became one-character rows (API-R10).** `get_futures`, `get_stocks`
  and `get_currency_pairs` iterated the message's characters into rows for `parse_many`;
  `get_positions_by_conid` returned `[]`. One `_flatten_buckets` helper serves all four and
  **raises `IBKRAPIError` with IBKR's message** on an error object — a behaviour change for
  a caller that relied on the empty list. The bare-array guard that then tripped on a
  docstring quoting the old pattern now reads code, not prose.

**Every response model was wrong against real IBKR data** (audit finding API-11, filed as a
Nit: "zero of 74 methods return a Pydantic model"). Measuring the six models that already
existed against responses captured from a live gateway found something larger — none of them
worked. `Order` **raised** on a real live order (`orderId` arrives as an `int`, the field
declared `str`); `Contract` **raised** on a `/trsrv/secdef` row (those carry `ticker`, not
`symbol`); `Notification` validated with **every field empty**, because `/fyi/notifications`
returns `D/ID/FC/MD/MS/R` and the model declared `id/date/headline/body/isRead` — zero
overlap; `Trade.time` was always `""` (the key is `trade_time`); `Position` kept 7 of 51 keys
and `AccountSummary` 4 of 108. All six passed their unit tests throughout, because each test
built the model's input by hand.
- **Models are now views over the payload, never a replacement for it.** The new
  `IBKRResponse` base keeps the response exactly as it arrived and serves it through the
  mapping protocol: `position.mkt_value` is the typed, alias-normalised view, while
  `position["mktValue"]`, `dict(position)`, `len(position)` and `for k in position` are what
  IBKR sent. A typed return therefore cannot narrow a 51-key position to seven fields.
  One dict behaviour does not carry over: `model == {...}` is False — compare `dict(model)`.
- **29 methods now return models** (API-11 closed 2026-09-17): `search_contract` and
  `get_secdef` (`Contract`), `get_positions` and `get_all_positions` (`Position`), `get_trades`
  (`Trade`), `get_live_orders` (`Order`), `get_account_summary` (`AccountSummary`),
  `get_notifications` (`Notification`), `get_accounts`, `get_account_meta` and
  `get_subaccounts` (`Account` — the three endpoints were measured key-for-key identical),
  `get_auth_status` (`AuthStatus`), `get_alerts` (`Alert`), `get_mta_alert` (`MTAAlert`),
  `get_watchlists` (`Watchlist`), `get_watchlist` (`WatchlistDetail`), `get_currency_pairs`
  (`CurrencyPair`), `get_secdef_info` (`SecDefInfo`), `get_contract_info` and
  `get_contract_info_and_rules` (`ContractDetails`), `get_contract_rules` (`ContractRules`),
  `get_futures` (`FutureContract`), `get_stocks` (`StockSearchResult`), `get_contract_algos`
  (`Algo`), `get_trading_schedule` (`TradingSchedule`), `get_market_history` and
  `get_market_history_paginated` (`MarketHistory`), `get_option_chain` (`OptionChain`) and
  `get_brokerage_accounts` (`BrokerageSession`). `client.py`'s module docstring enumerates
  them and a test derives the list from `models.py`.

  **Typing everything was never the bar, and the rest are not untyped by accident.** Every
  endpoint in the live capture either returns a model or is listed in
  `tests/test_client_returns_models.py::_NO_MODEL_BY_DESIGN` with the reason — a payload keyed
  by account or currency has no field to name; three captures are empty and a model built on
  an empty capture could only be tested against an invented shape — and
  `test_every_captured_endpoint_is_typed_or_reasoned` fails when a new capture belongs to
  neither set. `MarketHistory.high`/`low` are the reason the rule exists: IBKR sends them as
  `%h/%v/%t` strings, and a `float` field would have raised on every call — silently, because
  `parse_one` answers a validation failure by handing the payload back.
- **A record that will not validate is passed through as the dict it arrived as, never
  dropped** — hence `list[Position | dict[str, Any]]`. And a `null` is IBKR's "not
  applicable", not a malformed value: a search for AAPL returns a bond aggregate whose
  `symbol`, `companyName` and `description` are all null, so a null now falls back to the
  field default and stays readable as `contract["symbol"]`.
- **`AccountSummary` no longer reports P&L the endpoint does not publish** (API-18). The four
  amounts are `float | None`; a key IBKR did not send reads `None`, not `0.0`. Neither
  `unrealizedpnl` nor `realizedpnl` appeared in a 108-key capture and the endpoint's page
  documents none. P&L comes from `get_pnl()` — `/iserver/account/pnl/partitioned`,
  `upnl.{account}.{upl,dpl}`.
- **Every `_normalize` before-validator was dead code** (API-19): each mapped a declared alias
  onto its own field, which `populate_by_name` already did. Found by mutation — breaking
  `Trade`'s alias left the whole suite green. The multi-spelling cases are now `AliasChoices`
  and the validators are gone, 60 lines.
- New: `tests/fixtures/ibkr_live_shapes.json` — **40 endpoints** captured from an
  authenticated gateway (27 on 2026-09-16, 40 on 2026-09-17), plus
  `scripts/audit/capture_live_response_shapes.py` to re-capture and
  `scripts/audit/redact_live_payload.py`, which rewrites every owner-scoped value by default
  while preserving its type and domain. Models are tested against it rather than against
  hand-built dicts. **The first version of this entry read "account numbers rewritten, nothing
  else", and that was the defect**: the fixture was committed to a public repository carrying
  the account holder's name, balances, holdings and executed fills while its account-number
  assertion passed (SEC-13). `tests/security/test_published_identifiers.py` now holds that no
  owner-scoped scalar survives in the committed file.
- **The `get_notifications` tool has never shown a notification** (TOOL-10). Its renderer read
  `isRead` and `headline`/`title`; `/fyi/notifications` sends `R`, `MS`, `MD`, `D`, `ID`, `FC`
  and none of those three, so every notification came out as `- [UNREAD] ?` — right count, no
  titles, read state always wrong. Its test stubbed `{"id", "title", "body", "isRead"}`, a
  payload invented to match the guess. This predates the model work: the handler read raw
  dicts and guessed their keys, the same guess `Notification` made.
- **The price-alert create body was wrong in seven ways** (TOOL-02, widened). IBKR documents
  six Required condition fields; four were wrong or missing: `conid`+`exchange` went as two
  keys where IBKR documents one concatenated `conidex`, `logicBind` and `triggerMethod` were
  absent, and `conditionType: "Price"` was invented (`type: 1` already means Price). Three more
  in the same body: `isSizeCondition` appears in no IBKR page, `outsideRth` was a Python bool
  where IBKR documents an enum of 0/1, and the `tif` enum offered `DAY`, which IBKR does not
  document — it is now `GTC`/`GTD` with a new `expire_time` input, since IBKR documents
  `expireTime` as "Used with a tif of GTD only". **Breaking:** `tif="DAY"` is no longer
  accepted, and `tif="GTD"` now requires `expire_time`.
- **Five files cited a documentation page that no longer exists** (TOOL-08, API-07).
  `v1/endpoints/alerts/create-or-modify-alert.md` returns "# Page Not Found"; the live page is
  `api-reference/trading/trading-alerts/create-alert.md`, which is absent from `llms.txt` and
  so invisible to the index.
- **"Only `>`, `<` and `==` are usable through the gateway" was false** (DOCA-19). It appeared
  in `client.py` and in `docs/ibkr-api-behaviors-reference.md` — twelve lines above that same
  file's table showing those three operators being refused by IBKR with
  `can't recognize fix [>]`. **None of the five documented operators can create an alert**;
  "not blocked by the 403 filter" is not "usable". The standing conclusion is unchanged, only
  the reason a reader would give for it.
- **Two FYI write endpoints contradicted the pages they cite.** `mark_notification_read` sent
  `POST /fyi/notifications/{id}/read`; both of IBKR's documentation families document
  `PUT /fyi/notifications/{notificationId}` with an empty body (API-20). The live test meant to
  cover it accepted success, 400, 404 **and** 423, so it passed whether or not the endpoint
  existed; it is replaced by a local-refusal assertion plus an opt-in live write gated on
  `IBKR_TEST_NOTIFICATION_ID`. `update_delivery_option` conflated two endpoints that share
  neither verb nor parameter style (API-21): `device` is `POST /fyi/deliveryoptions/device`
  with a four-field body, of which two were sent, and `email` is
  `PUT /fyi/deliveryoptions/email?enabled=…`, which a POST-with-body could not reach.
  **Breaking:** `update_delivery_option` now takes `device_name` and `ui_name`, accepts only
  `"device"` or `"email"`, and requires a `device_id` for `"device"`.
- **Invariant 9 held as a claim about three names, not as a property** (SEC-03, SEC-04). It was
  documented as "every path-interpolated identifier passes its regex", had **no test**, and was
  false: an AST enumeration found 36 path interpolations and 10 whose interpolated value was
  never validated — including `get_positions`' page index, in a method that validated its
  account id in the same URL. `tests/security/test_path_identifier_validation.py` now holds the
  property per value, with written exemptions; new validators cover conids, page indices,
  notification ids and the delivery-option allowlist.
  `_resolve_one_reply` applies `_validate_reply_id`, the same check `reply_order` has used
  since 2026-07-11.
- **`_REPLY_ID_RE` is now measured, not inferred** (SEC-11). It was drawn from IBKR's single
  documented example; it has now been checked against **24 reply IDs IBKR actually sent**,
  recovered from the persisted reply logs of real orders placed 2026-09-10/11. All 24 matched,
  and every one was a standard lowercase UUID (8-4-4-4-12) — which the documented example is
  **not**, its third group being six characters. Matching on charset rather than UUID structure
  is what accepts both; tightening it would reject the only example IBKR publishes. Tests pin
  both directions. The IDs are not committed: this repository is public.
- **A failing unread count no longer discards the notification list** (TOOL-12).
  `/fyi/unreadnumber` returned `HTTP 423 {"status":"waiting for reply"}` on four consecutive
  attempts against a healthy gateway while `/fyi/notifications` answered normally; the handler
  called it unguarded. The count now degrades to "unread count unavailable".
- **`ibkr://positions/current` would have stopped carrying positions, silently** (TOOL-11).
  The resource `json.dumps` the client's return and its handler catches every exception, so a
  `Position` reaching it would have produced a successful response reading
  `{"error": "Object of type Position is not JSON serializable"}`. `models.json_default` is
  now passed wherever a response is serialised — **and "wherever" is now a rule read from the
  source, not the sites that happened to break**: `test_every_json_dumps_in_the_tool_layer_can_serialise_a_model`
  fails on any `json.dumps` in `claude_tools.py` or `mcp_server.py` without `default=json_default`
  (25 call sites). `ibkr://accounts` and the `get_alerts` tool had reached the same state on
  this branch a day after TOOL-11 was fixed, because the first fix covered the two sites that
  had broken and the next typed method armed the third.
- **A typed return is a mapping, not a `dict`, and three callers filtered on `isinstance(row,
  dict)`.** Typing `get_futures`, `get_secdef_info` and `get_contract_info` turned 21 futures
  rows into none, made every price report "currency unknown", and dropped the front-month
  `_contract` block — with the unit suite green, because every mock hands its handler a dict.
  Widened to `dict | IBKRResponse`; `tests/claude_tools/test_typed_returns.py` drives the
  affected handlers with models built from the capture. `CLAUDE.md` § Adding a New IBKR
  Endpoint carries both traps as a step. The same two checks in the package's one consumer
  dropped every position, order and fill — API-R6, under *Changed* above.
- **An empty payload did not round-trip (API-R5).** `IBKRResponse` promises `dict(model)` is
  what IBKR sent; for `{}` it answered nine default-valued *field* names, `len()` said 9 and
  `if not response:` flipped to False, because `_payload()` fell back to `model_dump()` on a
  falsy `_raw` and could not tell "IBKR sent `{}`" from "never given a payload". The test is
  `is not None` now; `model_construct()` keeps the fallback.
- **A 2xx with a non-JSON body escaped `IBKRCoreError` (API-15).** The gateway serves an HTML
  page once its session lapses, and `resp.json()` then raised `requests.exceptions.JSONDecodeError`
  straight past the `except IBKRCoreError` every caller is told to write. `client._decode`
  now raises `IBKRAPIError` naming the path and a 400-byte preview; every request helper routes
  through it, `ping` is the one named exemption, and a test fails if a second appears.
- **`modify_price_alert` still offered `tif="DAY"` and could not set an expiry (TOOL-R3).**
  TOOL-02 corrected the vocabulary on `create_price_alert` to IBKR's `GTC`/`GTD` +
  `expire_time` and never reached the modify tool — one fix on one branch of the same body.
  Both tools now share the vocabulary; a modify to `GTD` needs an expiry, from the caller or
  carried over from the alert.
- **`modify_price_alert` and `create_price_alert` say what they cannot do (TOOL-01 closed).**
  Creating or modifying an IBKR alert is not possible through the Client Portal Gateway as
  published — it refuses `>=`/`<=` bodies before IBKR sees them and IBKR refuses the rest —
  and the two descriptions, `README.md`, `docs/tools-reference.md` and the live suite all said
  the tools worked. They now state the block in one phrase, held by a test that also fails the
  day `docs/audits/live-test-log.md` records a passing round trip while the phrase remains.

Four technical indicators disagreed with the definitions they cite. Found by the
2026-09-16 release-readiness audit, which re-derived every one of the 14 against its
source authority instead of checking shapes and bounds. Each divergence below is
measured against a worked example the authority publishes itself — three downloadable
ChartSchool spreadsheets — and every figure is reproducible with
`scripts/audit/indicator_reference_divergence.py` and pinned by
`tests/test_indicators_worked_examples.py`.

**Results computed before this release are not comparable for these indicators.** The
precedent is the 2026-07-07 sortino migration, where pre-migration figures were likewise
accepted as not comparable.

- **`rsi` and `atr`: Wilder smoothing was seeded with the first observation, not the SMA
  of the first `period` values.** `ewm(alpha=1/period, adjust=False)` is a plain EMA
  recursion; Wilder's average is not. Against ChartSchool's published columns RSI was out
  by up to **19.78 points** — bar 15 read 50.75, neutral, where the reference reads 70.53,
  overbought, which is the opposite trading signal — and ATR by up to **22.2%**. Both now
  seed correctly and return NaN through the warm-up instead of printing a value where the
  indicator is undefined; `atr` did so from bar 1. TradingView publishes equivalent Pine
  source that makes the distinction explicit: `pine_rma` seeds `ta.sma(src, length)` while
  `pine_ema` seeds `src`.
- **`bollinger_bands` used the sample standard deviation.** `Series.rolling(n).std()`
  defaults to `ddof=1`; both StockCharts ("StockCharts.com calculates the standard
  deviation for a population") and TradingView (`ta.stdev`'s `biased` defaults to true)
  specify the population form. Every band sat `sqrt(20/19)` = **2.60%** too far from the
  middle at the default period, so every band touch — the signal — was under-reported.
- **`vwap` never reset.** VWAP is defined over a single trading session; this accumulated
  from the first bar of the frame to the last, so on a multi-day intraday frame every
  session carried all the ones before it. It now resets per `anchor` (default `"D"`), and
  raises on a frame with no DatetimeIndex rather than silently running cumulatively.
  `anchor=None` restores the old behaviour explicitly. `add_indicators` reports VWAP only
  for intraday timeframes, because on daily bars it collapses to the bar's typical price —
  "VWAP is not defined for daily, weekly, or monthly periods due to the nature of the
  calculation."
- **`keltner_channels` could not express its own documented default.** The ATR length was
  tied to the EMA length, giving EMA(20) ± 2·ATR(20) where ChartSchool's default triple is
  (20, 2.0, **10**). New `atr_period` argument, defaulting to 10. The two authorities
  genuinely differ here — TradingView's `ta.kc` uses an EMA of true range at the basis
  length — so this one is a documented choice, not a correction.

Verified correct and deliberately left alone: `ema` and `macd` (they match `pine_ema`,
which is what `pinescript.py` emits for TradingView — an SMA seed here would be a wrong
"fix", and a test now guards against it), `stochastic` (the Fast variant, now named in its
docstring), `obv`, `williams_r`, `sma`.

Not one existing test failed when RSI moved by 19.8 points. `tests/test_indicators.py`
asserted shapes and bounds only — `bb_upper >= bb_mid` holds for any non-negative
deviation, so it holds whichever `ddof` you pass — which is the same "control that cannot
fail" pattern this audit found in the live suite and the order-write boundary.

### Fixed
- **`modify_price_alert` sent a body IBKR never asked for, and it read as a create (TOOL-01).**
  The alert-detail response and the create/modify request body are different vocabularies —
  measured live against a real alert: 26 snake_case keys out, 19 camelCase fields expected in,
  and exactly two top-level names (`conditions`, `tif`) in common. The handler posted the
  detail response back with three camelCase keys written on top, so 17 of the 19 documented
  fields were absent by name — `orderId` among them, which is what distinguishes a modify
  from a create. `_alert_detail_to_request` now translates between the shapes, and the
  caller's patch applies to the translated body rather than beside the stale keys.

  Verified live: the translated body posts cleanly and still returns HTTP 403, which
  **eliminates body shape as the cause of the alert-write block** and confirms the `>=`/`<=`
  operator block independently. The owner's alert was unchanged and no duplicate was created.
- **SECURITY.md documented a weaker order-id mitigation than the code implements.** The
  control inventory printed `_ORDER_ID_RE = re.compile(r"^\d+$")` while `client.py`
  compiles `r"^[0-9]+$"`. Python's `\d` matches Unicode decimal digits and `int()` accepts
  them, so the documented pattern admits Arabic-Indic `"١٢٣"` (int reads 123) and mixed
  `"1٢2"` — which int reads as **122**, a different order id than the string appears to
  name. The same file records the fix for that exact gap in its audit log, so it
  contradicted itself, and a reader copying the documented form would have reintroduced it.
  `tests/security/test_documented_controls.py` now fails on drift in either direction;
  it is a documentation-accuracy check, **not** a twelfth invariant.
- **`run_backtest`'s child-exit error blamed the strategy for a caller-side mistake.** The
  sandbox child is started with the `spawn` method, so it re-imports the caller's
  `__main__`; a module-level call re-runs itself in the child and dies with
  `Strategy process exited unexpectedly (exit code 1)`. README's own Backtesting example
  reproduced this when pasted verbatim. The message now names
  `if __name__ == "__main__":` as a possible cause — which matters because `_safe_error`
  shows only `str(exc)`, where Python's own bootstrap guidance does not appear — and the
  example carries the guard.
- **Documentation corrected against the code it describes** (2026-09-16 audit): `docs/README.md`
  stated the gate policy as "re-run for every chained reply", the pre-2026-09-11 rule;
  `README.md` contradicted itself seven lines apart on whether Gate 1 re-prompts;
  `docs/tools-reference.md` documented `search_contract`'s pre-2026-08-05 "JSON array of
  matching contracts" behaviour, which was replaced by resolve-one-or-ask precisely because
  `contracts[0]` for IGV was the Mexican listing; `README.md`'s tool table was missing
  `get_pa_periods` (44 defined, 1 absent); and three documents described the CI dependency
  audit as running "over the full installed tree" when it runs a fresh resolve in
  requirements mode — the distinction that produced this audit's Phase 0 near-miss.
- **Max drawdown ignored any fall that began on the first bar.** `(1 + returns).cumprod()`
  starts the equity curve at the first bar's value, so the starting capital was never a
  peak. Measured:

  | returns | reported | correct |
  |---|---|---|
  | `[-0.50, 0, 0, 0]` | **0.0000** | −0.5000 |
  | `[-0.50, +1.0, 0, 0]` | **0.0000** | −0.5000 |
  | `[-0.10] * 4` | −0.2710 | −0.3439 |

  A strategy that halved on its first bar reported **zero drawdown beside a CAGR of
  −100%**, which cannot both be true. `calmar` returns 0.0 when drawdown is 0.0, so that
  strategy also scored the same Calmar as one that never drew down, and
  `max_drawdown_duration` reported 0 bars under water instead of 4.

  Drawdown is a risk measure and this understated it — the dangerous direction.
  Prepending the initial capital can only raise an early peak, so **every figure computed
  before this fix is understated or exact, never overstated**; 7 stored backtests are
  affected and are not comparable with new ones on this metric.

  Peak *selection* was already correct and is now pinned to Investopedia's published
  worked example (500k → 750k → 400k → 600k → 350k → 800k ⇒ −53.33%, where the interim
  600k peak is not used). That example passes both before and after, which is what makes
  it a usable control.
- **Price alerts could never fire under `--stream` (API-09).** `_stream_loop` subscribed to
  an alert's conid only from inside its `isinstance(item, LiveQuote)` branch. A `LiveQuote`
  is parsed only from an `smd+` frame, and the gateway sends `smd+` only after an
  `smd+{conid}` subscription — so no subscription meant no quote, and no quote meant no
  subscription. The two subscriptions made before the loop are executions and P&L, neither
  of which enters that branch.

  These are local SQLite alerts written by `add_price_alert`, independent of IBKR's own
  alert API (which is separately broken through the gateway), so this was a working feature
  that was silently dead. Reconciliation now runs before the loop and on every message
  regardless of type, and still releases the subscription when an alert is triggered or
  deleted. The loop body had no test at all — `test_stream_loop_retry_on_error` patches
  `_stream_loop` out entirely — which is how this survived; it now has two, and three
  mutants are caught.
- **`EndpointPacer`'s budget is per process; IBKR's limit is per IP (documented, not fixed).**
  Demonstrated on 2026-09-16: a run of short-lived probe scripts against the live gateway,
  each starting with an empty budget, earned HTTP 429 and the documented fifteen-minute
  penalty box although no single process exceeded 50 requests in a minute. A pytest run, a
  script and an MCP server are three processes on one IP, so this is how the package is
  normally used. Closing it needs cross-process state and has not been done; the limitation
  is now stated in `rate_limiter.py` and `docs/gateway-auth-reference.md`, with the
  practical rule: do not run live suites concurrently.
- **`direction=1` was documented as universally broken; it is instrument-specific.** The
  original conid-756733 measurement reproduced exactly, so IBKR changed nothing — but the
  rule had been generalised from one instrument. Re-measured across six: AAPL, MSFT, NVDA
  and IWM return proper forward windows; SPY and QQQ return HTTP 500 in every anchor/period
  combination tried. It is neither security type nor exchange — IWM and SPY are both ARCA
  ETFs. No code path is affected: `get_market_history_paginated` sends `direction=-1`,
  which worked on all six.
- **De-duplication in `get_market_history_paginated` had no real test.** Live chunk seams do
  not overlap (`5d/5min`: 299 bars from the chunks, 299 unique), so the live suite cannot
  exercise it, and in the unit suite a mutant removing it was caught only by accident — its
  early return also skipped an unrelated API-02 assertion. A test that forces an overlapping
  seam now kills both the de-dup and sort-order mutants.
- **A wide intraday history request returned a short answer and only logged it (API-02).**
  `get_market_history_paginated` stops at `_MAX_CHUNKS = 120`; past that it returned a
  well-formed result covering less than asked, announced by a `log.warning` that reaches no
  caller, no model and no cache.

  Verified live 2026-09-16 on AAPL: `1y`/`5min` hit the guard at exactly 120 chunks and
  returned **9,344 bars covering 174 of 365 days — 47.7%**. A backtest labelled "1 year"
  that silently saw under six months draws a conclusion about a period it never had. The
  control in the same session, `90d`/`1min`, finished in 62 chunks at 100.2% coverage and
  correctly carried no warning.

  The response now carries `ibkr_core_warning` naming the period requested, the guard, and
  the date actually reached. **`fetch_market_data` refuses to cache a flagged result**,
  which is the half that mattered: the Drive cache is shared across machines and keyed by
  (symbol, timeframe, period, end), so a partial window stored under `1y` answers every
  later request for a year as though complete — the same persistence that made the
  2026-08-05 `startTime` incident require a cache purge rather than just a code fix.
- **The per-request SSRF guard could raise from its own failure path, intermittently
  killing a crawl.** When a page tears down mid-request, Playwright resolves the
  outstanding route itself; `route.fetch` then raises, the handler's `except` branch called
  `route.abort()`, and abort raised `Route.abort: Route is already handled!` — *from inside
  the except block*, where nothing catches it. It escaped `_reject_private_requests` and
  Playwright re-raised it at teardown as `Browser.close: Route.abort: Route is already
  handled!`.

  This was the intermittent live failure first seen on 2026-09-16 (1 run in 5) and recorded
  then as unidentified, and **it was introduced by that same day's redirect fix** in this
  module. Captured in a full integration sweep by `test_crawl_site_saves_pages_to_drive`.
  Every abort is now best-effort (`_abort_quietly`), logging at debug rather than swallowing
  silently. The SSRF property is unchanged: host checks run before anything is fetched or
  served, so a request that reaches an abort has never been fulfilled. A guard whose failure
  path can itself throw is not a guard.

### Added
- **Five live market-data regression tests** (`tests/test_client_live.py`). API-01 was graded
  Critical and verified only against a stub; a stub encodes what we believe the endpoint does
  and cannot discover the belief is wrong, which is how API-01 happened. These assert the
  properties against the endpoint: the 1000-point cap, that pagination recovers what the cap
  drops (raw 1000 vs paginated 3534, zero lost), bar-size fidelity, that instruments which
  reject `direction=1` still paginate, and that an uppercase period is normalised before it
  reaches IBKR. Reproducible standalone via `scripts/audit/market_data_live_evidence.py`.
- **`rate_limiter.EndpointPacer` — requests are now paced before they are sent.** The module
  was named for pacing and three documents described it as doing token-bucket pacing; it only
  ever retried a 429 after earning one (audit finding API-04). That was not academic.
  Measured live against the gateway on 2026-09-16, `get_market_history_paginated` issued chunk
  requests at **284 per minute** against a published ceiling of 50, and its 120-chunk runaway
  guard would have completed in **~25 seconds** — 2.4x a minute's allowance inside half a
  minute. IBKR answers that with HTTP 429 and a **fifteen-minute penalty box on the IP that
  applies to every endpoint**, against a reactive retry budget of 1 + 2 + 4 = 7 seconds.

  A sliding window per endpoint, wired into every call site through `with_retry(..., path=)`.
  Spaced-out usage never waits. **Bounded by `_MAX_PACING_WAIT` (65 s)**: the 1-req/15-minutes
  endpoints would otherwise block a tool call for 900 s, which is worse than the 429 being
  avoided, and failing outright would break a call that succeeds today — past the cap it warns,
  naming the endpoint and how early the call is, and sends it. Exercised live: the `/pa/transactions`
  warning fired during the integration run and the test passed.
- `analytics.is_intraday_timeframe` — shares `periods_for_timeframe`'s bar-size vocabulary
  and parsing, so the two cannot disagree about what `1m` means (a month, in IBKR notation).
- `indicators.true_range` — True Range as a public function, shared with `atr` so the two
  cannot drift apart.

### Changed
- **`get_live_orders` / `get_orders_raw` read first and prime only on an empty result.** Both
  sent `/iserver/account/orders?force=true` before **every** read, spending two slots of a
  1-req/5-secs endpoint to answer one question. The warmup is real — a fresh brokerage session's
  first read returns an empty array — but it is a **per-session** need that was being paid
  **per call**, and the sibling `get_trades` already handled the identical warmup on
  `/iserver/account/trades` by reading first and retrying on empty.

  Measured live 2026-09-16 on a warm session: three consecutive plain reads, with no
  `force=true` ahead of them, each returned the open order. With pacing enforced,
  `get_live_orders()` went from **5.17 s to 0.35 s**, and from 10.07 s to ~5.0 s when called
  twice back to back — the residue being the published limit itself, which no implementation
  can go under. A cold session still primes; that path is tested in both directions.
- **The per-endpoint rate-limit table moved out of prose and into `rate_limiter.ENDPOINT_LIMITS`.**
  IBKR changed `/iserver/marketdata/history` from "5 concurrent requests" to "10 req/sec or 50
  req/min" at the 2026-08 documentation move, and the link-repointing pass updated the citation
  URL without re-reading the page behind it — leaving a wrong value with a correct-looking source
  beside it (audit finding API-03). Re-read and diffed row by row: **25 of 26 rows agreed and
  that one did not**. There is now one executable table and deliberately no second table in
  prose. (This entry claimed "a test that fails if a second copy reappears"; no such test
  exists — the per-tool one-liners in `docs/tools-reference.md` and `docs/api-reference.md`
  are checked by reading, and the history endpoint's still said "5 concurrent" in both, and
  in `client.py`, until 2026-09-17.)
- `get_market_snapshot`: the price fields reach the model **by name** (`last`, `bid`, `ask`,
  `high`, `low`, `change`, `change_pct`, `volume`, `volume_raw`) from the package's one map,
  `streaming.SNAPSHOT_FIELD_NAMES`; IBKR's numeric codes and server bookkeeping (`server_id`,
  `6119`, `conidEx`, `_updated`, `6509`, `55`) are no longer in the result. Live 2026-09-11 the
  model read `71`/`70` as bid/ask and `84`/`86` as the day's low/high and reasoned about a
  spread that did not exist (claudia_ui gap #52).
- `cancel_order` logs `Gate 1: granted for cancel:<id>` like the place and modify chains, so the
  server log witnesses every fingerprint (2026-09-11: the coverage matrix showed 8 of 12).
- Gate 2 dialogs (claudia_ui gap #42, 2026-09-11): the order detail is rendered in the
  accessory view with **values bold** and labels regular, above the disclaimer, above the
  banner — the reading order the dialog always had — with heights measured so long rows
  wrap; the MODIFY ORDER banner takes the order's colour (green buy / red sell, as IB does);
  a futures price row carries no currency (it is index points — the money is the
  multiplied total).
- `SECURITY.md` §Gate 1 corrected (claudia_ui gap #48): the policy is
  `LAPolicyDeviceOwnerAuthentication` with the device-password fallback, as the code has
  always had it — not biometrics-only; and Gate 1 is documented as once per order write.
- Gate 2: the modify and cancel dialogs render the same typed rows as the place dialog
  (Account / Action / Symbol / Quantity / Order Type / Price / Stop / TIF / Outside RTH /
  Total) plus `Order ID`, a `Changes` row (`<field> <previous> → <new>`, from `_changes`) and
  `Currently at IBKR` (from `_current_description`); raw body keys, nulls and the reason
  blob are gone (claudia_ui gap #40, 2026-09-10). A stop-limit's `auxPrice` now shows as
  its own `Stop` row on every dialog.
- `IBKRClient.modify_order` strips `_`-prefixed display keys before the POST, as
  `place_order` always did.
- **`search_contract` resolves a ticker to exactly ONE listing, with its currency — or asks which one was meant** (2026-08-05). It used to return every match `/iserver/secdef/search` produced, in that endpoint's undocumented order, while its own description told the model to *"use this to discover conids before calling tools that require one"*. Measured live: `contracts[0]` for **IGV was the Mexican listing** (conid 325209548, MEXI), with US/BATS 12658199 second. The consuming app's order path already refused symbol-only proposals, so placement was structurally safe — but the model was still being handed a menu whose first row was the wrong country.

  **Ranking the rows US-first and tagging them `_is_us` was built, measured, and then rejected.** It made the right answer easier to pick but still left the *pick* to the model, so correctness depended on the model reading a flag rather than on the code — the same weakness the original had. A list of plausible conids is the ambiguity, not a service.

  STK now delegates to `_resolve_stock_conid`, the resolver `get_market_snapshot` and `get_contract_info` already use, so there is **one** definition of "which listing did they mean" in this package instead of two that can drift. Three outcomes, none a guess: exactly one US listing (or one matching an explicit `exchange`) returns `{conid, currency, exchange}`; several or none returns the resolver's question naming every candidate **with no conid in it to lift**; IND/BOND keep the raw passthrough, because `/trsrv/stocks` is stocks-only and pretending otherwise would be a guess. A new `exchange` input answers the tool's own question — `IGV` resolves to 12658199/USD, `IGV` + `MEXI` to 325209548/**MXN**, both live-verified, and the currency is carried by `_Resolved` so it cannot be dropped on the way out.

  **The description was also wrong about the payload**: it advertised `exchange` and `currency`, and `/iserver/secdef/search` returns neither — no currency field at all, the exchange only as `description` and inside `sections`. Currency is precisely what separates a US listing from its foreign twin, so a caller trusting that promise read `None` at the worst possible moment. `client.search_contract`'s docstring claimed the same two keys and is corrected.

  **One defect found by running it rather than testing it**, and worth keeping even though the code it applied to is gone: an earlier build required an `isUS` verdict for every returned row and so did nothing at all for **AAPL and VOD** (4 of 5 rows covered for both). The uncovered row is conid **2147483647** (INT_MAX) — a *"Corporate Fixed Income"* aggregate with a null symbol and a BOND-only section, documented under bonds, which `/trsrv/stocks` rightly does not know because it is not a stock. IGV has no such row, which is why the first live check looked like a pass. Delegation removes the whole class: `/iserver/secdef/search` is no longer consulted for STK.

  845 tests, both design guarantees mutation-verified (resolving the ambiguous case instead of asking, and dropping the currency, each fail their intended test). Sources: [security-stocks-by-symbol](https://ibkrcampus.com/docs/web-api/v1/endpoints/contract/security-stocks-by-symbol.md) (`isUS` — *"States whether the contract is hosted in the United States or not"*), [search-contract-by-symbol](https://ibkrcampus.com/docs/web-api/v1/endpoints/contract/search-contract-by-symbol.md) (no currency field; ordering undocumented). Both read 2026-08-05.

- **The web scraper is now four tools with one job each and no fallback between them** (2026-07-30). Anything that takes a URL goes to the free local browser; Firecrawl keeps only whole-web search, the one thing the browser cannot do. `firecrawl_search` finds pages anywhere, `search_site` finds pages on one site, `crawl_site` archives a site to Drive, `fetch_page` reads one page. The first two return URLs; the last two return text.

  **The two-rung ladder was deleted because its premise was backwards.** It ran the paid engine first and fell back to the free one. Measured on the same URLs minutes apart: local returned 17,364 B in 1.2 s where Firecrawl returned 14,341 B in 16.8 s, and 8,786 B in 1.3 s against 5,515 B in 13.2 s — bigger, ~10× faster, free. Roughly 900 lines of arbitration went with it (`_merge_pages`, `_assess_fallback_need`, `_finalize_fallback_result`, `_scrape_with_fallback`, `_apply_crawl4ai_fallback_batch`, `_crawl4ai_root_scrape`, `_handle_firecrawl_crawl`), plus 330 lines of Firecrawl crawl machinery — job start, the 5 s polling loop, `next` pagination and its three termination guards. Net across the refactor: ~1,100 insertions against ~2,000 deletions.

  **The scraper no longer calls the Anthropic API at all.** `judge_completeness_llm` was the single documented exception to "ClaudeToolkit is the only layer that talks to Anthropic", and invisible to a host app's own token accounting. It is not better-guarded; with one engine per job there is nothing for a model to arbitrate.

  `WebDocsStore` is untouched — all 303 lines, the same `web_docs/` Drive layout, the same 48h manifest cache, the same slug-collision handling. It never referenced `FirecrawlClient` in code, only in docstrings, which is what let `crawl_site` slot in beneath it as a drop-in rather than a migration.

- **`firecrawl_search` finds without reading.** It used to fan out up to five concurrent local browsers to re-fetch every result, because Firecrawl's extraction was the only thing between the model and the page. It now returns URLs, titles and a ~400-character snippet, and points at `fetch_page`. Removing the extraction step is also what makes the search/read split legible to the model.

### Added
- **`search_site` — BM25-ranked page discovery within one domain.** Free: Crawl4AI's `AsyncUrlSeeder` over public sitemaps and the Common Crawl index, scored against each page's extracted `<head>`. ~5 s for 87 URLs. Two findings only a live run produced, both now load-bearing. **`extract_head=True` is mandatory, not a default** — with it 87 of 87 URLs are scored; without it *zero* are and the list is sitemap order. The vendor's own documented example omits the flag, so copying it yields something that looks like ranked search and is not. **A non-matching query scores 0.5, not 0.0** — the first live run answered "zzzq nonexistent topic xyzzy" with ten confidently-ranked pages (Privacy Policy, Contributing Guide, home page), every one at exactly 0.500, because BM25 gives every page a neutral score when no term overlaps. The unit tests had mocked a miss as 0.0: a mock weaker than its dependency, the same failure mode that let `create_profile` ship having never run. "Nothing matched" is now detected as a completely flat distribution, which the vendor's own `score_threshold` cannot express (0.51 empties the nonsense query but also discards genuine 0.400 hits).
- **`crawl_site` — archive a site with the local browser.** Breadth-first, same-host only (`include_external=False`, a safety property: it stops a hostile page walking the crawler onto another host), into the existing `WebDocsStore`. Works on sites behind a login, which the paid rung could not do at all. Two more live-only findings: **the strategy returns the root URL twice**, depth 0 and depth 1 byte-identical, which would make `save_crawl` write one file but record two manifest entries — found by probing the real API before writing the function. And **an error page is still a page**: crawling `docs.crawl4ai.com/core/` returned one 44-byte nginx `403 Forbidden` (that path is a directory prefix) and the handler reported "Crawl complete: saved 1 page(s)" while filing it into the research archive. That is the third instance of this trap here, after "saved 0 page(s)" reported as success and `fetch_page`'s "(1 B)" reading like a short page. It now refuses to save when every page grades `fallback`, and quotes the offending text.
- **`fetch_page` — a single-URL browser fetch tool** (44 tools total, 46 via the MCP server). Until now the only way to read one known URL was `firecrawl_crawl` against it, which archives up to 50 pages to Drive to answer a question about one — and which cannot open a paywall at all, because Crawl4AI was reachable only as a fallback *underneath* a Firecrawl attempt. `fetch_page` goes straight to the local browser: it finds a saved login profile by domain, states in its reply whether one was used, and returns the full article instead of the subscription stub. This is the piece that makes the paywalled-site capability (`docs/web-scraper-reference.md` §6) actually reachable; everything else — profile lookup, paywall detection, the `create-profile` CLI — was already built and tested. SSRF-validated before the browser is constructed, and degrades to a message (not a traceback) when the `[scraper]` extra is absent, the browser crashes, or the page comes back empty.

### Removed
- **The Crawl4AI Cloud rung** (`crawl4ai_cloud.py`, 432 lines, 37 tests, added earlier the same day). The recovery ladder is two rungs again: Firecrawl → local Crawl4AI. It bought nothing the local browser did not already do — on the only real block ever observed (2026-07-02, IBKR/Akamai) the free local rung won with 144,125 chars, so the paid rung addressed a failure mode never once seen. It also could not serve the requirement that motivated Crawl4AI in the first place: opening a paywall through Cloud would mean uploading a logged-in WSJ/FT session to a third party, and the vendor's own SDK does not even wrap that endpoint. `Config.crawl4ai_api_key`/`crawl4ai_api_url` and the `crawl4ai-cloud-sdk` dependency go with it; `Config.crawl4ai_profiles_dir` (the near-identically-named *paywall* setting) is unaffected. Findings from the live API — four vendor-doc errors and a response field that misreports its own billing — are preserved in `docs/web-scraper-reference.md` §5.1 as evidence for the standing "a published reference is a claim, not evidence" rule.

### Fixed
- **The crawl ladder's root rescue discarded Firecrawl's pages instead of adding to them.** `_handle_firecrawl_crawl` did `pages = root_pages` whenever the local rung's single root page outweighed everything Firecrawl returned. That honored the documented promise ("a fallback can never shrink what Firecrawl already returned") bytewise while breaking it page-wise: three genuinely complete ~1.5 KB documentation pages measure under the 5 KB bar, so a larger root scrape archived one page to Drive and silently dropped the other three. The rescue now merges by URL (`_merge_pages`), larger markdown winning when both rungs return the same URL, so it can only ever add. Because merging cannot cost anything, the rung no longer has to win outright to be used, and the `Source:` line names both rungs when both contributed. Regression tests: `test_root_rescue_keeps_firecrawls_pages_instead_of_replacing_them`, `test_root_rescue_prefers_the_larger_markdown_for_a_duplicated_url`, `test_local_rung_does_not_replace_a_larger_firecrawl_result`.
- **`fetch_page`'s tool description promised the model something false.** It named WSJ among the paywalled sites that "return the full article instead of the subscription stub". Re-measured 2026-07-30 with a real saved WSJ profile in place: `wsj.com` returns 1 B at HTTP 401 ("Blocked by anti-bot protection: DataDome captcha") headless *or* visible, with the profile *or* without — the block precedes authentication, so no login can move it. The description now says a saved profile is needed, names `wsj.com` as confirmed-blocked, and tells the model to report the block rather than retry or claim the page was read. `docs/web-scraper-reference.md` §6 carries the full status, and `ft.com` (59,455 B, HTTP 200, no profile) is identified as the host to prove the paywall path on.
- `FirecrawlClient.search()`/`.crawl()` were annotated `-> list[dict[str, str]]`, but both methods' own docstrings already documented a `"metadata": dict` field returned alongside the `str` fields — the annotation didn't match the method's own contract. Widened to `list[dict[str, Any]]` (4 sites in `web_scraper.py`); no behavior change, Python never enforced the narrower type at runtime. Found during the 2026-07-22 code-quality audit — see `docs/audits/2026-07-22-code-quality-audit.md`.
- `get_account_summary` no longer claims `/portfolio/{accountId}/summary` carries P&L fields — that endpoint's ~90-key response never includes `unrealizedpnl`/`realizedpnl` (live-verified 2026-07-17, confirmed against official docs); the tool description and formatter now point to `get_ledger`/`get_pnl` instead. See `docs/plans/2026-07-17-account-pnl-display-fixes.md` in the sibling `claudia_ui` repo.
- `get_pnl` (`/iserver/account/pnl/partitioned`) returned an empty `{"upnl": {}}` on a cold gateway session — even with open positions and real P&L — until something subscribed to the `spl` WebSocket topic at least once (live-verified 2026-07-17; same undocumented warm-up class as `/iserver/marketdata/snapshot`). `_get_pnl` now self-primes: on an empty first response it does a best-effort `spl` subscribe/unsubscribe touch and retries once, never raising on failure.
- Backtest sandbox strategy code that timed out (e.g. `while True: pass`) survived the 10-second timeout indefinitely in an orphaned `ThreadPoolExecutor` thread — `Future.cancel()` cannot stop a thread already executing. Worse, `concurrent.futures.thread` registers a non-daemon-thread join in its interpreter-shutdown hook, so a host process that ever hit this path could hang indefinitely on exit. The sandbox now runs strategy code in an isolated `multiprocessing.Process`, with a daemon watchdog thread that force-kills the child (SIGTERM, then SIGKILL after a grace period) if the timeout elapses — a real OS process can be forcibly stopped, unlike a thread. `run_backtest()`'s public signature and exception contract are unchanged. Full mechanism, including why `concurrent.futures.thread`'s shutdown hook could hang the host and why killing the child is what unblocks the parent's pipe read: `docs/plans/archive/infrastructure/2026-07-15-backtest-sandbox-subprocess-isolation-design.md`.

### Changed
- `[tool.mypy]` now sets `files = ["ibkr_core_mcp", "tests"]` — `tests/` (39 modules, 747 tests) had never actually been type-checked by CI or locally, only `ibkr_core_mcp/` was. A narrow `tests.*` override relaxes `disallow_untyped_defs`/`disallow_incomplete_defs`/`disallow_untyped_calls` (this codebase's tests have zero signature annotations by established convention) while every other `strict` check, including body-level `check_untyped_defs`, stays on. Surfaced 183 real findings across 12 test files, all fixed; CI's `mypy` step updated to match. Full inventory and triage: `docs/audits/2026-07-22-code-quality-audit.md`.

---

## [1.2.2] — 2026-07-15

### Fixed
- Dev `.venv` was accidentally built on Python 3.14 (Homebrew never had 3.11 installed on this machine) — reverted to 3.11; `requires-python` now pins `>=3.11,<3.14` and rejects 3.14 interpreters at install time, matching the `3.11`–`3.13` classifiers already declared. No 3.14-specific code existed in the package itself; this is a guardrail against future silent drift, not a functional-incompatibility fix.
- `websockets` moved from the `[server]` optional extra into base `dependencies` — `IBKRWebSocket`/`AlertManager` are exported from the package's top-level `__init__.py` as core public API, not server-only functionality, but their sole dependency was gated behind an extra alongside `mcp`/`starlette`/`uvicorn` (which remain server-only — they're used exclusively by the standalone `mcp_server.py` entry point). Consumers that `import IBKRWebSocket` directly without running the MCP server previously got a silent `ModuleNotFoundError` at runtime instead of an install-time failure.

---

## [1.2.1] — 2026-07-14

### Fixed
- `docs/api-usage-examples.md`: two print statements used `:.1f}%` instead of `:.1%` for `max_drawdown` (a negative fraction), which would silently print a 30% drawdown as "-0.3%"; the Portfolio Analytics 1-minute-bar example passed `periods=1440` (minutes/day) instead of `98280` (bars/year), mis-annualizing Sharpe/Sortino/CAGR/Calmar by ~68x

---

## [1.2.0] — 2026-07-14

### Added
- Firecrawl requests now retry on 429/408/5xx with Retry-After-aware exponential backoff (search, crawl job-start, crawl polling)
- `firecrawl_crawl` checks a Drive read-cache (<48h) before re-fetching a previously-archived URL

### Fixed
- `get_pa_transactions` was sending IBKR the wrong request body (a period string instead of a resolved conid) — redesigned to take `symbol`/`sec_type`/`currency`/`days`, matching `client.py`'s real signature
- `FirecrawlClient.crawl()` now follows the `"next"` pagination cursor — crawls whose result exceeded 10MB were silently truncated to the first chunk; retry loop bounded
- `_scrape_with_fallback`'s "Crawl4AI fallback used" reporting no longer overcounts — it now returns an explicit `used_fallback` flag instead of inferring from a non-empty note; `WebDocsStore.save_crawl` disambiguates filenames that collide after slugifying (e.g. `/a-b` vs `/a_b`)
- `gdrive_auth.load_or_refresh_credentials()` docstring promises it never raises, but an uncaught `RefreshError` from a revoked/expired token could propagate anyway — now caught and treated as no-credentials, matching the documented contract
- `pyproject.toml`'s `version` field was never bumped for the `v1.1.0` tag (stayed at `1.0.0`) — since `__version__` is derived via `importlib.metadata`, any `v1.1.0` install silently self-reported `1.0.0`. Corrected to `1.2.0` here; that stale `v1.1.0` tag itself is left as-is rather than rewritten.

---

## [1.1.0] — 2026-07-12

### Added
- Crawl4AI fallback (`local_browser.py`) for incomplete/paywalled Firecrawl results, gated by an LLM completeness check
- WebSocket `str` (trades) and `spl` (P&L) topics added to `IBKRWebSocket`
- `IBKRClient.place_order_and_confirm()` / `modify_order_and_confirm()` — loop Gate 1 (Touch ID) + Gate 2 (dialog showing the real IBKR reply text) across a chained-reply sequence until a terminal order state is reached
- `cancel_order()` gained an optional `order_details` param so Gate 2's cancel dialog shows full order details instead of just the order ID
- Futures support (STK/FUT/FOP) added to order staging
- `client.get_orders_raw()` / `get_pa_periods_raw()` made public — removes the last private `client._get`/`client._post` reach-ins from `claude_tools.py`
- `get_option_chain` reimplemented via the documented `secdef/search` → `secdef/strikes` flow

### Fixed
- SSRF guard closes DNS-rebinding and open-redirect gaps in the Crawl4AI fallback path
- `preview_order` gains `stop_price`/`sec_type` schema fields with correct `price`/`auxPrice` mapping for STP/STOP_LIMIT orders (previously a live HTTP 500 for any stop order)
- `get_option_strikes` read a nonexistent `'strike'` key and claimed the wrong month format (`'JAN2026'` vs IBKR's actual `'JAN26'`)
- `get_pnl` response shape corrected to match IBKR's documented `/iserver/account/pnl/partitioned` format; `create_price_alert`'s advertised FUT/OPT/FX support was unreachable and now resolves through the same conid-resolution path as market data
- `get_live_orders`/`diagnose_orders` checked `orderRef`/`cOID` instead of IBKR's real `order_ref` field — every order, including ClaudIA's own, fell through to an unreliable `clientId` check and was mislabeled EXTERNAL
- Chained order-reply confirmations (e.g. price-band %, no-market-data, mandatory-cap-price warnings) now auto-resolve through Gate 1 + Gate 2 instead of requiring manual `reply_order()` calls per step; the reply dialog shows the real IBKR warning text (HTML-stripped) instead of just a reply ID
- `run_backtest` sandbox errors now surface the real exception type and message (plus available DataFrame columns and the `signal` contract) instead of a redacted "strategy runtime error" — the LLM can no longer self-correct from a blanked message
- `get_analytics` annualizes by the request's actual timeframe instead of always assuming daily bars
- Flex `_get_statement` no longer swallows a `Warn`/error-1019 response as if it were a valid (empty) statement
- `get_market_history` period/bar values are lowercased before the request — IBKR silently mis-serves uppercase periods (e.g. `'6M'` returned ~4 months of data, not 6) and the tool schema itself had been teaching the LLM the wrong case
- `get_trades()` auto-retries an empty first response once — `/iserver/account/trades` has the same two-call subscription warmup as `/iserver/account/orders`; a prior "mobile fills missing" observation was this warmup, not an origin filter
- False "DATA STALE" warning on Flex sync no longer fires on ordinary T+1 lag (newest trade == yesterday); threshold now requires 2+ trading days with no new data
- `_create_alert` correctly detects a 403 response returned as toolkit text (the internal `except IBKRAPIError` branch never fired, since `ClaudeToolkit.execute()` already converts it to text)
- Gate 1 Touch ID policy corrected in-code and in docs to `LAPolicyDeviceOwnerAuthentication` (biometric with system-password fallback, not biometric-only)

### Security
- 5 GitHub CodeQL alerts resolved: least-privilege `permissions: contents: read` added to the CI test job; 3 `py/incomplete-url-substring-sanitization` false positives replaced with structural checks or suppressed with justification
- `DataFrame.eval`/`.query` blocked in the backtest sandbox — both run pandas' own expression engine outside `RestrictedPython`'s AST guards and could reach `sys.modules['os']` for RCE
- `order_id`/`alert_id`/`reply_id` now validated against strict regexes before URL construction — `delete_alert(alert_id="../order/<id>")` previously normalized to `cancel_order`'s exact URL, bypassing Touch ID and the confirmation dialog on live order cancellation
- `_ORDER_ID_RE` tightened from Unicode `\d` (accepted non-ASCII digit code points) to an explicit `[0-9]` class
- Gateway Docker container now binds to `127.0.0.1` explicitly — the prior `-p {port}:{port}` form published on all host interfaces by Docker's default behavior, not loopback-only as documented
- Gateway `conf.yaml` IP allowlist scoped from `192.*`/`172.*` (which matched the full `/8` blocks, including public IPv4 space) to the actual RFC 1918 ranges
- SSRF guard (`scrape_fallback.is_private_host`) now resolves both A and AAAA records via `getaddrinfo` — an IPv6-only private host previously bypassed the guard entirely via `gethostbyname`'s IPv4-only resolution
- `import_flex_file`'s path-boundary check switched from `str.startswith()` to `Path.is_relative_to()` — a sibling directory whose name was a superstring of `.ibkr_core` (e.g. `.ibkr_core_evil`) previously passed the allowlist

### Changed
- `analytics.sortino` migrated to the canonical target-downside-deviation form (Sortino's own definition, computed over all observations, not just below-target ones) — pre-migration Sortino figures are not directly comparable to figures produced after this change
- `claude_tools.py` full audit (design decisions D1–D5): several tool descriptions and behaviors corrected across the 42-tool set

---

## [1.0.0] — 2026-06-27

### Fixed
- `analytics.full_report()` hardcoded `periods=252` — now accepts `periods: int = 252` kwarg; intraday callers now get correct annualised Sharpe/Sortino/Calmar/CAGR
- `ClaudeToolkit.execute()` return type corrected to `tuple[str, None]` — was documented as returning an optional plotly figure but always returned `None`; second element reserved for future figure support
- mypy: 14 type errors resolved across 5 files (see below)
  - Missing `Path` import in `cache.py`
  - Missing `log` logger in `flex_query.py`
  - Bare `dict` / `list[dict]` annotations upgraded to fully typed equivalents
  - `conid` passed as `str` where `int` expected in two `ClaudeToolkit` handlers
  - Untyped lambda replaced with typed `def _has_prices(...)` in market snapshot handler
  - `Credentials.from_authorized_user_file` suppressed with `# type: ignore[no-untyped-call]` (third-party stub gap)
  - `save_crawl` return type narrowed; Drive file IDs wrapped in `str()`
- `__version__` now derived from `importlib.metadata` — single source of truth is `pyproject.toml`; eliminates drift between `__init__.py` and `pyproject.toml`

### Added
- Firecrawl web scraper integration: `firecrawl_search` and `firecrawl_crawl` Claude tools, `FirecrawlClient`, `WebDocsStore` with Drive persistence
- `SQLiteStore.get_market_calendar_context()` — NYSE + CME trading calendar for LLM context-aware scheduling
- `get_market_calendar_context`, `FirecrawlError`, `WebDocsStoreError` exported from `__init__.py`
- SSRF guard on `firecrawl_crawl` — only `https://` URLs with public hostnames accepted
- 484 unit tests (46 new ClaudeToolkit handler tests, 13 GDriveCache Drive path tests)
- Source: URLs on all IBKR Client Portal API docstrings
- `Field(description=...)` on all aliased Pydantic model fields — IDE autocomplete and `model.model_fields` expose IBKR wire-format field names
- `AuthStrategy` Protocol exported from `ibkr_core_mcp.__init__`
- `py.typed` registered in `[tool.setuptools.package-data]`
- Complete IBKR Flex error code table (21 official codes) in `flex_query.py`
- Docstrings with official IBKR CP API source citations on all 76 `IBKRClient` public methods
- Optional `start_date` / `end_date` parameters added to `FlexQueryClient.fetch_trades()`

### Changed
- `plotly` removed from package dependencies — was never used
- Dead HMDS code removed from `client.py`
- `_BROWSER_LOADERS` dict removed from `auth.py` — was mapping each name to itself

### Security
- `store._apply_filters` `time_col` parameter validated against allowlist before SQL interpolation
- Silent exception swallowing replaced with `log.warning(...)` in `flex_query.py` and `claude_tools._run_backtest`
- `WebDocsStore._get_service()` token file written with `0o600` permissions

---

## [Unreleased — earlier]

### Added
- `py.typed` registered in `[tool.setuptools.package-data]`
- Docs-first principle established: all external API behavior must be verified against official documentation before implementation; reference URLs added to `CLAUDE.md`, `README.md`, and inline comments
- Complete IBKR Flex error code table (21 official codes) in `flex_query.py`, sourced from https://www.ibkrguides.com/clientportal/performanceandstatements/flex3error.htm
- `with_retry()` docstring cites official IBKR rate limit policy and documents Retry-After behavior
- Optional `start_date` / `end_date` parameters (`fd` / `td`) added to `FlexQueryClient.fetch_trades()` for date-range overrides
- `_validate_flex_date()` helper in `flex_query.py` enforces YYYYMMDD format

### Fixed
- `ping()` try/except split so `tickle()` errors are no longer silently swallowed
- Drive `market_data/` folder discovery now sorts by `createdTime asc`; warns when duplicates exist
- Account ID regex unified: both `client.py` and `claude_tools.py` now enforce `^[A-Z0-9]{4,12}$`
- `py.typed` moved into `ibkr_core_mcp/` package directory (was at repo root — invisible to pip consumers)
- OS classifiers expanded: Linux and Windows added alongside macOS
- README: `--streaming` flag corrected to `--stream`, git+ install form, model ID updated
- **Flex Web Service endpoint** corrected from `gdcdyn.interactivebrokers.com` to `ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/` — wrong from day one
- **Required `User-Agent: Python/3` header** added to all Flex requests
- **Flex error 1001** correctly documented as transient generation failure (not rate limit)

---

## [0.4.0] — 2026-06-10

### Added
- **MCP server** (`ibkr_core_mcp.mcp_server`): 33 tools + 2 MCP-only alert tools + 3 resources; supports stdio and HTTP/SSE transports
- `--stream` flag for MCP server: enables WebSocket live quotes and price alert delivery
- **Streaming** (`streaming.py`): `IBKRWebSocket`, `LiveQuote` dataclass, `AlertManager`
- Price alerts persisted to SQLite (`price_alerts` table); `add_price_alert` / `get_price_alerts` MCP tools
- `sync_flex_trades` Claude tool for pulling full historical trade history via Flex Query
- `FlexQueryClient` hardens datetime parsing, URL validation, and type annotations
- Drive layout: `market_data/` subfolder auto-created inside `GOOGLE_DRIVE_FOLDER_ID`; `db/` subfolder for claudia.db
- `IBKRWebSocket` localhost guard — refuses non-localhost URLs at connect time
- 170 unit tests passing

### Security
- Full security audit (2026-05-25): all Critical/High/Medium findings resolved
- `SECURITY.md` added with responsible disclosure policy and threat model

---

## [0.3.0] — 2026-05-28

### Added
- **Touch ID gate** (`human_auth.py`): `require_touch_id()` via `pyobjc-framework-LocalAuthentication`; fingerprint-only, no password fallback, 60 s timeout
- **Confirmation dialogs** (`order_confirm.py`): tkinter modal for place/modify/cancel/reply; mouse click required, Enter key does not confirm
- Two-gate enforcement on all order write methods: `place_order`, `modify_order`, `cancel_order`, `reply_order`
- `HumanAuthError` exception exported from public surface
- Read-only endpoints explicitly ungated: `get_order_preview`, `get_live_orders`, `get_order_status`, alert endpoints

### Security
- Order write path requires fingerprint + visual confirmation before any IBKR network call
- `CLAUDE.md` security section documents two-gate architecture and contributor rules

---

## [0.2.0] — 2026-05-22

### Added
- **Technical indicators** (`indicators.py`): 14 pure-function indicators — SMA, EMA, RSI, MACD, Bollinger Bands, ATR, Stochastic, Williams %R, Keltner Channels, VWAP, OBV, Volume SMA, Volume Ratio; `add_all()` convenience
- **Portfolio analytics** (`analytics.py`): Sharpe, Sortino, Calmar, CAGR, max drawdown, max drawdown duration, win rate, profit factor, avg win/loss ratio, `full_report()`
- **Backtesting sandbox** (`backtest.py`): `RestrictedPython` executor; no network, no file I/O, no `os` access; `BacktestResult` dataclass
- **PineScript generation** (`pinescript.py`): v5 strategy and indicator scripts from backtest results or signal series; injection-safe `_sanitize()` helper
- **Pydantic v2 models** (`models.py`): `Contract`, `Position`, `Trade`, `Order`, `AccountSummary`, `Notification`; `bars_to_dataframe()` OHLCV normalizer
- `ClaudeToolkit` expanded to 19 tools including `add_indicators`, `run_backtest`, `generate_pinescript`, `get_analytics`
- `FlexQueryClient` for full historical trade data via IBKR Flex Web Service (6-day API limit bypass)

---

## [0.1.0] — 2026-05-15

### Added
- **`IBKRClient`** with all 79 IBKR Client Portal API endpoints
- **`GDriveCache`**: Google Drive parquet cache for OHLCV market data; manifest with TTL
- **`SQLiteStore`**: trades, position snapshots, signals, backtest results, log entries
- **`ClaudeToolkit`**: 15 Claude tool definitions + handlers (read-only, no order execution)
- **`GatewayManager`**: Docker lifecycle management for IBKR Client Portal Gateway
- **`Config`**: dataclass loaded from environment variables; `from_env()` factory
- Auth strategies: `BrowserCookieAuth` (Chrome cookie), `TokenAuth`, `NoAuth`
- Custom exception hierarchy: `IBKRCoreError` → 12 typed subclasses
- Token-bucket rate limiter + exponential backoff on 429 (`rate_limiter.py`)
- `py.typed` marker (PEP 561)
- Full unit test suite (no gateway required for unit tests)

---

[Unreleased]: https://github.com/stephus182/ibkr_core_mcp/compare/v2.1.0...HEAD
[2.1.0]: https://github.com/stephus182/ibkr_core_mcp/compare/v2.0.1...v2.1.0
[2.0.1]: https://github.com/stephus182/ibkr_core_mcp/compare/v2.0.0...v2.0.1
[2.0.0]: https://github.com/stephus182/ibkr_core_mcp/compare/v1.2.2...v2.0.0
[1.2.2]: https://github.com/stephus182/ibkr_core_mcp/compare/v1.2.1...v1.2.2
[1.2.1]: https://github.com/stephus182/ibkr_core_mcp/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/stephus182/ibkr_core_mcp/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/stephus182/ibkr_core_mcp/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/stephus182/ibkr_core_mcp/compare/v0.4.0...v1.0.0
[0.4.0]: https://github.com/stephus182/ibkr_core_mcp/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/stephus182/ibkr_core_mcp/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/stephus182/ibkr_core_mcp/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/stephus182/ibkr_core_mcp/releases/tag/v0.1.0
