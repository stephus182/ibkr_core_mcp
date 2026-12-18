# Security Architecture

The living design document for how `ibkr_core_mcp` keeps a language model, a web page, and a
future coding agent away from a live brokerage account — and how that is *enforced* rather
than intended.

**How this differs from the other two security documents.**

| Document | Kind | Answers |
|---|---|---|
| `SECURITY.md` | Policy and control inventory (the GitHub-conventional file, public-facing) | "What controls exist, where, and how do I report a vulnerability?" |
| **`docs/security-architecture.md`** (this file) | Living design | "Where are the boundaries, what must stay true, what enforces it, why was it built this way, and how do I change it without breaking it?" |
| `docs/audits/security-architecture-audit-2026-09-13.md`, earlier audits, and `docs/audits/owasp-mcp-guide-applicability-2026-09-14.md` (the external-baseline mapping) | Point-in-time evidence, never retroactively edited | "What was found on that day, what was proven, what was done?" |

When a control changes, `SECURITY.md` and this file change together; the audit that motivated
the change stays as it was.

**The five diagrams.** §2 (what the model can reach), §6.1 (an order write, end to end), §6.3
(the sandbox), §6.4 (the two SSRF layers) and §7 (the gates a push passes). Each shows
something its section cannot say in prose — an unreachable tier, an ordering, a process
boundary, a branch, what blocks versus what merely reports — and each is a control drawing, not
decoration: when the control moves, the diagram moves with it in the same commit. Where a
diagram and the prose beside it disagree, the prose and the test it names are the authority.

The bar a diagram has to clear here is that a reader takes something from it *at a glance* that
the prose or table beside it did not already give them. §3's map was drawn as a sixth diagram
and then cut: at 33 nodes it was the table re-boxed, and mermaid scales a wide diagram down to
the page column, so its labels landed around 8px. The ASCII map it would have replaced is
denser, sharper and readable at any width. A diagram that has to be zoomed to be read has
already failed.

---

## 1. Principals and threat model

| Principal | Trusted for | Not trusted for | Where it enters |
|---|---|---|---|
| **Human operator** | Configuration, credentials, approving each order write at the keyboard | Unattended automation of order writes (by design: every write needs a fingerprint and a click) | `.env`, the CLI, the two gates |
| **The model** (Claude, through `ClaudeToolkit` or the MCP server) | Reads, analysis, strategy code, proposing orders | Executing orders, reading credentials, reaching the local network, running unconfined code | Tool `inputs` dicts, resource URIs |
| **Web content** returned by `fetch_page`, `crawl_site`, `search_site`, `firecrawl_search` | Nothing | Anything — it is the prompt-injection vector | Back into the model context |
| **Another local process** (SSE transport only) | Nothing — it must present this launch's bearer token to be heard at all (§ 6.6) | Anything: with the token it has the full tool surface, and still never an order write (inv. 1) or a credential (inv. 6) | `GET /sse`, `POST /messages/` on 127.0.0.1 |
| **IBKR gateway** (localhost) | Market and account data | Rendering: reply messages are shown on Gate 2 and are HTML-stripped first | `IBKRClient._get/_post`, `IBKRWebSocket` |
| **A program on the same machine that reaches the gateway's port directly** (added 2026-11-29: a process on the host; a container that has a network) | Nothing | Anything. While a session lives the gateway asks it for no credential, and the two gates are in `IBKRClient`, which it does not go through. The one thing this package sets against such a caller is the gateway's origin list, which stops a page in a browser and not a program (§ 9; SECURITY.md § Residual risk) | `https://localhost:5055` on the host; from a container, the gateway container's address or `host.docker.internal:5055` (measured 2026-11-29 with the reachability probe) |
| **Flex Web Service, Firecrawl, Google** | Their own data | Redirecting us: Flex statement URLs are allowlisted by prefix | `flex_query.py`, `web_scraper.py`, `cache.py` |
| **In-process code** (the host app, a dependency) | Everything the process can do | — this package does not defend the process against itself | Direct calls |
| **A future coding agent** editing this repo | Producing lint-clean, typed, green changes | Preserving a boundary it never saw named | `git commit` |

The last row is the one the 2026-09-13 audit was about. The question it asked of every
boundary was: *could a perfectly linted, perfectly typed, fully tested change violate this
silently?* Where the answer was yes, the boundary now has a test that reads the source.

**The deployment this is drawn for.** One operator, one personal workstation, local processes
only. The MCP server runs as the operator's own user because two of its controls cannot run
anywhere else — Gate 1 is Touch ID on that machine, Gate 2 is a dialog on that screen. Until
2026-12-08 this sentence named "a third, the IBKR session, is read from that user's browser cookie
store". That was wrong: the gateway process holds the session, and a caller needs no cookie
(§ 9; `SECURITY.md` § Residual risk — Docker bridge-network sibling containers, "Corrected
2026-12-08"). stdio is the natural
trust path: the client is the process that spawned the server. `--transport sse` is optional,
binds loopback, and since 2026-09-14 authenticates its client (§ 6.6). There is no remote
endpoint, no second tenant, no delegated identity, no shared service account, and no tool
loaded at runtime — the tool set is the installed package version. Every boundary below is
drawn for that picture; the control-level statement of the same thing is `SECURITY.md`
§ Security Scope and Deployment Model, and the external baseline read through it is
`docs/audits/owasp-mcp-guide-applicability-2026-09-14.md`.

**Out of scope, on purpose.** OS-level compromise of the operator's machine; an attacker with
the operator's browser session and physical presence; in-process code that monkeypatches the
gates (documented in `human_auth.OrderWriteAuthorization`); the operator approving a bad order.

---

## 2. Privilege tiers

Every capability in the package sits in one of six tiers. The model may reach the first five
through tools; the sixth it cannot reach at all.

| Tier | Meaning | Examples |
|---|---|---|
| **READ** | Reads IBKR, Drive or SQLite; changes nothing | `get_positions`, `get_market_snapshot`, `check_cache` |
| **COMPUTE** | In-process computation on fetched data | `add_indicators`, `get_analytics`, `generate_pinescript` |
| **EXTERNAL IO** | Writes outside the process but not to the account: Drive, SQLite, a remote service, the local browser | `fetch_market_data`, `crawl_site`, `sync_flex_trades`, `firecrawl_search` |
| **LOCAL SENSITIVE IO** | Reads browser cookies, saved browser profiles, local files under an allowlisted root | `get_pnl` (cookie read for the WebSocket touch), `fetch_page` (profiles), `import_flex_file` |
| **ACCOUNT STATE** | Mutates IBKR server-side state that is *not* an order | `create_price_alert`, `delete_alert`, `activate_alert`, `modify_price_alert` |
| **ORDER EXECUTION** | Places, modifies, cancels or confirms an order | `IBKRClient.place_order` and its three siblings — **no tool** |

`SANDBOX_EXECUTION` (`run_backtest`) is EXTERNAL IO in effect — it runs model-written code in a
child process — and is treated as its own capability because its boundary is a different
mechanism (§ 6.3).

The machine form of this table is the `capabilities` frozenset on every tool definition
(`claude_tools.CAPABILITIES`; § 5, invariant 3).

**The shape that matters is what is not drawn: the model has no arrow into the red box.**
ORDER EXECUTION is not *guarded against* the model, it is **unreachable by** it — so there is no
edge to guard. (The left column holds six entries rather than five: the five reachable tiers plus
`SANDBOX_EXECUTION`, which the paragraph above carries as its own capability rather than as a
tier.)

```mermaid
flowchart TB
    classDef reach fill:#e4eefc,stroke:#1849a9,color:#111827
    classDef norch fill:#fbd9d3,stroke:#912018,color:#111827,stroke-width:2px
    classDef actor fill:#f3f4f6,stroke:#374151,color:#111827

    M(["The model<br/>ClaudeToolkit or an MCP client"])
    H(["The human operator<br/>at this keyboard"])

    subgraph REACH["Reachable through the 46 tools"]
        direction LR
        T1["READ<br/>get_positions<br/>get_market_snapshot"]
        T2["COMPUTE<br/>add_indicators<br/>get_analytics"]
        T3["EXTERNAL IO<br/>fetch_market_data<br/>crawl_site"]
        T4["LOCAL SENSITIVE IO<br/>get_pnl · fetch_page<br/>import_flex_file"]
        T5["ACCOUNT STATE<br/>price alerts — a real<br/>write, never an order"]
        T6["SANDBOX EXECUTION<br/>run_backtest — model<br/>code, in a child process"]
    end

    OE["ORDER EXECUTION<br/>place_order · modify_order · cancel_order · reply_order · place_bracket_and_confirm · attach_order_and_confirm<br/>No tool declares it, and none can: the name is absent from<br/>claude_tools.CAPABILITIES, so a definition that tried would fail<br/>the unknown-capability check rather than need catching in review"]

    M --> REACH
    H == "Gate 1 · Touch ID, then Gate 2 · an explicit click —<br/>once per write, with a dialog for every reply" ==> OE

    class T1,T2,T3,T4,T5,T6 reach
    class OE norch
    class M,H actor
```

---

## 3. Trust-boundary map

```
SOURCE                  VALIDATION / NORMALISATION            SERVICE                         PRIVILEGED SINK
──────                  ──────────────────────────            ───────                         ───────────────
model tool inputs ────► input allowlists (preview),           ClaudeToolkit handler ────────► IBKRClient reads          [READ]
                        identifier regexes (client.py),                                  ──► IBKRClient alert writes   [ACCOUNT STATE]
                        cache-key regexes (cache.py),                                    ──► GDriveCache / WebDocsStore [EXTERNAL IO]
                        path-under-root (import_flex_file),                              ──► SQLiteStore               [EXTERNAL IO]
                        import check, compile_restricted,     backtest.run_backtest ────────► spawn child, exec         [SANDBOX]
                          attribute allowlist (all three
                          run in the child),
                        _validate_public_url (layer 1) ───►   local_browser.scrape/crawl ──► Chromium + route guard    [EXTERNAL IO]
                                                              search_site_detailed ────────► httpx seeder + request hook

MCP HTTP request ─────► TransportSecuritySettings ───────────► SseServerTransport ─────────► every tool above
                        (Host / Origin loopback only)

web page content ─────► assess_quality (honesty flag) ───────► back into the model context    (no sink; the model is the sink)

IBKR reply message ───► reply_message_text (HTML strip) ─────► Gate 2 dialog                  (rendered to the human)

host app (in-process) ► _validate_account_id/_order_id ──────► IBKRClient.place_order ───────► Gate 1 ─► Gate 2 ─► POST /orders  [ORDER EXECUTION]
                                                              IBKRClient._whatif ──► POST /orders/whatif  [ORDER PREVIEW, ungated]
                                                                ↑ get_order_preview (one ticket) · get_bracket_preview (parent + children)

exceptions (any) ─────► _safe_error (type → sentence)  ──────► tool result
                        redact_error (detail, scrubbed) ─────► tool result / log
```

The full tool-by-tool classification (validation, service, sink, declared capabilities) is
Phase 1 of the 2026-09-13 audit; it is the reference when a tool's declaration is in doubt.

---

## 4. The privileged sinks and who may touch them

| Sink | Only through | Guarded by |
|---|---|---|
| `POST /iserver/account/{acct}/orders`, `POST …/order/{id}`, `DELETE …/order/{id}`, `POST /iserver/reply/{id}` | `place_order`, `modify_order`, `cancel_order`, `reply_order`, `_resolve_one_reply`, `place_bracket_and_confirm`, `attach_order_and_confirm` | Gate 1 + Gate 2 inside each; AST test that no other function builds these paths, in any string idiom (see § 5, invariant 1) |
| `POST …/orders/whatif` | `_whatif`, called by `get_order_preview` (one ticket) and `get_bracket_preview` (bracket array) | AST test that only `_whatif` builds the path; both entry points asserted to call no gate |
| IBKR alerts / watchlists / FYI / account switch | `IBKRClient` ungated writers | Identifier regexes; capability declaration `ACCOUNT_STATE` |
| Google Drive | `GDriveCache`, `WebDocsStore` | Cache-key regexes, slugs `[a-z0-9-]`, OAuth token file 0600 |
| SQLite | `SQLiteStore`, `flex_store` | Bound parameters; allowlisted dynamic fragments; generated schema |
| Local files | `_import_flex_file`, profile dirs, token persist | `resolve()` + `is_relative_to(~/.ibkr_core)`; `_safe_domain`; 0600 |
| Browser cookie store | `BrowserCookieAuth` | Browser-name allowlist; CR/LF stripped; only ever sent to loopback |
| Chromium / httpx | `Crawl4AIScraper.scrape`, `crawl_site`, `search_site_detailed` | `_validate_public_url` before; `_reject_private_requests` per browser request; `_reject_private_httpx_request` per seeder request |
| Subprocess | `order_confirm`, `gateway/manager`, `backtest` | AST module allowlist; no `shell=True`; constant or JSON-on-stdin arguments — except the login window's Chrome (`gateway/manager`, F44, 2026-10-13): list form, the binary from a fixed per-platform table or `PATH`, its arguments the manager's own base URL and the home directory, a named-variable environment (no host secret reaches it), and a unit test that would launch it is refused (`tests/conftest.py` door 5) — and the gateway's own log, read in-container (`gateway/manager.read_login_events`, F45, 2026-11-09): `docker exec` of the class constant's container, `grep -rHF` with six fixed phrases, list form, an environment of `PATH`, `HOME` and `DOCKER_*` only, **no parameter but a timeout** so no caller can hand docker a name or an option; only the time, event and code of each matching line leave it (`preflight.login_events`), never a line of a log that carries the username, cookies and device ids; a unit test that would run it is refused (door 6) |
| RestrictedPython `exec` | `backtest._execute_in_subprocess` | Attribute allowlist; frozen namespace; child process; watchdog |
| The audit record — `~/.ibkr_core/audit.jsonl` | `audit.record`, called from `ClaudeToolkit.execute`, `mcp_server._dispatch`, `client._audited_write` (every gated write) and `client._audited_before_the_gated_write` (a chained write that ends before its gated method, 2026-12-17) | Every string through `redact_text` plus an account-id mask and a cap; no response text; 0600 in 0700; fail-open; `tests/test_audit.py`, `test_every_gated_write_records_an_audit_entry` (2026-11-09), `test_a_refused_touch_id_leaves_one_denied_record_on_every_public_way_in` (2026-12-17) |
| The IBKR session — `ssodh/init`, `/logout`, `reauthenticate`, `docker restart/run/rm`, the login page | `gateway/session.py`, the owner (step 2, 2026-11-09): `release_session`, `attempt_soft_recovery`, `_recover`; `GatewayManager`'s own methods, from `gateway/manager.py`, `start()` guarded by `restart_refusal`; `IBKRClient.logout` / `reauthenticate` deprecated, removed in 3.0 | `test_gateway_boundary.py` (invariant 13): the model layer imports nothing from the gateway package and names no session write; the three endpoints are *called* only in the owner set; `start`/`restart`/`stop`/`startup` on a manager, and the login page, only inside the gateway package — a host constructs a manager and hands it to the owner, never drives it |

---

## 5. The sixteen invariants and their enforcement

Each row is a property that must stay true regardless of implementation. "Mechanism" is the
code that makes it true; "Enforcement" is the test that fails when it stops being true;
"To change" is the deliberate path when it genuinely must move.

Each is a property of this package's code, and none is a property of the gateway. Invariant 1
says where this package builds an order write; it does not say who else can send one to the
gateway's port (§ 1, the principal added 2026-11-29; § 9). In § 4's table "only through" is read
the same way: through which of this package's functions.

| # | Invariant | Mechanism | Enforcement (`tests/security/`) | To change deliberately |
|---|---|---|---|---|
| 1 | No order reaches IBKR except through the seven functions in `GATED_OWNERS` — the six public `IBKRClient` writes plus the private `_resolve_one_reply` — and the model layer never references them | Gates at the innermost call site; `_authorize_order_write` the one minter of `OrderWriteAuthorization` | `test_order_write_boundary.py`: endpoint templates only in the gated set — **whatever idiom builds the URL** (f-string, `+`, `%`, `.format`, `str.join`, a module-level constant, or assembled across statements); gate before the first network call, checked **transitively** so a helper one call deeper is seen, with two named exemptions, each a GET of the operator's own data — `_ensure_accounts_initialized` (IBKR's documented order prerequisite; the account list) and `get_order_status` (the attach write's read of its parent before Gate 1, 2026-10-17; a parent that is not working is refused before any fingerprint); `claude_tools.py`/`mcp_server.py` free of order-write names, `_post`, `_session`, `OrderWriteAuthorization`; body copied before the gates | Add the new function to `GATED_OWNERS` **and** give it both gates; there is no other legitimate change |
| 2 | Preview is not execution | Every preview posts to `/orders/whatif` through `_whatif` and calls no gate | `test_preview_is_not_execution.py`: path asserted; literal built once (**still one builder after `get_bracket_preview` was added 2026-09-20** — the set stayed size 1 because both entry points delegate); both entry points asserted gate-free; `preview_order` touches only `get_order_preview` | None foreseeable |
| 3 | Every tool declares its capabilities; `ORDER_EXECUTION` has no legal spelling | `capabilities` on all 46 definitions from a vocabulary that omits `ORDER_EXECUTION`; `tools` strips the field; the MCP server derives `ToolAnnotations` from the same set | `test_tool_capabilities.py`: declared, known, non-empty; the forbidden name absent from the vocabulary; `READ_ONLY` exclusive; dispatch dict and definitions name the same tools; every sink the handler's source touches is declared; annotations derived | New tool: declare; new sink in an existing handler: add to the declaration **and** the mutating-tool list in the test |
| 4 | Strategy code cannot touch the filesystem, processes or network; what it can touch is frozen | Attribute allowlist for pandas/numpy objects; constructor functions instead of classes; string-function names checked for every list-like spec and for named aggregation's function half; column labels pass as data; child process; capped error line; `build_sandbox()` | `test_sandbox_boundary.py`: canary read/write/clipboard/open; 14 by-name, class and list-like forms; column access and named aggregation still work; frozen globals, namespaces and builtin names; RestrictedPython's declared minimum. `test_sandbox_cold_path.py`: every kind of allowed operation in a fresh child; a strategy that holds an `import` statement refused in a sentence before it is compiled, in the child, with nothing of it run, and five forms still refused when they run; every builtin is RestrictedPython's own object | Add the name to `_PANDAS_ALLOWED_ATTRS` **and** re-check it cannot take a path, buffer or callable that escapes; update the frozen sets |
| 5 | Every externally derived URL is checked before the fetch and on every request afterwards | `_validate_public_url` (layer 1: scheme, host, literal parsing with `inet_aton`, DNS); `_reject_private_requests` (layer 2, Playwright route); `_reject_private_httpx_request` (layer 2 for the seeder) | `test_ssrf_boundary.py`: 20-row literal table; validate-before-reach ordering in every handler; both crawler entry points install the Playwright guard; `search_site` installs the httpx hook | New fetch tool: call `_validate_public_url` before constructing anything; if it is not a browser, say in its docstring that it has layer 1 only |
| 6 | Error text reaching the model or a log passes one redaction function | `_safe_error` (type → sentence) for `execute()`; `redact_error` (detail, scrubbed by shape, one line) everywhere else; in the gateway package every exception that becomes a reading or a log line passes it (F45 condition G, 2026-11-09) | `test_error_redaction.py`: 20 secret shapes never survive — including the quoted `{"identifier": "value"}` forms a JSON error body actually has, missed until SEC-06 (2026-09-17), and the same forms severed before their closing quote by a 400-character body preview, missed until SEC-R8 the same day; the figure read 14 against a real 13 before that, an off-by-one nothing checked; no `except … as exc` in the model layer is interpolated, formatted, `.args`-read, logged, `log.exception`ed or `exc_info`ed raw — nor in `gateway/preflight.py`, `gateway/manager.py` or `gateway/__main__.py` (F45) | Never interpolate `exc`; wrap it |
| 7 | Unit tests cannot open sockets, resolve names, see credentials, or start a desktop command (`docker`, `open`, `caffeinate`), or reach the operator's keychain; and no test of the suite is collected while the environment would change what the run checks or switch these guards off (register F59, 2026-11-18) | pytest-socket's own `disable_socket`/`enable_socket` markers applied at collection (so the block lands before any fixture, module-scoped included) plus a session block for import time; `_no_real_secrets` cuts the loader's default search (`find_dotenv` → `""`), keeps `load_dotenv` a no-op for any third party and removes every package-prefixed variable; an audit hook refuses the three commands by name from `pytest_configure` on (door 6, 2026-11-09), integration tests exempt from setup to teardown; `keyring`'s null backend set there too (door 7, 2026-11-09); `tests/__init__.py` refuses to be imported while `PYTEST_ADDOPTS`, `PYTEST_PLUGINS` or `PYTEST_DISABLE_PLUGIN_AUTOLOAD` is set, out of `sys.modules` first, so every module of the suite is refused in every import mode, `--noconftest` or not; `pytest_configure` refuses a second session the same; the pre-push hook refuses the three in shell before any gate | `test_no_live_io.py` (the variable set is derived from source; `keyring` imported in `secret_store.py` alone, the backend null under pytest); `test_conftest_hygiene.py` for the exemption list; `test_no_desktop_reached.py` (the door, every test safe on a broken guard); `test_run_changing_environment.py` (each of the three layers; pytest's own `resolve_package_path` puts every test module in the package, and no `test*.txt` doctest file exists; every test safe on a broken guard) | A test that needs DNS goes in `_REAL_DNS_EXEMPT_TESTS` with the reason; one that needs a secret sets a fake with `monkeypatch.setenv`; one that drives the manager patches `subprocess.run`/`Popen` by name, as every manager test does; an option a run needs goes on the command line, where it is seen |
| 8 | Processes are spawned only from three named modules, never through a shell | List-form `subprocess.run`; JSON on stdin for the dialog; the gateway's log read from constants with no caller argument (F45 condition D); `caffeinate -i` from `KeepAwake` with `PATH` alone in its environment (step 2) | `test_subprocess_boundary.py`: import allowlist — module imports **and** `from os import system/exec*/fork*/popen/spawn*`, which the probe missed until SEC-08 (2026-09-17), matched on the imported name so `as` cannot hide it; no `shell=True`; `test_no_desktop_reached.py`: a real `docker`, `open` or `caffeinate` cannot start from a unit test (door 6) | Add the module to `ALLOWED_SPAWN_MODULES` with the reason, in the same commit |
| 9 | Every value interpolated into a URL path is validated, or carries a written exemption | `_ACCOUNT_ID_RE`, `_REPLY_ID_RE`, `_NUMERIC_PATH_SEGMENT_RE` (order and alert IDs, conids, page indices, notification IDs — one rule since SEC-R7, 2026-09-17) and the `_DELIVERY_OPTIONS` allowlist, applied to the interpolated value itself | `test_path_identifier_validation.py` (added 2026-09-16 — this row claimed the invariant with no test behind it, and it was false for three methods: findings SEC-03, SEC-04); the 2026-07-11 audit's H-2 | New URL with an interpolated value: validate that value in the method, or add it to the test's `ALLOWED` with a reason |
| 10 | The HTTP transport validates `Host` and `Origin`, and admits only the holder of this launch's bearer token (widened 2026-09-14) | `TransportSecuritySettings` in `build_sse_app`, bare and wildcard loopback entries; `_BearerTokenGate` wrapping the whole app, `token` a required argument of `build_sse_app`; `_issue_sse_token` mints one `secrets.token_urlsafe(32)` per launch into a 0600 file | `test_transport_security.py`: 421 / 403 / loopback passes with and without a port; 401 for an absent, wrong, prefix, case-altered or scheme-altered credential, on `/messages/` and on `/sse`; a valid token reaches the SDK's own check; the signature has no token default | Adding a host means adding it to both allowlists; the test names the accepted set. The token stays required — an optional one makes an unauthenticated server the default again |
| 11 | An argument set that fails the tool's input schema never reaches a handler, on the MCP transport (added 2026-09-14) and through `ClaudeToolkit.execute` (widened in 2.2.0) | On MCP, the SDK's `call_tool(validate_input=True)`, written out explicitly in `build_server`; by default every name `_dispatch` routes is a listed tool, so the SDK's `if validate_input and tool` never falls through. Restated for a `tools=` subset (2.2.0): a routed name the server does not list falls through the SDK and still reaches no handler, because `execute()` refuses it as `not_offered` before its schema (invariant 15; `test_tool_subset.py`). In `execute()`, one validator per toolkit tool built once at import as the SDK builds one (`_INPUT_VALIDATORS`), checked before the handler; a failure is refused in the SDK's words and recorded `invalid_input`. Since 2.2.0 the schemas carry every string's format: an `enum`, a kind from `_STRING_KINDS`, or a `maxLength` for free text | `test_tool_input_validation.py`: seven malformed sets never reach `_dispatch` (three of them an argument the schema does not declare, since 2026-11-30), a well-formed one does, no package call passes `validate_input=False`, the routed names are a subset of the listed ones, and the probe reaches the handler for all seven sets with validation off; since 2.2.0 the four toolkit sets never reach a handler through `execute()`, in the server's own words, and ClaudIA's own call shapes do. `test_tool_schema_strictness.py` (2026-11-30): every object in every schema sets `additionalProperties` to false, and no handler reads an argument its schema does not declare; since 2.2.0 every string field has an `enum`, a kind's anchored `pattern` and `maxLength`, or a `maxLength` for free text, and each kind refuses a trailing newline and accepts what its handler-side check accepts | Never pass `validate_input=False`, and never call a handler around `execute()`'s check; a port to an SDK without the flag keeps that test green by adding its own validation step. A new server-local tool is added to `_ALL_TOOL_DEFS` as well as `_dispatch` |
| 12 | A secret read from the OS keychain or from `.env` never enters the process environment; the package reads a user-set secret from the environment and writes none (register F48, 2026-10-16; the keychain 2026-11-09) | `load_env_file`: `dotenv_values`, settings exported where unset, secrets as `SecretStr` in `EnvFile.secrets` and in `Config`; a file accessible to group or others refused on POSIX, the refusal through `collapse_home`; `Config.from_env` resolves environment first, then the OS keychain (`secret_store.resolve`, 2026-11-09), then file; `gateway.preflight.gateway_api_url` and `crawl4ai_profiles_dir_from_env` each read their one setting through `config._setting`, which exports nothing (F45; feedback A9, 2026-11-27) | `tests/test_config.py` (the loader, the refusal by mode, `from_env`'s contract, the string coercion); `tests/test_secret_store.py` (the keychain: precedence, a broken keychain reads as absent, nothing reaches the environment, the command line prints no value); `tests/security/test_no_live_io.py`: `load_dotenv` nowhere in the package or `scripts/`, `dotenv_values` only in `config.py`; `tests/security/test_error_redaction.py`: the refusal warning under a throwaway `HOME` | Add a name to `SECRET_NAMES`; never export one; a host adds its own names through the parameter |
| 13 | The model layer imports nothing from the gateway package and names no session write (register F45, condition A, 2026-11-09) | The gateway package declares no tool; nothing in `claude_tools.py` or `mcp_server.py` imports `ibkr_core_mcp.gateway*` or names `logout`, `reauthenticate`, `release_session`, `attempt_soft_recovery`, `GatewaySession`, `SuspendLock`, `GatewayManager`, `get_session`, `read_login_events`, `KeepAwake` or `restart_refusal`; the three session endpoints are called only in the owner set, and a manager is driven only inside the gateway package | `test_gateway_boundary.py`: both import forms by AST, nested blocks included; `names_referenced ∪ attribute_names_referenced` disjoint from the set; the review's probe M1 (an import under `if False:` and a `.restart()`) seen by both; the endpoint callers and the manager drivers by AST walk, prose ignored, each proven on a violating snippet | Never a tool: the model learns what it needs from a 401, and a gateway operation is the operator's — the command line or a host's button, through the owner |
| 14 | A tool whose definition does not say exactly `not_required` runs only on the approval of the host's approver, given for that one call; the approver is shown a copy of the arguments (2.2.0; the operator's decision of 2026-12-01) | `review` on all 46 definitions, `delete_cache` alone `required`; `_requires_review` read at call time, failing closed; `ClaudeToolkit(…, approver=)` asked after the schema check with a `copy.deepcopy` of the arguments, the call run only on `is True`, nothing kept; the MCP server passes no approver, and `_dispatch` refuses a local tool that requires review; `actor` (`model` or `host`) labels the caller in the record, unverified | `test_tool_review.py`: the low-risk set frozen by name (45); a definition without the key refused end to end, in `execute()` and in the local branch; every answer but `True` refused with its decision, the handler a canary; `True` runs it once with the arguments shown; an approver that changes what it was shown changes nothing; asked again on each call; the actor reaches the approver and the record, an invalid one refused and recorded `invalid`; no `review` in the published schemas or the MCP list; the MCP server refuses `delete_cache` and builds its toolkit with no approver | Make a tool low-risk (§ 10): its definition, the frozen set and its reason in `SECURITY.md`, in one commit. Never call a handler around `execute()`'s check; never keep an approval |
| 15 | A tool the toolkit does not offer never runs, and the MCP server does not list it (2.2.0; every tool offered by the operator's decision of 2026-12-01) | `ClaudeToolkit(…, tools=)`: `None` offers all 44; a set is checked at construction (`ConfigError` on a name that is not one of the 44) and `.tools` computed once; `execute()` refuses any other known name (`not_offered`) after the unknown-name check and before the schema, review and handler; `build_server` lists `_ALL_TOOL_DEFS` filtered by the names in `toolkit.tools`, plus its two; `_dispatch` still routes all 44 names to `execute()`; `main()` passes nothing | `test_tool_subset.py`: construction refuses an unknown name, a case variant and the server's own tools; `.tools` is exactly the subset, in definition order, computed once; an empty set offers none and never falls back to all; a tool not offered never runs and is recorded `not_offered`, ahead of the schema and the approver; an unknown name stays `unknown_tool`; the default is every tool, and the server lists all 46; with a subset the server lists it and its two, and a routed name it does not list reaches no handler | Offer fewer tools (§ 10). Never list a tool the toolkit does not offer; never route around `execute()` |
| 16 | A toolkit admits at most `TOOL_CALL_LIMIT` tool calls per `TOOL_CALL_WINDOW_S` (60 a minute), its own tools and the MCP server's two local tools together, and refuses the rest at once, never waiting (2.2.0; the operator's decision of 2026-12-01) | `rate_limiter.ToolCallLimit`: a deque, a lock, an injectable clock and `try_acquire()`, which never sleeps; one per toolkit, private (`_call_limit`), asked in `execute()` right after the actor check; every admitted call counted whatever happens to it next, a refused one not counted; `_dispatch`'s local branch counts through the same counter; a refusal recorded `rate_limited` | `test_tool_call_limit.py` (`time.sleep` patched to fail, a fake clock): 60 pass and the 61st is refused, its handler never run; a burst of refusals does not push the next admission back; unknown names, schema failures and review refusals use the budget, an invalid actor does not; the local tools share the budget; each toolkit has its own; a refusal recorded. `test_documented_controls.py`: `SECURITY.md`'s figure equals `TOOL_CALL_LIMIT` | Change the tool-call limit (§ 10): the constant and `SECURITY.md`'s figure, in one commit. Never wait inside a tool call |

`pytest -m security` runs the whole set in about twenty seconds; it is also part of every
unit run, of the pre-push hook, and of CI.

---

> **Scope correction, 2026-09-16.** Invariant 1's AST probe reconstructed only string
> literals and f-strings, in function bodies. Every other ordinary way of building the same
> URL — `"/iserver/account/" + acct + "/orders"`, the `%` form, `"/".join([...])`, a
> module-level constant formatted at the call site, or a path assembled over two statements
> — was invisible to it, so a new gate-free order-write call site written in any of them
> would have passed `pytest -m security` silently. That is the one thing this invariant
> exists to prevent, and the limitation was recorded nowhere; the rows above stated the
> property without qualification.
>
> It survived because the probe's own guard-on-guard used an f-string in both of its cases —
> the form `client.py` happens to use — so it proved the probe fires for the shape already
> there and nothing else. `_template` now also reconstructs `+`, `%`, `.format`, `str.join`,
> module-level constants and locals assigned earlier in the same function, and the
> guard-on-guard is parametrised over all six spellings, each verified missed beforehand.
> Re-run against the real `client.py`, the owner set is still exactly the five gated
> methods — the widening adds no false positives.

## 6. Subsystem designs

### 6.1 Order writes — two gates and one authorization

`place_order`, `modify_order`, `cancel_order`, `reply_order`, `place_bracket_and_confirm` and
`attach_order_and_confirm` each run **Gate 1**
(`human_auth.require_touch_id`, `LAPolicyDeviceOwnerAuthentication`, 60 s) and then **Gate 2**
(`order_confirm.*`, a modal with the full order and an explicit button; Enter does not
confirm; after 60 s the modal dismisses itself and nothing is sent — `ConfirmationTimeoutError`,
its own outcome since 2026-09-29; a bracket dialog refusing a pair that is not a bracket, no
dialog backend, osascript not found, or a dialog answering something unreadable sends nothing
either — `ConfirmationFailedError`, its own type since 2026-12-07, so a bare `HumanAuthError` is
Gate 1's alone) *before* the first network call. The gates are inside the client
methods, not in a wrapper, so there is no way to call the method and skip them.

`place_bracket_and_confirm` is the fifth, added for the 2.1.0 bracket seam: a parent plus its
held children in **one** POST of a ticket array. It is not a branch of `place_order` — the
single-order path is live-proven and gains no code — so it builds the order-write URL itself
and therefore carries its own gates. Its Gate 1 scope hashes the **whole array**, not the
parent, so a child altered between the fingerprint and the POST falls outside the
authorization (the SEC-07 defect, pointed at the child); its Gate 2 is **one**
`confirm_bracket_dialog` carrying every leg, because two dialogs would permit the parent to
be sent with the child declined — the one state a bracket exists to prevent. It was absent
from this section, from the table in § 4 and from the diagram in § 3 until 2026-09-21, while
present in `GATED_OWNERS` and `SECURITY.md` throughout; the omission is now machine-checked
across every tracked document by
`test_every_document_that_enumerates_the_gated_writes_enumerates_them_ALL`.

`attach_order_and_confirm` is the sixth (2026-10-17, for the 2.2.0 seam): **one** child on
an order already working at IBKR, the sequential bracket form. It reads the parent from IBKR
**before** Gate 1 and refuses one that is not working, so no fingerprint is spent on an order
nothing can be attached to — that read is the second named pre-gate exemption (invariant 1),
a GET of the operator's own order. The child is completed from IBKR's record rather than the
caller's, the bracket rules run unchanged, the Gate 1 scope binds the ticket **and the
parent's id** (kind `attach`), and Gate 2 is `confirm_bracket_dialog` with an `At IBKR` row in
its Parent section. One ticket per write; the response is checked for the link (`attached_entry`) and
a response without it is logged, never reported as success. Since 2026-12-18 the parent is read
again after Gate 2, and the child is sent only if IBKR still reports the working order the dialog
showed; otherwise `OrderValidationError`, recorded `refused`, and nothing sent (the 2.2.0 review
of the order path, finding 4).

On a futures parent that section names the contract as well (2026-12-06): a `Currently at IBKR`
row with IBKR's own sentence for the order, from the same pre-gate read, and the parent's size
and notional when the caller states `_multiplier` for the child. Both are display rows. The
ticket and the Gate 1 scope are the same with them as without, and the same whatever the
sentence says (`test_the_attach_dialogs_new_facts_reach_neither_the_wire_nor_the_gate_1_scope`),
and no read is added before the gate. The multiplier is the caller's statement, shown and not
checked, as on the place and bracket dialogs; one thing is held: a child that names another
contract's conid lends the parent nothing
(`test_attach_lends_the_parent_nothing_from_a_child_that_names_another_contract`).

The chained variants `place_order_and_confirm` / `modify_order_and_confirm` take **one**
fingerprint per write and pass an `OrderWriteAuthorization` down the call chain: bound to the
SHA-256 of the account id plus the canonical body (`_order_write_scope`; the account was
added 2026-09-17, SEC-07 — without it an authorization for one account covered a
byte-identical body sent to another), 300 s, frame-local, checked identically
at the write and at every IBKR precaution reply, expiring closed. Every reply still gets its
dialog. A reply that is not confirmed — its dialog declined or not answered, or, since
2026-12-07 (feedback A3), its own Touch ID not passed once the 300 s have run out — is answered
no to IBKR before `ReplyNotConfirmedError` is raised: the write was posted when IBKR asked.
The value is minted only by `_authorize_order_write`, right after Touch ID succeeds;
the AST test holds that to one function. The body the dialog shows is a private copy taken at
method entry, so the caller's dict cannot change what is sent.

```mermaid
sequenceDiagram
    autonumber
    participant App as Host app
    participant C as IBKRClient
    participant G1 as Gate 1 · Touch ID
    participant G2 as Gate 2 · dialog
    participant IB as IBKR

    App->>C: place_order_and_confirm
    C->>G1: require_touch_id — once, for the chain
    G1-->>C: granted, else HumanAuthError
    C->>C: mint authorization<br/>body hash, 300 s
    C->>G2: confirm dialog
    G2-->>C: explicit click
    C->>IB: POST .../orders
    IB-->>C: precaution reply

    loop each reply, until terminal
        C->>C: authorization covers scope?<br/>if not, Gate 1 again
        C->>G2: reply dialog, real IBKR text
        alt confirmed
            G2-->>C: click
            C->>IB: reply confirmed true
            IB-->>C: next reply, or terminal
        else declined
            C->>IB: reply confirmed false
            C-->>App: HumanAuthError
        end
    end
    C-->>App: terminal status
```

The model has no lane here at all — it cannot call any of this (§ 2, invariant 1), which is why
the diagram starts at the host app. What it shows that the prose cannot is the ordering: Gate 1
runs before the authorization exists, and the authorization is re-checked at every reply while
Gate 2 runs unskipped each time.

What this does not defend against: in-process code constructing an authorization by hand, or
monkeypatching `require_touch_id`. That code already has `_post`. The gates defend against the
model and against unattended automation, not against the process.

### 6.2 Preview

`get_order_preview` builds the same body shape and posts to `/orders/whatif`. It is ungated
because the endpoint simulates. The structural risk is that the two paths are one literal
apart, which is why the literal, its owner, and the handler's reach are all pinned by tests.

`get_bracket_preview` was added 2026-09-20 for the attached-profit-taker work. A bracket is
one request carrying an *array* of tickets, so it cannot go through `get_order_preview`, which
posts a single one. The obvious implementation — a second method spelling `/orders/whatif` for
itself — is precisely the copy-paste this control exists to catch, so instead both delegate to
a private `_whatif` that owns the literal. The invariant therefore **grew stronger rather than
weaker**: the assertion is still a set of exactly one builder, while the previewable surface
widened. `_bracket_tickets` refuses a pair whose child does not carry `parentId == the parent's
cOID`, because two unlinked tickets are two independent live orders — and a standalone
opposite-side order can open a position rather than close one.

### 6.3 The backtest sandbox

Strategy code is model-written, so it is treated as hostile. Four layers:

1. **`compile_restricted`** (RestrictedPython) and the builtins it runs on: no `_`-prefixed
   names, guarded attribute access, and no `open`/`eval`/`exec`/`__import__` builtin — so an
   ordinary `import` statement compiles and would fail when it ran. It does not get that far:
   the child looks for the statement first and refuses the strategy in a sentence
   (`backtest._first_import_line`; SECURITY.md § `import` statements: refused in words). The
   builtins are the boundary, the check is the wording (this line said "no `import`" under
   the compiler until 2026-11-17). The builtins are the dict of a module object,
   `_SandboxBuiltins`, whose class answers the imports C code makes underneath a strategy
   and nothing else: it loads nothing and returns nothing (SECURITY.md § C-level imports
   underneath strategy code). Which builtins is this project's list, not RestrictedPython's:
   `_SANDBOX_BUILTIN_NAMES`, the 77 names of RestrictedPython 9.0, which is also the declared
   minimum (SECURITY.md § Builtins: a frozen list, and RestrictedPython's minimum).
2. **Attribute allowlist** (`backtest._sandboxed_getattr`): on any pandas or numpy object,
   only the names in `_PANDAS_ALLOWED_ATTRS` / `_NUMPY_ALLOWED_ATTRS` (and, for ufuncs,
   `_UFUNC_ALLOWED_ATTRS`) resolve; a DataFrame column label passes as data when no method
   shadows it. `pd.DataFrame`/`pd.Series` are constructor *functions*, not the classes, so no
   unbound method of either is handed to strategy code. The positional function spec of
   `apply`/`agg`/`aggregate`/`transform`, whatever its list-like shape, and the function half of
   every named-aggregation keyword face the same list, because pandas resolves those names with
   its own `getattr`. This replaced a two-name denylist after the 2026-09-13 audit showed
   `df.style.from_custom_template` reading any file and `df.to_csv` writing any path; the
   constructor functions and the list-like recursion came from the fresh-eye review the same
   day, which reached the writer through `pd.Series.apply(series, 'to_csv', …)`.
3. **Process isolation**: `multiprocessing` spawn child, `Pipe` result, daemon watchdog that
   `SIGTERM`s at 10 s and `SIGKILL`s 1 s later if the child has not exited, 4,096-char code limit.
4. **A bounded error channel**: a runtime error leaves the child as one line, capped at 300 chars
   — enough for the model to fix its own code, not enough to be a transfer. A strategy that does
   not compile is answered with RestrictedPython's messages, which the child does not cap: they
   hold names from the strategy's source and nothing it computed, since none of it has run. The
   handler caps every sandbox error the model sees at 1,000 chars; a direct caller of
   `run_backtest` receives the messages whole.

```mermaid
flowchart TB
    classDef guard fill:#fff3d6,stroke:#b54708,color:#111827
    classDef proc fill:#e4eefc,stroke:#1849a9,color:#111827
    classDef out fill:#e3f5e8,stroke:#1a7f37,color:#111827
    classDef stop fill:#fde3e1,stroke:#b42318,color:#111827

    CODE["Model-written strategy code<br/>at most 4,096 characters"]
    SPAWN["Layer 3 · multiprocessing spawn"]
    CODE --> SPAWN

    subgraph CHILD["The child — its own interpreter, the operator's uid"]
        direction TB
        IM["Import check<br/>any import statement is refused"]
        CR["Layer 1 · compile_restricted<br/>no _-prefixed names, guarded attributes"]
        NS["build_sandbox() · a frozen namespace<br/>no open / eval / exec / __import__,<br/>pd.DataFrame / pd.Series<br/>are functions, not classes"]
        GA["Layer 2 · _sandboxed_getattr<br/>pandas and numpy attributes<br/>checked against an allowlist"]
        EX["exec"]
        IM --> CR
        CR --> EX
        NS --> EX
        GA --> EX
    end

    SPAWN --> IM
    IM -. "BacktestSyntaxError" .-> SYN["Refused before it runs,<br/>the reason in words"]
    CR -. "BacktestSyntaxError" .-> SYN
    WD["Daemon watchdog<br/>SIGTERM at 10 s,<br/>SIGKILL 1 s later"] -. "kills the child" .-> CHILD
    EX -- "DataFrame, over a Pipe" --> RES["Result to the caller"]
    EX -- "error, redacted" --> ERR["Layer 4 · one line,<br/>at most 300 characters"]

    class IM,CR,GA,WD guard
    class SPAWN,NS,EX proc
    class RES out
    class ERR,SYN stop
```

The namespace is a value (`build_sandbox()`), so the test suite pins its key set and the two
safe namespaces. The child still runs with the operator's uid; an OS-level sandbox
(`sandbox-exec`) is the next layer if the allowlist ever proves insufficient (§ 9).

### 6.4 SSRF — two layers, and one path with only one

**Layer 1**, `ClaudeToolkit._validate_public_url` → `local_browser.is_private_host`: scheme must
be http/https; hostname required; `localhost`/`0.0.0.0`/`127.*`/`169.254.*` short-circuit;
canonical literals classified; every other literal parsed with `socket.inet_aton` (decimal,
hex, octal, short forms — the C library's rules, which are Chromium's) before DNS; resolved
addresses checked for private, loopback, link-local, reserved, unspecified, `100.64.0.0/10`
and the IPv4 inside an IPv4-mapped IPv6 address.

**Layer 2**, `_reject_private_requests`, a Playwright route handler installed on every browser
`scrape` and `crawl_site` open: re-checks every request Chromium makes — navigation, each
redirect, each subresource — at the moment it is sent. This is what closes DNS rebinding and
redirect-to-private. Since 2026-09-17 (SEC-R9) the hand-walked chain also does what the
browser does to the headers: `Authorization` and `Proxy-Authorization` are dropped from the
first cross-origin hop on, per the Fetch standard's HTTP-redirect step, measured against real
Chromium before it was written.

**`search_site` has the same second layer in httpx form.** It drives crawl4ai's httpx sitemap
seeder, not a browser; `_reject_private_httpx_request` is installed as a request hook on the
seeder's own client, and httpx runs request hooks on every request including redirect hops.
Until the 2026-09-13 review the seeder had layer 1 only, and a sitemap listing a loopback URL
was fetched from the operator's machine.

```mermaid
flowchart TB
    classDef guard fill:#fff3d6,stroke:#b54708,color:#111827
    classDef stop fill:#fde3e1,stroke:#b42318,color:#111827
    classDef ok fill:#e3f5e8,stroke:#1a7f37,color:#111827
    classDef proc fill:#e4eefc,stroke:#1849a9,color:#111827

    U["A URL from the model"] --> L1{"Layer 1 · _validate_public_url<br/>scheme, hostname, literal via inet_aton,<br/>then DNS — see the prose above"}
    L1 -->|"private, loopback, link-local,<br/>reserved, 100.64/10, mapped IPv6"| X["Refused —<br/>nothing is opened"]
    L1 -->|"public"| F{"Which fetcher?"}
    F -->|"fetch_page, crawl_site"| PW["Chromium, via Playwright"]
    F -->|"search_site"| HX["crawl4ai's httpx sitemap seeder"]
    PW --> R1["Layer 2 · _reject_private_requests<br/>every navigation, redirect, subresource"]
    HX --> R2["Layer 2 · _reject_private_httpx_request<br/>every request, redirect hops included"]
    R1 -->|"still public when sent"| NET["Fetch"]
    R2 -->|"still public when sent"| NET
    R1 -->|"now private"| X
    R2 -->|"now private"| X

    class L1,R1,R2 guard
    class X stop
    class NET ok
    class PW,HX,F proc
```

Both branches reach layer 2, which is the whole reason the second check exists: layer 1 judges a
name once, and a TTL-0 rebinding answer or a redirect can make that judgement stale between the
check and the socket. Layer 2 re-asks at the moment of sending.

### 6.5 Error text — two functions, one rule

`_safe_error` maps an exception *type* to a fixed sentence and is what `execute()` returns for
anything a handler did not catch. `redact_error` is for the places that need detail (and
`redact_text`, the same scrub over any text, is what the audit record applies to every string
it keeps, 2026-11-09): type name
plus the first line of the message, secret-shaped material scrubbed, one line, 300 chars. The
rule enforced by test: a name bound by `except … as` is never interpolated, `str()`'d or logged
in `claude_tools.py` or `mcp_server.py` except through `redact_error`. The reason is concrete —
a `requests` exception carries the full request URL, and the Flex token travels in `?t=…`.

### 6.6 Transport

stdio is the default and has no HTTP surface. `--transport sse` binds `127.0.0.1` and passes
`TransportSecuritySettings` so only loopback `Host` and `Origin` values are accepted (any
port, or none — the SDK matches `host:*` wildcards by prefix, so bare entries are listed too). Without those settings the MCP SDK disables its DNS-rebinding protection, which is how
it ran until 2026-09-13.

Host/Origin validation stops the browser and the LAN. It says nothing about another
*process* on the machine, which needs no DNS trick and no browser — it can simply open the
port, start a session and drive every tool. **`_BearerTokenGate` closes that half**
(2026-09-14): `_issue_sse_token` mints one `secrets.token_urlsafe(32)` per launch, writes it
0600 into `~/.ibkr_core/mcp_sse_token` and logs only the path; the gate wraps the whole app,
so `/sse` — where a client reads its session id — is refused as surely as `/messages/`.
`build_sse_app` takes the token as a **required** argument, for the same reason
`ORDER_EXECUTION` was removed from the capability vocabulary rather than asserted to be
unused: a default cannot be forgotten into existence. The comparison is
`hmac.compare_digest` over the whole header value, scheme included, and the gate is pure ASGI
because a Starlette `BaseHTTPMiddleware` buffers the response and would break the event
stream.

The token check runs before the SDK's Host/Origin check, so an unauthenticated caller learns
nothing about the loopback policy. OWASP §1 ("if you must use local HTTP … still utilize
explicit authorization/authentication"), the MCP best-practices page ("require an
authorization token") and the transports specification ("SHOULD implement proper
authentication") all name the step; it was documented as a residual on 2026-09-14 and closed
the same day, once a consumer check found nothing that would break (§ 8).

stdio remains the preferred transport and needs none of this: the client is the process that
spawned the server.

### 6.7 Test isolation

`pytest_collection_modifyitems` gives every test one of pytest-socket's own markers —
`enable_socket` for `integration`-marked tests and the curated DNS-exempt list (guarded by
`test_conftest_hygiene.py`), `disable_socket` for everything else — so the plugin applies the
block in its own `pytest_runtest_setup`, which runs before any fixture of any scope. A
session-wide block from `pytest_configure` additionally covers import and collection. (The
first design used a session block plus a function-scoped fixture; pytest-socket's teardown
re-enabled sockets after every test, and the first live module's module-scoped fixture ran
blocked and skipped silently — review 2026-09-13.) `_no_real_secrets` cuts the loader's
default search (`find_dotenv` → `""`), keeps `load_dotenv` a no-op for any third party, and
removes every variable carrying a package prefix, so `Config()` in a test cannot pull the
repository's `.env` into the process; an explicit tmp path given by a test still reads.

Four more things a unit test cannot reach, each by structure rather than by every test
remembering, and each from `pytest_configure` on, but for a person, whose doors are shut earlier:

- **The operator's data** (2026-09-30). An audit hook refuses every SQLite open under
  `~/.ibkr_core` and every file opened, created, changed or removed there
  (`test_no_real_data_io.py`); integration tests alone are exempt.
- **A person** (2026-10-01). The two gates end at a human — a Touch ID prompt, a Gate 2 dialog —
  and a test that replaced one gate and not the other could open the real one: a mutation run
  that skipped Gate 1 did, on the operator's screen. The five doors are shut: Apple's
  `LocalAuthentication` framework and `AppKit` are replaced in `sys.modules` by stand-ins that
  answer a read and refuse a call, `tkinter.Tk` is replaced where tkinter exists, and an audit
  hook refuses a child process that would run `_order_dialog.py` or `osascript`, or open the
  Chrome login window (register F44). The refusal is a `BaseException`, so no
  `except Exception` on its way, the dialog's fallback among them, can absorb it; it is
  recorded, and the run fails at its end if
  one was swallowed. Nothing is exempt — a test of a gate places its own double for its own
  duration (`test_no_human_reached.py`, every test of which is safe on a broken guard). The two
  stand-ins are held in a dict, not as attributes of the conftest, and no test module holds
  one: pytest 9.2.0 reads `_mock_name` off every object of the namespaces it scans for
  fixtures, and a stand-in found there took that read for a reach, so every run ended red with
  no test at fault. A person is reached only by a call, so a stand-in now answers a read and
  refuses a call, or a class built on what a read answered (§ 8, 2026-11-16), and the dict stays
  as a second layer. The doors are shut while pytest imports the root conftest, before any other
  conftest of the suite (§ 8, 2026-11-17): a folder named on the command line has its
  `__init__.py`, its conftest and that conftest's first hooks run before `pytest_configure`,
  and `tests/scripts/conftest.py` imports the package at its top. What runs before that call,
  `tests/__init__.py` and the root conftest's own statements above it, imports neither a GUI
  framework nor the package, and a second session in the same process has its
  `pytest_configure` shut them again.
- **The operator's machine** (2026-11-09, register F45, door 6). The same kind of audit hook refuses
  a child process that would run `docker`, `open` or `caffeinate`, by each word's last path
  component: `docker restart` ends the live IBKR session held in the container, `open -a Docker`
  starts Docker Desktop, `caffeinate -i` holds the machine awake — and every test of
  `gateway/manager.py` patched the spawn by name, so a test that patched one call and not another,
  or a mutant that moved the call, could have acted on the operator's machine from a unit run
  (F32's class, on the machine instead of the screen). Inventoried first: a full run makes 16
  starts, all `git`, `python3.11` or `ruff`, so nothing is exempt but integration tests, which
  read the gateway's own log through `docker exec` by design (`test_no_desktop_reached.py`, every
  test safe on a broken guard — the `open` and `caffeinate` cases run a decoy linked to `true`).
- **The operator's keychain** (2026-11-09, door 7). `pytest_configure` sets `keyring`'s null
  backend for the whole run — set, never read first, since asking for the current backend would
  initialise the real one — so a `Config.from_env()` inside a test reads no keychain item and
  nothing prompts; the store's own tests stand in an in-memory backend for their duration, and
  `keyring` is imported in `secret_store.py` alone (`test_no_live_io.py`).

**None of this can be switched off from the environment** (2026-11-18, register F59). pytest
prepends `PYTEST_ADDOPTS` to every command line, loads the plugins `PYTEST_PLUGINS` names and
honours `PYTEST_DISABLE_PLUGIN_AUTOLOAD`, and the command shows none of it. Measured before the
change: `--force-enable-socket` there let a unit test create a socket, `--noconftest` switched off
every guard above at once, and a `-k` made the pre-push hook print "all four gates green" after 9
tests of 2,950. `tests/__init__.py` now refuses to be imported while any of the three is set.
pytest imports the package for every module of the suite, conftest or not: a test asks pytest's
own `resolve_package_path` that every test module resolves to it (a folder without
`__init__.py`, or whose name is not an identifier, would not), and that no `test*.txt` file,
which pytest collects as a doctest without importing anything, exists. The package takes itself
out of `sys.modules` before it refuses: pytest's importlib mode keeps a package whose `__init__`
raised, and every later module imported past it (2,814 tests collected under
`--import-mode=importlib --continue-on-collection-errors` before that line). The root conftest's
`pytest_configure` refuses a second session in the same process. The pre-push hook refuses the
three in shell before its first gate, where no pytest option reaches; it is the layer that holds
for a value that makes pytest collect nothing of the suite, `--help` (exit 0), `--ignore=tests` or
a doctest glob, which meets no package to refuse it (`test_run_changing_environment.py`, every test
safe on a broken guard). An empty value is unset, as pytest reads all three; any other value, one
made only of newlines included, is set in both layers. The message names the variables, never their
values. What it leaves to the person at the command line is in § 9.

### 6.8 The capability registry

Every entry of `TOOL_DEFINITIONS` and both server-local definitions carry `capabilities`. The
vocabulary is `claude_tools.CAPABILITIES`; the semantics are in its docstring. `ORDER_EXECUTION` is not in it: the forbidden capability has no legal spelling, so a definition
that tries fails the unknown-capability check by construction. The honesty
test derives, from the handler's own source, which sinks it touches (client writes, store
writes, cache writes, the sandbox, the browser, the seeder, Firecrawl, Flex) and requires each
to be declared, and a registry test holds that `execute()`'s dispatch dict and
`TOOL_DEFINITIONS` name the same tools. `ClaudeToolkit.tools` returns a precomputed copy with
the field stripped, because the Anthropic tool schema rejects unknown keys; the MCP server
derives `ToolAnnotations` (`readOnlyHint` = nothing but READ/COMPUTE/LOCAL_IO,
`destructiveHint` = Drive or account state, `openWorldHint` = network or web fetch) from the
same set, so an MCP client that gates confirmation prompts on those hints sees them.

Since 2.2.0 each definition also carries `review`, `required` or `not_required`, read at call time by
`execute()` and by the MCP server's local branch. Anything but `not_required` requires review, so a
definition that forgets the key fails closed (invariant 14). `tools` strips it with `capabilities`
(`_PACKAGE_KEYS`), and the MCP list builds each `Tool` from the name, the description, the schema
and the annotations only, so neither key reaches a client.

---

## 7. CI as a security instrument

| Gate | Detects | Blind to | Blocking |
|---|---|---|---|
| ruff check (incl. `S`) | Known-bad calls: `shell=True`, `verify=False` without a reason, `assert`, weak hashes | Architecture; anything list-form | yes |
| ruff format | — | — | yes |
| mypy strict | Type errors, unstubbed dependencies | Everything typed correctly and wrong | yes |
| pytest unit, including `tests/security/` — per push, and weekly with the rest of the test job since 2026-11-12, so a dependency release that breaks the code is seen without a commit | Behaviour, and the sixteen invariants above (structural and canary) | Anything without a test | yes |
| **pip-audit** (`dependency-audit` job) | A known-vulnerable version in the **resolved** tree, `[dev,server,scraper]`, fresh resolution in requirements mode (`pip install --dry-run --report`, nothing installed), per push and weekly | Unknown vulnerabilities | yes for fixable; no-fix findings go in `security/pip-audit-ignores.txt` with a reason and a re-check date |
| **gitleaks** (`secret-scan` job) | A committed secret in the pushed range | History before the scan started (run `gitleaks git --redact` locally) | yes |
| **SBOM** (`sbom` job, 2026-11-09) | Nothing by itself — it records what a user installs (`.[server,scraper]` resolved on the runner, CycloneDX 1.6) per push and per week, so an advisory is answered from the artifact | A vulnerability nobody has published; the operator's own environment, which may differ from the runner's resolve | no — an artifact |
| **trivy** (`gateway-image-scan` job, 2026-11-09) | A known-vulnerable OS package, Java library or Go program in the gateway image, built as `GatewayManager` builds it; CRITICAL and HIGH, unfixed ignored. Since 2026-11-29: a finding that is not in `security/trivy-ignores.txt`, where each accepted one is listed with its reason, and a build of IBKR's zip other than the one recorded in `security/gateway-zip.sha256` | IBKR's own code inside the zip beyond its libraries; the image on the operator's machine, which is as old as its last build: one built before the Dockerfile last changed, or before Ubuntu published a fix (CVE-2026-136270, fixed by Ubuntu 2026-12-08, stays in every image built before the Dockerfile began upgrading its packages on 2026-12-12); whether an accepted finding is reachable through a class loaded by name at run time; a file that a line of the `Dockerfile` removes (measured 2026-12-17: with `usr/bin/pebble` removed the scan has no row for it; the file is still in the base image the gateway image is built on, whose layer was read on 2026-12-12); a finding below HIGH, or one with no fix, which the job does not ask for | yes, since 2026-11-29: for a CRITICAL or HIGH finding that has a fix and is not listed, and for another build of IBKR's zip. Informational (`continue-on-error`) until its first green run and one deliberate red run had both been seen that day (runs 46342096518 and 46343105597); in the red one the job failed and the run still concluded "success" |
| **CodeQL default setup** (GitHub, outside `ci.yml`) | Actions-workflow injection and permissions; a fixed set of Python patterns (URL-substring checks, weak hashing, insecure protocols, …) | **Taint from this codebase's untrusted source** — tool `inputs` dicts are not "remote flow sources" under the `remote` threat model, so its injection queries cannot fire here; not a merge gate | no |
| **Dependabot alerts** (GitHub) | Advisories against the *manifest's* direct dependencies | Transitive dependencies (the nltk advisory was seen by pip-audit only) | no |

```mermaid
flowchart TB
    classDef gate fill:#e4eefc,stroke:#1849a9,color:#111827
    classDef stop fill:#fde3e1,stroke:#b42318,color:#111827
    classDef soft fill:#f3f4f6,stroke:#6b7280,color:#111827,stroke-dasharray:4 3

    DEV["git push"] --> HOOK{"pre-push hook<br/>the same four steps"}
    HOOK -->|"any step red"| STOP["Refused<br/>--no-verify bypasses"]
    HOOK -->|"green"| CI["ci.yml"]

    subgraph TESTJOB["test · 3.11, 3.12 and 3.13 · stops at the first red step"]
        direction LR
        A1["ruff check"] --> A2["ruff format"] --> A3["mypy strict"] --> A4["pytest<br/>incl. tests/security"]
    end

    DA["dependency-audit<br/>pip-audit · push + weekly"]
    SS["secret-scan<br/>gitleaks · pushed range"]
    SB["sbom<br/>CycloneDX of what a user installs · artifact"]
    GS["gateway-image-scan<br/>trivy over the built image · push + weekly"]

    CI --> A1
    CI --> DA
    CI --> SS
    CI --> SB
    CI --> GS

    OUT["CodeQL · Dependabot<br/>outside ci.yml, never gates"]
    CI -. "reported only" .-> OUT

    class HOOK,A1,A2,A3,A4,DA,SS,GS gate
    class STOP stop
    class OUT,SB soft
```

Three facts to keep straight when reading results: CodeQL's zero open alerts is partly blindness,
not cleanliness — the `tests/security/` suite is the coverage for the model-input boundary;
a `gh run watch … | tail` reports `tail`'s exit status, so read `gh run view --json conclusion`
or `--exit-status` without a pipe; and the hook's green means what CI's means only because
neither runs under an environment that changes what pytest checks. The hook refuses to start
while `PYTEST_ADDOPTS`, `PYTEST_PLUGINS` or `PYTEST_DISABLE_PLUGIN_AUTOLOAD` is set (register
F59, 2026-11-18: before that, a `-k` left in a shell made it print "all four gates green" after 9
tests of 2,950), and CI sets none of the three (§ 6.7).

**What no job watches (2026-11-30).** Every job above watches code, a dependency or an image.
None watches the guidance this document and `SECURITY.md` are read against. A read on 2026-11-30
found four things that had drifted unseen: an OWASP cheat sheet on MCP security, nine months old
and never read; a link to the MCP transports specification two revisions back; a transport the
specification has deprecated, still offered as `--transport sse`; and the OpenSSF baseline for
open-source projects, never read. A design for a watch is proposed and not built: a list of
sources with the fingerprint of each as last read, a weekly job that goes red when one changes or
cannot be read, and a release that waits for it
(`docs/audits/gateway-caller-exposure-2026-11-30.md` § 8).

---

**Publishing (added 2.0.1).** `.github/workflows/publish.yml` is the one workflow that holds a
privileged credential: `id-token: write` on its two publish jobs, exchanged for a short-lived PyPI
token by Trusted Publishing (PyPI publisher bound to owner / repo / workflow filename / environment).
The `pypi` environment requires a reviewer and a `v*` tag rule, so an upload needs a human click after
the gates and the build; TestPyPI needs no reviewer. Actions are pinned by SHA; Dependabot bumps them.

## 8. Decision log

Dated, so a future reader can tell a decision from a default.

| Date | Decision | Why | Revisit if |
|---|---|---|---|
| 2026-05 | Gates live inside `IBKRClient`, at the innermost call site | A wrapper can be bypassed by calling what it wraps | Never; make it observable instead (done 2026-09-13) |
| 2026-07-11 | `eval`/`query` denied by name in the sandbox | Pandas' expression engine escapes RestrictedPython | Superseded by the allowlist |
| 2026-09-11 | One Touch ID per order write, authorization frame-local and body-bound | Matches IBKR Mobile/TWS; OWASP/NIST "authentication fatigue"; every reply still gets a dialog | Never cache, never make global |
| 2026-09-13 | **Allowlist, not denylist**, for sandbox attribute access | Two demonstrated escapes through ordinary public method names; a denylist is the eval/query fix forever | A strategy genuinely needs a name: add it with a check that it takes no path, buffer or callable |
| 2026-09-13 | No OS-level sandbox yet | The allowlist held against 22 probed forms; `sandbox-exec` would replace the spawn child with a platform-specific subprocess | The allowlist is found insufficient, or strategies must run untrusted third-party code |
| 2026-09-13 | Capabilities as a frozenset on each tool definition, not a class hierarchy | Fits the existing dict registry; one filter strips it; three tests hold it | The registry itself is rewritten |
| 2026-09-13 | Detail via `redact_error`, not blanket `_safe_error` | The model must see enough of a sandbox or browser failure to act; the danger is secrets, not detail | — |
| 2026-09-13 | pip-audit over the full tree with a reasoned ignore file; **no dependency ceilings** | Ceilings for security are churn; floors bump when a fix ships; no-fix findings are the only ignores | — |
| 2026-09-13 | CodeQL default setup **kept, not extended, not made a gate** | Free on a public repo; one real catch (workflow permissions) and one false positive in three months; structurally blind to tool inputs; `security-extended` would add low-precision noise (`verify=False`, `assert`) already reasoned at the site | Alerts start recurring on the same dismissed pattern, or the repo gains web request handlers CodeQL can model |
| 2026-09-13 | Semgrep not added | Every uncovered class is a 30-line `ast` test with zero noise and no new tool | External contributors, or a second HTTP client |
| 2026-09-13 | Dependabot alerts kept; no `dependabot.yml` version-update PRs | Floors are unpinned, so update PRs would be churn; alerts cost nothing | **Superseded 2026-09-19** (below): version updates were added; the alerts stay |
| 2026-09-13 | Sandbox exposes `pd.DataFrame`/`pd.Series` as constructor functions, never as classes | A class hands out unbound methods whose first argument is the object; the string-function guard cannot see past it — the fresh-eye review wrote four files that way | Never; `isinstance(x, pd.DataFrame)` is the one idiom lost, and strategies do not need it |
| 2026-11-17 | The sandbox answers C-level imports through a module-valued `__builtins__`; it neither warms numpy's caches nor wraps calls | Measured: a warm-up cannot satisfy the imports CPython makes on every call (`strftime`, every C-level warning on 3.13), and a wrapper cannot reach operators or formatting. The service loads nothing and returns nothing, and a strategy's own `import` still fails in the dict | CPython stops reading `__import__` as an attribute of a module-valued `__builtins__`, or stops taking a frame's builtins from its dict — `test_sandbox_cold_path.py` goes red on the first run |
| 2026-11-17 | The builtins strategy code can name are a frozen list the project owns (`_SANDBOX_BUILTIN_NAMES`); `RestrictedPython>=9.0` with no ceiling; `bytes`, `reversed`, `sorted`, `tuple` and `zip` are not handed back | Measured: the set RestrictedPython ships moved in both directions inside the range `>=7.0` allowed, 9.0's removal of four names reached no test, and 7.0 still compiles `try/except*` and a positional-only parameter named `_getattr_`, which 8.0 and 8.3 closed as sandbox escapes. The four names bypass no guard here (`_getiter_` is `iter`); they stay out because the sandbox's vocabulary is pandas, numpy and literals | `test_restrictedpython_ships_no_builtin_this_project_has_not_reviewed` goes red (a release added or removed a builtin), or strategies are to get a wider vocabulary, as one decision |
| 2026-11-17 | A strategy that holds an `import` statement is refused before it is compiled, in a sentence; the run-time refusal stays underneath | The rule was already what the model is told (`no imports or I/O`), and a strategy that broke it learned so only when the statement ran, in CPython's words (`ImportError: __import__ not found`). The strategy is refused either way, and OWASP's MCP guide § 3 asks no more of an input that does not match; refusing it before anything of it is compiled or run, with a clear error, is this project's choice, and the practice OWASP's Input Validation Cheat Sheet describes ("before the application uses it"). Measured on 42 statements: every form of the statement gets the sentence unless the parser rejects the source, and none of the 14 that hold no `import` statement is answered differently. Rewording the text where it is raised would mean recognising CPython's message: unchanged since Python 2.7 and quoted by RestrictedPython's own documentation and tests, but promised by no compatibility policy. A subclass of RestrictedPython's transformer would have changed the compiler; a check in front of it changes nothing in it and can only refuse. The check is a search for two kinds of statement, so it is not the control: the control is the builtins. Stricter on purpose: an `import` that never ran, or whose failure the strategy caught, used to let the strategy complete | Strategies are to import something, which is a decision about the boundary (SECURITY.md § C-level imports underneath strategy code), not about this check |
| 2026-09-13 | `ORDER_EXECUTION` removed from the capability vocabulary | "No tool declares it" was a test asserting an empty set; an unspellable capability fails by construction | Never |
| 2026-09-13 | Test isolation on pytest-socket's own markers, applied at collection | A session block plus a per-test fixture left module-scoped live fixtures blocked (silent skips) and unit-scope fixtures uncovered; the plugin's setup hook runs before every fixture | — |
| 2026-09-13 | The seeder gets an httpx request hook rather than "documented as layer 1 only" | The seeder accepts a client and httpx runs hooks per request including redirects — the browser's layer 2 in httpx form, for one function | — |
| 2026-09-13 | No package-wide logging filter | A `logging.Filter` on the `ibkr_core_mcp` logger would not apply to child loggers (`ibkr_core_mcp.flex_query` …) — logger filters do not propagate; a handler filter belongs to the host that owns the handlers. `redact_error` on the model layer's own log calls is the achievable part | The host app installs a redacting handler filter (claudia_ui) |
| 2026-09-14 | The OWASP *Practical Guide for Secure MCP Server Development* v1.0 is the principal external baseline; the MCP best-practices page is a supporting protocol reference | The MCP page is a companion to the Authorization spec and most of its sections describe OAuth conditions this deployment lacks; two rows of the old six-row mapping had come to cite sections that mean something else. Mapping: `docs/audits/owasp-mcp-guide-applicability-2026-09-14.md` | The guide is superseded, or the deployment gains a remote transport |
| 2026-09-14 | No signed tool manifests | No load-time trust decision exists; the honesty test attests code against declaration on every run, which a signature cannot | Dynamic or third-party tool loading is introduced |
| 2026-09-14 | SSE requires a **per-launch bearer token**, written 0600, never printed | First recorded as "presented, not implemented" on the belief that consumers would break. The review checked: there are none — claudia_ui does not run this server, desktop clients use stdio, no launch agent starts it — and `mcp.client.sse.sse_client` already takes `headers=`. With the cost at zero the rule applies: fix it, do not document it | A consumer appears that cannot send a header (then a unix socket, not a weaker token) |
| 2026-09-14 | MCP argument validation is **invariant 11**, not a widening of 9 | First folded into 9, which is specifically about path-interpolated identifiers; the two fail independently, live in different files and have different change recipes, so one row would have carried two of everything | — |
| 2026-09-14 | The operator's home directory is collapsed to `~` in every message shown to the model | OWASP §6 names filesystem paths beside tokens; the 2026-07-11 audit had already noted the Flex import "discloses the exact home-directory path on any invalid probe" and left it. One definition (`redaction.collapse_home`) for both surfaces, as `price_text_safe` is one definition of rendering a price | A surface needs the real path — then it is not a model-facing surface |
| 2026-09-17 | `collapse_home` covers **logs as well as model messages**, by an inventory of call sites rather than a logging filter | Its docstring had claimed "the model or a log" since 2026-09-14 while two log lines wrote the absolute path — the SSE token file and `store._restrict`'s chmod warning (SEC-10). A library installing a filter on the host's root logger would be the wrong fix, so the four call sites are named in `SECURITY.md` and each is driven under a throwaway `HOME` by `test_error_redaction.py` | A fifth surface appears and is not added to the inventory — then the count in `SECURITY.md` is wrong, which is what the test is for |
| 2026-09-14 | No output size cap; no `outputSchema` for text tools | Measured: lists are bounded, pages are whole (144,125 characters is the largest on record, `docs/web-scraper-reference.md` § 5); a silent clip hides content; nothing structured exists to validate | A host reports context exhaustion (then explicit, marked truncation); a structured tool is added (then it declares a schema) |
| 2026-09-14 | No per-invocation audit log | The client transcript is the operator's trail; a parameter log would carry model-supplied URLs and paths into a channel `redact_error` does not cover | **Superseded 2026-11-09** (below): the channel now passes the same redaction |
| 2026-09-14 | GitHub Actions stay tag-pinned, not SHA-pinned | `gh secret list` is empty and every job is `contents: read` on a public repository; a moved tag gains nothing | CI holds a write-capable secret (a publish token). **Superseded 2026-09-19** (below): the publish workflow came to hold a credential |
| 2026-09-14 | The read-then-fetch exfiltration chain under prompt injection is accepted, not blocked | Any public URL can carry data, so a filter is theatre; what the chain cannot reach — credentials, order execution — is held by test; fetch tools carry `openWorldHint` for clients that confirm outbound calls | A host consumes the server without per-call confirmation, or the tools gain a credential-bearing read |
| 2026-09-19 | GitHub Actions **pinned by SHA**; Dependabot **version updates**, weekly, for GitHub Actions and pip (`.github/dependabot.yml`) | The publish workflow became the first to hold a credential (`id-token: write`), the condition the 2026-09-14 row set; `3e3a09c`'s message names OpenSSF Scorecard's Pinned-Dependencies and Dependency-Update-Tool checks. Written on 2026-11-19, from that commit: the two rows it reversed had not been updated | — |
| 2026-10-01 | No unit test can reach a person: the gates' four doors (`LocalAuthentication`, `AppKit`, `tkinter.Tk`, a child process running `_order_dialog.py` or `osascript`) are shut from `pytest_configure`, with no exemption | What kept a test from opening a real prompt or dialog was each test replacing both gates. A mutation run skipped Gate 1 in `cancel_order`, the test had replaced Touch ID alone, and the real Gate 2 dialog opened on the operator's screen in a live session (nothing reached IBKR: the DELETE was a mock, sockets blocked) — the mutant's verdict was then a person's click. Five older tests had the same shape (register F32). Stand-ins in `sys.modules` rather than patches of our own functions, because the framework is the one door every route shares | An integration test needs a real gate — then an opt-in by name with a staleness test, as for DNS |
| 2026-10-16 | Secrets stay in the protected `.env` and never enter the process environment (invariant 12, register F48) | `load_dotenv` copied the whole file into the environment of this process and of every child — the Gate 2 dialog, `osascript`, the docker CLI — none of which needs a token (CWE-526; OWASP Secrets Management). One loader; `SecretStr`; a file open to others refused, as OpenSSH does with a key file. The environment is still read, for the MCP server's contract, never written | Encryption at rest (the OS keychain) if the operator asks for it — only the loader changes |
| 2026-11-09 | No unit test can start `docker`, `open` or `caffeinate` (door 6, register F45): refused **by command name**, sized to an inventory, integration tests exempt from setup to teardown | The gateway package is about to gain the session owner (F45), whose recovery path restarts the container holding the live session, and every manager test patches the spawn by name — a mutant that moved the call would act on the operator's machine from a unit run (F32's class). Inventoried first: 16 starts, all `git`, `python3.11`, `ruff`; refusing by name fires on nothing and needs no exemption list to go stale; the live test reads the gateway's log through `docker exec` by design, so integration tests are exempt as they are from the data hook. The inventory also found a unit test reading the operator's keychain through the default `BrowserCookieAuth` → browser_cookie3 (`security find-generic-password`), fixed with `auth=NoAuth()` rather than refused: a dependency's spawn, not the package's | A test needs a real desktop command — it does not; a live check is an integration test or done by hand. A second test reaches the keychain — then a default-auth client in a unit test becomes a structural refusal |
| 2026-11-09 | Every function that disables certificate verification pins its URL to loopback first, through one helper (`config.require_loopback_url` / `is_loopback_url`), and the set of such functions is held by test (`test_tls_policy.py`; register F45, condition C) | `SECURITY.md` had said "exactly three code paths … every one pinned to loopback" since 2026-07 with no test behind either half: the two pins were inline tuples written twice and the manager's two polls had none (F45 review, probe M6, 2026-11-09). The session owner brings seven more certificate-exempt calls into the package, so the rule is held before any lands; one helper replaces two tuples | A certificate-exempt call to anything but the local gateway — there is none, and the allowlist's comment says every entry is the gateway |
| 2026-11-09 | The gateway package is model-unreachable by test — invariant 13 (register F45, condition A) | The F45 move brings every session write into one package; the model layer imported nothing from it on the day (grep), but nothing held that: probe M1 — a READ_ONLY handler importing `GatewayManager` under `if False:` and calling `.restart()` — passed 350 security tests, and M2 showed a handler that *declared* `ACCOUNT_STATE` could call `logout`. OWASP LLM06:2025, "limit the extensions … to the minimum necessary"; the right direction for a package that exists to keep the session away from the model is a test, not a tool. The session-endpoint and manager-driver walks are the consumer's AST tests, ported, so their property survives the move | A model-facing status tool is wanted — it is not: a 401 already says it |
| 2026-11-09 | The package keeps a redacted per-call audit record — every tool call, every gated order write, every session write (step 2) — in `~/.ibkr_core/audit.jsonl` (`audit.py`) | MCP security checklist 8.1 (score 3) was the one NO the first pass could fix in code. The 2026-09-14 objection — parameters carry model-supplied URLs and paths — is answered by making the record a redaction surface: every string passes `redact_text` (the same patterns as `redact_error`), account ids are masked, values capped, nesting bounded, no response text. Evidence, not a gate: fail-open, one redacted warning. The writes record on the gated method itself (`_audited_write`), beside the gates, so a bypass of the record is a bypass of the gates | The record grows a reader (a host dashboard) — then a schema version field first; a SIEM appears — then the file is what ships to it |
| 2026-11-09 | Secrets at rest live in the OS keychain (MCP security checklist 7.1): `secret_store` over `keyring`, read by `Config.from_env` between the environment and the `.env` file; the 2026-10-16 deferral lifted by the operator the same day | A 0600 file is plain text to anything that runs as the operator, and the checklist asks for a vault; the OS keychain is the vault a single workstation already has, costs no server, and leaves `load_env_file` the one file reader and `config.py` the one environment reader. The environment stays first because it is the MCP server's documented `"env"` contract; the file stays last so a machine without a keychain still runs. Door 7 shuts the keychain to every unit test | A host that needs the file to win over the keychain (none known); a keychain backend that prompts on read (macOS does not for this package's own entries; Linux Secret Service unlocks the collection) — then `read_secret` is where a timeout would go |
| 2026-11-09 | The gateway's CORS origin is its own, `https://localhost:5055`, not IBKR's wildcard (MCP security checklist 5.4) | Measured on the live gateway the same day: under `"*"` a foreign origin's preflight was approved for `POST`/`DELETE`/`PUT`, and a request with no cookie was served on the authenticated session — the session is the gateway process's, so `allowCredentials: false`, the stated mitigation since the file was adopted, protected nothing. Nothing legitimate is cross-origin: the login page is the gateway's own origin and every client is a process sending no `Origin`. After the rebuild the gateway refuses a foreign origin with `403` before the session, and the login works | A browser-side client of the gateway on another origin (none exists); an IBKR release that changes how `origin.allowed` is read (the measurement is the check — IBKR documents the key, not its semantics) |
| 2026-11-09 | The gateway session has one owner in the package — `gateway/session.py` (register F45, step 2): every login, every session endpoint, every restart of a container holding a session passes through it; `startup()`, the command line and a host's button run its one sequence | A session write from several modules is several authorities over one brokerage session, and each actor fixed alone revealed the next gap (six in one day, 2026-08-06); the owner lived in the consumer, so no invariant about it could be held here | A second host needing a different sequence (then the owner grows a parameter, never a copy) |
| 2026-11-09 | A restart is guarded inside `GatewayManager.start()`: a LIVE, REFUSED or VALIDATING session raises `RestartRefusedError` before any Docker command; `force=True` overrides (condition F) | A restart ends the session the container holds; the consumer's reset script carried the rule in bash where only its own test could hold it; inside `start()` no route to a restart can skip it | A reading a restart could help that the guard refuses (none known; the rule's five cases are the test) |
| 2026-11-09 | The suspend lock is 0600 in a 0700 directory, a pid below 1 is malformed, and the liveness check is platform-bound — `os.kill(pid, 0)` on POSIX, `OpenProcess` on Windows (condition E) | `os.kill(0, 0)` succeeds, so a lock saying `pid: 0` would have suspended every keepalive forever (probes M3/M4); on Windows `os.kill` with any signal but the console events terminates the process, so the consumer's check moved as it was would have killed the lock's owner | A platform without either call |
| 2026-11-09 | `startup()` opens the page on a login IBKR refused, after naming it; no page on one IBKR is still validating | The owner's rule (operator, 2026-10-12): the remedy is a website login then one gateway login, and withholding the page would deadlock it; step 1's gate had refused the page there. The owner had no rule for VALIDATING and step 1's protection would have gone with the body it guarded, so the owner gained that one branch | The operator revisiting the 2026-10-12 rule on the real log |
| 2026-11-11 | The login window's leftover Chrome lock is not cleaned up, and the window's Chrome gets no switch against its background traffic to Google | The lock holds no credential, inside `0700` directories, and Chromium removes an orphaned one at the next launch; the switch that silences the traffic also turns off the Safe Browsing service on the window where the credentials are typed, and nothing is added to that window without a login seen through it (`SECURITY.md` § The login window's profile) | A network capture of a login shows more than Chrome's documented signed-out traffic; crash reporting is found enabled in that profile; a second OS user shares the machine |
| 2026-11-16 | The human-gate stand-ins answer a read and refuse a call, or a class built on what a read answered, where they had refused every read but a dunder | A person is reached only by a call (`LAContext.new()`, `NSAlert.alloc()`), while tools read attributes off what they inspect, and a refused read failed runs in which no test was at fault: pytest 9.2.0's fixture scan reads `_mock_name`, which ended every run red until the stand-ins left the conftest's namespace, and `pickle.whichmodule` walks `sys.modules`. Measured before it was chosen, on pytest 9.1.1 and 9.2.0: Touch ID, the in-process dialog, a dialog built by hand and a call made while a module is imported are still refused; a read made while a module is imported is not, and reaches no one | A way is found to reach a person through a stood-in framework without a call or a class, or a gate comes to use a framework the guard does not stand in for |
| 2026-11-17 | The human-gate guard's doors are shut while pytest imports `tests/conftest.py`, where they had been shut in `pytest_configure` | Measured on pytest 9.2.0 and 9.1.1: when a folder is named on the command line, its `__init__.py`, its conftest and that conftest's `pytest_addoption`, `pytest_plugin_registered` and `pytest_configure` run before the root conftest's `pytest_configure`, and `tests/scripts/conftest.py` imports the package at its top, so `pytest tests/scripts …` imported the package, 31 of its modules, before the doors were shut: a framework imported in any of them, or at the top of a module of the package, would have been the real one, and nothing would have refused a call to it. No code did either; the review of the second commit found the window. The root conftest is imported before all of them, and what runs before its call, `tests/__init__.py` and its own statements above the call, imports neither a framework nor the package, by test; `pytest_configure` shuts the doors again only when an earlier session in the same process has opened them. The other guards of § 6.7 stay in `pytest_configure`: under an audit hook, the imports `pytest tests/scripts` makes before it did nothing the socket, data or desktop guards refuse but a loopback `bind`, urllib3's IPv6 probe | Something has to run before the root conftest and import a framework or the package: a `conftest.py` at the repository's root, which a test refuses, or a plugin |
| 2026-11-18 | No test of the suite is collected, and the pre-push hook runs no gate, while `PYTEST_ADDOPTS`, `PYTEST_PLUGINS` or `PYTEST_DISABLE_PLUGIN_AUTOLOAD` is set: `tests/__init__.py` refuses, the root conftest's `pytest_configure` refuses a second session, and the pre-push hook refuses in shell (register F59) | The operator asked for the cause to go rather than for each child to be given a filtered environment ("can we avoid having PYTEST_ADDOPTS in the first place"). A filter protects the one child it is written for; nothing protected a run typed by hand, or the hook, which printed "all four gates green" after 9 tests. A refusal in the conftest alone cannot see `--noconftest`, which switches off every guard of § 6.7, so the first layer is the package, which pytest imports for every module whatever else loads; it leaves `sys.modules` before refusing because importlib mode keeps a package that raised. The hook's check is in shell, where no pytest option reaches. Measured in scratch clones before it was built, every case and every import mode | pytest documents another variable that changes what a run checks: it goes in the package's list, the hook's and the test's together. The suite needs an option from the environment: none does |
| 2026-11-29 | The image scan's findings in IBKR's jars are accepted one by one, by id and with a reason (`security/trivy-ignores.txt`); the scan stops for a finding that is not listed and for a new build of IBKR's zip (`security/gateway-zip.sha256`); no entry expires by date; the job blocks in two stages, the second taken the same day | All 85 findings are in jars IBKR ships and has not rebuilt since 2023-04-24, so the job had been red on every run and could report nothing. Leaving that folder out of the scan was considered and rejected by the operator once the standards were read ("avoiding the folder was not a good call"): NIST SP 800-218 asks that each vulnerability be analysed and its risk response recorded, OWASP that an ignore cover only the CVE, and the package's own baseline that new CVEs be monitored, which a folder left out would hide. An expiry date was rejected as arbitrary: no source names a number of days that fits, and a new advisory or a new build is what changes an answer, so those two stop the job (25 of the 83 advisories were published after IBKR's build date) | IBKR publishes a new gateway build: every entry is placed again. A finding of group C turns out to be reachable from outside this machine, or is listed by CISA as exploited. The listener stops being TLS |
| 2026-11-29 | The gateway is not moved to a Docker network of its own. A rule for the operator's containers stands in, and it is a rule, not a control: a container that needs no network runs with `--network none`; one that needs the network runs only while the gateway holds no session | Measured that day on Docker Desktop (engine 29.9.3) with a session held, with the reachability probe and no cookie: a container is answered from the default bridge and from a network of its own, at the gateway container's address and through `host.docker.internal`; a container with no network is not. So a network of its own for the other container keeps nothing out. For the gateway it was not measured; by reading it would not close the way in through the host, which enters by the published port and not by the gateway's network, and the port has to be published. Docker's page says of a port published on the localhost address that "only the Docker host can access" it; that did not keep a container out here, and why is not established. The OWASP MCP guide asks a local MCP server on HTTP for "explicit authorization/authentication" (the MCP security best practices give an authorization token as an example); the gateway is IBKR's and its shipped settings name nothing that identifies a caller | Something that lets the gateway tell its callers apart is designed, in front of it or by IBKR. The gateway on its own network is measured and found to close a way in. Docker Desktop stops giving a container a way to the host's published ports. The package is run on Docker Engine on Linux, which was not measured |
| 2026-11-30 | No fix for the gateway's missing authentication of its callers is built before the requirements a fix is held to are settled. The operator: "Before juming on an easy fix and patch, let's reflect and research carefully on security guidelines we should use" | The operator's words are the reason. The read that followed them proposes this: the gates are enforced in `IBKRClient` and the gateway, the last program before IBKR, repeats neither (CWE-306, CWE-602; ASVS 8.3.1), and an address is not by itself a credential (CWE-291; NIST SP 800-207, by analogy), so a measure that only narrows who can reach the port would not close the finding alone, though the sources still count such measures as a useful part. The read proposes eight requirements and judges six designs against them; none is adopted and none is built (`docs/audits/gateway-caller-exposure-2026-11-30.md` §§ 6–7) | The operator adopts requirements and a design. IBKR opens OAuth to individual accounts, which would remove the port, or lets the gateway ask a caller for a credential. A request the package did not send is seen in the gateway's log |
| 2026-11-30 | For the two gaps that rest on IBKR, nothing is built around the gateway: they are to be understood exactly, with a record and an alert around them. The package's own gaps are to be fixed, three of them first and before the 2.2.0 release. The operator, on the first report of the full read: "If IBKR related gaps cannot be fully resolved by us (and only the vendor) and seem overkill, it is better to understand them perfectly and create a good controll system (logs, alert) around them"; and, of the Drive grant, the tool schemas and standard output, "I propose we adress these and resolve" | The full read (`docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`) lists twenty-five gaps. Two bear directly on an order, and both are in a program this package does not own; what could be built around it is large and would not change it. The others are the package's own and can be dealt with one by one. Nothing is built by this row: it records the direction | IBKR lets the gateway ask a caller for a credential, or opens OAuth to individual accounts. The record shows a write the package did not make. The operator asks for a preventive control after all |
| 2026-11-30 | Google's sign-in is a command the operator runs, never something a call path starts. The stock server sends the package's warnings and errors to standard error, one scrubbed line each, and leaves informational records off. In the stdio transport, file descriptor 1 is pointed at standard error and the transport writes through a duplicate taken first | A model's tool call could open a browser and a local listener and block on a human, and the flow's prompt went to standard output, the protocol stream; the consuming application had already refused the same thing for its own Drive class. A fixed sentence in a tool result tells the operator what to run. For standard output, auditing this package's own `print` calls would not have held the specification's sentence, because libraries print too and their behaviour changes by version (by its 0.9.2 docstring, Crawl4AI's logger moved from standard output to standard error; the floor here is 0.5.0), so the descriptor is reserved instead. For the logs, warnings were chosen because the three lines the read named are warnings (of the three, only the failed audit write was in fact discarded; the other two were printed unscrubbed, a correction of 2026-12-01), and informational lines were left off because nobody had read them for what they hold | A host needs the informational lines, after a pass over what they hold. A transport other than stdio is given standard output. The Drive grant is narrowed or moved to an account of its own, which changes what the sign-in command asks for |
| 2026-12-01 | The Google Drive grant stays `auth/drive`, the whole Drive of the account that signs in, and the package recommends an account used for nothing else (README). The operator moves both projects to such an account, with one Google Cloud project and OAuth client each. The operator: "I want to migrate out of my personla Goog drive to a dedicated on with more space and no contraints. We will add also to a readme that is is recommended to use a dedicated good acc for it" | Google publishes no scope limited to one folder; `drive.file` cannot see files placed by hand, which the package reads (Flex statements); a service account cannot own files on a personal account. With the grant wide, what it reaches is made small by the account instead (the full read of 2026-11-30, gap 3, and the research of that day) | Google publishes a folder-level scope (a `drive.item` scope was seen in Google's console and refused by the Drive API on 2026-11-24, undocumented). The package stops reading files it did not create |
| 2026-12-01 | Review is required for `delete_cache` alone. Every other tool is low-risk by name, the four alert writes, `sync_flex_trades` and the four web tools among them. The host's approver decides each call (`approver=`); without one the call is refused, and the MCP server has none. `actor` labels the caller, `model` or `host`, unverified. The operator: "The host's approver is shown the tool and its full arguments, and the call runs only if approved within that same call. With no approver, the call is refused"; "the list : alert and flex sync are excluded"; "exclude web tools" | OWASP's MCP guide asks for an approval checkpoint on high-risk actions, "e.g., deleting data", and `delete_cache` is the one tool that deletes the operator's data. A price notification is not an execution path (`CLAUDE.md`); `sync_flex_trades` takes no destination; the web tools stay offered as ClaudIA offers them. The approver is the order gates' pattern without Touch ID: bound to one call, kept nowhere, failing closed. The package cannot tell who calls `execute()`, so `actor` is a label for the record, not authority | A tool gains a way to delete data or send it elsewhere; a host needs a review rule that depends on the session (not built); the MCP server gains an approver of its own (not built) |
| 2026-12-01 | Offered tools: the mechanism, and every tool offered. `ClaudeToolkit(…, tools=)` lets a host offer a subset; a tool not offered never runs and is not listed over MCP. The default offers all 44, and `main()` passes nothing. The operator: "(a) piece 3 is only the mechanism, and ClaudIA keeps offering the web tools as today, no extra approval" | Gap 5: the OWASP MCP Security Cheat Sheet asks to "Separate sensitive servers (payment, auth, PII) from general-purpose ones", and one server holds the brokerage tools and the web tools. The package gives a host the means; which tools a host offers is the operator's call, and today it is all of them. The exfiltration chain of `SECURITY.md` § Tool composition stays accepted | A host needs a toolkit or a server without the web tools; the web tools gain a way to send account data out; named groups or a flag are asked for (not built) |
| 2026-12-12 | A finding in the gateway image's system packages that Ubuntu has fixed is fixed in the `Dockerfile`, which now runs `apt-get upgrade` before its install, and not listed in `security/trivy-ignores.txt`. The operator agreed the plan the same day | CVE-2026-136270 (glibc, HIGH) turned the scan red: Ubuntu's fix in the archive since 2026-12-08, the base image last built 2026-12-02, its next build undated (Canonical's last eleven intervals ran 3 to 20 days). § 10's recipe reads two ways for a finding in a base image its publisher has not rebuilt, and its first branch, a fix in this package's own `Dockerfile`, was open. A list entry would keep the scan green if the upgrade stopped working, which is the failure the gate exists to show, and the list holds IBKR's jars only. `apt-get upgrade` never installs or removes a package (apt-get(8)); the new version of each of the 36 pending packages needs nothing the image lacks, checked offline against Ubuntu's signed indexes. Waiting for the base image would have left every push and the weekly run red for an unknown time | An upgrade is kept back, fails in a build, or stops the gateway starting. The base image starts upgrading in its own build. A fixed package is phased and not yet offered to a build |
| 2026-12-12 | `GatewayManager.build_image()` builds with `--pull --no-cache`. The image is still built only when none is under the tag, never on a schedule or because of its age | A cached rebuild kept the base image and every package layer of an earlier build, so an Ubuntu fix reached a machine only through an edit of the `Dockerfile`. Docker's building best practices give the two flags for that: "Use both together to get a fresh base image and re-execute all build steps". OWASP's Docker Security Cheat Sheet, Rule #0: the software in an image "is only patched when the image is rebuilt and redeployed". The cost is accepted: every rebuild downloads IBKR's zip again, unverified locally (the accepted risk of `SECURITY.md` § Supply Chain — Dockerfile now applies to every rebuild), and a rebuild needs Docker Hub, Ubuntu's archive and IBKR's download server. A rebuild when the image is older than its packages was left out of this change | A rebuild fails on an upstream change and the operator needs the previous image. The zip comes to be verified by checksum inside the `Dockerfile`. An automatic rebuild is wanted |
| 2026-12-12 | The gateway container runs with `--security-opt no-new-privileges`, one of `start()`'s run options, so a container made without it is recreated at its next start | OWASP's Docker Security Cheat Sheet, Rule #4: "Always run your docker images with `--security-opt=no-new-privileges`", and no decision either way had been recorded. The image's Ubuntu layers hold seven setuid-root programs, and CVE-2026-136270 escalated through such programs. While every process runs as root the option takes nothing from them; it closes the setuid and setgid route for a process that is not root. The cost accepted: the first start after the change recreates the container and its log goes with it | A process in the gateway needs to gain privileges at run time (none is known: IBKR's `bin/run.sh` starts `java` with no change of user). Docker changes the option's meaning |
| 2026-12-12 | The gateway runs as `ibkrgw`, uid and gid 10001, set by `USER` in the `Dockerfile`, not by `docker run -u`; the account owns `logs/` and `.vertx/` under the working directory and nothing else | OWASP's Docker Security Cheat Sheet, Rule #2: "Configuring the container to use an unprivileged user is the best way to prevent privilege escalation attacks"; Docker's building best practices ask for an explicit UID/GID. 10001 is used by nothing in the base image and is not 1000, its `ubuntu`. The two folders are what `docker diff` showed the running gateway writing there; the JVM's `/tmp` is already 1777. In the image, not a run option, because `-u` would also reach an image built before, whose folders are root's. The limit, stated where the control is: a non-root user does not protect the session, because a foothold in the gateway is inside the process that holds it; it limits what a foothold can change in the container, and its reach toward the Docker VM. The cost accepted: an image built before keeps root until it is rebuilt, and the rebuild recreates the container | The gateway is seen writing somewhere else (a new IBKR build, a log setting): the folder joins the account's, by measurement, with the test. A rebuilt image fails to start, log or take a login as `ibkrgw` |
| 2026-12-18 | The base image's service manager, Pebble (`/usr/bin/pebble` and its state folder `/var/lib/pebble`), is removed by a `RUN` of the `Dockerfile`, and nothing is listed for it in `security/trivy-ignores.txt`. The operator chose the removal on 2026-12-17 and had it tried in CI before it was written | Six advisories rated HIGH on that one file turned the scan red on 2026-12-17. The scan had reported the same file before, on 2026-11-19, while it was still red on IBKR's jars. The six are in the standard library of the Go release the program was built with (fixed in Go 1.27.5 of 2026-12-08), and Go publishes security releases about once a month. Ubuntu ships the program inside its own image and outside any package (Canonical, https://bugs.launchpad.net/bugs/2153133: "For the time being, Pebble isn't delivered via a deb"), so the `apt-get upgrade` of 2026-12-12 cannot reach it; on 2026-12-17 no build of the base image carried the fixed Go, and Pebble's newest release (v1.33.4, 2026-12-07) is a day older than it. § 10's first branch, a fix in this package's own `Dockerfile`, was open, as it was for glibc: nothing the image runs names the program (the `Dockerfile`, its two scripts, `conf.yaml`, the base image's entry script, and every file of IBKR's zip, its 4,879 class files included). The OWASP MCP guide, § 6, asks of a container to "drop all unnecessary container packages, dependencies, or Linux capabilities to limit residual attack surface" (written for the server's own container, read here for the gateway's), and NIST SP 800-40 Rev. 4 § 2.1 names removal as a way to avoid a risk: "eliminating the attack surface, such as by uninstalling the vulnerable software". The list was the other branch: six ids that day and more with each Go release, for a program the image never starts. It is not the path left out of the scan that the row of 2026-11-29 rejects: the scan still reads the whole image, and the file is not in it. Measured first (draft pull request 19, CI run 50227721645, closed unmerged): with the line the scan has no row for the file, 28 rows where run 50193546620, on the same base image, has 29. The limits, stated where the control is: the file stays in the base image the gateway image is built on; only CI's linux/amd64 build was read and scanned; CI does not start a container from the image | A rebuilt image fails to start or to take a login. Ubuntu stops shipping it: the line then removes nothing (`rm -f`) and can go. Ubuntu delivers Pebble as a package: the line is replaced by the package's removal, or dropped if the upgrade then reaches it. The gateway or this package comes to need a service manager. A scanner that reads an image's layers, not its final file system, is adopted: it will still find the file |
| 2026-12-18 | An attach reads its parent again after Gate 2 and sends the child only if IBKR still reports the working order the dialog showed. The check is made once, at placement; nothing reads the parent after the request is sent, IBKR's own questions included | The review of the order path, finding 4: the parent was read once, before Touch ID, so a parent cancelled, filled or cut while the human decided still had its child sent. The operator, 2026-12-18: while an order is being placed, a parent that is no longer true or is different stops the child; once the order is placed, a parent that changes is the trader's to manage | IBKR is shown to take a child whose parent ended between the second read and the request |

---

## 9. Known limits and open items

- **The sandbox child runs as the operator.** The allowlist is the boundary; there is no
  OS-level confinement. (§ 6.3)
- **In-process bypass of Gate 1 by design.** `place_order(authorization=…)` trusts a value
  only `_authorize_order_write` should mint; the AST test holds the minting site, not the
  caller. (§ 6.1)
- **The gateway asks a caller for no credential while a session lives, and a container that has a
  network reaches it** (measured 2026-11-29 with the reachability probe, from the default bridge
  and from a Docker network of its own: SECURITY.md § Residual risk). No cookie is needed, and
  the two gates are in `IBKRClient`, not in the gateway. Putting the other container on a network
  of its own kept nothing out; only a container with no network was kept out. Moving the gateway
  to one was not measured and, by reading, would not close the way in through the host. Not
  closed. What stands in is a rule for the operator's containers, not a control: `--network none`,
  or no session held. Nothing that would let the gateway tell its callers apart is built. This
  line said "accepted while no other container shares the host" until 2026-11-29; nothing checks
  that condition.
- **By reading, the same holds for a program on the machine itself, and the package does not
  see either caller (2026-11-30).** The first row of that measurement is the host, with no
  cookie: one request, typed by the operator. A program running as the operator needs no
  container, and the rule above does not speak of it. Nothing here lists another container or
  reads who called the gateway: `read_login_events` reads the gateway's log for the lines of a
  login only, and the audit record holds the tool calls served and the order and session writes
  made, not every request sent. By reading, a caller without the operator's identity could be
  shut out by a credential, provided the gateway's own listener can be confined to its
  container's loopback, which is not known; a program running as the operator and aimed at this
  setup could not be shut out by this package on one account, which is the line this section
  draws below for the SSE token. No design is adopted, and by the operator's decision of that day
  none is built before the guidelines are settled (§ 8;
  `docs/audits/gateway-caller-exposure-2026-11-30.md`).
- **Limits found by the full read of 2026-11-30**
  (`docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`, which lists twenty-five
  gaps), none of them changed here:
  - **closed 2026-11-30:** when a tool needed Google Drive and found no usable token,
    `GDriveCache._get_service` and `WebDocsStore` ran Google's interactive sign-in inside the
    server's process. By its source it prints to standard output, which in stdio mode is the
    protocol stream, opens a browser and listens on a local port (read, not run). Both now
    raise `DriveSignInRequiredError`; signing in is the command
    `python -m ibkr_core_mcp.gdrive_auth`; and while the stdio transport runs, standard output
    is reserved for the protocol, with exceptions: start-up before the transport and shutdown
    after it, output buffered before it started, a write to `sys.__stdout__`, and a server
    started with standard error closed (SECURITY.md § MCP Transports);
  - **closed 2026-11-30, for warnings and errors:** the package puts a `NullHandler` on its
    logger and `mcp_server.main()` configured none, so the stock server discarded the
    package's log records, a failed audit write among them. (The read also named a fired price
    alert and the SSE token's line; those were printed unscrubbed by Python's last-resort
    handler, since under `python -m` the server's logger was `__main__`. Measured 2026-12-01.)
    `main()` now sends warnings and errors to standard error, one scrubbed line each, and the
    server's logger is named for the package. Informational records are still discarded, on
    purpose: they were never read for what they hold;
  - the Google Drive grant is `auth/drive`, the whole Drive. It was `drive.file` until commit
    `f036b9b` (2026-06-23), widened because that scope could not see folders the operator made.
    **Kept, decided 2026-12-01:** Google offers no scope limited to one folder, so the README
    recommends a Google account used for nothing else (decision log);
  - **closed in 2.2.0:** no tool schema set a `pattern` on a string field, so a string's format
    was checked by the handler that read it or not at all. Every string field now carries an
    `enum`, one of 15 kinds (an anchored `pattern` and a `maxLength`, `_STRING_KINDS`) or, for
    free text, a `maxLength` alone, and invariant 11 holds it (`test_tool_schema_strictness.py`;
    SECURITY.md § Tool inputs and outputs, *String kinds*). The other half of that finding was
    **closed on 2026-11-30**: the read found that no schema set `additionalProperties` to false (measured
    in-process on the 44 definitions; the server's own two by reading), so an undeclared
    argument passed validation. All 46 now set it, and invariant 11 holds it
    (`test_tool_schema_strictness.py`);
  - an unknown resource address is answered as a success, where the specification asks for a
    JSON-RPC error; and no test holds the HTTP transport's bind to `127.0.0.1`;
  - the modules that log outside the model layer are more than the four named below, and one of
    those four has no logger.
  The same read answers some of the limits already on this page against the practice that names
  each, and finds the server to be a legacy one in the specification's terms.
- **By reading, the scraper's profiled browser opens a debugging port (2026-11-30).** For a site
  with a saved login profile `local_browser._browser_config` asks Crawl4AI for its managed
  browser, and Crawl4AI 0.9.2, read in an installed copy, launches it with
  `--remote-debugging-port` (9222 unless set). A program that connects to such a port can drive
  that browser while the scrape runs. Not run, not measured, and nothing is changed for it; it
  was found by the independent reader of the document above (its § 9).
- **Nothing watches the guidance (2026-11-30).** § 7's jobs watch code, dependencies and the
  image. A changed baseline, a new revision of the MCP specification or a new OWASP publication
  reaches this repository only when someone looks. A watch is proposed, not built (§ 7).
- **`--transport sse` is the HTTP+SSE transport the MCP specification deprecated** (in protocol
  version `2025-03-26`; noted here 2026-11-30). The specification says existing implementations
  "**SHOULD** migrate to" Streamable HTTP. That is not done and no replacement is decided. Its
  controls are unchanged and it is off by default (`SECURITY.md` § MCP Transports).
- **In-memory secrets.** `Config` holds the Flex token and the Firecrawl key as `SecretStr`;
  the session cookie and the SSE token are plain strings, and each secret is a plain string at
  the one place that sends it. **Secrets at rest are in the OS keychain** since 2026-11-09
  (`secret_store`; the 2026-10-16 deferral lifted). A `.env` still works, as the fallback store,
  and is plain text at 0600 — `python -m ibkr_core_mcp.secret_store list` shows which secrets
  still sit there, `import-env` moves them. The Drive OAuth token and the SSE token stay 0600
  files the package writes itself.
- **A run started with the suite's guards off on purpose is not a gate (2026-11-18).** A
  `--noconftest`, `-p no:…` or `-o addopts=` typed on the command line, or an edited
  `tests/__init__.py`, conftest or hook, still runs without the guards of § 6.7. That is a
  decision made in the command, like `git push --no-verify`; the same option coming from the
  environment is refused (§ 6.7, register F59). Outside the hook, the package refuses only what
  imports it: a value that steers pytest away from the suite (`--help`, `--ignore=tests`, a
  doctest glob or `--doctest-modules`) starts a run that collects no test of the suite and meets
  no refusal. It can still import the package's modules, or run an example from a document (two
  audit files hold `>>>` lines today; the package and `scripts/` none), with no guard. The hook
  refuses all of them. Nor is a second session refused when it is started inside a
  process that has imported the package and given `--noconftest` through its own
  `PYTEST_ADDOPTS`: the suite starts one only in the children of two tests, one with nothing set,
  the other setting a variable to see it refused. Two variables are not refused, because neither
  changes which tests run: pytest's `PYTEST_DEBUG_TEMPROOT` moves `tmp_path`, and pytest-timeout's
  `PYTEST_TIMEOUT` moves the 300 s backstop, so a run can hang or fail but not pass.
- **Coverage as a security instrument** — a named-module branch-coverage report — is
  proposed in the audit and not started.
- **The keepalive tickles with `GET /tickle`** where IBKR documents a POST, as the consumer's
  script has since 2026-08-06 (a GET answers 200 and renews); a change to POST is a behaviour
  change to measure on the live gateway first (F45 design § 11.3).
- **CodeQL cannot see tool inputs.** Do not read its zero as coverage of the model boundary.
- **Logs outside the model layer are not scrubbed.** `flex_query`, `gdrive_auth`, `web_scraper`
  and `streaming` log through their own loggers; a logger-level filter would not reach them
  (§ 8). The redaction guarantee is for what reaches the model and for the model layer's own
  log calls; a host that ships logs elsewhere should filter at its handlers.
- **Read-then-fetch exfiltration under prompt injection (2026-09-14).** A hostile page can
  have the model read account data and send it to a public host through a fetch tool. Accepted:
  no credential or order is reachable; every fetch tool is `openWorldHint=true`; the URL is in
  the transcript (§ 8; `docs/audits/owasp-mcp-guide-applicability-2026-09-14.md` § Phase 3 E).
- **The SSE token is a bearer credential on a local file.** Anything running as the operator
  can read `~/.ibkr_core/mcp_sse_token`, which is the same boundary as the `.env` and the
  browser cookie store: the gate defends against *other* local principals, not against code
  running as the operator (§ 6.6).
- **Resolver divergence between layer 1 and the fetcher.** Layer 1 and the per-request hooks
  each resolve names independently of Chromium's or httpx's resolver; a TTL-0 rebinding name
  that answers public to the guard and private to the fetcher is still theoretically possible.
  DNS pinning (resolve once, dial the classified address) is the next step if it ever matters.
- **The login window's profile is a store at rest, and its Chrome talks to Google.**
  `~/.ibkr_core/login-chrome` keeps the gateway's `localhost` cookies (encrypted by Chrome, `0600`
  in a `0700` profile — modes that are Chrome's, not enforced here), a three-URL history and
  Chrome's lock after a close; the Chrome that runs on it contacts Google by itself at launch.
  Not determined: which request sets Google's `NID` cookie, and whether crash reports are
  enabled in that profile (`SECURITY.md` § The login window's profile, 2026-11-11).
- **The audit record is evidence, not a gate, for review as for the order writes (2026-12-01).**
  OWASP's *AI Agent Security Cheat Sheet* asks to "Fail closed when risk classification, approval
  validation, policy lookup, or audit logging fails." The first three fail closed here (invariant
  14); the fourth does not: a failed audit write is one warning and never stops a call (`audit.py`;
  `SECURITY.md` § Audit Record). Not met, by the existing design; a verdict for the operator, not
  widened by 2.2.0.
- **Gap 8's second half is open, and the paced wait was measured, not built (2026-12-01).** A
  page's text has no cap: `fetch_page` and `crawl_site` return what the page holds. Gap 8's first
  half is invariant 16, which refuses rather than waits: a paced wait was measured to stall the
  MCP server (measured live: all four answers held to 15.44 s) and was not built.

---

## 10. Change recipes

**Add a tool.** Add the definition with a `capabilities` set (never `ORDER_EXECUTION`) and a
closed schema (`"additionalProperties": False`, with every argument the handler reads declared
in it, and every string argument built from a kind, `{**_STRING_KINDS["…"], "description": …}`,
or given an `enum`, or, for free text, a `maxLength` and a line in `_MAX_LENGTH_ONLY`); add the
handler to `execute()`'s dict (the call records its audit entry there — nothing to add); declare `review`, `"required"` unless the operator has decided the tool is low-risk (next recipe); if it writes anywhere, add it to the mutating-tool list in
`test_tool_capabilities.py` and to SECURITY.md's capability table; if it fetches a URL, call
`_validate_public_url` first and, if it opens a browser, install the route guard; if it shows
an exception, wrap it in `redact_error`. Run `pytest -m security`; every one of those is a
failing test if forgotten.

**Make a tool low-risk.** A decision, not a default. Set `"review": "not_required"` on its definition,
add its name to `LOW_RISK` in `tests/security/test_tool_review.py`, and give the reason in
`SECURITY.md` § Capability declarations, in one commit. The reverse, for a tool that comes to delete
data or send it elsewhere, is `"required"`: a host without an approver then refuses it, and so does
the MCP server.

**Offer fewer tools.** A host passes `ClaudeToolkit(…, tools={…})` with the names it offers. Nothing
else changes: `.tools` lists only those, `execute()` refuses the rest as `not_offered`, and
`build_server(toolkit, …)` lists only those beside its two. Never filter `toolkit.tools` by hand
instead: a tool left out of the list but still routed would run (invariants 11 and 15).

**Change the tool-call limit.** Change `rate_limiter.TOOL_CALL_LIMIT` (or `TOOL_CALL_WINDOW_S`)
and the figure `SECURITY.md` § Rate Limiting and Retry Safety states in bold, in one commit, with
the reason. `test_documented_controls.py` reads both and fails when they differ, and
`test_tool_call_limit.py` pins the operator's figure, so it changes too. Never make the limit wait
instead of refuse (invariant 16).

**Add an IBKR endpoint.** Validate every path-interpolated identifier with the regex helpers
in `client.py`. If it writes an order, it is one of the seven functions in `GATED_OWNERS` (the
six public writes plus `_resolve_one_reply`) or it does not
exist, and it carries `@_audited_write("<its name>")` so the record sees it. If it mutates anything else, the tool that exposes it declares `ACCOUNT_STATE`.

**Add a subprocess.** Add the module to `ALLOWED_SPAWN_MODULES` with a one-line reason; list
form; constants or stdin, never a model-derived argument; never `shell=True`.

**Expose something new to strategy code.** Add it to `build_sandbox()`, to the frozen set in
`test_sandbox_boundary.py`, and — if it is a pandas/numpy name — to the allowlist after
checking it accepts no path, buffer, callable or string that is resolved as a name. Test what
it *can* do in a fresh child (`run_backtest`), never in the pytest process, which has already
run everything once: `tests/security/test_sandbox_cold_path.py` says why.

**Change a gate.** Read CLAUDE.md § Security and SECURITY.md § Two-Gate System first; the
policy (`LAPolicyDeviceOwnerAuthentication`, once per write, dialog per reply) is deliberate.
Then run `test_order_write_boundary.py` and update the same three documents in one commit.

**Accept a pip-audit finding.** Only if there is no fixed release. One line in
`security/pip-audit-ignores.txt`: ID, why the code path is unreachable or the risk accepted,
date added, re-check date.

**Accept an image-scan finding.** Fix it where this package can: its own `Dockerfile`, the base
image it names. A finding in the base image is first tried in the `Dockerfile`: an upgrade of its
packages (glibc, 2026-12-12), or the removal of a program nothing in the image starts (Pebble,
2026-12-18), once that is shown by reading, the scan is seen without its row, and a test holds the
line. Removing what the scan reports is never the answer for a program the image uses. Where the
package cannot fix it — a library IBKR ships inside its zip, or a finding in the base image that
neither of those reaches — read the advisory's own words, then the gateway as
shipped, and place it (SECURITY.md § Supply Chain — the libraries inside IBKR's zip): a condition
the image does not meet, code nothing refers to, or code the gateway uses. Then one line in
`security/trivy-ignores.txt`: the id alone, under a comment that gives the reason and the date.
No expiry date. If IBKR's zip is a new build (`security/gateway-zip.sha256`), every entry is
placed again before the checksum is changed.

**Add a gateway operation.** It is the operator's, never the model's: no tool, and no import of
`ibkr_core_mcp.gateway` in the model layer (`test_gateway_boundary.py`, checks 1–2). A session
write — `/logout`, `ssodh/init`, a container restart, the login page — lives in the gateway
package's owner set and nowhere else (checks 4–5); it pins its URL before any certificate-exempt
request (`test_tls_policy.py`), renders every exception through `redact_error`
(`test_error_redaction.py`), names only this package's commands and documents in its strings,
spawns from `gateway/manager.py` alone with constants or a timeout as its arguments, and its unit
tests patch `subprocess.run` / `Popen` by name — door 6 refuses the real `docker`, `open` and
`caffeinate`.

**Add a secret.** Add its variable name to `SECRET_NAMES` in `config.py`; read it from
`EnvFile.secrets` (or `Config`) as a `SecretStr`; unwrap with `.get_secret_value()` only where
it is sent; never put it in `os.environ`. The OS keychain reads it under the same name with no
further code (`secret_store.resolve`), and `python -m ibkr_core_mcp.secret_store set NAME` stores
it — a host's own name needs `--names`. Invariant 12's structural test refuses a new
`load_dotenv`; a new secret read through `os.environ.get("NAME")` is covered by
`test_no_live_io.py`'s derived scan.

---

## 11. Cross-references

- Controls and disclosure: `SECURITY.md`
- Contributor rules: `CLAUDE.md` § Security & Fingerprint Authentication
- The audit that produced this document, with probe evidence: `docs/audits/security-architecture-audit-2026-09-13.md`
- The external baseline (OWASP MCP guide v1.0), mapped section by section: `docs/audits/owasp-mcp-guide-applicability-2026-09-14.md`
- The operator's MCP security checklist (29 items, eight sections), answered item by item, with the checklist's own text in full in its appendix (added 2026-11-11): `docs/audits/mcp-security-checklist-2026-11-09.md`
- The gateway's callers, read against the catalogued weaknesses, OWASP, NIST and IBKR's own pages, with the requirements and designs proposed and the sources never read (2026-11-30): `docs/audits/gateway-caller-exposure-2026-11-30.md`
- OWASP's MCP Security Cheat Sheet and the MCP specification's current revision, read against the whole package, with every gap listed once (2026-11-30): `docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`
- Earlier security audits: `docs/audits/security-audit-2026-07-11.md` and predecessors
- Order flow examples: `docs/order-management-examples.md`
- Web scraper boundaries: `docs/web-scraper-reference.md`, `docs/web-scraping-methodology.md`
