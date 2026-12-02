# OWASP's MCP Security Cheat Sheet and the MCP specification's current revision, read against the whole package — 2026-11-30

**Kind.** A full read, not a fix and not a plan. `gateway-caller-exposure-2026-11-30.md` followed
one issue, the gateway's callers, and met two sources this package had never been read against as
a whole. The operator, the same day: "we should start from there first to have a full assesment
before starting a fix plan", and, of the gaps found by following one issue, "we are risking
overkill for not actually solving the issue : IBKR's gateway itself". This document is that
assessment. **Nothing is built, nothing is changed in the package, and nothing was run against a
gateway or a running server.** Like every file in `docs/audits/`, it is dated evidence and is not
edited retroactively.

**What was read.**

- OWASP Cheat Sheet Series, *MCP (Model Context Protocol) Security Cheat Sheet*, as it stood on
  2026-11-30: its twelve practices, 69 bullets. Its overview and its closing list of do's and
  don'ts repeat the practices; where one of them adds something, § A says so.
- The MCP specification at its current revision, `2026-07-28`: 16 lines selected from its pages
  on tools, resources, the two transports, authorization, the base protocol and the changelog,
  being those that ask something of a server that bears on security or on conformance. The
  selection is this document's; the specification does not number them.

**Not read here.** OWASP's *Securing Agentic Applications V2*, OWASP's guide for using
third-party MCP servers, the OpenSSF baseline, and the ten items of OWASP's MCP Top 10. Whether
they become sources is the operator's decision. Reading the cheat sheet here does not make it a
baseline of this package either: that too is undecided.

**How each line is answered.** YES: held, with the test or file named. PARTIAL: held in part,
the gap named. NO: not held. N/A: asked of someone else, or of a deployment this is not. Many of
the cheat sheet's bullets are written for the program that *uses* MCP servers (a host). Such a
line is N/A. Where a server can make the host's work easier the evidence cell says how, but that
is a note and not an answer. A line is answered for the server only where a server can itself do
what the bullet says. An answer taken from an earlier document of this repository cites it;
where the tree at `d9ad00a` was found to differ from that document, the cell says so. One point
was measured for this read (§ A, practice 2); the rest is by reading.

**Result.**

| | YES | PARTIAL | NO | N/A | Total |
|---|---|---|---|---|---|
| Cheat sheet, 69 bullets | 10 | 19 | 8 | 32 | 69 |
| Specification, 16 lines selected | 6 | 2 | 5 | 3 | 16 |

The totals are counted from the tables below by a script, not by eye.

**What matters most in it.** Two gaps bear directly on an order and rest on IBKR: the gateway
authenticates no caller, and the session it serves has every right of the login. Everything else
is the package's own or shared with the host or the operator. Four things were not in any
document of this repository before this read: a tool's path can write to standard output and
start an interactive sign-in (§ B); the server discards its own log records (§ B); the tool
schemas admit arguments they do not declare (measured); and the server speaks an older protocol
revision than the current one. One was on record only as a commit message: why the Google Drive
grant is the whole Drive. § C keeps apart what is IBKR's and what is the package's, and § D lists
every gap once.

**Reviewed.** An independent reader was given this document and the saved sources and asked to
find what does not hold. It reported twenty-eight points; each was checked and each held. § F
lists what changed because of them.

---

## A. The cheat sheet, practice by practice

"Server" in the Whose column is this package. "Host" is the application that connects to MCP
servers and shows the model's tool calls to a person.

### 1. Principle of least privilege

| Practice (condensed) | Whose | Answer | Evidence · gap |
|---|---|---|---|
| Minimum permissions for each server | Server, operator | PARTIAL | Within the process, every tool declares its capabilities and none can execute an order (invariants 1, 3). The process itself runs as the operator with everything the operator has: see practice 3 |
| Scoped, per-server credentials; none shared across servers | Server | PARTIAL | Each credential is for one service and is sent only to it, and none is handed to another MCP server. But two are not scoped (the next line and the one after it), and the process holds more than the four a first count gives: the IBKR session, the Flex token, the Firecrawl key, the Drive OAuth token with its client secret, the SSE token, the scraper's saved site logins and the login window's cookies. The Drive credential helper is written to be shared with the consuming application (`gdrive_auth.py`) |
| Narrow OAuth scopes | Server | **NO** | The one OAuth grant, Google Drive, is asked for with `https://www.googleapis.com/auth/drive` (`cache.py`, `web_scraper.py`), "full read/write access" in `cache.py`'s own words. It was not always so: `security-audit-2026-05-26.md` (CA-05) records `drive.file` as a PASS, and commit `f036b9b` of 2026-06-23 widened it, "was drive.file, couldn't see user folders". The package reads files the operator places in Drive (the Flex archive under `account_data/`), writes its cache and page snapshots, uploads the trade database and deletes cache files. **No document records the wide scope as a limit, and the audit of May still says the opposite** |
| Short-lived tokens over long-lived ones | Server | PARTIAL | The SSE token lives for one launch; the IBKR session for a day at most by IBKR's FAQ. The Flex token, the Firecrawl key, the Drive refresh token, the login window's cookies and the scraper's saved logins are long-lived |
| Read-only access enforced at the data source | Server, IBKR | **NO** | The brokerage session carries every right of the login, and the gateway serves it to any caller (`gateway-caller-exposure-2026-11-30.md`). The Drive grant is read, write and delete over the whole Drive. Whether the Flex token can do anything but read was not checked for this read |
| After enabling a read-only mode, verify it took effect | Server | N/A | There is none to verify yet |

### 2. Tool description and schema integrity

| Practice (condensed) | Whose | Answer | Evidence · gap |
|---|---|---|---|
| Inspect every description and schema before approval | Host | N/A | Note: a test holds each tool's declared capabilities to what its handler's source does (invariant 3). The description's own text is checked only for the words "read-only" (`tests/claude_tools/test_tool_descriptions.py`) |
| Treat the whole schema as an injection surface | Host | N/A | Note: the schemas are static, in source |
| Pin reviewed tool definitions by hash; review on change | Host | N/A | Note: the tool set is the installed version's, and nothing is loaded at run time |
| Run a scanner such as `mcp-scan` | Operator | N/A | None has been run against this server (gap 16) |
| Strict JSON Schema: `additionalProperties: false`, and `pattern` "(or similar)" on string fields | Server | **NO** | **Measured for this read** on the 44 definitions of the tool layer: none sets `additionalProperties` to false and none carries a `pattern`; on one tool, an argument the schema does not declare passed validation while a missing required argument was refused. By reading, the server's own two definitions set neither. Of 90 string properties, 12 carry an `enum`, which is the "or similar". What holds instead: validation against the schema is on and tested (invariant 11), every value that enters a URL path is checked where it is used (invariant 9), and by a reading of the 44 handlers none reads a key its schema does not declare |

### 3. Sandbox and isolate MCP servers

| Practice (condensed) | Whose | Answer | Evidence · gap |
|---|---|---|---|
| Run a local server in a sandbox with minimal privileges | Server, operator | **NO**, by decision | The server runs as the operator because Touch ID, the dialog and the browser's cookie store exist nowhere else (`SECURITY.md` § Security Scope). Containers were classed not applicable on 2026-09-14. Nothing confines the process |
| Restrict the file system to required directories | Server | PARTIAL | Nothing at the operating-system level. A tool argument that names a file is resolved under the package's own directory; strategy code is kept from the file system by an allowlist (invariant 4), not by the operating system |
| Disable network access unless needed | Server | PARTIAL | The network is the server's function, so it cannot be off. Two listeners open that the work does not need: by reading, the debugging port of the scraper's browser on a saved profile (`gateway-caller-exposure-2026-11-30.md` § 9), and the local listener of Google's sign-in step when a tool call finds no usable Drive token (§ B) |
| Use stdio for local communication | Server | YES | The default transport (`mcp_server.main`) |
| Separate sensitive servers (payment, auth, PII) from general-purpose ones | Server | **NO** | One server holds the brokerage tools and the four web tools. `SECURITY.md` § Tool composition under prompt injection describes what their combination allows: a fetched page can have the model read account data and send it out through a fetch tool, "not closable inside this package without breaking the web tools". Whether two servers would close it is not said by the cheat sheet, and by reading they would not alone: a host that connects both still has both sets of tools in one conversation, which is why the cheat sheet's practice 8 asks hosts to watch data flowing between servers |

### 4. Human-in-the-loop for sensitive actions

| Practice (condensed) | Whose | Answer | Evidence · gap |
|---|---|---|---|
| Explicit confirmation for destructive, financial or data-sharing operations | Server, host | PARTIAL | Every order write: Touch ID, then a dialog (invariant 1), for a caller that goes through this package. Nothing of the package's own stands before the alert writes, `delete_cache` (deletes files in Drive), `sync_flex_trades` (uploads the trade database to Drive) or the fetch tools; the server marks them destructive or open-world (`mcp_server.tool_annotations`) so that a host can ask |
| Show the full parameters, not a summary | Host | N/A | Note: no tool places an order. For a write made through the client, Gate 2 shows the whole order |
| Never auto-approve tool calls | Host | N/A | |
| The confirmation cannot be bypassed by text the model writes | Server | YES | The dialog and the fingerprint are outside the protocol; no tool result or model output can answer them (`SECURITY.md` § Two-Gate System). By reading, a caller that goes straight to the gateway meets neither (the gateway finding) |
| Do not take a tool's availability for consent | Host | N/A | |
| Decide which operations need more authorization by their effects, not by a read/write label alone | Server | PARTIAL | The capability registry is a set of labels, held by test (invariant 3). Only order writes get an authorization of their own, and no tool reaches one |
| Choose controls by risk; bind an approval to the action and its arguments; prevent reuse | Server | PARTIAL | For order writes, all of it: one authorization per write, bound to the hash of that write's account and body, 300 s, never stored (`docs/security-architecture.md` § 6.1). For the state-changing tools of the first line, no control of the package's own |
| Payment terms set by a server | — | N/A | No tool is paid for by the caller |
| A spending limit for every paid integration, and a total | Server | PARTIAL | `firecrawl_search` spends the operator's Firecrawl credits. Each call is clamped to ten results (`web_scraper.py`); nothing limits the total |

### 5. Input and output validation

| Practice (condensed) | Whose | Answer | Evidence · gap |
|---|---|---|---|
| Validate all inputs | Server | YES | Invariants 11 and 9; practice 2's last line is the limit of it |
| Sanitize against SQL, command and path injection | Server | YES | Bound SQL parameters; list-form processes from three modules (invariant 8); paths resolved under a root (the checklist of 2026-11-09, item 6.1) |
| Validate and sanitize outputs before they reach the model | Server | PARTIAL | Every error passes one redaction (invariant 6). A fetched page's text is returned as fetched: `SECURITY.md` says no sanitiser here claims to neutralise an instruction hidden in it |
| No raw shell commands or unchecked paths | Server | YES | Invariant 8 for processes; the under-root check for paths |
| SSRF: no arbitrary URL from the model without a strict allowlist | Server | PARTIAL | Internal targets are refused at two layers (invariant 5). Any public address is fetched, which is what the web tools are for; there is no list of permitted hosts |

### 6. Authentication, authorization and transport security

| Practice (condensed) | Whose | Answer | Evidence · gap |
|---|---|---|---|
| Authentication on remote endpoints | Server | N/A | There is no remote endpoint |
| OAuth 2.1 profile with the `resource` parameter | Server | N/A | |
| Validate a token's audience; never pass it upstream | Server | N/A | No such token exists. The SSE token is compared whole and sent nowhere |
| Authorization checked on every protected request; a session id is never authentication | Server | YES | The bearer token on every request to `/sse` and `/messages/` (invariant 10) |
| TLS for remote connections | Server | N/A | |
| Verify a remote server's identity | Host | N/A | |
| Rate limits, quotas and timeouts | Server | PARTIAL | Calls to IBKR are paced per endpoint by the package (`rate_limiter.EndpointPacer`) and strategy code is capped. Nothing limits tool invocations as such. List outputs are capped; a page's text is not (the checklist of 2026-11-09, item 6.3) |
| OAuth access and refresh tokens in the operating system's credential store | Server | **NO** | The package's one OAuth token, Google Drive's, is a file that also holds the client secret (`docs/security-architecture.md` § 9). The API keys, which are not OAuth tokens, can be kept in the keychain since 2026-11-09; a plain-text `.env` remains a supported store |
| No OAuth token in plain text in a configuration file or in application settings | Server | PARTIAL | The Drive token is not in a configuration file: it is a file of its own, written with mode 0600; the mode of a token file that already exists is not checked when it is read. It is in plain text |
| Bind local HTTP to localhost | Server | YES | By reading, `mcp_server.py` starts the HTTP server on `127.0.0.1`. No test holds the bind |
| Validate `Origin`; 403 for an invalid one | Server | YES | `tests/security/test_transport_security.py` |
| Validate `Host` | Server | YES | The same test: 421 |

The cheat sheet's overview also says "The older HTTP+SSE transport is deprecated." That is not
one of this practice's bullets; it is answered in § B, where the specification says it. Its
closing list of don'ts adds one line no practice has: "Store secrets in source code, plaintext
config files, or logs." The `.env` route above is a plain-text file; `docs/security-architecture.md`
§ 9 already lists it as a limit.

### 7. Optional message-level integrity

N/A, no bullets. The cheat sheet itself says not to present message signing as a requirement.

### 8. Multi-server isolation and cross-origin protection

| Practice (condensed) | Whose | Answer | Evidence · gap |
|---|---|---|---|
| Treat each server as its own untrusted domain | Host | N/A | |
| No description may steer another server's tools | Host | N/A | Note: a search of this server's 46 descriptions and parameter descriptions for a reference to another server or an outside tool found none. A search, not a proof |
| Watch for data flowing between servers | Host | N/A | |
| A proxy or gateway that enforces isolation | Host | N/A | |

### 9. Supply chain security

| Practice (condensed) | Whose | Answer | Evidence · gap |
|---|---|---|---|
| Install servers from trusted sources | Installer | N/A | Note: releases go to PyPI by Trusted Publishing |
| Review a server's source before installing | Installer | N/A | Note: the source is public |
| Verify integrity by checksum or signature | Server | PARTIAL | The releases carry attestations; they were verified once, by hand, for 2.1.0. IBKR's zip is held to a recorded checksum in CI, which by `SECURITY.md`'s own words "does not verify what a user's own `docker build` downloads" |
| Scan dependencies for known vulnerabilities | Server | YES | pip-audit on a fresh resolve and a scan of the gateway image, per push and weekly (`docs/security-architecture.md` § 7) |
| Watch for changed descriptions after installation | Host | N/A | |
| Check package names for typosquatting | Installer | N/A | |
| A scanner for installed servers | Host | N/A | |

### 10. Monitoring, logging and auditing

| Practice (condensed) | Whose | Answer | Evidence · gap |
|---|---|---|---|
| Log every tool invocation with full parameters, context and time | Server | PARTIAL | The audit record holds every tool call and every order or session write since 2026-11-09 (`SECURITY.md` § Audit Record). Not "full": a value is cut at 200 characters and a mapping at 50 keys, so a long strategy is not recoverable. A read of one of the four resources leaves no record. And a failed write of the record is one warning that the stock server discards (§ B) |
| Feed the logs to a SIEM | Operator | N/A | One operator, local logs |
| Alert on unusual patterns | Server, host | **NO** | Nothing alerts (the checklist of 2026-11-09, item 8.3). The anomaly this deployment would most want surfaced is a write at the gateway that the package did not make |
| Redact secrets and personal data from logs | Server | PARTIAL | The audit record and everything the model layer logs pass the redaction. Other modules log exceptions through their own loggers unscrubbed: at least `flex_query`, `web_scraper`, `streaming`, `cache`, `store`, `flex_sync`, `flex_import`, `local_browser` and `client`. The list of four in `docs/security-architecture.md` § 9 is out of date, and one of its four, `gdrive_auth`, has no logger |
| Regular audits and simulated attacks | Server | PARTIAL | Dated audits, a suite that reads the source for each boundary, a mutation battery, and live looks at the running gateway (2026-11-09, 2026-11-29) and at a real browser. No simulated attack against a running MCP server, and no test from outside |
| Judging a third party's records | — | N/A | |

### 11. Consent and installation security

| Practice (condensed) | Whose | Answer | Evidence · gap |
|---|---|---|---|
| A clear consent dialog before a new server is connected | Host | N/A | |
| Show the exact command a local server is started with | Host | N/A | Note: the documents give the command in full |
| Identify the server's source and publisher | Host | N/A | Note: the package is published under one project name, with attestations |
| Ask again when tool definitions change | Host | N/A | |
| Web content must never trigger an installation | Host | N/A | Note: nothing in this package installs or starts a server on anyone's behalf |

### 12. Prompt injection through tool return values

| Practice (condensed) | Whose | Answer | Evidence · gap |
|---|---|---|---|
| Treat every tool response as untrusted | Host | N/A | |
| Separate and label tool data; tell the model it is data | Host; a server can mark what it returns | **NO** | A search of the tool layer, the scraper and the server for any wording that marks returned web text as untrusted content found none. The text of a fetched page reaches the model as the tool's result |
| Filters only as an extra | Host | N/A | The package has none and claims none |
| Enforce authorization and validate later tool calls in trusted code, not in the model's reading | Server | PARTIAL | The gates and the capability boundary are code the model cannot reach (invariants 1, 3). Nothing validates the call that follows a fetched page: the registry "is not a composition control" (`SECURITY.md`), which is the accepted residual of practice 3 |
| Return structured data, not raw HTML | Server | PARTIAL | A page is returned as markdown text, not as HTML; it is not reduced to fields |

---

## B. The specification, revision `2026-07-28`

| Requirement | Where | Answer | Evidence · gap |
|---|---|---|---|
| "Servers **MUST**: Validate all tool inputs" | Tools, security considerations | YES | Invariants 11 and 9, with § A practice 2's limit |
| "Implement proper access controls" | The same | YES | stdio: the client is the process that started the server. HTTP: the bearer token (invariant 10). Order writes: the gates |
| "Rate limit tool invocations" | The same | **NO** | Calls to IBKR are paced per endpoint, which is not a limit on tool invocations. A loop of fetches, crawls, backtests or paid searches is slowed by nothing |
| "Sanitize tool outputs" | The same | PARTIAL | Errors are redacted (invariant 6); a fetched page's text is not altered |
| The tool list "**MUST NOT** vary per-connection" | Tools | YES | One list in source, returned in order (`mcp_server._ALL_TOOL_DEFS`) |
| A human in the loop "with the ability to deny tool invocations" (SHOULD) | Tools | N/A | Addressed to applications, that is to the host. Note: the package adds its own for order writes |
| "Servers **MUST** validate all resource URIs" | Resources, security considerations | YES | Four fixed `ibkr://` addresses; any other is recognised as unknown |
| "If the requested resource does not exist, servers **MUST** return a JSON-RPC error with code `-32602`" | Resources, error handling | **NO** | An unknown address is answered with a successful result whose text is a JSON error (`mcp_server.handle_read_resource`; `tests/test_mcp_server.py` holds that shape). Not found in any document of the repository |
| Access controls for sensitive resources, and permissions checked before operations (SHOULD) | Resources, security considerations | YES | The same controls as for tools |
| "Binary data **MUST** be properly encoded"; file paths sanitized for `file://` resources | The same | N/A | Every resource is JSON text, and none is a file |
| "The server **MUST NOT** write anything to its `stdout` that is not a valid MCP message." | stdio | **NO** | One path does. When a tool needs Drive and no usable token exists, `GDriveCache._get_service` and `WebDocsStore` run Google's interactive sign-in (`InstalledAppFlow.run_local_server`), which by its source prints its prompt to standard output, opens a browser and listens on a local port. It is reached from tool handlers in the server's own process (`_check_cache` and others). `flex_query.py` already notes the flow as "a browser window, then a warning, on every pull"; that it writes into the protocol stream is not noted anywhere. Not run for this read. No test holds the property |
| Validate `Origin` (MUST); bind to localhost and authenticate (SHOULD) | Streamable HTTP, "Security & Endpoint" | YES | Applied to the SSE transport (invariant 10; the bind by reading). The page states them for Streamable HTTP |
| The HTTP+SSE transport: "existing implementations **SHOULD** migrate to" Streamable HTTP | Streamable HTTP; the deprecated-features registry | **NO** | `--transport sse` is that transport, deprecated since `2025-03-26` and "eligible for removal in a future revision". By reading, the installed MCP SDK (1.30.0, within `mcp>=1.10,<2`) ships a Streamable HTTP server transport that takes the same security settings; it is the session-based shape of an earlier revision, so moving to it would answer this line and not the last one of this table |
| "Authorization is **OPTIONAL**". An stdio implementation "**SHOULD NOT** follow this specification, and instead retrieve credentials from the environment." | Authorization | N/A | Credentials come from the keychain, an `.env` file or the environment |
| "Implementations using an HTTP-based transport **SHOULD** conform to this specification." | Authorization | PARTIAL | The HTTP transport is authorized, by this launch's bearer token and not by the specification's OAuth flow. A decision: one operator, no identity provider (the checklist of 2026-11-09, item 4.1) |
| "servers MUST implement" `server/discover`; the `initialize` handshake is removed; every result carries `resultType`; cache fields on list results | Changelog, major changes 2, 3 and 8; minor change 5 | **NO** | The server is what the specification calls a legacy one. The installed SDK, 1.30.0, speaks `2025-11-25` at most; whether a later 1.x or 2.x release implements `2026-07-28` was not read. `pyproject.toml` holds the SDK below 2 on purpose, because 2.0 removed the decorators `mcp_server.py` registers its handlers with. By the specification's own table, a client that speaks only the current revision fails against a legacy server, and one that speaks both falls back |

**Found beside the stdio line, and not a line of the specification: the server discards its own
log records.** `ibkr_core_mcp/__init__.py` puts a `NullHandler` on the package's logger, as a
library should, and `main()` configures no handler. So in the stock server every log record of
the package goes nowhere: a fired price alert, a failed write of the audit record, and the line
that says where the SSE token was written among them. A host that configures logging gets them.
Not found in any document of the repository. It is gap 18.

The server uses neither the protocol's logging feature, nor sampling, nor roots, which this
revision deprecates, and it declares no prompts and asks for no elicitation (a search of
`mcp_server.py`). No schema uses `$ref`, so the base protocol's rule on it has nothing to bear on.

---

## C. What is IBKR's, what is this package's, what is someone else's

The operator's caution is the right one: several gaps met on 2026-11-30 are faces of one fact
about a program this package does not own.

| Whose | What | Can this package close it? |
|---|---|---|
| **IBKR's** | The gateway asks a caller for no credential, and the session it serves has every right of the login | Not at the source. By reading, something stood in front of the gateway could shut some callers out, on a condition not yet known (`gateway-caller-exposure-2026-11-30.md` § 7); a login with fewer rights could limit the session, if IBKR offers one; and a record could show a write the package did not make |
| **This package's** | The Drive grant is the whole Drive. A tool's path can start an interactive sign-in and write to standard output. The server discards its log records. The tool schemas admit undeclared arguments. An unknown resource is answered as a success. The brokerage tools and the web tools are one server. The Drive token is a file. Nothing limits tool invocations or alerts. The transport is the deprecated one and the protocol revision is not the current one. By reading, the scraper's browser opens a debugging port | Each by itself, and without the gateway's question being answered first. Two exceptions to "closed": separating the servers would not by itself close what a host that connects both can do, and no sandbox changes what code inside the process can reach |
| **The host's** | Consent, pinning and scanning of tool definitions, labelling of tool data, isolation between servers | No. The package can make them easier: honest capabilities, annotations, a fixed tool set, and a marker on web text |
| **The operator's** | Whether the server and the session run on a machine or account of their own; what else runs beside a live session; which scanner or outside test to run | No. It can document it |

The operator's direction, given on this document's first report: for the two gaps that rest on
IBKR, "it is better to understand them perfectly and create a good controll system (logs, alert)
around them"; for the package's own, "I propose we adress these and resolve".

---

## D. Every gap, once

Twenty-five. "On record" says where a document of this repository already had it before this
read; "not found" names the search that found nothing.

| # | Gap | Source | Whose | On record? | What it could lead to |
|---|---|---|---|---|---|
| 1 | The gateway authenticates no caller | The OWASP MCP guide § 1, carried over to the gateway by analogy (`gateway-caller-exposure-2026-11-30.md`); it shows here in practice 4 | IBKR's | Since 2026-11-29 | By reading, an order that passes no gate |
| 2 | The session has every right of the login | Cheat sheet 1 | IBKR's; the operator's choice of login | Since 2026-11-30 | The same, whoever the caller |
| 3 | The Drive grant is the whole Drive | Cheat sheet 1 | Package | In a commit message of 2026-06-23 only; the audit of 2026-05-26 says the opposite | Whoever holds the token file, which also holds the client secret, reads, writes and deletes every file in the operator's Drive |
| 4 | Tool schemas are not strict | Cheat sheet 2 | Package | Not found; measured | An undeclared argument reaches a handler, which does not read it; the audit record keeps it. No harm is known from it |
| 5 | Brokerage tools and web tools in one server | Cheat sheet 3 | Package; the host for what it connects | The risk since 2026-09-14; the practice not until now | Account data sent out through a fetch tool under an injected instruction. No order |
| 6 | No sandbox around the server | Cheat sheet 3 | Package, operator | By decision, 2026-09-14 | A flaw in the server has the operator's whole reach, the client's order path included (`docs/security-architecture.md` § 6.1: code in the process "already has `_post`") |
| 7 | The Drive token is a file, not in the keychain | Cheat sheet 6 | Package | A known limit | A program that reads the operator's files reads the token |
| 8 | No limit on tool invocations; a page's text has no cap | Specification, tools (MUST); cheat sheet 6 | Package | In part: checklist 6.3 | A loop of fetches, crawls, backtests or paid searches runs unslowed |
| 9 | Web text reaches the model unmarked and unfiltered | Specification, tools ("Sanitize tool outputs"); cheat sheet 5, 12 | Package; the host for what it does with tool results | The risk since 2026-09-14 | Feeds gap 5 |
| 10 | Nothing alerts | Cheat sheet 10 | Package, host | Checklist 8.3 | A misuse, a write at the gateway by another caller among them, is found afterwards or not at all |
| 11 | Logs outside the model layer are not scrubbed | Cheat sheet 10 | Package | A known limit, with an out-of-date list | A secret in a log line, wherever a host sends its logs |
| 12 | The HTTP transport is the deprecated one | Specification; the cheat sheet's overview | Package | Since 2026-11-30 | None for security; the specification calls it eligible for removal |
| 13 | The server is a legacy one: revision `2025-11-25` at most | Specification | Package | Not found (a search for `server/discover`, "legacy" and the revision) | None for security; a client of the current revision only cannot use it |
| 14 | A tool's path can run Google's interactive sign-in: it prints to standard output, opens a browser and a local listener | Specification, stdio (MUST) | Package | In a code comment, as a nuisance; not found in a document, and not as a write into the protocol | In stdio mode the protocol stream is broken at that call; a model's tool call starts a sign-in on the operator's screen |
| 15 | By reading, the scraper's browser opens a debugging port | — (found 2026-11-30) | Package | Since 2026-11-30 | A local program driving a browser that holds a saved login |
| 16 | No simulated attack against a running server; no scanner run; no test from outside | Cheat sheet 2, 10 | Operator; package | In part | Unknown, which is the point |
| 17 | Long-lived credentials: the Flex token, the Firecrawl key, the Drive refresh token, the login window's cookies, the scraper's saved logins | Cheat sheet 1 | The services that issue them; the package for where each rests | In part | A copied credential stays good until someone revokes it |
| 18 | The stock server discards its own log records | Cheat sheet 10 (by extension) | Package | Not found (a search for the handler) | A fired price alert, a failed audit write and the SSE token's path reach nobody |
| 19 | An unknown resource is answered as a success | Specification, resources (MUST) | Package | Not found | None for security; a client cannot tell a wrong address from data |
| 20 | No total limit on paid searches | Cheat sheet 4 | Package | Not found | The operator's Firecrawl credits spent by a loop |
| 21 | The audit record cuts long values and does not record resource reads | Cheat sheet 10 | Package | The cuts are its stated design; the reads not found | A long strategy cannot be recovered from the record; a read of positions through a resource leaves none |
| 22 | The loopback bind of the HTTP transport is held by no test | Specification, Streamable HTTP | Package | Not found | A change of that one argument would pass the suite |
| 23 | Integrity is verified in part: a user's own image build is not checked, the attestations were verified once by hand | Cheat sheet 9 | Package | A known accepted risk; checklist item partial | A changed IBKR zip reaches a user's image unnoticed until CI's next run |
| 24 | A plain-text `.env` remains a supported store for API keys | The cheat sheet's closing list | Package, operator | A known limit | A program that reads the operator's files reads the keys |
| 25 | State-changing tools other than order writes have no control of the package's own | Cheat sheet 4 | Package, host | By decision for the alert writes; not found for `delete_cache` and `sync_flex_trades` | A cache file deleted, or the trade database uploaded, on a model's call |

Gaps 1 and 2 bear directly on an order, and both rest on IBKR. Gap 6 bears on one too, through
the process: code inside it can reach the client's order path, which is the limit `SECURITY.md`
§ Threat Model already states. Five gaps have no consequence for security that this read found
(4, 12, 13, 19 and 22).

Gaps 5, 6 and 10 are the package's own, and they are also what a control around the gateway
would rest on: `gateway-caller-exposure-2026-11-30.md` takes three of its proposed requirements
from the same practices.

Three PARTIAL answers are decisions rather than gaps and are not listed by themselves: any
public address fetched (practice 5, which is part of gap 5); a page returned as markdown and not
as fields (practice 12); the HTTP transport authorized by a bearer token and not by the
specification's OAuth flow (§ B).

---

## E. Not done in this read

- No gap above was tried against a running server or gateway. Practice 2's last line is the one
  measurement, made in-process on the schemas alone. In particular the sign-in path of gap 14
  was read in the package and in the installed Google library, and not run.
- "A search found none" (practices 8 and 12; the features of § B's note; the "not found" cells
  of § D) is a search for wording, not a proof.
- Whether the Flex token can do anything but read was not checked.
- Which narrower Drive scope would still serve the package was not worked out. The history says
  `drive.file` did not, for folders the operator made.
- Whether older versions of the scraping library that the package's floor admits write to
  standard output was not read.
- The four sources named at the top as not read.

## F. What the independent reading changed

Twenty-eight points, each checked in the sources or the code before it was applied, and each
held. The ones that changed an answer or a finding:

- **Standard output.** The first text said that by reading nothing in the server's path writes
  to it, and that logging goes to standard error. Both were wrong: the Drive sign-in path
  prints, and the package's log records are discarded. Gaps 14 and 18.
- **The Drive scope.** The first text said no document discusses it. One does, and says the
  opposite of what the code does; the reason for the wide scope is in a commit message.
- **Eight answers were too generous** and are now PARTIAL. Six had been YES: scoped credentials;
  authorization by effect; controls by risk; integrity; logging every invocation with full
  parameters; later tool calls validated in trusted code. Two had been N/A: spending limits and
  network access. One host line had been answered YES and is N/A.
- **Three references were wrong:** the loopback bind is not held by invariant 10 or by any
  test; invariant 3 holds the capability declarations, not the descriptions; invariant 8 covers
  processes, not paths.
- **"Separation would close it"** was an inference the cheat sheet does not make.
- **The specification's lines** were called "14 requirements" as if the specification counted
  them. Three were added, among them the error an unknown resource must return, which the server
  does not return; one, on the order of the tool list, was taken out as not a matter of
  security; and the line on a human in the loop, which is the host's, is N/A.
- **The counts and the list of gaps** followed: 25 gaps for 17, and what was called new is now
  said by where it was or was not on record.

The corrections were not read a second time.

## Sources

| Source | URL | Retrieved 2026-11-30 by |
|---|---|---|
| OWASP MCP Security Cheat Sheet | https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet.html | Firecrawl |
| MCP specification `2026-07-28`: index; base protocol; tools; resources; stdio; Streamable HTTP; authorization; versioning; logging; deprecated features; changelog | https://modelcontextprotocol.io/specification/2026-07-28 and the pages beneath it | plain HTTP, each page's `.md` form, with a made-up page in the same batch whose body read "Page Not Found" |
| The MCP SDK 1.30.0; `google-auth-oauthlib` 1.5.0 | the installed packages | read on disk |
| The tool schemas | `ibkr_core_mcp/claude_tools.py` at `d9ad00a` | validated in-process with `jsonschema`; a missing required argument was the control, and was refused |

## Addendum, 2026-11-30, later the same day: gap 4 is closed in part

Everything above is left as written, the answers and the counts included. This addendum records
what was done afterwards, on the operator's word for the package's own gaps: "I propose we
adress these and resolve".

**Gap 4, "Tool schemas are not strict".** Every one of the 46 tool schemas now sets
`additionalProperties` to false, and on the MCP transport an argument a tool does not declare is
refused before a handler runs, with `Input validation error: Additional properties are not
allowed ('<name>' was unexpected)`. Held by three more malformed sets in
`tests/security/test_tool_input_validation.py` and by the new
`tests/security/test_tool_schema_strictness.py`, which also holds that no handler reads an
argument its schema does not declare (none did).

The bullet of practice 2 that § A answers **NO** would now be answered **PARTIAL**: its first
half is held and its second, a `pattern` on string fields, is not. No string field carries one.
That is left for a pass of its own, field by field, because a wrong pattern refuses a real symbol
or a real date.

The other twenty-four gaps are as § D lists them.

## Addendum, 2026-11-30, later the same day: gaps 14 and 18 are closed

Everything above is left as written. This records the second thing done afterwards, on the same
word of the operator.

**Gap 14** (a tool's path can start Google's interactive sign-in, which prints to standard
output) and **gap 18** (the stock server discards the package's log records) were dealt with as
one change:

- with no usable token the two Drive classes raise `DriveSignInRequiredError`; signing in is
  the command `python -m ibkr_core_mcp.gdrive_auth`, and no call path starts the flow;
- in the stdio transport, standard output is reserved for the protocol: file descriptor 1 and
  `sys.stdout` point at standard error while the transport runs, so the specification's
  sentence no longer rests on what this package or a library it loads happens to print;
- the server sends the package's warnings and errors to standard error, one scrubbed line
  each. Informational records are still discarded, on purpose.

Held by `tests/security/test_drive_sign_in.py` and `tests/security/test_protocol_stream.py`.

The line of § B that answers **NO** to "The server **MUST NOT** write anything to its `stdout`
that is not a valid MCP message" would now be answered **YES** for this package's own process,
by construction and by test. It was read and tested, not run against a client.

Still as § D lists them: the other twenty-two gaps, and the `pattern` half of gap 4.

## Addendum, 2026-12-01: gap 3 is decided, not changed

Everything above is left as written. **Gap 3** (the Drive grant is the whole Drive) is decided by
the operator: the grant stays `https://www.googleapis.com/auth/drive`, and the package recommends,
in its README, a Google account used for nothing else. The operator moves both projects to such an
account. The operator: "I want to migrate out of my personla Goog drive to a dedicated on with more space and no contraints. We will add also to a readme that is is recommended to use a dedicated good acc for it".

Why it is not narrowed: Google publishes no OAuth scope limited to one folder; `drive.file`
reaches only files the application created or was given, and the package reads files the operator
places by hand; a service account cannot own files on a personal account. What § D says gap 3
could lead to now reaches every file of an account that holds nothing else. The bullet of
practice 1 that § A answers **NO** is unchanged: the scope is not narrow; what it reaches is.

## Addendum, 2026-12-01: what the independent review of the gaps 14 and 18 change corrected

Everything above is left as written, the two addenda of 2026-11-30 included. The change the
second addendum records (`5688290`) was read by an independent reviewer before it was pushed.
Before any edit, each finding a run could show was reproduced in a fresh interpreter, and the
others were checked by reading (one point, a client that never reads standard error, was not
run). The operator chose to correct the sentences rather than build code to make them true,
except where the code was wrong:
"I prefer this aproach that buildong on top : fixing the sentence rather than building code to
make it true".

**Corrected in the code** (`1a2374e`, `6d33436`). Run as `python -m`, the server's logger was
`__main__`, outside the package, so the handler the change added never saw the server's own
lines; it is named for the package now. The sign-in command built a whole `Config`, which
exported a host `.env`'s other lines into the browser it starts; it crashed on a token file that
is not a token; and the message did not name `--env-file`. All three are fixed.

**Corrected in this document.**

- § B's note and § D's gap 18 say a fired price alert, a failed audit write and the SSE token's
  path reached nobody. Only the audit write did: it was on the package's logger, whose
  `NullHandler` silenced it. The other two were on the server's own logger, `__main__` under
  `-m`, and Python's last-resort handler printed them, unscrubbed. Measured 2026-12-01.
- The second addendum says the stdio line of § B "would now be answered **YES** for this
  package's own process, by construction and by test". That is stronger than what holds. While
  the transport runs, descriptor 1 and `sys.stdout` point at standard error and the transport
  writes through a duplicate of the real one, by construction. Outside it nothing holds the
  line: start-up before the transport and shutdown after it are not covered (by reading, nothing
  of this package prints there); output buffered before the transport started is sent to the
  real standard output first; and a write to `sys.__stdout__` during the transport reaches it
  when the process ends (those two measured 2026-12-01). The tests run in-process and none
  drives a real client. So the line is answered **PARTIAL**, not YES.

**Left as limits, on the operator's choice not to build code for them:** the cases above that
the reservation does not cover; a client that starts the server with standard error closed (the
reservation then does nothing, measured); a client that goes away while the transport's last
write is still buffered (the flush error then replaces any exception in flight and descriptor 1
is not given back, measured); a server started with `sys.stdout` set to `None`, which does not
start (measured); a client that pipes standard error and never reads it (not run); a token
granted for another scope, which loads as usable (measured; what Google then answers was not);
token files that are JSON but not an object, or carry an `expiry` that is not a string, which
still raise google-auth's own `AttributeError` (measured); and, on a machine with no Drive
folder configured, one warning line on standard error per
Flex sync run through the server (before the change the stock server discarded that warning,
and with a client file present the sync opened a browser).

Gaps 14 and 18 stay closed. Still as § D lists them: the other twenty-two gaps, and the
`pattern` half of gap 4.

## Addendum, 2026-12-02: gaps 4, 5, 8 and 25, after the tool-layer change of 2.2.0

Everything above is left as written, the addenda included. This records five commits of
2026-12-02, `d6ae379` to `d40f29c`, made on the operator's decisions of 2026-12-01.

**Gap 4 is closed, both halves, on both paths.** The first half, `additionalProperties` false on
every schema, held on the MCP transport since 2026-11-30. Since `d6ae379` it holds on the
Anthropic-API path too, where a host such as ClaudIA calls `ClaudeToolkit.execute`: every call is
validated against the tool's input schema before its handler runs, with a validator built as the
MCP SDK builds one, and a call that fails is refused with the SDK's own text and recorded
`invalid_input` (`tests/security/test_tool_input_validation.py`). The operator: "A jsonschema
required  seems like a more robust option, simpler". The second half, since `ddd88b0`: each of the
93 string fields of the 46 tools carries an `enum` (12); or one of fifteen kinds defined once, each
a `pattern` with an end anchor and a `maxLength` (74); or a `maxLength` alone (7: two search
queries, two alert names, two strategy names, and the strategy's code, capped where the sandbox
caps it). `tests/security/test_tool_schema_strictness.py` lists the seven with their reasons and
refuses a string field that has none of the three. Both paths check the same schemas, so both
refuse the same values.

The bullet of practice 2 that § A answers **NO**, and the first addendum **PARTIAL**, would now be
answered **YES**, the seven free-text fields capped by length alone, since no format exists for a
search query or a name. The kinds were checked against the values the suite already used, the
handlers' own checks and the live capture (`tests/fixtures/ibkr_live_shapes.json`). A read-only
check of each kind against the live gateway is built and is the operator's to run; until it has
run, no kind has been seen on a live request.

**Gap 5: the mechanism exists; the offering is accepted by decision.** Since `cec5005` a host can
offer a subset: `ClaudeToolkit(…, tools=…)` names the tools offered, `tools` lists only those, the
MCP server lists only those and its own two, and a tool not offered never runs: it is refused
before its schema and before review, and recorded `not_offered`
(`tests/security/test_tool_subset.py`). What is offered has not changed, by the operator's
decision: "piece 3 is only the mechanism, and ClaudIA keeps offering the web tools as today, no
extra approval". The MCP server still offers all 46. So the bullet of practice 3 that § A answers
**NO** is unchanged, and what § D says gap 5 could lead to stands, accepted: a host can now keep
the web tools apart from the brokerage tools, and none does. As § A notes, keeping them in two
servers would not alone close it for a host that offers both in one conversation.

**Gap 8: the first half is closed; the page cap stays open.** Since `d40f29c` a toolkit admits 60
tool calls a minute, the MCP server's two local tools counted in the same budget. A call over the
limit runs nothing, is refused at once with a sentence that says to wait, and is recorded
`rate_limited` (`tests/security/test_tool_call_limit.py`). `SECURITY.md` § Rate Limiting and Retry
Safety states the figure once, and a test holds it equal to `rate_limiter.TOOL_CALL_LIMIT`. Why
60: the busiest minute in ClaudIA's record was 10 core calls (471 calls, before production), and
the operator: "agree to 60 per minute which seems enough for now, and can revisit in the future".

The line of § B that answers **NO** to "Rate limit tool invocations" would now be answered
**YES**, by test with a fake clock; it was not run against a client. The limit counts calls, not
what one call costs: a crawl may still fetch up to 100 pages. The bullet of practice 6 stays
**PARTIAL**: a page's text still has no cap. That is gap 8's second half, the measured decision of
2026-09-14 (the checklist of 2026-11-09, item 6.3), and it is left open.

**Gap 25: `delete_cache` is behind the approver; the alert writes and `sync_flex_trades` are
accepted by decision.** Since `c45cb18` every tool definition states whether it requires review,
and only `delete_cache` does. It runs only when the host's approver, shown the tool's name, a copy
of its full arguments and the caller, returns exactly `True` for that call. The handler then runs
with the arguments that were validated, not with what the approver was shown, and nothing is
kept, so the next call asks again. With no approver the call is refused (`review_no_approver`).
The MCP server builds its toolkit with none, so over MCP `delete_cache` is listed and refused; a
host that passes none, ClaudIA today, has it refused too (`tests/security/test_tool_review.py`;
invariant 14). The others are low-risk by the operator's decision of 2026-12-01 ("alert and flex
sync are excluded"), each for its reason, recorded in `SECURITY.md` § Capability declarations:
- the four alert writes: "a price notification is not an execution path" (`CLAUDE.md`),
  reaffirmed by the operator that day;
- `sync_flex_trades`: it takes no destination argument; the configuration sets the folder it
  uploads to, so a call cannot choose where the trade database goes.

The two bullets of practice 4 that § A answers **PARTIAL** stay **PARTIAL**. For `delete_cache`
there is now an approval bound to the call and its arguments, and never reused. For the alert
writes, `sync_flex_trades` and the fetch tools there is still no control of the package's own, by
decision. The approver is the host's code: whether a person sees the call is the host's to decide,
which is why it is not a gate like the two of the order writes.

Still as § D lists them, with the addenda above: the other nineteen gaps. Open from this change:
the page cap of gap 8.
