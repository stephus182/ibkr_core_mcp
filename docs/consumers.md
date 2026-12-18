# Consuming Projects

| Project | Repo | Uses |
|---|---|---|
| ClaudIA Trading Assistant | `github.com/stephus182/claudia_ui` | IBKRClient, GDriveCache, SQLiteStore, ClaudeToolkit, GatewayManager |
| Order Management UI | (future) | IBKRClient (order endpoints), SQLiteStore, ClaudeToolkit |
| ML Feature Pipeline | (future) | IBKRClient, GDriveCache, SQLiteStore, indicators |
| PineScript Generator | (future) | IBKRClient, GDriveCache, indicators, pinescript |
| Automated Scanner Bot | (future) | IBKRClient, SQLiteStore, analytics |

## Changes consumers should know about

### Unreleased — the front-month rule has a public name: `front_month`

`from ibkr_core_mcp import front_month, FrontMonth` (since 2026-12-06). A host that resolves a
bare futures root itself asks this function and carries no copy of the rule:

```python
answer = front_month(client.get_futures(["ES"]))
if answer.row is None:
    raise LookupError(f"no front month for ES: {answer.reason}")
conid = answer.row["conid"]
```

- `answer.row` is the earliest dated row that can still be traded: the very row that was
  passed in, a `FutureContract` or a dict. `None` when there is none.
- `answer.reason` is `None` with a row. Without one it is `"nothing_listed"` (no rows),
  `"all_expired"` (every row is past its last trade date) or `"no_dated_row"` (rows remain
  that are not known to be past, and none of them carries a date).
- `answer.last_trade_date` is a `YYYYMMDD` int: the day the row stops trading, which is the
  earlier of its `ltd` and `expirationDate` and neither field alone for every root (ES reports
  `ltd` as the earlier, CL `expirationDate`). With `"all_expired"` it is the latest such day
  among the rows, for a refusal to show. Otherwise 0.
- `today=` (a `datetime.date`) fixes the day to judge by; left out, it is today's date in UTC.
  A contract is kept through its last trade date.
- Pass the rows of one root. Rows of several roots are not told apart.
- **`"no_dated_row"` is an answer, not a contract.** `/trsrv/futures` returns its rows in no
  date order, so the first row listed is not the nearest. This package's quote path takes the
  first row that carries no date there, as a last resort; the answer does not carry that row,
  and which rows carry no usable date is not public.
- It is the rule the `get_futures` tool's `front_month` flag and the toolkit's resolver of a
  bare root apply: both call it.

**What to do (ClaudIA):** its order path's copy of the rule (`order_flow._last_trade_key` and
the lines that use it) can go once its pin reaches the release that carries this name, with one
decision to take first. On a chain where no contract still tradeable carries a date, the copy
takes the first one listed; with `"no_dated_row"` the order path has to refuse before the
gates, or ask which contract was meant. Keeping the old answer would mean keeping the copy.
IBKR sent both dates for every root measured, so the case has not been seen.

### Unreleased — an attach to a future names its contract: put `_multiplier` on the child

The Parent section of `attach_order_and_confirm`'s dialog is built from IBKR's order-status
read. On a **futures** parent it now shows two more facts (2026-12-06):

- **The contract month, with nothing from the host.** A row `Currently at IBKR` carries IBKR's
  own sentence for the working order and its state, e.g.
  `Buy 1 MES Dec18'26 Limit 7070.00, Day (Submitted)`. It is the row the cancel and modify
  dialogs show under that label. It is absent when IBKR sends no sentence.
- **The size and the notional, when the child carries `_multiplier`.** The status read holds
  no contract multiplier, and the ticket sent is the parent's contract by construction. With
  `"_multiplier": 5` on the child, the Parent section reads `1 (×5 per contract)` and
  `35,350.00 USD (×5 multiplier)` for one MES lot at 7,070.00. Without it both sections read
  `multiplier unknown`, as before.

```python
client.attach_order_and_confirm(
    account_id,
    parent_order_id,
    {"orderType": "STP", "price": 6999.25, "_multiplier": 5, "_companyName": "MESZ6 · expires 2026-12-18"},
)
```

- `_multiplier` is the host's statement. Nothing checks its value, here or on the place and
  bracket dialogs: a wrong value makes the parent's notional wrong on the screen.
- It must be a number (`5`, not `"5"`). A string raises while the rows are built: after
  Touch ID, before the dialog, with nothing sent. The place and bracket dialogs do the same.
- Leave `conid` off the child, or give the parent's. The child's conid is never sent (the
  ticket takes the parent's), and a child that names another contract lends the parent
  nothing: the Parent section stays `multiplier unknown`.
- With `_multiplier_unknown` on the child as well, the parent stays unknown.
- `_companyName` on the child names the child's rows only. The parent keeps IBKR's company name.
- Display only: the ticket sent and the Gate 1 scope are the same with these keys as without.
- A stock parent's rows are unchanged. An option parent's rows are unchanged too; they belong
  to the options work.

**What to do (ClaudIA):** pass `_multiplier`, as a number, on the child of an attach to a
future, from the contract information it already holds for the parent's conid. The month
needs nothing.

### Unreleased — 60 tool calls a minute per toolkit

Each `ClaudeToolkit` admits 60 tool calls a minute; the 61st is refused at once with a sentence
that names the limit and says to wait, runs nothing, and is recorded `rate_limited`. It never
waits. Every call the limit admits counts, even one then refused for its arguments or by review;
a call the limit refuses does not. One budget per toolkit: a host that builds one toolkit and
calls it from worker threads shares the 60 across them.

**What to do (ClaudIA): nothing in normal use.** ClaudIA's busiest minute in its record was 10
core calls. If a refusal appears, `SECURITY.md` § Rate Limiting and Retry Safety says where the
figure lives and when to revisit it. ClaudIA's own calls through `execute()` (the startup sync,
the chart button, the P&L listener's `get_ledger`) count in the same budget: should the model
spend it, they too get the refusal sentence until earlier calls leave the 60-second window.

### Unreleased — `delete_cache` waits for the host's approver; `actor=` labels the caller

**What a host sees.** `delete_cache` runs only if the toolkit was built with an approver and it
returns exactly `True` for that call: `ClaudeToolkit(client, cache, store, config, approver=fn)`,
called `fn(name, shown, actor)`. Without one the call is refused with a sentence and recorded
`review_no_approver`; `False` is `review_denied`; any other answer, or a raise, `review_error`.
The other 43 toolkit tools run as before, and the published schemas do not change (`tools`
strips the new `review` key). Over MCP, `delete_cache` is refused: the server has no approver.
**Breaking, narrowly.**

**The approver's contract.**
- called synchronously, on the calling thread: in ClaudIA, `asyncio.to_thread` workers, so two
  calls can be asked at once;
- the package imposes no timeout;
- `shown` is a copy of the arguments as sent, already schema-checked. The handler normalises
  after it (`delete_cache` upper-cases the symbol and defaults `outside_rth=False`), and nothing
  the approver does to `shown` reaches the handler;
- nothing is stored: each call is asked.

**`actor`.** `execute(name, inputs, *, actor="model")`. A host calling a tool for itself passes
`actor="host"`, and the record says `host`. Anything but `"model"` or `"host"` is refused and
recorded `invalid`. **The label is the caller's own and the package does not verify it:** an
approver must not treat `"host"` as authority.

**What to do (ClaudIA).**
- An approver for `delete_cache`: a screen showing the tool and its full arguments, returning
  `True` only on the operator's yes. Until there is one, the model's `delete_cache` is refused.
- `actor="host"` on `record_and_execute` (`claudia/tool_record.py`: the startup sync and coverage
  check, and the chart button) and nowhere else. `get_ledger` in
  `execution_listener.get_live_pnl_text` is reached through the model's `get_live_pnl` tool, so it
  keeps `"model"`.

### Unreleased — every string parameter carries a format; the tools must be sent non-strict

**What a host sees.** Every string parameter of the 46 tools now has an `enum`, an anchored
`pattern` with a `maxLength`, or, for free text, a `maxLength`. A value outside its format is
refused by `execute()`, as over MCP, with `Input validation error: ` and the reason, and
recorded `invalid_input`. A value a handler already refused in its own words still reaches
that sentence: `period="ytd"`, a second bar, `order_type="TRAIL"`, `localhost`, a path outside
`~/.ibkr_core`. Newly refused, by the operator's decision of 2026-12-02: whitespace around a
value, non-ASCII outside URLs and paths, a date other than `YYYY-MM-DD`, an id over 19 digits.
ClaudIA's 471 recorded core-tool calls gave no new refusal.

**What to do.** Send the toolkit's tools to the Messages API **without `strict: true`**.
Anthropic's strict tool use does not support "String constraints (`minLength`, `maxLength`)"
or "Lookahead/lookbehind assertions", and answers a request that uses one with a 400
(https://platform.claude.com/docs/en/build-with-claude/structured-outputs, read 2026-12-01). ClaudIA already sends them non-strict: by reading,
`agent.py` hands `self._toolkit.tools` on as they are, and only its own three tools in
`proposal_tools.py` set `"strict": True`. **Not yet seen on a live request:** after
upgrading, one ClaudIA request that completes without a 400 is the proof.

**Prompt size.** The tool list ClaudIA sends with each request grows by 5,084 characters
(43,956 to 49,040, 11.6%), measured on the 44 toolkit tools' JSON; the token count was not
measured.

### Unreleased — `ClaudeToolkit.execute` refuses a call that fails the tool's schema; `jsonschema` is a base dependency

**What a host sees.** A call whose arguments fail the tool's input schema (a wrong type, a
missing required argument, a value outside an `enum`, an argument the schema does not declare)
is refused before the handler runs, with the MCP SDK's own sentence: `Input validation error: `
and the reason, for example `Input validation error: 'CLOSE' is not one of ['DAY', 'GTC', 'IOC',
'OPG']`. The audit record's decision is `invalid_input`. Until now only the MCP server refused
such calls; a host calling `execute()` directly reached the handler, and some handlers answered
with a sentence of their own, which a schema-invalid value no longer reaches.

**What to do.** Nothing, for a host that sends what the schema declares. ClaudIA's own calls
(the startup Flex sync and coverage check, the chart button, the ledger read) were checked
valid. A host that matched a handler's refusal text for such a value matches the schema's
sentence instead.

**Dependency.** `jsonschema>=4.20.0` joins the base dependencies (the floor `mcp` requires; an
environment with the `[server]` extra already has it). A base install gains it and four packages
it needs, one of them compiled (`rpds-py`).

### Unreleased — Google Drive signs in by a command, never by itself; a broken token file is "no token"

**What a host sees.** `GDriveCache` and `WebDocsStore` no longer open a browser when they find
no usable token. They raise `DriveSignInRequiredError` (a `CacheError`, exported from the
package), whose message names the command `python -m ibkr_core_mcp.gdrive_auth`. A machine that
already holds a usable token sees no difference, and a refresh still happens by itself.
**Breaking for a first sign-in.**

**What a host does.**

- **Sign in once with the command, with the host's own settings.** The command takes
  `GDRIVE_TOKEN_FILE` and `GDRIVE_CREDENTIALS_FILE` from its environment first, then from the
  `.env` that `--env-file` names (or the one it finds by search), then the defaults. A host
  that keeps them in its own `.env` runs
  `python -m ibkr_core_mcp.gdrive_auth --env-file <the host's .env>`; otherwise the command
  can sign in to another token file. It reads only those two settings and exports nothing.
- **Replace any text that tells the operator to authenticate "via `GDriveCache` first":**
  `GDriveCache` no longer signs in.
- **`gdrive_auth.load_or_refresh_credentials`** returns `None` for a token file that is empty,
  not JSON, or a JSON object missing a field, where it raised `ValueError`. A host that already
  handles `None` needs nothing more. Other malformed files (JSON that is not an object; an
  `expiry` that is not a string) still raise google-auth's `AttributeError`, as before.

**Nothing else.** No public name was removed; `gdrive_auth` gains `require_credentials`,
`sign_in`, `main`, `DRIVE_SCOPES` and `SIGN_IN_COMMAND`. `cache` and `web_scraper` no longer
import `InstalledAppFlow`, `load_or_refresh_credentials` or `persist_credentials`, so a test that
patched any of them there has nothing left to patch.

### Unreleased — a gated write is sent once; after which answers a host must not say "not placed"

**What a host sees.** After one Touch ID and one dialog, a gated write's own request — the
placement, the modify, the cancel, `reply_order`, the reply chain's confirm, the bracket and
the attach — is sent once. Answered with a 429, or a 503 with no message of IBKR's, it raises
`IBKRRateLimitError` at once, `status_code` saying which. 2.1.0 waited and sent the same request
again, up to four times in all, and could return the accepted answer of a later one. The
message now says the request was sent once and not sent again, and that its outcome is not
known. The reply chain's decline keeps its retries; reads and the preview keep theirs. The
exception types are unchanged.

**After these, a host must not say "not placed".** None of them says whether IBKR took the
order:

- `IBKRRateLimitError` from an empty 503 or a 429. IBKR documents a 503 on the place, modify,
  cancel and reply endpoints as "service is unavailable. For example if request takes more than
  10s due to some internal service unavailability, request aborted and this status returned",
  and not whether the order was taken before the abort
  ([submit-new-order](https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-orders/submit-new-order),
  the same sentence on `modify-open-order`, `cancel-open-order` and `confirm-order-reply`). It
  documents a 429 on its [pacing page](https://www.interactivebrokers.com/docs/web-api/v1/pacing-limitations)
  as the answer to a request over the limit; what such a request leaves is not documented, and
  none of those order pages names a 429. Neither is measured on an order.
- `IBKRRateLimitError` from a 503 that carries IBKR's message, kept as `.detail`. It is raised
  at once on any request (register F36), and its text gives IBKR's sentence. On those four
  pages the 503's `error` is optional, an "error reason", and they still do not say whether
  the order was taken. So unless IBKR's sentence itself says what became of the order, the
  rule is the same.
- `IBKRAPIError` from a 500 or an HTML page. IBKR documents the 500 as "internal server error,
  returned when incoming request cannot be processed. It can sometimes include subset of bad
  requests. For example, wrong accountId passed and it can only be detected later in handling
  request" (the same four pages): whether an order was taken first is not documented. The HTML
  page is what the gateway serves once its session lapses (`client._decode`); what happened to
  the order is not documented.
- A `requests` exception from the write's own request — a read time-out, or a dropped
  connection. It has no type of its own in this release.

**What a host does.** After any of them, it reads the live orders — by `cOID` where it sent
one — before anything else, and only then tells its user anything or sends again. After a 429
the IP is in IBKR's fifteen-minute penalty box for every endpoint (the pacing page), so that
read waits for the box too.

### Unreleased — backtests: strategies that call numpy array methods now run

**What a host sees.** `run_backtest` (and the `run_backtest` tool) used to fail with
`Strategy runtime error: KeyError: '__import__'` on strategies that had imported nothing: any
that took `.values` or `.to_numpy()` and called `.max()`, `.mean()`, `.std()` and the like on
the array, formatted a date with `strftime`, or printed an array. They now run. A strategy
that writes `import ...` is still refused (the second entry below says what it is now told).

**What a host does.** Nothing. No signature, return type or exception type changed.

**What this fix does not change.** What strategy code can reach (the next entry is a separate
change that does). `build_sandbox(df)` returns the same keys; the value under
`"__builtins__"` is now a module object whose dict holds the sandbox's builtins, where it used
to be RestrictedPython's dict itself. A host that read
`build_sandbox(df)["__builtins__"]` as a dict would use `vars(...)` of it; ClaudIA does not
read it.

### Unreleased — backtests: RestrictedPython 9.0 or newer, and four builtins gone from strategy code

**What a host sees.** Installing this release upgrades RestrictedPython to 9.0 or newer where an
older one is installed. Strategy code can then no longer call `sorted`, `zip`, `tuple` or
`bytes`: it fails with `Strategy runtime error: NameError: name 'sorted' is not defined`. Where
RestrictedPython 9.0 was already installed this is not new, because 9.0 removed them itself.

**What a host does.** Nothing in code. If its prompts or examples show strategies that use one of
the four, replace them: `df['close'].sort_values()` for `sorted`, a tuple literal `(a, b)` for
`tuple`, column arithmetic or `pd.DataFrame({...})` for `zip`. ClaudIA's tracked files show no
such strategy.

**Why.** The sandbox's builtins are now a list this package owns
(`backtest._SANDBOX_BUILTIN_NAMES`), so that a RestrictedPython release can no longer change
what strategy code may call without a test turning red; and `RestrictedPython>=7.0` admitted
releases with sandbox escapes that later ones closed. `SECURITY.md` § *Builtins: a frozen list,
and RestrictedPython's minimum* has both.

### Unreleased — backtests: a strategy that holds an `import` statement gets a sentence, and `BacktestSyntaxError`

**What a host sees.** `run_backtest` (and the `run_backtest` tool) answers a strategy that holds
an `import` statement with `BacktestSyntaxError`: `Strategy syntax error: Line 1: import
statements are not available to strategy code; pd and np are already provided.` Until now it was
`BacktestRuntimeError`, `Strategy runtime error: ImportError: __import__ not found`, raised when
the statement ran. The refusal now comes before the strategy is compiled, so it also meets an
`import` that did no harm before: one that never ran (inside a function nobody calls, under
`if False`), or one whose failure the strategy caught (under `try/except ImportError`). Those
strategies used to complete. And a strategy with an `import` is told about the `import` only:
whatever else is wrong with it is reported on the next attempt.

**What a host does.** A host that catches `BacktestError` does nothing. A host that tells
`BacktestRuntimeError` from `BacktestSyntaxError`, or matches the text `__import__`, looks at
that code; ClaudIA's tracked files do neither. If a host's prompts or examples show strategies
that begin with `import pandas as pd` or `import numpy as np`, remove those lines: `pd` and `np`
are already in the namespace.

**Why.** CPython's text named a missing builtin and not the rule, and a real backtest failed on
exactly that line in July 2026. What strategy code can reach is unchanged: the sandbox's
builtins still hold no `__import__`. `SECURITY.md` § *`import` statements: refused in words*.

### Unreleased — an option order's dialog shows no total unless the host supplies `_multiplier`

**What a host sees.** A Gate 2 dialog for an order whose `secType` names an option (`OPT`,
`667629330:OPT`, `667629330@OPT`) printed `Total (est.)` as price × quantity: `25.00 USD` for ten
contracts at 2.50, which cost 2,500. It now reads `— (contract multiplier unknown; not price ×
quantity)`, the line a future has shown since 2026-09-21.

**What a host that stages option orders does.** Pass the contract's multiplier as the display key
`_multiplier`, as for a future — IBKR returns it on `/iserver/secdef/info` (`get_secdef_info`), and
its own example there is an AAPL put with `"multiplier": "100"`. The total is then price × quantity
× multiplier. Display keys are stripped before the wire, as before.

**What does not change.** A body with no `secType` and no multiplier key — how ClaudIA sends a
stock — still prints price × quantity. `manualIndicator` is still set for futures and futures
options only. No option order has been placed live through this package (2026-11-12); this is the
dialog's arithmetic, measured without a gateway.

### Unreleased — the gateway session has one owner in the package: `get_session()`, `up` / `reset` / `keepalive`, `startup()` through the owner (register F45, step 2)

**What a host imports.** `from ibkr_core_mcp.gateway import get_session, GatewayManager` —
`get_session()` is the process-wide owner (`GatewaySession`). `get_session().establish(
GatewayManager(), url=cfg.gateway_url, emit=print)` brings the session to LIVE or says why it
cannot, blocking (call it from `asyncio.to_thread`); `recover(manager, force=False)` clears a
session by restarting the container, behind the guard below; `start(url=…)` begins the 60 s
poll every other component reads from, `state()` / `phase` / `is_live()` / `may_call_ibkr()` are
the synchronous reads, and `subscribe(callback)` fires on a phase change. `SessionPhase`,
`SessionState` and `SuspendLock` are exported too. The lock path (`~/.ibkr_core/session.suspend`)
is a contract: a keepalive still installed from a host reads the same file.

**Behaviour changes.** `GatewayManager.startup()` is now the owner's sequence and returns
whether the session is LIVE — the two `input()` prompts are gone (nothing reads stdin), a login
IBKR **refused** is named and the page still opens (the step-1 gate had refused the page; the
operator's rule of 2026-10-12 stands), and a login IBKR is still **validating** gets no second
page. `GatewayManager.start()` / `restart()` raise `RestartRefusedError` (`.code`, `.reason`)
on a LIVE, REFUSED or VALIDATING session unless `force=True`; `recover()` reports that refusal
as a reading, never an exception — and, since 2026-12-05, a restart Docker cannot do as well
(until then that one raised `GatewayError` and left no record). Every session write — the
logout, the soft recovery, the restart — leaves a redacted `session_write` record in the audit
log.

**The command line.** `python -m ibkr_core_mcp.gateway up [--wait-timeout S] [--allow-restart]`
(0 LIVE · 1 DOWN · 3 otherwise; no `--no-wait`), `reset [--force]` (the before verdict, the
restart behind the guard, the after verdict; 1 when refused), `keepalive [--print-url]
[--interval S]` (the host-side tickler; a launchd or systemd unit runs it with the venv's
Python), `preflight --release` (the one opt-in logout). All take `--env-file`.

**Your test suite.** The owner's I/O is three names in `ibkr_core_mcp.gateway.session`:
`read_state`, `confirm_session`, `read_login_events` — patch them there, pass
`lock=SuspendLock(path=tmp_path / "session.suspend")`, and stand in `sleep` and `monotonic`.
`read_login_events` is a `docker exec`; a unit test must stand it in (this package's door 6
refuses the real command).

### Unreleased — `IBKRClient.logout()` and `reauthenticate()` are deprecated; the session owner is the one path (register F45, step 2)

Both methods now emit a `DeprecationWarning` and will be removed in 3.0. They still send their
request, so nothing breaks today — but each is a second authority over the one brokerage
session, which is what the gateway session owner (`ibkr_core_mcp.gateway.session`, this
release) exists to remove. Use instead:

- to drop a held session, `python -m ibkr_core_mcp.gateway preflight --release` — the one
  logout in the package, opt-in, and possibly ending an IBKR Mobile session too (IBKR does not
  document the scope of `/logout`); in Python, `gateway.session.release_session(url)`;
- to clear a session a restart can clear (a borrowed one), `python -m ibkr_core_mcp.gateway
  reset` or `get_session().recover(GatewayManager())`;
- for a soft timeout (`connected` with `authenticated` false after a working session), nothing:
  the owner's poll recovers it with `ssodh/init` and `compete: false`. `reauthenticate` is
  IBKR's own deprecated endpoint and ends fresh logins — never call it proactively.

### Unreleased — secrets at rest: the OS keychain is read before the `.env` file

`keyring>=25` is a new base dependency. `Config.from_env` now resolves `IBKR_FLEX_TOKEN`,
`FIRECRAWL_API_KEY` and every name you pass as `secret_names` in one order: the environment you
set, then the OS keychain (macOS Keychain, Windows Credential Locker, Linux Secret Service;
service `ibkr_core_mcp`, the variable name as the account), then the `.env` file. Nothing changes
for a host that does nothing: a secret in `.env` or in the environment is read as before, and a
machine without a usable keychain reads as "absent" with one DEBUG line on the
`ibkr_core_mcp.secret_store` logger. No secret enters the environment from either store
(invariant 12).

To move a secret: `python -m ibkr_core_mcp.secret_store set IBKR_FLEX_TOKEN` (typed, never
echoed, never an argument), or `import-env .env` to store every secret the file holds and be
told which lines to remove; `list [--env-file PATH]` prints where each is held and never a value.
Your own names — `ANTHROPIC_API_KEY`, say — take `--names ANTHROPIC_API_KEY` on each subcommand,
as they take `secret_names=` in code; in Python, `secret_store.read_secret(name)` returns a
`SecretStr | None` and `secret_store.resolve(name, env)` the stored value in keychain-then-file
order.

**Your test suite:** set `keyring`'s null backend once in `pytest_configure`
(`keyring.set_keyring(keyring.backends.null.Keyring())`) so no unit test reads the operator's
keychain — this package's suite does (door 7), and a `Config.from_env()` inside a test otherwise
reads the real one.

### Unreleased — verify the release you pin: PEP 740 attestations

Every release since 2.0.1 is published by Trusted Publishing from `publish.yml`, and PyPI holds a
PEP 740 provenance attestation for each artifact — checked for 2.1.0 on 2026-11-09 (one bundle,
GitHub publisher `stephus182/ibkr_core_mcp`, workflow `publish.yml`). pip does not verify it at
install, so a consumer that pins an exact version (claudia_ui's `core-ref.txt`) can verify the
artifact it installs, in CI or by hand, with the reference tool:

```bash
pip install pypi-attestations
pypi-attestations verify pypi --repository https://github.com/stephus182/ibkr_core_mcp \
  pypi:ibkr_core_mcp-2.1.0-py3-none-any.whl
# OK: ibkr_core_mcp-2.1.0-py3-none-any.whl          (measured 2026-11-09, pypi-attestations 0.0.31; the sdist likewise)
```

`--repository` is the claim being checked: the artifact was built by *this* repository's publish
workflow, not merely signed by someone. A failure is a stop, not a warning — the file on PyPI is
not the one the tag built. (MCP security checklist 1.2, `docs/audits/mcp-security-checklist-2026-11-09.md`.)

### Unreleased — the package keeps an audit record; a host configures and names itself once

Every tool call and every gated order write now leaves one redacted JSON line in
`~/.ibkr_core/audit.jsonl` (`ibkr_core_mcp.audit`; MCP security checklist 8.1). What a host does:

- **Configure once at start:** `audit.configure(cfg.audit_log_path)` — the new `Config.audit_log_path`
  (env `IBKR_AUDIT_LOG`, default `~/.ibkr_core/audit.jsonl`). Without it the default path is used;
  constructors never configure, so a `Config` built in a test cannot repoint the record.
- **Name yourself:** `with audit.context(client="your-app 1.2", agent="<model id>"):` around the
  code that drives the toolkit or the client — the `client` and `agent` fields read `unknown`
  otherwise. The MCP server fills `client` from the initialize handshake by itself, and the
  gateway's command line records its own session writes as `ibkr_core_mcp.gateway`, `agent` `none`.
  A tool the host calls for itself (a button, a start-up sync) passes `actor="host"` to
  `execute`, and the record's `actor` then says `host`, not `model` (the `actor=` entry above).
- **Nothing else.** `ClaudeToolkit.execute` records every call; the seven gated writes record
  themselves with the gates' own outcome (`sent`, `denied`, `declined`, `timed_out`, `refused`,
  `error`). A host that already keeps its own transcript or decision store keeps it; this is the
  package's record of what it did, redacted (every string through `redact_text`, account ids
  masked, no response text), 0600, one rotation at 20 MB, and never an exception into your path.
- One new public name in `ibkr_core_mcp.redaction`: `redact_text(text, limit)`.

**Your test suite:** a test that executes a tool or a gated write appends a line to the
operator's `~/.ibkr_core/audit.jsonl` unless a path was configured first, and no constructor
configures one. Give each test its own path with an autouse fixture that calls
`audit.configure(tmp_path / "audit.jsonl")`, as this package's suite does
(`_audit_record_under_tmp` in `tests/conftest.py`). Per test and not once per session, so a test
that configures a path of its own does not leave it to the next.

### Unreleased — `startup()` opens no login on a session that must not be logged into; the gateway package has a command line (register F45, step 1)

**Behaviour change in `GatewayManager.startup()`.** Once the gateway answers, and before any
login page, it reads the session — `GET /tickle`, `GET /sso/validate`, and after a FREE reading
the gateway's own log through `docker exec` — and acts on the verdict: a **live** session returns
`True` at once (as the fast path already did when the container was running); a **contested**
session (another IBKR client competing), a **borrowed** one (the gateway holding an SSO session
issued to another app), a login **IBKR refused**, a login IBKR is **still validating**, or a
gateway that stopped answering, print the verdict and its guidance and return `False` **without
opening a login page**. Only a **free** gateway goes on to the login as before. A consumer that
relied on `startup()` opening the page on every unauthenticated gateway now gets `False` and the
printed reason on those readings — which is what the readings exist to say: on three of the four
a login is the wrong move. **Superseded at step 2 for two readings** (the section above): a
login IBKR refused is named and the page opens, by the operator's rule; a login IBKR is still
validating still gets no page. The others stand.

**New public module `ibkr_core_mcp.gateway.preflight`** — the readings and the rule, read-only:
`GatewayState`, `read_state(url)`, `confirm_session(url)`, `verdict(state)` with
`EXIT_READY … EXIT_VALIDATING`, `LOGIN_PHRASES`, `LoginEvent`, `login_events`, `last_login`,
`refine_with_log`, `gateway_api_url(env_file=None)`. **New in `gateway.manager`:**
`read_login_events(timeout=15.0)` — the gateway's own log reduced to time, event and code; no
container argument. **New in `config`:** `LOOPBACK_HOSTS`, `is_loopback_url`,
`require_loopback_url`. `read_state` and `confirm_session` raise `ConfigError` on a
non-loopback URL before any request.

**New command line:** `python -m ibkr_core_mcp.gateway preflight [--env-file PATH]` (exit: the
verdict's code, 0 READY · 1 DOWN · 2 FREE · 3 BUSY · 4 BORROWED · 5 REFUSED · 6 VALIDATING) and
`… diagnose [--env-file PATH]` (0 on READY or FREE, else 3). `--env-file` is the `.env` a host
keeps elsewhere; a non-loopback gateway URL exits 1 before any request. The user id is never
printed. Step 2 adds `up`, `reset`, `keepalive` and `preflight --release`.

### Unreleased — one child attached to a working order; two new rows on the bracket dialog

**New public API** (claudia_ui gap #36, design 2026-10-17):

| Name | What it is |
|---|---|
| `IBKRClient.attach_order_and_confirm(account_id, parent_order_id, child, *, reply_log=None)` | Touch-ID gated. **One** child on an order already working — IBKR's sequential bracket form. The parent is read from IBKR **before Gate 1** and refused (`ValueError`) unless working; the child is completed from IBKR's record (contract, size, opposite side, TIF unless stated — a stated TIF longer than the parent's is refused before any gate, 2026-10-18) and the caller's conid, side and quantity are overridden; Gate 1 scope kind `attach`, bound to the ticket **and** the parent's id; Gate 2 is the bracket dialog titled for an attach, the child's side on its banner, with a `Parent — At IBKR` row; the parent is read again after the dialog and the child is sent only if it is still the working order the dialog showed, otherwise `OrderValidationError` (also a `ValueError`) with nothing sent, its message ending "The attached order was not sent." (2026-12-18); one ticket posted, its reply chain resolved. Returns IBKR's terminal entries. Two children are two calls. Measured live 2026-10-18 |
| `attached_entry(parent_order_id, entries)` → `dict` or `None` | The entry IBKR reports as attached to the parent, by the `parent_order_id` it echoes, never by position. A **module-level function** — `from ibkr_core_mcp import attached_entry`. The write runs it and logs a response without the link at ERROR; a consumer runs it to word the outcome |

**What a consumer does with the result.** `attached_entry(...)` returning `None` after a write
means IBKR answered without reporting the link: the order may exist unattached. Say so, and never
say "attached".

**The bracket dialog is three sections since 2026-10-19** (`Parent`, `Profit taker`, `Stop loss`, each
titled once, a dict value per section in `details`) **and carries two rows added in this window:** the
Parent section's `At IBKR` on an attach, and `⚠ Partial fill`
on any bracket whose parent is above one lot without `allOrNone: true` — rendered red and bold, as
every `⚠` row now is. A consumer that sets `allOrNone` by product class (IBKR's list: stocks, ETFs,
options, bonds, EFPs; never futures) sees the line only where a partial fill is possible.
A third row since 2026-12-06, on an attach to a future only: `Currently at IBKR` (the section
"an attach to a future names its contract" above).

### Unreleased — `Config.flex_token` and `.firecrawl_api_key` are `SecretStr`; a `.env` secret never enters the environment

`Config.from_env()` used to run `load_dotenv(override=False)`, so a consumer that called it
found `IBKR_FLEX_TOKEN` and `FIRECRAWL_API_KEY` in `os.environ` afterwards and every child
process inherited them (CWE-526; register F48). It now reads the file through
`load_env_file`: settings still reach the environment where unset, secrets reach the `Config`
only, as `pydantic.SecretStr`.

What changes for a caller:

- `cfg.flex_token` and `cfg.firecrawl_api_key` are `SecretStr`. `if cfg.flex_token:` keeps
  working (an empty secret is falsy); `== "…"`, string formatting and `json.dumps` do not —
  call `.get_secret_value()` at the one place that sends the value. `Config(flex_token="…")`
  with a plain string still works at runtime (coerced in `__post_init__`), but the parameter
  is typed `SecretStr`, so typed code — and a test suite under mypy — passes
  `SecretStr("…")`; assigning the attribute after construction must assign a `SecretStr`.
- A consumer whose `.env` lies elsewhere than the package's search finds it passes the path:
  `Config.from_env(dotenv_path="/path/to/.env")`. Until now the secrets reached `from_env`
  through the environment a host had already filled; they no longer do, so a host that
  removes secrets from its environment (claudia_ui does) must pass the path or the Flex
  token reads as "not configured".
- A secret set in the real environment is still read, and wins over the file.
- On POSIX a `.env` readable by group or others has its secrets refused — `EnvFile.refused`
  carries the message (`load_env_file(...)` returns it), and the package logs a warning.

### Unreleased — `IBKRWebSocket.connect()` completes IBKR's handshake

`connect()` used to return the moment the socket opened. IBKR drops any topic sent before its
`sts` frame ("Authentication Status", sent on every new connection) and says nothing, so a
consumer that subscribed straight after `connect()` — every consumer did — could hold a socket
that stayed open, heartbeated, and never delivered (claudia_ui gap #68: its automatic fill
report had never fired in production). `connect()` now returns once `sts` has reported
`authenticated: true`; frames read on the way reach `listen()` first, in order.

What changes for a caller:

- `await ws.connect()` can now take a moment (IBKR's own example waits three seconds before
  its first topic) and raises `StreamingError` after `auth_timeout` seconds without an `sts`
  (default 10), or when `sts` reports the brokerage session as not authenticated. The socket is
  closed before the error is raised. A retry loop that already catches exceptions from
  `connect()` needs nothing new; one that treated `connect()` as infallible now has an error to
  handle — the error is the truth it was missing.
- Subscribing right after `connect()` is now correct. Remove any sleep added to work around
  the drop.
- `listen()` still yields `LiveQuote | TradeExecution | PnLUpdate` only. `sts` and the other
  unsolicited topics are logged (DEBUG, by topic; WARNING for an `sts` reporting the session
  unauthenticated mid-stream), never yielded.
- The constructor's `session_cookie` is unchanged. Its docstring now names IBKR's documented
  form, `api=<session>` from `POST /tickle`; measured 2026-09-24, the gateway authenticated
  the socket with and without it, so this is documentation, not a behaviour change.

### Unreleased — `get_trade_date_coverage`: the `stale` flag follows the statement rule

The flag used to compare the newest settled **trade** date with the NYSE session before the
last one, so on day D a store through D-2 read `stale: False` all day (claudia_ui gap #72,
measured 2026-09-24), and a weekday with no fills read as behind although its statement was
held. It now applies one sentence: **the store is current when it holds the statement for the
weekday before today (ET)** — "holds" read from IBKR's own `toDate` in the Flex archive, "the
weekday before today" from `ibkr_core_mcp.store.newest_statement_day(now)`, which is public
so a consumer can stop carrying its own copy (claudia_ui's `flex_sync.newest_statement_day`
is that function).

What changes for a caller:

- Two keys added: `statement_through` (IBKR's `toDate` of the newest statement held, ISO or
  None) and `newest_statement_day` (ISO). One removed: `last_trading_day` — the NYSE date the
  old rule needed. The market calendar's own `last_trading_day`, in
  `get_market_calendar_context`, is unchanged.
- `stale` is `statement_through is None or statement_through < newest_statement_day`. A store
  with no Flex archive at all is stale; so is one whose archive holds no statement.
- The empty store returns **every** key (register F1) — `stale: True`, `oldest`, `newest` and
  `days_since_newest` None, `total_trades` 0 — where it used to return four. A consumer that
  read a missing `stale` as "current" was wrong before and gets the right answer now.
- `days_since_newest` and `days_since_settled` count to the ET date of `now`; the latter is
  None when no settled trade exists (it used to borrow the legacy table's date).
- `get_trade_date_coverage(now=<aware datetime>)` is new and optional: the verdict is for that
  instant, the current time by default.
- `check_flex_coverage`'s stale note carries the verdict's evidence:
  `⚠ DATA STALE (statement through 2026-09-22; the newest that can exist is through 2026-09-23)`.

### Unreleased — a Gate 2 timeout is its own outcome

The dialog's auto-dismiss used to raise the abandon button's `HumanAuthError("Order cancelled by
user")`, so a consumer could not tell a declined dialog from one nobody answered — and told its
user an order was cancelled when the timeout had kept it (claudia_ui gap #67, register F21, seen
live 2026-09-25). Now:

- `ConfirmationTimeoutError`, a subclass of `HumanAuthError` exported from `ibkr_core_mcp`, is
  raised when the dialog dismisses itself with no decision, on all three renderers (the AppKit
  subprocess, the osascript fallback, tkinter). Its message names what the timeout leaves:
  "Confirmation dialog timed out after 60 s with no decision — nothing was sent to IBKR; the
  order is as it was". Catch it before `HumanAuthError` to record a timeout as a timeout; a bare
  `except HumanAuthError` keeps working.
- The dialog script prints `TIMED_OUT` beside `CONFIRMED` and `CANCELLED`; `order_confirm`
  imports the three tokens from `_order_dialog`, so the reader cannot drift from the writer.
- A consumer that classified the abandon message by its text ("cancelled by user") no longer
  sees a timeout under it; one that already matched "timed out" gets the right stage for free.
- The abandon button has its own type and its own sentence per dialog since the same release —
  the next section.

### Unreleased — the Gate 2 dialogs: a declined dialog has its own type; buttons say validate or discard

Reviewed with the operator on the rendered dialogs, one at a time (register F6, 2026-10-01).

- **Match the type, not the words.** Pressing a dialog's abandon button raises
  `ConfirmationDeclinedError`, a subclass of `HumanAuthError` exported from `ibkr_core_mcp` —
  beside `ConfirmationTimeoutError`, and never the same outcome. Until this release it was a
  bare `HumanAuthError("Order cancelled by user")` on every dialog. **A consumer that recognised
  a decline by finding "cancelled by user" in the message must switch to `isinstance`**: the
  sentence is gone, and an unmatched `HumanAuthError` is easily reported as a Touch ID failure
  (claudia_ui's table would have done exactly that).
- **The message says what the click leaves in place**, per dialog, and none says "cancelled":
  place and bracket "Not sent — nothing reached IBKR."; modify "Left unchanged — the order is as
  it was."; cancel "Kept — the order is still working."; reply "Not confirmed — the order was
  not placed." — that last one on the standalone `reply_order()` only; inside a chain the reply
  has its own type, next item.
- **A reply that was not confirmed is `ReplyNotConfirmedError`** (register F34), raised by the
  chains of `place_order_and_confirm`, `modify_order_and_confirm` and the bracket after IBKR
  has been answered no. A `HumanAuthError`, exported, and **neither Gate 2 type**: the write had
  already been posted when IBKR asked, so a row that says "nothing was sent" must not claim it.
  The message says what happened and why, and quotes IBKR's question on one line — "IBKR asked
  for a confirmation before accepting the request, and it was declined at the dialog — IBKR was
  answered no. IBKR's question: "…"" — with "nobody answered the dialog in time", "the dialog
  could not be completed (…)" or "Touch ID was not passed for it" as the other three reasons;
  `__cause__` is the dialog's own error, or Touch ID's in the last case.
  It was `HumanAuthError("User declined IBKR order reply")` for the first three, a timeout
  included. **A consumer that matched "declined IBKR order reply" must match the type.**
  The fourth reason is new since 2026-12-07 (feedback A3): once a chain's 300 s authorization
  has run out, IBKR's question asks for Touch ID again, and a Touch ID not passed there left the
  question unanswered and raised Touch ID's bare `HumanAuthError`, which reads like nothing was
  sent although the write had been posted. Now IBKR is answered no first. **What a consumer sees
  change for that case:** the type, `ReplyNotConfirmedError` in place of a bare
  `HumanAuthError`; the message, the sentence above in place of Touch ID's own words, which stay
  in `__cause__`; and the audit record's word, `declined` in place of `denied`. If the no itself
  cannot be delivered, that request's error is raised in its place, as for a declined dialog:
  `IBKRRateLimitError` after its retries, or `requests`' own `ConnectionError`, with Touch ID's
  error only as `__context__` and the audit word `error`.
- **Gate 2's own refusals and failures are `ConfirmationFailedError`** (2026-12-07, feedback
  A6), a subclass of `HumanAuthError` exported from `ibkr_core_mcp`, and neither of the two
  Gate 2 types above: the bracket dialog refused a pair that is not a bracket, no dialog backend
  is available (not macOS, no tkinter), osascript was not found, or the dialog answered
  something unreadable. On the client's gated writes Touch ID had been passed; nothing was
  sent. **Every message is unchanged** ("Bracket confirmation refused: …", "No GUI dialog
  available: …", "Confirmation dialog failed: …", "Unexpected dialog response: …"). They were a
  bare `HumanAuthError`, which a host could not tell from Touch ID: **a bare `HumanAuthError`
  is now Gate 1's alone.** Not every dialog that fails to appear is one, as before: an osascript
  that exits non-zero having shown nothing reads as a decline, and another error starting a
  process, or tkinter with no display, leaves as its own error. What a consumer sees change: a
  row that matched the type exactly (`type(e) is HumanAuthError`, or its name) no longer
  matches these fifteen raises (`isinstance` and `except HumanAuthError` still catch them); the
  audit word is `error`, where it was `denied`; and an
  osascript dialog process that does not return in 65 s is `ConfirmationTimeoutError`
  (`timed_out`) with the AppKit renderer's sentence for the same event, "… the order is as it
  was (the dialog process did not return)", where it was "Confirmation dialog failed: …". Inside
  a chain that last case reads "nobody answered the dialog in time"; IBKR is answered no either
  way, and the audit word stays `declined`.
- **One colour rule on every dialog: the button that validates is blue, the button that
  discards is red.** The banner says what the action is; the colour says go ahead or back out.
- **The cancel dialog's buttons are now `VALIDATE` and `DISCARD`** (were `CANCEL ORDER` and
  `KEEP ORDER`): under a banner that already reads CANCEL ORDER, a blue `CANCEL ORDER` over a
  red `KEEP ORDER` read as ambiguous. **A consumer that names the Gate 2 button in its own text
  must update the cancel path.** The other dialogs keep `SEND TO IBKR` / `DO NOT SEND`,
  `MODIFY ORDER` / `LEAVE UNCHANGED`.
- **The reply dialog's buttons are `CONFIRM` and `CANCEL`** (were `CONFIRM REPLY` and `DO NOT
  REPLY`; register F35, settled on the rendered dialogs 2026-10-02), and the sentence under
  IBKR's message says what each does for the write the question belongs to: "CONFIRM sends the
  order. CANCEL: the order is not placed." for a new order, "CONFIRM applies the change. CANCEL:
  the order stays as it was." for a modify — there CANCEL leaves a live order working.
- The banner text is centred; the banner for an unstated side is yellow, not amber.
- **Your own mark on the dialog:** `ibkr_core_mcp.set_dialog_icon(path)` at startup replaces the
  default icon with an image of yours, drawn as it is; `None` clears it. The default is the
  package's own generic exchange glyph (`assets/exchange-icon.png`, since 2026-11-07), tinted
  to the label colour; the package ships no broker's logo. An unreadable file leaves the
  default. Either icon is 56 pt, centred over the title. AppKit dialogs only.

### Unreleased — `get_market_calendar_context` says who holds a session today, per exchange

`is_trading_day` was, and is, the **primary** exchange's flag (NYSE by default), and
`holidays_by_exchange` is built from weekdays, so a consumer asking "who is open today?" on a
Saturday found nobody in any holiday list and read every exchange as open — claudia_ui's
startup briefing printed "All tracked exchanges open today" on Saturday 2026-09-26 (gap #78,
register F24). The calendars were loaded; the answer was not in the dict.

- New key `sessions_today: dict[str, bool]`, keyed like `holidays_by_exchange`, one verdict per
  exchange from its own calendar (`is_session(today)`): a Saturday is `False` everywhere, a
  Friday is `False` for Tadawul, a NYSE holiday says nothing about CME or London.
- On the failure marker (`{"error": ..., "is_trading_day": None}`) it is `None` — unknown, not
  an empty map that would read as "nobody open".
- New optional `today=` (a `date`): the verdicts for that day rather than the current one; the
  process cache keys on it. `last_trading_day` / `next_trading_day` are then relative to that
  day's midnight UTC.
- The weekday rule a consumer had to carry itself (claudia_ui's briefing decides a weekend
  before reading any list) can be deleted once it reads `sessions_today`.
- New key `early_closes_today: dict[str, dict[str, str]]` (register F18): for each exchange whose
  session today ends early, `{"close": "13:00", "tz": "America/New_York"}` — the exchange's own
  time and its IANA zone. Empty on an ordinary day; `None` on the failure marker. The figures
  are the calendar library's; `scripts/calendar_half_days.py` lists them beside each exchange's
  own page, and its docstring records the last comparison (2026-10-02: the date agreed on 17 of
  17 checks, the time on four exchanges of five read).
- **CME never appears in `early_closes_today`.** Its holiday hours differ by product group and
  the library holds one closing time. `futures["holiday_schedule_today"]` (`True` / `False`,
  `None` when unknown) says that today Globex runs a holiday schedule; the hours are on CME's
  own calendar, which `futures["note"]` names.
- **An exchange whose calendar cannot be read is left out, and nothing in the answer says so.**
  It is absent from `sessions_today` and from `holidays_by_exchange`; there is no `error` key,
  and the answer does not list the exchanges asked for. A consumer that reads "all open" from
  the keys present cannot see the gap: compare the keys with the exchanges you asked for. The
  first exchange in the list is the exception. If its calendar cannot be read, the whole
  answer is the failure marker.
- **That partial answer is kept for the day.** The process cache keys on the day and the list
  of exchanges, so an exchange left out once stays out of every later answer for the same day
  and list, until the process restarts. The failure marker is not kept.
- **`sessions_today["CME"]` is `False` on a Sunday, although Globex ordinarily opens that
  evening.** The calendar library files Sunday evening's trading under Monday's session, so
  Sunday itself holds none. The hours are in `futures`, in the same answer.

### Unreleased — `ClaudeToolkit.store` and `.config` are public; the Drive cache is not

A host that needed the store or the configuration the toolkit was built with read the private
`_store` and `_config`, because `client` was the only public accessor. A private name carries
no compatibility promise.

- **New, read-only:** `toolkit.store` (the `SQLiteStore`) and `toolkit.config` (the `Config`),
  each the object passed to the constructor. Switch `toolkit._store` → `toolkit.store` and
  `toolkit._config` → `toolkit.config`.
- **`config` holds secrets** (the Flex token, API keys — hidden from its repr). Read the field
  you need; never log the object.
- **The Drive cache has no public accessor, on purpose.** `toolkit.cache` would hand a consumer
  the whole Drive client — uploads, the `store.db` backup, deletes — where reading cached bars
  is two calls. A consumer that reads `_cache` today (claudia_ui's chart pane does: `check` and
  `load`) is reading a private name and should pin it in its own contract test; if that need is
  ever served publicly, it will be with a narrow read, not with the object.
- The public surface of a toolkit is exactly `client`, `store`, `config`, `tools`, `execute`.

### Unreleased — `cancel_order` can carry the CME Rule 536-B tag

IBKR documents `manualIndicator` as required on a futures or futures-option **cancel**, as it is
on a place and a modify: "Regardless of original submission, the cancellation must also include
the manualIndicator tag". `cancel_order` sent a bare `DELETE`, which IBKR accepts (seventeen futures
cancels measured, 2026-07-28 to 09-24) — accepted, not shown compliant.

- **New, keyword-only:** `cancel_order(account_id, order_id, order_details=None, *,
  manual_indicator=None)`. `True` → `?manualIndicator=true`, `False` → `?manualIndicator=false`,
  `None` → the bare `DELETE`, exactly as before. Nothing changes for a caller that passes nothing.
- **What a consumer should do:** pass `manual_indicator=True` when a person cancels a FUT or FOP
  order (`False` if your own automation does). Leave it out for other classes. The package does
  not derive it: only the caller knows the contract class and who decided.
- **Strict on purpose:** anything that is not a bool or `None` raises `OrderValidationError`
  before Touch ID — the string `"false"` is truthy and would otherwise be sent as `true`.
- **Measured 2026-10-01:** a tagged cancel of a resting ES limit order was accepted and read back
  `Cancelled`; the gateway's request log shows the query string. IBKR answers a tagged and a bare
  cancel with the same body, so check the log line `cancel:<id> manualIndicator=…`, not the
  response, to know which was sent. `extOperator` is not sent (rejected on a place as field 8089).
- claudia_ui passes it for futures cancels once its pin moves to this release (its gap #7).

### Unreleased — the Flex dataset has a typed read API, and every reader in this package uses it

The package owns the Flex dataset and what it means (claudia_ui's Flex boundary, decided
2026-09-29). Until now a consumer that wanted realised P&L by window, closed-lot statistics or
"is this fill on a statement yet" wrote SQL against `flex_trade` and `flex_lot` — claudia_ui
held twenty-two such statements — while this package's own `get_trades(source='store')` summed
a different table and reported a different lifetime figure (register F20).

What changes for a caller:

- **Ask `ibkr_core_mcp.flex_dataset.FlexDataset`, not the tables.** Open, ask, close, on one
  thread:

  ```python
  from ibkr_core_mcp.flex_dataset import FlexDataset

  with FlexDataset.open(config.sqlite_path) as flex:
      week = flex.realised_window(monday, today)   # RealisedWindow: total, by_asset, currencies
      settled = flex.settled_execution_ids(ids)    # frozenset of the ids a statement holds
  ```

  Every method raises `StoreError` when the dataset cannot be read — a missing file, table or
  column, a damaged database, an unparseable stored date — so an unreadable store is never
  shown as zero. The connection is `mode=ro`; nothing the reader does can write. The path is
  opened as `SQLiteStore` opens it — no `~` expansion, a relative path against the working
  directory — and a path holding a NUL is refused rather than cut at it.
- **A class's row adds up: `TypeBreakdown.wash_sale` (since 2026-12-06).** Each row of
  `realised_by_type` carries the loss IBKR deferred for that asset class, read from
  `flex_wash_sale` over the same window as the lots. In IBKR's data
  `net == gross_win + gross_loss + wash_sale`; on a row it can differ by a cent, since each
  figure is rounded on its own. The field is last and defaults to `0.0`: a seven-argument
  `TypeBreakdown(...)` keeps working, and a row where nothing was deferred reads `0.0`.
  **One exception to the rule above:** a store that has no `flex_wash_sale` table also
  reads `0.0` here, not an error; this package's writer creates that table with the others.
  A host's own query on `flex_wash_sale` can go.
- **The dataset's state is `ibkr_core_mcp.flex_sync`:** `validate_dataset`,
  `dataset_fingerprint`, `last_import`, `statement_through`, `pull_due`. These never raise.
  claudia_ui carried them as `claudia/flex_sync.py`; same names, same signatures, same answers.
  Its `validate_dataset_daily` — a verdict kept for the day in a file beside the store — is not
  carried over: the checks take a quarter of a second, so a host runs `validate_dataset` at
  each start and the answer always describes a check that just ran.
- **What the last pull did is `flex_sync.last_pull(path)`** — new in this release, never raising.
  It returns a `PullOutcome` read from the `session_log` row `sync_flex_trades` writes after
  every pull: `at`, `trades_fetched`, `archive_ok` / `archive_reason`, `backup`
  (`uploaded` / `unchanged` / `failed` / `not-configured`) and `valid`, with `problems` naming
  what is known to have gone wrong (`archive`, `backup`, `validation`, in that order). **Take a
  display level from `problems`, never from the tool's text** — a consumer that showed the text
  under a tick showed "✅ … ⚠ store.db Drive backup failed". A field is `None` when the pull did
  not record it (rows written before this release): unknown, not a problem and not a success.
  Compare `at` with when you asked — a pull that raised before recording leaves an older row
  as the newest. `None` for no row, an unopenable store, or a malformed row; the account the
  row names is never carried.
- **A pull backs the store up to Drive by itself.** `FlexQueryClient.fetch_trades` uploads
  `store.db` to `account_data/` when the pull changed the dataset and records the outcome in
  `last_backup_result`. A consumer that made this backup after its own pull should stop: a
  second upload re-sends the file the pull has just sent.
- **`get_trades(source='store')`, `verify_flex_import`, `ibkr://trades/recent` and
  `get_trade_date_coverage` read the Flex dataset.** Their totals and counts change where the
  legacy table was wrong: each execution appears once, `total_trades` counts executions, the
  realised total matches `realised_window`. The resource keeps its keys. The tools' text
  changes as the CHANGELOG lists; a host that renders it verbatim (claudia_ui's System log
  does) shows the new backup and validation lines of `sync_flex_trades`.
- **`SQLiteStore.get_trades`, `get_all_execution_ids` and `upsert_trades` are deprecated and
  warn** (legacy table; removed in 3.0). Their replacements are
  `FlexDataset.executions`, `FlexDataset.trade_ids` and
  `SQLiteStore.upsert_flex_trades_from_live`.
- **The legacy `trades` table is no longer written, and nothing reads it.** Its rows stay; an
  existing `store.db` is not changed. A host that reads the table directly sees no row added
  after the upgrade: read `flex_trade` through `FlexDataset`. claudia_ui's 0.9.5 branch reads
  neither the table nor its three methods (measured 2026-12-09). Text a host may render
  changes in four places: `sync_flex_trades`'s refusal line ("⚠ Flex statement NOT stored
  …"), `import_flex_file` and `sync_flex_archive` on a refused file, the "FLEX DATASET
  EMPTY" coverage line, and `verify_flex_import`, which lists a file the dataset does not
  hold as "✗ N missing" whatever its hash. The reason in a refusal line is one line of at
  most 300 characters. "Flex sync complete: N trades fetched …" is unchanged. For a host
  that calls `FlexQueryClient` itself: a store that cannot be opened during a pull is
  reported on `last_archive_result` where it used to raise out of `fetch_trades`,
  `sync_archive_from_drive()["trades"]` counts the stored statements only, and `fetch_trades`
  and `import_from_file` return an empty list for a statement the Flex import cannot parse, its
  `<Trade>` count kept on `last_archive_result.trade_count`. The flow is
  drawn in `docs/flex-query-reference.md` § *The `trades` table is legacy*.

### 2.1.0 — brackets, and three stricter refusals

**New public API.** A bracket — a parent order plus its held children — is one POST of a
ticket array, and it has its own entry point rather than a branch of the single-order path:

| Name | What it is |
|---|---|
| `IBKRClient.place_bracket_and_confirm(account_id, parent, children)` | Touch-ID gated. **One** Gate 1 bound to the whole array, **one** Gate 2 showing every leg, then every ticket's reply chain resolved; a child whose TIF is longer than the parent's is refused (`ValueError`) before any gate — IBKR's rule, 2026-10-18 |
| `IBKRClient.get_bracket_preview(account_id, parent, children)` | Whatif for a parent plus its children. Read-only, ungated, like `get_order_preview`. Both legs are sent so the array is validated as one unit, but IBKR prices the **first ticket only** — a mismatched bracket previews clean (measured live 2026-09-20, re-confirmed 2026-09-22), so a clean preview is never evidence about the child |
| `pair_bracket_response(tickets, entries)` → `BracketPairing` | Which returned entry is which leg. A **module-level function**, not a method on `IBKRClient` — `from ibkr_core_mcp import pair_bracket_response` |

**IBKR's bracket response is not index-aligned with the submission.** Two separate live
sends returned `[child, parent]` for a `[parent, child]` array, so pairing `entries[i]` with
`tickets[i]` reads the parent's status off the child. Use `pair_bracket_response`; it matches
by identifier. It is public for exactly this reason — the rule is IBKR protocol knowledge and
belongs in one repository, not copied into each consumer.

`BracketPairing`'s fields are typed `Mapping[str, Any]`, **not** `dict`. Raw wire dicts
satisfy that unchanged; a consumer annotating `dict[str, Any]` will go red under mypy, which
is why the type is declared this way in the release that first publishes it rather than
widened later.

**Three things that used to be accepted are now refused.** None is reachable from a correct
bracket, and all were unreachable from claudia_ui, which does not yet use this seam:

- `_bracket_tickets` and `confirm_bracket_dialog` now refuse a child on the parent's own side
  or carrying no side, a parent carrying no `cOID` or no side, a child carrying its own
  `cOID`, and a child quantity that cannot be compared with the parent's (including `NaN`).
  The refusal happens **before Gate 1**, so no fingerprint is taken for a bracket that could
  never be placed.
- `reply_order` now returns IBKR's body wrapped in a list when it is not already one, instead
  of discarding it as `[]`. A caller reading `result[0]` on a non-empty response is unchanged;
  a caller relying on `[]` to mean "non-list body" was relying on information loss.
- Gate 2 refuses rather than approving when a bracket's quantities cannot be compared.

**Fixes a consumer may notice.** `preview_order` now reports IBKR's refusal and every
warning, and reads the margin and commission keys IBKR actually sends (four of its five
figures were `N/A` on every real call before). A futures order is recognised from IBKR's own
`secType` spelling (`"265598:FUT"`), so its notional is no longer printed as
`price × quantity`. A bare futures root resolves to a contract that is still tradeable.

**Gate 2 shows more rows than it did in 2.0.1, because it now shows every execution-affecting
body key.** Until 2026-09-22 a non-`_` key the dialog had no typed row for was sent to IBKR
verbatim and appeared on no row — measured that day, a body carrying `allOrNone`,
`trailingAmt` and `trailingType` rendered a row set byte-identical to a body carrying none of
them, so the human authorised an order whose execution differed from the one on screen, while
Gate 1's scope hash had been binding those values all along. Unknown now fails **toward** the
screen: a key this package has never heard of is rendered under its own name rather than
hidden, with a short suppression list for identity, routing and compliance keys (`conid`,
`acctId`, `cOID`/`parentId`, `secType`, `manualIndicator`) and a present `None` skipped. Three
smaller changes to the same screen: a body carrying `ticker: None` no longer renders
`Symbol: None`, an unnamed contract prints its conid instead of a bare `UNKNOWN`, and a
bracket child inherits the parent's `ticker` — this package's own documented bracket example
printed `Symbol: UNKNOWN` on both children, the two legs the human has never seen before.

**Nothing a consumer imports changed.** `order_confirm.price_text_safe` and
`order_confirm.change_value_text` — the two symbols claudia_ui imports and pins in its
`tests/security/test_cross_repo_contract.py` — are untouched by that commit, and no consumer
imports `_order_rows` or asserts on the dialog's row set (grepped across claudia_ui on
2026-09-22: one comment names `_order_rows`, with no import and no assertion behind it). A
consumer rendering its own proposal card from the same body is unaffected. A golden-text test
over the *dialog* would need updating, and none exists today.

### 2.0.1 — the package is on PyPI

`pip install "ibkr-core-mcp>=2.0.1,<3"` replaces the `git+https://…@vX.Y.Z` pin. claudia_ui: its
`pyproject.toml` dependency and the `core-ref.txt` checkout in its CI both move to the PyPI
specifier.

### 2026-09-17 — BREAKING: 29 `IBKRClient` methods return models, not dicts

`get_positions`, `get_all_positions`, `get_live_orders`, `get_trades`, `get_accounts`,
`get_contract_info`, `search_contract` and 22 more — `client.py`'s module docstring names
every one — return `IBKRResponse` models (audit finding API-11). A model is a **mapping over
exactly what IBKR sent**: `row["mktValue"]`, `row.get(...)`, `in`, `len`, iteration and
`dict(row)` all work unchanged, and a record that fails validation is passed through as the
dict it arrived as. It is **not a `dict`**.

What breaks, measured in ClaudIA on 2026-09-17 with rows built from the live fixture
(audit finding API-R6):

| ClaudIA parser | Guard | Raw dicts | Typed rows |
|---|---|---|---|
| `dashboard_data.parse_orders` | `isinstance(row, dict)` | 1 of 1 | **0 of 1** |
| `contract_identity.parse_contract_info` | `isinstance(info, dict)` | identity | **None** |
| `dashboard_data.parse_positions` | `isinstance(row, Mapping)` | 2 of 2 | **0 of 2** |
| `live_realised.parse_fills` | `isinstance(row, Mapping)` | 4 of 4 | **0 of 4** |

Both suites stayed green throughout, because every mock returns a dict — the blind spot this
package had already documented for its own handlers.

- **`isinstance(row, Mapping)` guards**: no change required. `IBKRResponse` derives from
  `collections.abc.Mapping[str, Any]` since the same day; it had served the protocol without
  being one, because the ABC has no structural hook.
- **Protocols and annotations written against `dict`**: a method returning `Model | dict[str,
  Any]` does not satisfy `-> dict[str, Any]`, so mypy goes red on the upgrade — ClaudIA's did,
  six errors in two files. Declare `Mapping[str, Any]`, and `Sequence[Mapping[str, Any]]` for a
  list, since `list` is invariant; a `dict` from the older core satisfies both, so the change is
  safe before and after the pin moves.
- **`isinstance(row, dict)` guards**: widen to `Mapping`. A model will never be a `dict`. In
  ClaudIA that is two lines, `parse_orders` and `parse_contract_info`.
- **`json.dumps(row)`**: pass `default=json_default` — `from ibkr_core_mcp import json_default`.
- **`row == {...}`**: compare `dict(row)`.
- **Typing**: every model is importable from the package root, e.g. `from ibkr_core_mcp import
  ContractDetails`; a method's annotation is `Model | dict[str, Any]`, the dict being the
  pass-through for a record that would not validate.

### 2026-09-17 — `anthropic` is no longer a base dependency

Moved to the `dev` extra: no module under `ibkr_core_mcp/` imports it, and the only importer
in the repository is an audit script. If your project imports `anthropic`, declare it in your
own dependencies — it was previously arriving by accident.

### 2026-09-17 — BREAKING: `Config` no longer carries an Anthropic key

`Config.anthropic_api_key` is removed and `Config.from_env()` no longer raises when
`ANTHROPIC_API_KEY` is unset. Nothing in this package ever read the field (audit finding
TOOL-07), while `mcp_server` refused to start without it.

- **`Config.from_env()` callers**: no change required.
- **Keyword `Config(...)` constructions**: delete `anthropic_api_key=`.
- **Positional `Config(...)` constructions**: the second argument is now `gdrive_folder_id`.
- **Anything reading `config.anthropic_api_key`**: read the environment, or construct the SDK
  client with no argument — `anthropic.Anthropic()` and `AsyncAnthropic()` read
  `ANTHROPIC_API_KEY` themselves. ClaudIA already does this (`claudia/agent.py`) and needs no
  change; it neither constructs `Config(...)` directly nor reads the field.
- **MCP setup**: `ANTHROPIC_API_KEY` can be dropped from the `env` block in
  `claude_desktop_config.json`. The server never used it.

The rule going forward: this package makes no model calls, so it carries **no model credentials
from any vendor**. A host app owns its model client and its own key.

### 2026-08-10 — Flex sync and coverage text

`sync_flex_trades` and `check_flex_coverage` can now emit two lines they never did before.
Host apps that render this text verbatim (ClaudIA's opening status does) will show them.

- **`⚠ Flex archive NOT updated (<kind>): <reason>`** — leads the `sync_flex_trades`
  response when the complete-capture write into the `flex_*` tables refused while the
  legacy `trades` upsert succeeded. Previously that refusal reached a log line and nothing
  else, so a sync that had silently stopped populating the Flex dataset still reported
  "Flex sync complete". The trade count still follows; the warning does not replace it.
- **`⚠ FLEX DATASET EMPTY`** — replaces the staleness note when `flex_trade` exists but
  holds no settled rows.

The staleness note also changed shape: it now reads
`⚠ DATA STALE (settled through 2026-08-05, 5d)` instead of `⚠ DATA STALE (0d old)`. The
old form mixed two tables — `stale` is derived from `flex_trade` while the day count came
from the legacy `trades` table — and could report `0d old` while warning that data was
stale. `get_trade_date_coverage` gained `settled_newest`, `days_since_settled` and
`flex_dataset_empty` alongside the existing keys; no existing key changed meaning.
