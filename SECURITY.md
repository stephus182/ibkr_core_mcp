# Security Policy — ibkr_core_mcp

This document describes the security model, threat mitigations, and responsible disclosure process for `ibkr_core_mcp`. It is the **control inventory**; the design behind it — principals, privilege tiers, the trust-boundary map, the invariants and the tests that enforce them, the decision log — is `docs/security-architecture.md`, and the dated evidence is in `docs/audits/`. The external baseline it is measured against is the OWASP GenAI Security Project's *A Practical Guide for Secure MCP Server Development* (v1.0, February 2026); the section-by-section applicability decision is `docs/audits/owasp-mcp-guide-applicability-2026-09-14.md`. The package connects a Claude AI agent to live brokerage infrastructure; security is treated as a first-class architectural concern throughout, not an afterthought.

---

## Reporting a Vulnerability

**Do not open a public GitHub issue for security vulnerabilities.**

Email: **stephane.menard@gmail.com**

Include:
- A description of the vulnerability and its potential impact
- Steps to reproduce or a proof-of-concept
- The affected version(s) and component(s)

You will receive an acknowledgement within 48 hours. Critical findings will be patched on a priority basis.

---

## Security Scope and Deployment Model

`ibkr_core_mcp` is built for **one operator on one personal workstation**. Everything it
protects sits on that machine:

- **Local processes only.** The MCP server, the Claude client (Claude Desktop, Claude Code, or
  a host app such as `claudia_ui`) and the IBKR Client Portal Gateway (Docker, published on
  loopback) all run on the operator's machine. The server runs as the operator's own user
  because its two strongest controls cannot run anywhere else: Gate 1 is Touch ID on that
  machine, and Gate 2 is a dialog on that screen. Until 2026-12-08 this sentence gave a third
  reason, the IBKR session "read from that user's browser cookie store". That was wrong: the
  gateway process holds the session, and a caller needs no cookie (§ Residual risk — Docker
  bridge-network sibling containers, "Corrected 2026-12-08").
- **stdio is the trust path.** The default transport hands the server its pipes from the
  process that spawned it; there is no network surface and no third party to authenticate.
- **SSE is optional and lower-trust.** `--transport sse` binds `127.0.0.1`, validates `Host`
  and `Origin`, and requires this launch's bearer token — the browser, the LAN and any other
  local process each have to get past one of those (§ MCP Transports). Prefer stdio; start SSE
  only for a local consumer that needs it.
- **Not this deployment:** a public or remote MCP endpoint; more than one tenant or user;
  delegated or enterprise identities; a shared service account; Kubernetes or a service
  mesh; a marketplace of third-party tools loaded at runtime. The tool set is the installed
  package version.

Read every control below, and every external baseline, through that model. OWASP
recommendations whose failure class cannot arise here — OAuth/OIDC client authentication,
tenant-scoped authorization and session isolation, token brokerage, network policy, SIEM
feeds, workload identity, signed tool manifests and registries, AIBOM, policy engines — are
classified **not applicable** in `docs/audits/owasp-mcp-guide-applicability-2026-09-14.md`,
and that is a security conclusion, not a backlog. One of them is qualified for the gateway since
2026-11-29: network policy was set aside because the listeners bind to loopback, and the
gateway's port, published on the host's loopback, was measured not to keep out a container that
has a network (§ Residual risk — Docker bridge-network sibling containers; that document's
addendum of the same date). The SSE listener was not measured.

---

## Threat Model

`ibkr_core_mcp` sits at the boundary between an LLM agent (Claude) and a live IBKR brokerage account. The principals, and what each is trusted for:

| Principal | Trusted for | Explicitly not trusted for |
|---|---|---|
| **Human operator** | Configuration, credential management, approving each order write at the keyboard | Unattended automation of order writes |
| **LLM / Claude agent** | Read operations, analysis, strategy generation, proposing orders | Order execution, credential access, unconfined code execution, reaching the local network |
| **Web content** returned by the four web tools | Nothing — it is the prompt-injection vector | Anything |
| **A future coding agent** editing this repository | Producing lint-clean, typed, green changes | Preserving a boundary it never saw named — which is why each boundary has a test that reads the source (§ Security Regression Suite) |

This separation is enforced **architecturally**, not by policy, and since 2026-09-13 it is also **machine-checked**: no combination of prompt, tool call, or LLM-generated input can bypass the human-in-the-loop controls — they require physical presence at the machine — and a change that would open such a path fails `pytest -m security`. In-process code (the host application, a dependency) is not a principal this package defends against; it already has everything the process has.

The secondary threat surface is the LLM tool boundary. External content is treated as untrusted: controls bound the privileged effects it can reach — no credential, no order write, no unconfined execution — while prompt-injection-driven composition remains a documented residual risk (§ Tool composition under prompt injection; `docs/audits/owasp-mcp-guide-applicability-2026-09-14.md` § Phase 3 E; `docs/security-architecture.md` § 9). Syntactic injection into a URL or a SQL statement is a separate, closable problem and is closed by validation at each sink; semantic prompt injection is not, and no sanitiser here claims to neutralise it. Error text must never carry a secret. The full model, with privilege tiers and the trust-boundary map, is `docs/security-architecture.md` §§ 1–3.

---

## External Baselines — OWASP (Principal), MCP (Supporting)

The principal external baseline is the OWASP GenAI Security Project's
[*A Practical Guide for Secure MCP Server Development*, v1.0, February 2026](https://genai.owasp.org/resource/a-practical-guide-for-secure-mcp-server-development/)
— the PDF behind that page's *Download* link, cited by section below. It was retrieved in
full on 2026-09-14 and mapped item by item in
`docs/audits/owasp-mcp-guide-applicability-2026-09-14.md`. It was checked against OWASP's site
again on 2026-12-08: still version 1.0, the same text (every check so far, and the steps to
make the next one: `docs/external-docs-reference.md`, "Checking the principal baseline again").
The summary: An enterprise MCP security checklist
(29 scored items) was read beside it on 2026-11-09:
`docs/audits/mcp-security-checklist-2026-11-09.md`.

| OWASP domain | Standing here | Where in this document |
|---|---|---|
| Landscape — tool poisoning, code injection, credential leakage, excessive permissions | Covered; code execution and permissions are *stronger* than the guide asks (an attribute allowlist in a child process; a mechanical honesty test instead of manual review) | § LLM / AI Boundary Controls, § Backtest Sandbox |
| Landscape — rug pulls; §2 signed manifests; §7 signing | Not applicable — architecture: no tool is loaded at runtime; integrity is the pinned git tag | — |
| Landscape / §1 — session, identity and tenant isolation; lifecycle; per-session quotas | Not applicable — deployment model: one principal. Compute isolation applies and holds. One quota exists since 2.2.0: 60 tool calls a minute per toolkit, refused at once | § Backtest Sandbox, § Rate Limiting and Retry Safety |
| §1 — local transport: prefer stdio; bind loopback; validate Origin; authenticate clients | All four: stdio is the default and preferred; SSE binds loopback, validates `Host`/`Origin`, and requires this launch's bearer token | § MCP Transports |
| §2 — descriptions match behaviour; minimal fields to the model | Held by test, from source, on every run | § Capability declarations |
| §3 — input schemas; output schemas; sanitization; size limits | Inputs validated against the tool's schema on both paths: the MCP transport (invariant 11, tested since 2026-09-14) and, since 2.2.0, `ClaudeToolkit.execute`; outputs are text, with a rule for future structured tools; sanitization covered; sizes measured, no page cap by decision | § Tool inputs and outputs |
| §4 — structured invocation; human-in-the-loop for high-risk actions | Covered; the order-write checkpoint is *stronger* than an MCP elicitation (out-of-band, server-side, cannot be answered by a client). Since 2.2.0 the one tool that deletes data, `delete_cache`, runs only on the approval of the host's approver, given for that call; the MCP server has none and refuses it. The alert writes and the web tools run without review, by the operator's decision of 2026-12-01 | § Two-Gate System, § Capability declarations |
| §5 — OAuth 2.1/OIDC, delegation, token lifetimes | Not applicable — no remote server, no client token. "Sessions are state, not identity" and "centralize enforcement" hold | § Session Security |
| §6 — secrets, containers, segmentation, supply chain, CI gates, error handling | CI gates, `pip-audit`, `gitleaks` and error redaction covered — including the filesystem paths on OWASP's list, collapsed to `~` since 2026-09-14; vault, container and segmentation not applicable (loopback binds; for the gateway's published port that is qualified since 2026-11-29, when it was measured not to keep out a container on the same machine that has a network: § Residual risk — Docker bridge-network sibling containers; a server that must run as the operator; `.env` read once and never logged, though its 0600 mode is the operator's doing, not something this package sets); Actions pinned by SHA since 2.0.1 (2026-09-19), when the publish workflow became the first one holding a credential (`id-token: write`); declined before that while CI held no secret | § Secrets Management, § Security Regression Suite |
| §7 — governance: review, audit logs, non-human identities | Review is a standing practice for one maintainer; the package keeps its own audit record since 2026-11-09 (until then this cell said "the client transcript is the audit trail", and it went on saying so until 2026-11-30); NHI not applicable | § Audit Record |
| §8 — SAST/SCA, runtime protection, SIEM, Scorecard | ruff `S`, CodeQL, `ast` tests, `pip-audit`; OS-level confinement is the documented next layer for the sandbox; SIEM and Scorecard not applicable | § Security Regression Suite |

The official [MCP security best practices](https://modelcontextprotocol.io/docs/tutorials/security/security_best_practices)
page is a **supporting, protocol-specific reference**, not a second framework. It is written
as a companion to the MCP Authorization specification, and most of its sections
(confused-deputy OAuth proxies, token passthrough, state-handle hijacking, scope minimization
of OAuth tokens) describe conditions this deployment does not have. Two of its sections are
more specific than the OWASP guide and are cited where they apply: SSRF (redirect targets,
encoding tricks, DNS time-of-check/time-of-use — § Network Security) and local server
hardening (stdio, or a token / IPC for HTTP — § MCP Transports), together with the
[transports specification's security rules](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http)
(Origin validation MUST; loopback bind and authentication SHOULD; the page states them for the
Streamable HTTP transport, under "Security & Endpoint", and this package applies them to its SSE
server. Until 2026-11-30 this link pointed at the `2025-06-18` revision, two behind the current
one, where the same three rules stood under "Security Warning"). Until 2026-09-14 this
document carried a six-row mapping onto that page; it is retired because the OWASP guide
covers the same ground more broadly, and two of the rows had come to cite sections that now
mean something else.

**Checked again on 2026-11-30** (`docs/audits/gateway-caller-exposure-2026-11-30.md` § 4). The
OWASP guide's page still shows February 16, 2026 and the same download link and stamp (the PDF,
where the version is printed, was not fetched again); the MCP page is still the `2026-07-28`
revision and unchanged in what it asks of a local server; and OWASP's MCP Top 10, cited below
for two of its items, is still a beta. The other standards this document cites were not checked
for change. Four sources were found that this package has never been read against:
OWASP's *MCP Security Cheat Sheet* (Cheat Sheet Series, first published 2026-03-02, last changed
2026-11-25), OWASP's *Securing Agentic Applications V2* (October 2026), OWASP's *A Practical
Guide for Securely Using Third-Party MCP Servers* (v1.0, October 2025) and the OpenSSF *Open
Source Project Security Baseline* (v2026.08.28). That document reads them on one issue, the
gateway's callers. Whether any becomes a source the package is read against as a whole is not
decided. Nothing in the repository watches these sources for a change: § 8 of that document.

**Then read against the whole package, the same day**
(`docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`): the cheat sheet's twelve
practices, bullet by bullet, and the security requirements of the MCP specification at its
current revision, `2026-07-28`. Reading the cheat sheet does not make it a baseline of this
package: that is still undecided. Of its 69 bullets, 32 do not apply here, most of them because
they are asked of the program that uses a server and not of a server; of the other 37, 10 are
held, 19 in part, and 8 are not. Of 16 lines selected from the specification, 6 are held, 2 in
part, 5 are not, and 3 do not apply. Twenty-five gaps in all, each listed once in that document
with whose it is. Two bear directly on an order, and both rest on IBKR's gateway and on the
login it serves. Four were in no document before: when a tool needs Google Drive and finds no
usable token, the package runs Google's interactive sign-in from inside the server, which by its
source prints to standard output (into the protocol stream, in stdio mode), opens a browser and
a local listener; the stock server discards the package's own log records, a fired price alert
and a failed audit write among them; the tool schemas admit an argument they do not declare
(measured); and the server speaks protocol revision `2025-11-25` at most. One was on record only
as a commit message: the Google Drive grant is the whole Drive, widened from `drive.file` on
2026-06-23 because that scope "couldn't see user folders", while the audit of 2026-05-26 still
records the narrow scope as a pass. Nothing is changed for any of them in this commit: the
operator asked for the full assessment before any plan of fixes.

**Since that read.** The tool schemas are closed (2026-11-30, later the same day, on the
operator's word to resolve the package's own gaps): every one of the 46 sets
`additionalProperties` to false, so an argument a tool does not declare is refused on the MCP
transport before a handler runs (§ Inputs below). That is one half of the cheat sheet's second
practice. The other half, a `pattern` on string fields, followed in 2.2.0 (§ Tool inputs
and outputs, *String kinds*).

Two more of that read's gaps were closed the same day, as one change (§ MCP Transports,
*Standard output and the package's log records*). A tool call no longer starts Google's
sign-in: with no usable token the two Drive classes raise `DriveSignInRequiredError`, and
signing in is a command the operator runs, `python -m ibkr_core_mcp.gdrive_auth`. The stock
server sends the package's warnings and errors to standard error, one line each, through the
package's redaction. (The read above said a fired price alert was discarded too. It was not:
the server's own lines were printed, unscrubbed, by Python's last-resort handler; only the
package's records, the failed audit write among them, were discarded. Found by the independent
review of the fix, measured 2026-12-01.) And while the stdio transport runs, standard output
is reserved for the protocol: what a library or a child process writes then goes to standard
error. The exceptions are listed in § MCP Transports: start-up and shutdown, output buffered
before the transport, a write to `sys.__stdout__`, and a server started with standard error
closed.

---

## Order Execution Security — Two-Gate System

**All order write operations require two sequential human-in-the-loop validations: one biometric per order write, and a dialog with an explicit button for every message. There is no bypass and no session cache; the biometric's own OS recovery path (the device password after a failed scan) is the one fallback, by design.**

**What that sentence covers (added 2026-11-29).** The gates are in `IBKRClient`, so "all" and "no bypass" speak of order writes made through this library. They are not in the gateway. A program that reaches the gateway's port while a session lives can send it a request directly, and the gateway cannot tell whether a gate ran. Who can reach that port, measured: § Residual risk — Docker bridge-network sibling containers. **Added 2026-11-30:** by reading, that is not only a container: the host's own request was answered with no cookie, and a program on the machine itself would be answered the same way. The weakness has a name, CWE-602: a server that relies on the client for a protection meant to protect the server. Here the client is `IBKRClient` and the server is the gateway. (In § External Baselines "server-side" means this package as against an MCP client; that is a different pair.) What kind of weakness it is, who could be shut out and who could not, and the designs judged, none of them built: `docs/audits/gateway-caller-exposure-2026-11-30.md`.

### Gate 1 — Biometric Authentication (Touch ID)

| Property | Value |
|---|---|
| Mechanism | Apple `LocalAuthentication` — `LAPolicyDeviceOwnerAuthentication` (biometrics first, device password on a failed scan) |
| Frequency | **Once per order write.** Place, modify and cancel each take one Touch ID — as IBKR Mobile and TWS ask once per placement, modification or cancellation — and the precaution replies IBKR sends for that write validate through their own dialogs (explicit button, order named in the title) without a second fingerprint. `client._authorize_order_write` → `human_auth.OrderWriteAuthorization`: bound to the write's own account id and body (hashed; the account joined the scope 2026-09-17, SEC-07), 300 s, checked identically at the write and at every reply, fails closed, never persisted, never global. User rule 2026-09-11; sources (OWASP, NIST SP 800-63B-4, CISA, EU RTS 2018/389, Apple) in claudia_ui `docs/api-reference.md` § Order authorization. |
| Password / PIN fallback | **Device password after a failed biometric read** — Apple's own recovery path under this policy. The biometrics-only policy (`…WithBiometrics`) was evaluated and rejected: a failed scan under it leaves the user no recovery at all (`human_auth.py`). Corrected 2026-09-11: this document had claimed biometrics-only with no fallback while the code never did (claudia_ui gap #48). |
| Timeout | 60 seconds; Touch ID not answered raises a plain `HumanAuthError` ("Touch ID timed out after 60s") and is handled as a denial, the row below. (This row described Gate 2's `ConfirmationTimeoutError` until 2026-12-07, found by feedback A3's independent review.) |
| On denial | `HumanAuthError` raised immediately; IBKR endpoint is never contacted. One exception (2026-12-07, feedback A3): Touch ID asked again at a question IBKR asks inside a chain, once the write's 300 s have run out. The write has been posted by then, so a Touch ID not passed there answers IBKR no (`{"confirmed": false}`), as a declined reply dialog does, and `ReplyNotConfirmedError`, a `HumanAuthError`, is raised |
| Location | `ibkr_core_mcp/human_auth.py` |

`LAPolicyDeviceOwnerAuthentication` is distinct from `LAPolicyDeviceOwnerAuthenticationWithBiometrics`: under the former the OS itself offers the device password after a failed biometric read. The code chose it deliberately (`human_auth.py`); until 2026-09-11 this paragraph described the latter, which was never the policy in force.

### Gate 2 — Visual Order Confirmation Dialog

| Property | Value |
|---|---|
| Mechanism | On macOS the core's own AppKit modal window run in a subprocess (`_order_dialog.py`; one layout for every dialog at every height since 2026-11-07, claudia_ui #111 — an `NSAlert` until then, which drew three layouts by content height and label width; a titled window with no close, minimise or zoom button, so the ways out are the two buttons, Escape and the timer; banner colour-coded by side: green BUY, red SELL, red CANCEL, yellow when the side is unknown; the button that validates is blue and the one that discards is red, on every dialog, painted so the colours hold in an inactive window), falling back to an `osascript` dialog if that subprocess fails; a `tkinter` modal on other platforms. All three show the typed order rows and a live-order disclaimer; the two fallbacks draw no button colours |
| Confirmation | Explicit mouse click on the confirm button (labelled for the action: SEND TO IBKR / MODIFY ORDER / VALIDATE on the cancel dialog / CONFIRM on a reply). **Return confirms on none of the three renderers**, by three different mechanisms: AppKit clears the Return key equivalent off the confirm button and gives Escape to the abandon one, so no button is default at all — and since 2026-11-07 the confirm button also refuses keyboard focus (`refusesFirstResponder`), so with Full Keyboard Access on, Space cannot press it either: the confirm is a mouse click or nothing (OWASP Transaction Authorization § 1.1, What You See Is What You Sign — an acknowledgement the user did not make is not one); `osascript` names the abandon button `default button`; `tkinter` marks no default, and Tk's `Button` class binds `<space>` and the mouse — never `<Return>`. This row read "the default button is the abandon one" until 2026-09-17, which held for `osascript` alone (SEC-09); each mechanism now has the test that checks it |
| Button → verdict | Each button's action is a method of a plain Python target (`_order_dialog._Decision`) that stops the modal loop with its own code — 1000 for the validating button, 1001 for the abandon one — and 1000 is the only response `_order_dialog.py` turns into `CONFIRMED` (`outcome_token`). Until 2026-11-07 the code was NSAlert's `NSAlertFirstButtonReturn` for the **first button added**, and nothing tied that position to a title: swapping the two `addButtonWithTitle_` lines — GO BACK placing the order, SEND TO IBKR abandoning it — passed all 1,537 unit tests when it was tried on 2026-09-17 (SEC-R4). `test_the_button_titled_send_stops_the_loop_with_the_confirm_code_and_the_other_cannot` presses each button by its TITLE through the selector set on it and reads the code; `test_the_abandon_button_cannot_report_confirmed` holds the other direction; `test_the_row_is_two_equal_buttons_blue_left_red_right_centred` reads the frames by title — never by position |
| Timeout | 60-second countdown ticker; the dialog dismisses itself and raises `ConfirmationTimeoutError` (a `HumanAuthError`) — nothing sent, the order as it was |
| Refused or failed | The bracket dialog refused a pair that is not a bracket, no dialog backend is available (not macOS, no tkinter), osascript is not found, or the dialog answered something unreadable: `ConfirmationFailedError` (a `HumanAuthError`, never Touch ID's bare one) — nothing sent. A dialog process that does not return is a timeout under both macOS renderers. Since 2026-12-07 (feedback A6); a bare `HumanAuthError` until then, read by a host as a Touch ID failure. Not covered, as before: an osascript that exits non-zero having shown nothing reads as a decline, and another error starting a process, or tkinter with no display, leaves as its own error — nothing sent in either |
| Rationale for timeout | Prevents an unattended dialog on a locked screen from being confirmed by physical access |
| Location | `ibkr_core_mcp/order_confirm.py` |

### Enforcement Location

Both gates are applied at the **innermost call site** inside `IBKRClient`, not at the tool layer or any middleware. This ensures no code path can bypass them by calling the method differently.

```
place_order()   ──► require_touch_id() ──► confirm_dialog() ──► POST /iserver/account/{id}/orders
modify_order()  ──► require_touch_id() ──► modify_dialog()  ──► POST /iserver/account/{id}/order/{orderId}
cancel_order()  ──► require_touch_id() ──► cancel_dialog()  ──► DELETE /iserver/account/{id}/order/{orderId}
reply_order()   ──► require_touch_id() ──► reply_dialog()   ──► POST /iserver/reply/{replyId}
place_bracket_and_confirm()
                ──► require_touch_id() ──► bracket_dialog() ──► POST /iserver/account/{id}/orders
attach_order_and_confirm()
                ──► require_touch_id() ──► bracket_dialog() ──► POST /iserver/account/{id}/orders  (one child, parentId = a working order's id)
```

`place_order_and_confirm` / `modify_order_and_confirm` / `place_bracket_and_confirm` /
`attach_order_and_confirm` run the
write's gates once and then, for each precaution reply IBKR returns, the reply dialog (covered
by the write's `OrderWriteAuthorization`, so no second fingerprint). The order dict is copied at
method entry, so the body the dialog shows is the body sent. Since 2026-09-13 this whole shape
is read from the source by `tests/security/test_order_write_boundary.py`: those seven functions
are the only ones that may build an order-write URL, each must call a gate before its first
network call, and `claude_tools.py` / `mcp_server.py` may not name any of them.

`place_bracket_and_confirm` (2026-09-21) is the one write that does **not** delegate to a
single-order method: a bracket is one POST of an *array* of tickets, and the live-proven
single-order path must not gain a branch for it. So it builds the place endpoint itself and
carries its own gates — one Touch ID whose scope hashes the **whole ticket array**, so a child
altered after the fingerprint falls outside the authorization, and one Gate 2 showing every
leg. Its reply chain is resolved per ticket, index-aligned: the single-order idiom of reading
`response[0]` would leave a precaution raised against the child unanswered and drop that leg,
leaving a resting position with no exit.

`attach_order_and_confirm` (2026-10-17) attaches **one** child to an order already working at
IBKR — the sequential bracket form. The parent is read from IBKR (`get_order_status`) **before
Gate 1** and refused unless working, so no fingerprint is spent on a filled or cancelled
order; that read is the second named pre-gate exemption in the boundary test, beside
`_ensure_accounts_initialized`, and like it a GET of the operator's own data. The child is
completed from IBKR's record — contract, size, opposite side, TIF — never from the caller;
the bracket rules run unchanged; Gate 1's scope binds the ticket **and the parent's id**
(kind `attach`), so an authorization earned for one parent never covers a child of another;
Gate 2 is the bracket dialog with a `Parent — At IBKR` row. On a futures parent it also
carries `Parent — Currently at IBKR`, IBKR's own sentence for the order from that same read
(the contract month), and the parent's size and notional when the caller states `_multiplier`
for a child that names no other contract (2026-12-06): display rows only, the ticket and the
Gate 1 scope unchanged, and the multiplier the caller's statement, not checked. One child
per write, one Touch
ID per write. The post-send check (`attached_entry`) logs a response that does not report
the link at ERROR and never reports it as success.

The parent is read **a second time, after Gate 2**, and the child is sent only when that read
gives the order the dialog showed (2026-12-18; the 2.2.0 review of the order path, finding 4).
Touch ID and the dialog can take about two minutes between them, and until then a parent
cancelled, filled in full or cut in that time still had its child sent. A parent no longer
working, one that differs in anything the child is derived from or the dialog stated, or one
that cannot be read again (IBKR refuses the read, nothing answers, or the answer is no order
record) ends the write with `OrderValidationError`, recorded `refused`, and nothing sent. The
check is made once, at placement. What stays: the moment between that read and the request; a
fill of part of the parent between the two reads, which neither looks at; and the time of
IBKR's own questions after the request, during which the parent is not read.

### Gated vs. Ungated Endpoints

**Gated (Touch ID → confirmation dialog required before any order-write request):**

| `IBKRClient` method | Dialog shown |
|---|---|
| `place_order` | Full order details + live-order disclaimer |
| `modify_order` | Change summary (old → new) |
| `cancel_order` | Cancellation confirmation |
| `reply_order` | IBKR reply confirmation |
| `place_bracket_and_confirm` | Every leg on one screen: parent, each held child, one notional named as the parent's |
| `attach_order_and_confirm` | The bracket dialog titled `LIVE ATTACHED ORDER CONFIRMATION`, its banner the child's side (the order being sent), one more row `Parent — At IBKR` (the working order's id, state and children count), on a futures parent `Parent — Currently at IBKR` (IBKR's own sentence for the order, naming the month) and the parent's size and notional when the caller states `_multiplier` for the child (the caller's statement, not checked), and the red `⚠ Partial fill` line on a multi-lot parent without all-or-none |

**Explicitly ungated.** What these have in common is not that they read — it is that none of
them can place, modify, cancel or confirm an order. That is the property the gates protect, and
it is held by construction: `ORDER_EXECUTION` is not a capability any tool can declare
(§ Capability declarations). They are *not* all read-only.

*Read-only and simulation:*

| `IBKRClient` method | Reason |
|---|---|
| `get_order_preview`, `get_bracket_preview` | IBKR `whatif` endpoint — simulates, never executes; both post through the single `_whatif` builder |
| `get_live_orders` / `get_order_status` / `get_orders_raw` | Read-only |

*Ungated non-order `ACCOUNT_STATE` mutations* — these do change state on IBKR's servers. They are
ungated deliberately: a price notification is not an execution path, and the two gates are
reserved for order writes.

| `IBKRClient` method | What it changes |
|---|---|
| `create_alert` | `POST` — creates a price alert (given an existing alert id, modifies it) |
| `delete_alert` | `DELETE` — removes a price alert permanently |
| `activate_alert` | `POST` — enables or disables an existing alert |

**The alerts are not the only ones.** This table listed three ungated state-changing methods
until 2026-09-17 while the client had nine (audit finding `SEC-R2`); an inventory missing an
entry reads as complete while it is not, which is `SEC-12` one level up. The rest:

| `IBKRClient` method | What it changes |
|---|---|
| `create_watchlist` | `POST` — creates a watchlist |
| `delete_watchlist` | `DELETE` — removes a watchlist permanently |
| `mark_notification_read` | `PUT` — marks one FYI notification read |
| `update_delivery_option` | `POST`/`PUT` — enables or disables a notification delivery channel |
| `switch_account` | `POST` — changes the active account (advisor / family accounts) |
| `unsubscribe_market_data` | `POST` — drops a streaming market-data subscription |
| `invalidate_positions_cache` | `POST` — force-refreshes IBKR's position cache |
| `logout` / `reauthenticate` / `tickle` | `POST` — session lifecycle |

**None of the nine is reachable from the model layer** — measured 2026-09-17 by searching
`claude_tools.py` and `mcp_server.py` for each name. The only ungated writes a tool can reach
are `run_iserver_scanner` and `get_pa_periods_raw`, and both are POST-as-query: IBKR takes a
request body for them, they change nothing. So this was a gap in the *inventory*, not in the
boundary. `tests/security/test_documented_controls.py` now fails if a write method in
`client.py` is neither gated nor named here.

Until 2026-09-14 the read-only table was headed "read-only; no execution risk" for all six methods, which
was wrong for the three alert writes. The capability registry had them right the whole time —
`create_price_alert`, `modify_price_alert`, `delete_alert`, `activate_alert` are the
`ACCOUNT_STATE` row of § Capability declarations — so this is a documentation correction only;
no classification, gate or behaviour changed.

---

## LLM / AI Boundary Controls

### No order writes in the tool surface

`ClaudeToolkit` exposes **44 tools** to the LLM (46 through the MCP server, which adds two
local price-alert tools). **None of them can place, modify, cancel or confirm an order** —
`tests/security/test_tool_capabilities.py` asserts that `ORDER_EXECUTION` is not even a legal
capability — it is absent from the vocabulary, so a definition that tries fails the
unknown-capability check by construction. They are *not* all read-only, and until 2026-09-13 this section
said "42 read-only tools" while eight of them mutated state outside the machine
(docs/audits/security-architecture-audit-2026-09-13.md, B3). The complete tool surface is:

| Category | Tools |
|---|---|
| Market data | `fetch_market_data`, `check_cache`, `list_cache`, `delete_cache`, `get_market_snapshot` |
| Contracts | `search_contract`, `get_contract_info`, `get_option_chain`, `get_futures` |
| Account | `get_account_summary`, `get_positions`, `get_ledger`, `get_allocation`, `get_pnl` |
| Trades | `get_trades`, `sync_flex_trades`, `sync_flex_archive`, `check_flex_coverage`, `import_flex_file`, `verify_flex_import` |
| Orders (read, plus the whatif preview) | `get_live_orders`, `preview_order`, `get_order_status`, `diagnose_orders` |
| Scheduling | `get_trading_schedule` |
| Watchlists | `get_watchlists` |
| Scanners | `run_scanner` |
| Notifications | `get_notifications` |
| Price alerts (IBKR server-side — `ACCOUNT_STATE`) | `create_price_alert`, `modify_price_alert`, `delete_alert`, `activate_alert`, `get_alerts` |
| Analytics & backtest | `add_indicators`, `run_backtest`, `generate_pinescript`, `get_analytics` |
| PA reporting | `get_pa_periods`, `get_pa_performance`, `get_pa_transactions` |
| Web scraping | `firecrawl_search`, `search_site`, `crawl_site`, `fetch_page` |

### No gateway session operation in the tool surface (register F45, 2026-11-09)

The gateway package — `ibkr_core_mcp.gateway`: the container, the login page, the session's
readings and, since step 2 the same day, its writes (`/logout`, `ssodh/init`, the suspend lock,
the recovery) — declares no tool, and the model layer cannot reach it: `claude_tools.py` and
`mcp_server.py` import nothing from it and name none of `logout`, `reauthenticate`,
`release_session`, `attempt_soft_recovery`, `GatewaySession`, `SuspendLock`, `GatewayManager`,
`get_session`, `read_login_events`, `KeepAwake`, `restart_refusal` (constitution **(13)**,
`tests/security/test_gateway_boundary.py`). The capability registry alone did not hold this:
a handler that declared `ACCOUNT_STATE` could have called `logout`, and one importing
`GatewayManager` under `if False:` passed the whole suite (F45 review, probes M1 and M2).
The same file holds that the three session endpoints are *called* only in the owner set
(`gateway/session.py`'s `release_session` and `attempt_soft_recovery`, and `IBKRClient.logout` /
`reauthenticate`, deprecated, until 3.0) and that a `GatewayManager` is *driven* —
`start`, `restart`, `stop`, `startup`, the login page — only inside the gateway package; a host
constructs one and hands it to the owner. A gateway operation is the operator's, through the
command line or a host's button, and the model learns what it needs from a 401.

### Capability declarations

Every tool definition carries a `capabilities` frozenset drawn from `claude_tools.CAPABILITIES`
(`READ_ONLY`, `COMPUTE`, `NETWORK`, `WEB_FETCH`, `LOCAL_IO`, `GOOGLE_DRIVE`, `DATABASE`,
`ACCOUNT_STATE`, `ORDER_PREVIEW`, `SANDBOX_EXECUTION` — and deliberately not `ORDER_EXECUTION`);
`ClaudeToolkit.tools` strips the field before schemas reach the Anthropic API, and
`tool_capabilities()` returns the toolkit's map (the two server-local tools are declared beside
their definitions in `mcp_server.py`). The MCP server derives the protocol-native
`ToolAnnotations` (`readOnlyHint`, `destructiveHint`, `openWorldHint`) from the same set, so an
MCP client that gates its confirmation prompts on those hints sees them. The test suite checks
four things: every tool declares a non-empty known set; `ORDER_EXECUTION` has no legal spelling;
the `execute()` dispatch dict and `TOOL_DEFINITIONS` name the same tools; and every sink a
handler's own source touches (an IBKR write, a store write, a Drive write, the sandbox, the
browser, Firecrawl, Flex) is declared. The tools
that mutate state, as that test freezes them:

| Capability | Tools |
|---|---|
| `ACCOUNT_STATE` (IBKR server-side, ungated) | `create_price_alert`, `modify_price_alert`, `delete_alert`, `activate_alert` |
| `ORDER_PREVIEW` | `preview_order` |
| `GOOGLE_DRIVE` (write/delete) | `fetch_market_data`, `delete_cache`, `sync_flex_trades`, `firecrawl_search` (with `save_to_drive`), `crawl_site` |
| `DATABASE` (SQLite write) | `get_trades`, `sync_flex_trades`, `sync_flex_archive`, `import_flex_file`, `verify_flex_import`, `run_backtest`, `add_price_alert` |
| `SANDBOX_EXECUTION` | `run_backtest` |
| `WEB_FETCH` | `fetch_page`, `crawl_site`, `search_site` |
| `NETWORK` (remote service) | `sync_flex_trades`, `firecrawl_search` |

Order placement must go through `IBKRClient` directly, which enforces both gates; `tests/security/test_order_write_boundary.py` asserts that `claude_tools.py` and `mcp_server.py` never reference an order-write method, `_post`, `_session` or `OrderWriteAuthorization`.

This is OWASP's *Excessive Permissions* item and its §4 human-in-the-loop checkpoint in the strong form: the model's maximum scope is the five reachable tiers, and the order-write elevation is an out-of-band human act inside the server that no tool call — and no MCP client answering an elicitation on the user's behalf — can perform.

**Review (2.2.0).** Each definition also carries `review`: `"required"` on `delete_cache`,
`"not_required"` on the other 43 toolkit tools and on the server's two local ones. Only that
exact value skips review. A definition without the key, or with any other value, requires it, so
the declaration fails closed (OWASP, *AI Agent Security Cheat Sheet*: "Unknown tools fail closed.
Only explicitly low-risk tools skip review."). `ClaudeToolkit.tools` strips `review` as it strips
`capabilities`, and the MCP server's list carries neither.

A tool that requires review runs only if the host's approver, passed as
`ClaudeToolkit(…, approver=…)`, returns exactly `True` for that one call. It is called
`approver(name, shown, actor)` after the schema check, with a copy of the arguments; the handler
runs with its own copy, so nothing the approver does to `shown` reaches it. Nothing is stored, so
the next call asks again: the order gates' pattern, without Touch ID. Each refusal is recorded and
runs no handler:

| The approver… | Decision |
|---|---|
| is not set | `review_no_approver` |
| returns `False` | `review_denied` |
| returns anything else (`1`, `"yes"`, `None`) | `review_error` |
| raises | `review_error`, with the exception's type as `outcome`, never its text |

An approved call's record carries `review: approved`. The MCP server builds its toolkit with no
approver, so over MCP `delete_cache` is listed and refused; its local branch refuses a local tool
that requires review (none does). Held by `tests/security/test_tool_review.py`.

**Why one tool.** OWASP's MCP guide asks for an approval checkpoint on high-risk actions, "e.g.,
deleting data"; `delete_cache` deletes a dataset from the operator's Drive. The other tools are
low-risk by the operator's decision of 2026-12-01, each for a stated reason:
- the four alert writes (`create_price_alert`, `modify_price_alert`, `delete_alert`,
  `activate_alert`): "a price notification is not an execution path" (`CLAUDE.md`), reaffirmed by
  the operator that day;
- `sync_flex_trades`: it takes no destination argument; the configuration sets the folder it
  writes;
- the web tools (`firecrawl_search`, `crawl_site`, `search_site`, `fetch_page`): offered with no
  approval, by the same decision;
- the rest write only to the package's own Drive cache or SQLite store, or not at all.

Making a tool low-risk is a decision: its definition, its name in the test's frozen set and its
reason here, in one commit (`docs/security-architecture.md` § 10).

### The model as a confused deputy

A confused deputy is a trusted intermediary manipulated into using its privileges on an attacker's behalf; here the deputy is the model and the attacker is whatever it read. (The MCP best-practices page's section of that name is about OAuth proxy servers, a condition this deployment does not have.) In this system:

- The LLM (deputy) has no path to order execution regardless of instruction — no tool exists for it to call.
- Every value interpolated into a URL path is validated before use, preventing path-manipulation attacks:

```python
_ACCOUNT_ID_RE = re.compile(r"^[A-Z0-9]{4,12}$")
_REPLY_ID_RE = re.compile(r"^[0-9a-fA-F-]{1,64}$")
_NUMERIC_PATH_SEGMENT_RE = re.compile(r"^[0-9]+$")
# Blocks values like "../../iserver/auth/status", "../order/987654321", etc.
```

`_NUMERIC_PATH_SEGMENT_RE` is the one numeric rule, applied through `_require_numeric` by
`_validate_order_id` (order and alert IDs), `_validate_conid`, `_validate_page` and
`_validate_notification_id`. The last three were added 2026-09-16: those values carry
`int` annotations that do not survive into the interpolation — and `/iserver/secdef/search`
returns `conid` as a **string** — so a string there is an ordinary value, not a
hypothetical misuse. Until 2026-09-17 the order-id rule was a separate `_ORDER_ID_RE`,
byte-identical to this one, behind its own validator with its own message — one rule in
two places, which is how a fix reaches one copy and not the other (SEC-R7).
`tests/security/test_documented_controls.py` now fails if two names in `client.py` compile
one pattern, or if a numeric validator stops going through `_require_numeric`.

`_REPLY_ID_RE` is applied in both places that build `/iserver/reply/{id}` — `reply_order`
and `_resolve_one_reply`. Only the first validated until 2026-09-16 (SEC-03).

**It is measured, not inferred.** The pattern was drawn from IBKR's single documented
example; on 2026-09-16 it was checked against **24 reply IDs IBKR actually sent**,
recovered from the persisted reply logs of real orders placed 2026-09-10/11 in the
consuming project's decision store. All 24 matched. Every one was a standard lowercase
UUID (36 characters, 8-4-4-4-12) — which the documented example is **not**: its third
group is six characters. Matching on charset rather than on UUID structure is what accepts
both, and tightening this to a UUID pattern would reject the only example IBKR publishes.
The IDs are not reproduced here: this repository is public and they are the account
holder's.

One path segment is not a regex at all: `update_delivery_option`'s `option` is checked
against `_DELIVERY_OPTIONS = frozenset({"device", "email"})`, the two channels IBKR
publishes, because no other value forms a real path.

**This bullet said "`account_id`, `order_id`/`alert_id`, and `reply_id` … are validated"
until 2026-09-16, and that was a claim about three names rather than about the property.**
An AST enumeration found 36 path interpolations and 10 with no validator for the value
being interpolated — including `get_positions`' page index, in a method that validated its
account id in the same URL. `tests/security/test_path_identifier_validation.py` now holds
the property itself: every interpolated value is passed to a validator, or listed with a
reason (audit findings SEC-03, SEC-04).

`_NUMERIC_PATH_SEGMENT_RE` is `[0-9]`, never `\d`. Python's `\d` matches Unicode decimal
digits, and `int()` accepts them: `\d+` admits `"١٢٣"` (Arabic-Indic), which `int()` reads
as 123, and `"1٢2"`, which it reads as **122** — a different order id than the string
appears to name. This block printed the `\d` form of the then-separate `_ORDER_ID_RE`
until 2026-09-16 while `client.py` had `[0-9]`, so the documented mitigation was weaker
than the implemented one and a reader copying it would have reintroduced the gap; the fix
itself is recorded in the audit log at the end of this file.
`tests/security/test_documented_controls.py` now fails if the two drift apart again.

  (`order_id`/`alert_id` validation was added 2026-07-11 after an audit found `delete_alert(alert_id="../order/<id>")` could collapse to `cancel_order`'s URL — see `docs/audits/security-audit-2026-07-11.md` H-2. `account_id` alone was not sufficient; every path-interpolated identifier needs the same treatment.)

### Error text and raw payloads reach the model only through redaction

OWASP §6 (*Safe Error Handling*: no stack traces, tokens, filesystem paths or tool internals in what the model or client sees) and §3 (sanitize outputs) are the baseline. Raw API responses, exception messages and external service errors are never forwarded to the model unsanitized: they may carry attacker-controlled content from an IBKR response or from strategy code, and a `requests` exception carries the full request URL. (Until 2026-09-14 this section was framed as the MCP page's *token passthrough* anti-pattern, which is about forwarding a client's OAuth token downstream — a different thing, and one that cannot arise here because the server receives no client token.)

All tool errors go through `_safe_error`, which maps exception types to controlled strings:

```python
def _safe_error(tool: str, exc: Exception) -> str:
    if isinstance(exc, IBKRAuthError):
        return f"Tool '{tool}' failed: IBKR session not authenticated. Re-open the gateway and log in."
    if isinstance(exc, IBKRAPIError):
        return f"Tool '{tool}' failed: IBKR gateway returned an error (HTTP {exc.status_code})."
    if isinstance(exc, BacktestRuntimeError):
        return f"Tool '{tool}' failed: strategy raised a runtime error."
    if isinstance(exc, FlexQueryError):
        return f"Tool '{tool}' failed: Flex Web Service error. Check IBKR_FLEX_TOKEN and IBKR_FLEX_QUERY_ID, or retry — ..."
    ...  # one fixed sentence per exception type; the status code is the only value interpolated
    return f"Tool '{tool}' encountered an unexpected error."
```

Adversarial strategy code that raises exceptions with embedded payloads cannot inject text into the model context through this path. Raw IBKR API error bodies, Flex XML content, and Python runtime exception messages are never forwarded.

Where a handler must show the model *detail* — the sandbox error it has to fix, a browser
failure it can act on, a resource handler's reason — it goes through one function,
`redaction.redact_error`: exception type plus the first line of the message, secret-shaped
material scrubbed by *shape* — Authorization and Cookie values, `sk-ant-`/`fc-` keys, URL
userinfo, every URL query string whole, and any `identifier=value` — quoted or not, so the
JSON and repr forms `{"identifier": "value"}` are covered too (SEC-06) — whose identifier contains
token/secret/password/session/credential/auth or names an API, access, secret or private key
(the first version anchored on exact words and let `refresh_token=` through; review
2026-09-13) — one line, 300 characters. A `requests` exception carries the full request URL,
and the Flex token travels in `?t=…` — probed 2026-09-13, verbatim in the text — which is why
every `{exc}`, `str(exc)`, `%`/`.format` interpolation, `.args` read, log call, `log.exception`
and `exc_info=` in `claude_tools.py` and `mcp_server.py` is routed through it and
`tests/security/test_error_redaction.py` fails on any that is not.

One text reaches the model that is not an exception caught in the model layer: the reason a
Flex statement was refused (`FlexArchiveResult.reason`), which the Flex tools print when they
report a refusal. `flex_query` builds it from the import's exception, and it was that
exception's text whole: `sync_flex_trades` carried one line of 1,703 characters for a
statement with sixty attributes the schema does not know (measured 2026-12-10), and nothing
scrubbed it. Since 2.2.0 it passes `redact_text` where it is built, so every tool that prints
it gets one line of at most 300 characters, secret shapes scrubbed;
`test_error_redaction.py` drives the four ways the write can refuse, with a canary. The
reason can still quote the file: the import's message names the element and the attributes
it does not know, which is what the operator needs to regenerate the schema.

OWASP's list also names **filesystem paths**, and the username an absolute path carries is
exactly what the model never needs: the Flex import's root is documented to it as
`~/.ibkr_core`, while the refusal message spelled out `/Users/<name>/.ibkr_core` in full —
something the 2026-07-11 audit noted in passing ("discloses the exact home-directory path on
any invalid probe") and left. Since 2026-09-14 one function, `redaction.collapse_home`,
rewrites the home directory as `~`. One definition of "show a
path", the way `price_text_safe` is one definition of showing a broker price.

**Six surfaces call it**, and the set is an inventory rather than a filter, because a library
must not reconfigure the host application's logging: `redact_error` applies it to all exception
text before the length cap; `_import_flex_file` builds its refusal from it; since
2026-09-17, `mcp_server._issue_sse_token`'s token-file line and `store._restrict`'s
chmod-failure warning; since 2026-10-16 (register F48), `config.load_env_file`'s warning
that a `.env` accessible to others had its secrets refused, which carries the `chmod 600` fix
the operator will paste; and, since 2026-11-09, `audit.record`'s warning that a record could not
be written, which names the file (every string *inside* a record passes `redact_text`, which
collapses the home directory itself). Those three are **logs, not model surfaces** — the rule below is
about the model and was never broken — but the function's own docstring claimed "every surface
that shows one to the model or a log" while both wrote `/Users/<name>/…` in full (audit finding
SEC-10; the store one came out of its sweep, which is why the count is stated and checked
rather than left to a reader). `test_error_redaction.py` drives each of the four under a
throwaway `HOME`. `local_browser._main`'s `print`s are deliberately outside the inventory: the
operator's own terminal, with `create-profile` refusing to run without a TTY.

### Tool inputs and outputs

**Inputs (invariant 11).** On the MCP transport an argument set that fails the tool's
`inputSchema` never reaches a handler: the SDK runs `jsonschema.validate` before calling
`handle_call_tool`, and `build_server` now says `validate_input=True` explicitly rather than
inheriting it. Until 2026-09-14 the property was the SDK's default and nothing more — no test
sent a malformed argument — which matters because `mcp` is the one dependency with a hard
ceiling (`mcp<2`: 2.0 removed the decorator carrying that default), so a port could drop the
check while every existing test stayed green.
`tests/security/test_tool_input_validation.py` now drives seven malformed sets (wrong type,
missing required, enum violation, the same on a server-local tool, and since 2026-11-30 an
argument the schema does not declare, on a tool with properties, on one with none and on a
server-local one) through the real
request handler and asserts `_dispatch` — the single funnel behind every tool call — is never
reached; that no call anywhere in the package passes `validate_input=False`; and, because the
SDK validates only tools it has listed, that every name `_dispatch` routes is a listed tool.
That holds by default. With a `tools=` subset (2.2.0) a name the toolkit does not offer is routed
but not listed, so the SDK does not check it; `execute()` refuses it as `not_offered` before any
handler (`tests/security/test_tool_subset.py`).
A probe proves all seven cases reach the handler once validation is switched off.

**The Anthropic-API path too (2.2.0).** Until 2.2.0 `ClaudeToolkit.execute` had no schema step:
handlers coerced what they read and any exception became one fixed `_safe_error` sentence, so a
host such as ClaudIA could hand a handler arguments the MCP server refuses. `execute()` now
validates every call against the same schemas, with one validator per tool built once at import
the way the SDK builds one (`validator_for(schema)(schema)`, no format checker). A failure is
refused with the SDK's own text (`Input validation error: ` and the best-matching error's
message; the value it quotes passes `redact_text`, and a `pattern` it quotes is kept whole),
never reaches the handler, and is recorded `invalid_input`. A
call over MCP is therefore checked twice. The same test file drives the four toolkit sets
through `execute()`, asserting the handler never runs and the sentence equals the server's; the
three server-local sets are answered `unknown_tool` there, since `execute()` does not serve
them. A handler's own refusal of a schema-invalid value (a type outside `fetch_market_data`'s
enum, a `tif` IBKR does not list) stays behind the check and is no longer reached through
`execute()`.

**The schemas are closed (2026-11-30).** JSON Schema admits what it does not forbid, and until
that day no schema here forbade anything: `fetch_market_data` validated with an argument nobody
had declared (measured in-process;
`docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`, gap 4). Every one of the 46
schemas now sets `additionalProperties` to false, written out in each definition, and a client
that sends an undeclared argument is told `Input validation error: Additional properties are not
allowed ('<name>' was unexpected)`. `tests/security/test_tool_schema_strictness.py` holds two
properties: every object in every schema is closed, at any depth; and no handler reads an
argument its schema does not declare, followed through the helpers a handler hands its
arguments to, since such an argument would now be unreachable over MCP while still working for a
host that calls `execute`. Six planted breaks were each caught. OWASP's *MCP Security Cheat
Sheet*, practice 2, asks for this and for a `pattern` on string fields; the `pattern` half
followed in 2.2.0, next.

**String kinds (2.2.0).** Every string parameter of the 46 tools, array items included, now
carries one of three things:

- an `enum` (12 fields, unchanged);
- one of 15 *kinds*, an anchored `pattern` with a `maxLength`, defined once in `claude_tools.py`
  as `_STRING_KINDS` (74 fields);
- for free text and code, which have no format, a `maxLength` alone (7 fields: the two queries
  1,000; the alert and strategy names 256; `code` at `backtest._MAX_CODE_LEN`, 4,096).

| Kind | Takes | `maxLength` | Fields |
|---|---|---|---|
| `symbol` | a ticker or contract symbol that IBKR or the trade store looks up; a space inside (share classes, the Flex statement's option symbols); or blank, which `get_trades` reads as no filter | 32 | 12 |
| `cache_symbol` | a symbol that becomes a cache key: `cache._SAFE_SYMBOL_RE`'s characters, either case | 20 | 6 |
| `short_code` | a bar size, a period or a cache key, or blank | 10 | 15 |
| `date` | `YYYY-MM-DD`, or blank where blank means absent | 10 | 9 |
| `sec_type` | an IB security type or asset class | 8 | 7 |
| `exchange` | an exchange code, or blank | 20 | 4 |
| `currency` | three to eight letters | 8 | 1 |
| `numeric_id` | an order or alert id | 19 | 4 |
| `account_id` | `_ACCOUNT_ID_RE`'s form, upper case, or blank | 12 | 1 |
| `option_month` | `JAN26`, or blank | 5 | 1 |
| `alert_time` | IBKR's `YYYYMMDD-HH:mm:ss`, or blank | 17 | 2 |
| `ib_code` | a code the handler or IBKR defines: an action, an order type, a source, a scanner's codes | 64 | 8 |
| `url` | anything without whitespace or a control character | 2,048 | 2 |
| `host` | a host name, or an IPv4 or IPv6 literal | 253 | 1 |
| `file_path` | anything without a control character | 4,096 | 1 |

**A kind is the format, never the policy.** It accepts every value the handler-side check
accepts, case variants included, and the handler keeps its refusal in its own words:

- `ytd` still reaches the period grammar, `1S` the second-bar sentence, `TRAIL` "Invalid order_type";
- `localhost`, an IP literal, a non-http scheme and a path outside `~/.ibkr_core` still reach
  `Blocked:`.

A kind is narrower than its handler only where the operator decided it, on 2026-12-02, on the
field-to-kind table:

- no whitespace around a value (`_bar_problem`, `_iso_day` and the web tools strip it);
- ASCII only, except in `url` and `file_path` (`.upper()` maps a dotless `ı` onto `I`);
- dates as `YYYY-MM-DD` only (`date.fromisoformat` also takes `20260801`);
- ids of at most 19 digits.

**How each pattern is written.** Anchored `^…(?![\s\S])`, never `^…$`: jsonschema applies
`pattern` with `re.search`, where `$` matches before a trailing newline, so `"AAPL\n"` would pass.
`[0-9]`, never `\d`, which takes any Unicode digit. No nested quantifiers, because jsonschema
evaluates `pattern` even when `maxLength` has already failed. The patterns are ECMA-262, as JSON
Schema requires: on 2026-12-02 each one compiled in Node 26, with and without the `u` flag, and
accepted and refused the same samples as Python.

**What holds it.** `tests/security/test_tool_schema_strictness.py`:

- every string field has an `enum`, one kind's `pattern` and `maxLength`, or a place on the
  `maxLength`-only list with its reason;
- every kind refuses a trailing newline;
- each kind accepts every value its handler-side check accepts. The check is run on generated
  values, case variants included, for the cache symbol and key, IBKR's period grammar, the step
  table, the cache date, the account id and the numeric path segment;
- each kind accepts the documented values, IBKR's pages among them, and the live capture's
  symbols, exchanges, currencies, security types, months and ids;
- the narrowings decided above stay refused.

ClaudIA's 471 recorded core-tool calls were run through the kinds: no new refusal (the two
refused are an older `get_market_snapshot` call shape, refused since 2026-11-30), and no recorded
value near a limit.

**The tools are sent non-strict.** Anthropic's strict tool use does not support "String
constraints (`minLength`, `maxLength`)" or "Lookahead/lookbehind assertions", and "If you use an
unsupported feature, you'll receive a 400 error with details"
(https://platform.claude.com/docs/en/build-with-claude/structured-outputs, read 2026-12-01). A tool sent without `strict` takes "A JSON Schema
object" as its `input_schema` (https://platform.claude.com/docs/en/agents-and-tools/tool-use/implement-tool-use). So a host hands
`ClaudeToolkit.tools` to the Messages API without `strict: true`. ClaudIA does: by reading, only
its own three proposal tools set it (`docs/consumers.md`). **Not yet seen on a live request:** the
first ClaudIA request on 2.2.0 is that proof.

**Adding a string parameter.**

- Spread its kind into the property: `{**_STRING_KINDS["symbol"], "description": "…"}`.
- A value no kind fits gets a new kind beside the others: format only, anchored as above, with a
  sample in the test's `_SAMPLES` and its real values among the documented ones.
- Free text gets a `maxLength` and a line in `_MAX_LENGTH_ONLY` with its reason.

The guard fails otherwise.

**Outputs.** All 46 tools return unstructured text; none declares an `outputSchema`, so there
is nothing to validate and none was invented. Rule: a future tool that returns structured
content declares an `outputSchema` and lets the SDK validate it. Output size was measured
rather than capped. List outputs are bounded: 50 rows from `get_trades`' store branch, 20 from
its CP-API-session branch, 50 from `get_pa_transactions`, 10 page URLs from `crawl_site`. The
sandbox's runtime errors are capped twice — the child sends one `redact_error` line of 300
characters, and the handler re-caps at 1,000. A strategy that does not compile is answered with
RestrictedPython's messages, which only the handler caps, at 1,000, so a list of several
violations is not cut at 300; nothing of the strategy has run when they are sent. `fetch_page`
returns the whole page (typically 5–35 KB; 144,125 characters
is the largest on record, `docs/web-scraper-reference.md` § 5). No cap is imposed there — the page is untrusted at
any size, and a silent clip would hide content from the operator. If a host ever reports
context exhaustion, the fix is explicit, marked truncation, not silent clipping.

### Tool composition under prompt injection

The capability registry classifies tools one at a time; it is not a composition control, so
OWASP's warning about chained calls was checked against concrete chains
(`docs/audits/owasp-mcp-guide-applicability-2026-09-14.md` § Phase 3 E). One is real: a
fetched page can instruct the model to read account data (`get_positions`,
`get_account_summary`, `get_trades`, `get_pnl`) and then call `fetch_page` or `crawl_site`
with that data in the URL — exfiltration to an attacker-chosen public host through two
individually permitted tools. It is not closable inside this package without breaking the web
tools, because any public URL can carry data, hostname labels included. The other two web
tools are weaker channels, not equivalent ones: `firecrawl_search` sends its query to
Firecrawl, not to a host the page chooses, and `search_site` ranks locally with BM25 and takes
a domain rather than a path — a domain the attacker controls is still a channel, but a much
narrower one.
What bounds it: no credential leaves (no tool returns one; `test_error_redaction.py`), no
order is placed (`test_order_write_boundary.py`), every fetch tool carries
`openWorldHint=true` for clients that confirm outbound calls, and the URL is visible in the
transcript. **Accepted, 2026-09-14.** The other chains checked — alert writes, cache
deletion, archiving hostile content to Drive, sandboxed compute, re-importing the operator's
own Flex archive — add no privilege beyond their declarations, and no chain reaches an order
write.

**Offering fewer tools (2.2.0).** OWASP's MCP Security Cheat Sheet asks to "Separate sensitive
servers (payment, auth, PII) from general-purpose ones" (gap 5 of the 2026-11-30 read). The
package now gives a host the means: `ClaudeToolkit(…, tools=names)` offers only those tools, so a
toolkit, or an MCP server built over it, can leave out `fetch_page` and `crawl_site`, and with
them the chain above. A tool not offered is not listed and never runs: `execute()` refuses it
(`not_offered`) before its schema, its review and its handler, and the MCP server lists only what
the toolkit offers (constitution (15)). **Every tool stays offered**, by the operator's decision of
2026-12-01: "piece 3 is only the mechanism, and ClaudIA keeps offering the web tools as today, no
extra approval". `main()` passes nothing, so the server offers all 46, and the acceptance above
stands.

---

## Code Execution Security — Backtest Sandbox

Model-written strategy code runs in a `RestrictedPython` sandbox inside a child process — OWASP's *Code Injection & Unsafe Execution* item and §1's "run in isolated subprocesses": restricted file system access, restricted network access, and explicit resource limits.

### What is blocked

| Capability | Mechanism |
|---|---|
| `import` statements | Refused before the strategy is compiled: the child looks for the statement in the parsed source and the strategy is answered with `BacktestSyntaxError`, "Line N: import statements are not available to strategy code; pd and np are already provided." (*`import` statements: refused in words* below). Underneath that check, and unchanged, a strategy frame's builtins hold no `__import__`, so an `import` that reached execution would raise `ImportError: __import__ not found`. That second refusal is the boundary; the check is the wording. `compile_restricted` is neither: it allows the statement. It checks only the names listed after the word `import`, and their aliases, as it checks any name (one that starts with an underscore is refused, `__import__` among them), and it refuses a `*`. This row said "blocked syntactically" until 2026-11-17, while `import os` compiled and failed only when it ran |
| `open`, `eval`, `exec`, `compile` | Removed from `__builtins__` |
| `bytes`, `reversed`, `sorted`, `tuple`, `zip` | Not on the frozen list of builtins (*Builtins: a frozen list* below). RestrictedPython 9.0 removed the four it shipped, and they are deliberately not handed back |
| Network access (`urllib`, `requests`, `socket`) | Not importable — `__import__` removed |
| OS access (`os`, `sys`, `subprocess`) | Not importable |
| Module mutation (`pd.read_parquet = ...`) | Custom `_write_guard` blocks writes to `ModuleType` and `SimpleNamespace` |

### Safe namespaces

Raw `pd` and `np` module objects are replaced with `types.SimpleNamespace` wrappers that expose only in-memory operations:

- `_SAFE_PD`: `DataFrame`, `Series`, `concat`, `to_datetime`, `isna`, `notna`, `NaT`, `NA`
- `_SAFE_NP`: arithmetic, array creation, and math functions only — no `load*`, `save*`, `read_*`, `to_*`

This keeps `pd.read_*` out of reach and stops strategy code poisoning the process-level module
singletons. It does **not** by itself restrict what `df` — a real DataFrame — can do; that is
the attribute allowlist below.

### Attribute allowlist (2026-09-13)

`_sandboxed_getattr` applies an **allowlist** to every pandas or numpy object, instance or
class: only the names in `backtest._PANDAS_ALLOWED_ATTRS` / `_NUMPY_ALLOWED_ATTRS` resolve — the
vectorised-strategy vocabulary (arithmetic, reductions, indexing, rolling/ewm/expanding/groupby
windows, reshaping, `.str`/`.dt`, in-memory `to_numpy`/`to_list`/`to_frame`/`to_dict`). No
`to_*` writer, no `style`, no `plot`, no `info`, no `attrs`. The string-function argument of
`apply`/`agg`/`aggregate`/`transform` faces the same list, because pandas resolves that name
with its own unguarded `getattr`. `pd.DataFrame` and `pd.Series` are exposed as constructor
*functions*, not classes: a class hands out unbound methods whose first argument is the object,
which the string-function guard could not see — `pd.Series.apply(df['close'], 'to_csv', …)`
wrote a file after the first fix (fresh-eye review, 2026-09-13). Positional function specs of
any list-like shape are checked (dict views and generators reached pandas untouched); named
aggregation checks the function half of `(column, func)`; a column label (`df.close`) passes as
data when no DataFrame method shadows it. The runtime-error text returned to the model is one
line capped at 300 characters.

Why an allowlist: the 2026-09-13 audit demonstrated, by execution, that the previous two-name
denylist (`eval`, `query`) left `df.style.from_custom_template(dir, file)` rendering **any file**
through jinja2 into the error channel (arbitrary read, A1), `df.to_csv(path, header=False)`
writing **attacker-chosen bytes to any path** as the operator (A2), `df.to_clipboard()` spawning
`pbcopy`, and `df.apply("to_csv", path_or_buf=path)` / `df.pipe(pd.DataFrame.to_csv, path)`
reaching the writer by name. Every one of those is an ordinary public method. Naming the bad
ones one at a time is the `eval`/`query` fix again, forever. `tests/security/test_sandbox_boundary.py`
holds each path closed with canary files and pins the sandbox globals and the two safe
namespaces to frozen sets — widening any of them is a security change made in that test too.

### C-level imports underneath strategy code (2026-11-17)

A strategy's builtins hold no `__import__` on purpose. Until 2026-11-17 that absence also broke
code that had imported nothing. CPython's `PyImport_Import` takes the globals of the innermost
*Python* frame, reads `__builtins__` out of them and calls the `__import__` it finds there; C
functions push no frame, so C code called directly by a strategy was looking in the strategy's
builtins. numpy fetches the Python helper behind `ndarray.max()` that way on first use, CPython's
`datetime` asks for `time` on every `strftime`, and from Python 3.13 every warning raised in C
asks for `warnings`. In a freshly spawned sandbox child each of these raised
`KeyError: '__import__'`, `np.maximum.outer` killed the child with SIGSEGV, and a genuine numpy
error was replaced by the `KeyError`. It failed closed, and both published releases, 2.0.1 and
2.1.0, have it. No test saw it: the one strategy in the suite that called a method on a numpy
array in a child was covered by an earlier pandas line that made numpy's call first, and a
strategy run in the pytest process finds those calls already made from an ordinary frame.

The sandbox's `__builtins__` is now a module object, `backtest._SandboxBuiltins`:

- Its **dict** is what a strategy frame resolves builtins in and what a strategy's own `import`
  statement searches. It holds the builtins of the frozen list below, each RestrictedPython's own
  object, with nothing added, so
  an `import os` that runs fails exactly as before (a strategy that holds one is refused
  earlier, and in words: *`import` statements: refused in words* below).
- Its **class** carries `__import__`. For a module-valued `__builtins__`, `PyImport_Import` reads
  `__import__` as an attribute of the module, not as an item of its dict. The function behind it,
  `_serve_c_import`, imports nothing and returns nothing: CPython discards what `__import__`
  returns there and takes the module from `sys.modules` itself. So the service only answers
  whether the module is already loaded, and refuses any other in a message that names it and
  says the limit is the sandbox's.
- The child loads `_strptime` and `_pylong` before the strategy runs
  (`backtest._PRELOADED_FOR_C_CODE`): the two modules CPython's own C code loads on first use.

What this does not change. Strategy code cannot name `__builtins__` or `__import__`
(`compile_restricted` rejects a name that starts with an underscore), cannot read either as an
attribute (`safer_getattr`), and is handed no module by the service. Modules were already being
loaded while strategies ran, by pandas' and pyarrow's own lazy imports in their own frames; the
service loads none. `tests/security/test_sandbox_cold_path.py` runs one statement of each kind
in a fresh child, sweeps the numpy vocabulary in one, and holds every builtin to a name and an
object of RestrictedPython's set.

### Builtins: a frozen list, and RestrictedPython's minimum (2026-11-17)

The builtins a strategy can name are a list this project owns, `backtest._SANDBOX_BUILTIN_NAMES`:
77 names, the set RestrictedPython 9.0 ships. RestrictedPython supplies the objects (its guarded
`setattr`, `delattr` and `_getattr_`, Python's own for the rest); the list decides which names
enter the sandbox. A name is in a strategy's builtins only if it is on the list **and**
RestrictedPython ships it.

Until 2026-11-17 the sandbox copied whatever the installed RestrictedPython shipped, and that set
moved while nothing here watched it: `Ellipsis` came and `ExceptionGroup` went between 7.0 and
8.4, and 9.0 removed `bytes`, `sorted`, `tuple` and `zip`. One release of this package gave
strategy code 81 builtins where RestrictedPython 8.4 was installed and 77 where 9.0 was. Now:

- A name RestrictedPython **adds** does not reach strategy code. It is filtered out until
  someone puts it on the list.
- A name RestrictedPython **removes** leaves the sandbox with it.
- Either way `test_restrictedpython_ships_no_builtin_this_project_has_not_reviewed` turns red, on
  the weekly CI run at the latest, and a decision is owed: hand the name to model-written code,
  or record it in the test file as reviewed and withheld.

`bytes`, `reversed`, `sorted`, `tuple` and `zip` are deliberately not on the list.
RestrictedPython dropped them because they iterate their argument in C, past the `_getiter_`
guard. Here `_getiter_` is plain `iter`, so that is not this sandbox's reason. Its reason is
the vocabulary: strategy code is pandas and numpy expressions, literals and comprehensions,
and `list`, `min`, `max`, `sum` and `enumerate` have never been in it either. Widening it is
one deliberate decision, not one name at a time.

**The minimum is `RestrictedPython>=9.0`, with no ceiling.** The earlier `>=7.0` admitted
releases whose own change log names sandbox escapes that later ones closed: `try/except*`
(closed in 8.0, CVE-2025-22153), and a positional-only parameter that shadows an injected guard
such as `_getattr_` or `_write_` (closed in 8.3), the two guards this sandbox injects. 8.4
closed `string.Formatter` traversal through `safer_getattr` (CVE-2026-76825), the function the
attribute hook ends in. 9.0 is also the release the list was taken from and the one CI installs.
There is no ceiling, so that the weekly CI run meets each new release.
Source: https://github.com/zopefoundation/RestrictedPython/blob/9.0/CHANGES.rst

### `import` statements: refused in words (2026-11-17)

A strategy cannot import, and the reason has not changed: its builtins hold no `__import__`
(above). What changed is what it is told, and when. CPython's own text, `ImportError: __import__
not found`, names a missing builtin and not the rule, it came only once the strategy had run as
far as the statement, and a real backtest that began `import numpy as np` was answered with it
(July 2026).

The child now parses the strategy before it compiles it and looks for `import` statements
(`backtest._first_import_line`). If it holds one, anywhere, nothing of the strategy is compiled or
run, and the answer is `BacktestSyntaxError`: "Line N: import statements are not available to strategy code; pd and np are already provided."

- **The check can only refuse.** Source without an `import` statement goes on to
  `compile_restricted` exactly as before. So does source the parser rejects, whatever it
  raised: what becomes of it is `compile_restricted`'s business, as before, and a syntax error
  is still reported in its words.
- **It is not the boundary.** The run-time refusal is still underneath, and five tests reach it
  by calling `compile_restricted` and `exec` themselves, past the check. Without the check an
  `import` would fail as it did before. It would not succeed.
- **It reads statements, not text.** The word `import` in a string, a comment or a name is
  none of its business. It parses the source as `compile_restricted` does next (the same
  function, the same arguments), with one difference: the parser's warnings are silenced, so
  that each is shown once, by the second parse. Where a host turns warnings into errors, a
  source that holds such a warning and an `import` is therefore answered about the `import`
  first. And it runs in the child, where the compile has always run: the parent parses nothing.
- **One answer at a time.** A strategy that holds an `import` statement is told about the
  `import` and nothing else. Whatever else `compile_restricted` would have objected to in source
  that parses (a name that starts with an underscore, a `return` outside a function), and
  whatever would have failed or run too long before the statement was reached, is reported on
  the next attempt, once the `import` is gone.
- **It is stricter than the run-time refusal, on purpose.** An `import` that did no harm used
  to let the strategy complete: one that never executed (inside a function nobody calls, under
  `if False`), or one whose failure the strategy caught (under `try/except ImportError`). Each
  is now refused like any other. The rule is the one these documents always stated: strategy
  code holds no `import`.
- **The exception class changed** for a strategy that imports: `BacktestSyntaxError`, where it
  was `BacktestRuntimeError`. Both are `BacktestError`.
- **The answer carries nothing to redact.** It is a constant sentence and a line number: no
  exception text, no path, nothing copied from the strategy (OWASP §6, *Safe Error Handling*).

### Resource limits

| Limit | Value | Error on breach |
|---|---|---|
| Code length | 4,096 characters | `BacktestSyntaxError` |
| Execution timeout | 10 seconds | `BacktestRuntimeError` (via a daemon watchdog thread that force-kills the `multiprocessing.Process` running the strategy — see `backtest.py`) |

### Residual risk

**DataFrame write methods (fixed 2026-09-13)** — This paragraph used to say strategy code
could write "the OHLCV market data passed to the sandbox to a local file, but cannot access
credentials, read arbitrary paths, or make network calls". The first half understated it (the
content was arbitrary) and the second half was false (`Styler.from_custom_template` read any
file). Both are closed by the attribute allowlist above. What remains: the sandbox child runs
with the operator's uid and no OS-level confinement, so the allowlist is the boundary. An
OS-level second layer (`sandbox-exec` on macOS) is the next step if that ever proves
insufficient.

**`DataFrame.eval`/`.query` (fixed 2026-07-11)** — Both methods run pandas' own expression engine on a string, entirely outside `compile_restricted`'s AST-level guards, and could reach `__globals__`/`sys.modules['os']` for full RCE (see `docs/audits/security-audit-2026-07-11.md` H-1). The sandbox's `_getattr_` hook denies `eval`/`query` by name with a specific message. Since 2026-09-13 that denylist is superseded in effect by the attribute allowlist above — neither name is on it — and the rule for a newly discovered string-evaluating method is the inverse: it is blocked unless someone adds it to `_PANDAS_ALLOWED_ATTRS`, which is the security change.

**C-level imports (fixed 2026-11-17)** — Allowed operations failed in a fresh child whenever C code underneath them asked CPython for an import (`arr.max()`, `ts.strftime(...)`, printing an array, any numpy warning on Python 3.13), and one of them crashed it. The section *C-level imports underneath strategy code* above has the mechanism and the answer. What remains: a module C code asks for that the sandbox has not loaded is refused, and the operation fails with a message that says so.

**Thread timeout non-termination (fixed 2026-07-16)** — The sandbox once ran strategy code in a `ThreadPoolExecutor` thread, which `Future.cancel()` cannot stop: `while True: pass` outlived the 10-second timeout and could hang the host at exit. It now runs in a `multiprocessing` spawn child with a `Pipe` for the result and a daemon watchdog that escalates SIGTERM → SIGKILL at the deadline — a process can be killed, a thread cannot, and killing it is also what unblocks the parent's pipe read. Design and review record: `docs/plans/archive/infrastructure/2026-07-15-backtest-sandbox-subprocess-isolation-design.md`.

---

## MCP Transports — stdio Preferred; SSE Loopback-Bound, Validated and Authenticated

**stdio is the default and the preferred transport** (OWASP §1 "prefer STDIO"; the MCP best-practices page's "use the stdio transport to limit access to just the MCP client"). The client is the process that spawned the server; there is no HTTP surface and no third party to authenticate.

`--transport sse` serves HTTP on `127.0.0.1:5174`. That bind stops the LAN, not the operator's
own browser: a page whose DNS answer flips to 127.0.0.1 becomes same-origin with the server,
opens `/sse`, reads the session id, and can POST JSON-RPC to `/messages/` — every tool, from an
unattended tab. The MCP SDK ships DNS-rebinding protection but **disables it when no settings
are passed** ("for backwards compatibility"), which is how `SseServerTransport("/messages/")` ran
until 2026-09-13 (audit A3). `mcp_server.build_sse_app` now passes `TransportSecuritySettings`
allowing only loopback `Host` and `Origin` values on any port; a foreign `Host` gets 421, a
foreign `Origin` 403. `tests/security/test_transport_security.py` drives the Starlette app both
ways; the SDK applies the same check to the `GET /sse` handshake and to `POST /messages/`.

### Standard output and the package's log records (2026-11-30)

The MCP specification, revision `2026-07-28`, stdio transport: "The server **MUST NOT** write
anything to its `stdout` that is not a valid MCP message." And: "The server **MAY** write UTF-8
strings to `stderr` for any logging purposes including informational, debug, and error
messages." Until 2026-11-30 nothing held the first sentence and the package made no use of
the second (`docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`, gaps 14
and 18, both found by reading). Three things changed (`5688290`, with corrections after its
independent review, 2026-12-01).

**Standard output is the transport's.** `mcp_server._stdout_reserved_for_the_protocol` keeps
a duplicate of the real standard output for the transport and, for as long as the transport
runs, points file descriptor 1 and `sys.stdout` where standard error points. A stray `print`,
a library's banner and a child process that inherits descriptor 1 all land on standard
error. This package can keep its own code from printing; it cannot keep every library at
every version from doing so. One example, by reading: Crawl4AI 0.9.2's logger defaults to
standard error "so that log output does not pollute stdout-based transports such as MCP
stdio", the default before that being standard output, and this package accepts Crawl4AI
from 0.5.0 (which release made the move was not looked up). **Not covered:** what is written
before the transport starts or after it ends, the server's start-up included (by reading,
nothing of this package prints there); output a library had buffered before the transport
started, which is sent to the real standard output first; a write to `sys.__stdout__`
during the transport, which reaches the real standard output when the process ends; and a
server started with standard error closed, where the duplicate takes descriptor 2 and nothing
is redirected (those three measured 2026-12-01). A C library's own buffer flushed at exit is
outside it too, by reading. The tests run in-process; none drives a real client.

**Google's sign-in is a command, never a side effect.** `GDriveCache._get_service` and
`WebDocsStore._get_service` used to answer "no usable token" by running Google's interactive
flow where the call stood. Both are reached from tool handlers, so a model's tool call could
open a browser on the operator's machine, start a listener on a local port and block until
somebody signed in; and by its source (google-auth-oauthlib 1.5.0, `flow.py`) the flow prints
its prompt to standard output. Read in the source, not run. Both classes now call
`gdrive_auth.require_credentials`, which raises `DriveSignInRequiredError` (a `CacheError`).
The tool layer answers with one sentence naming the command; the operator runs
`python -m ibkr_core_mcp.gdrive_auth` with the server's own `GDRIVE_*` settings (from its
environment, or from a `.env` named with `--env-file`), which opens the browser, writes the
token with mode 0600 and never prints it. It reads its two settings one by one rather than
loading the `.env`, so a host's other lines
are not exported to the browser it starts (2026-12-01). `gdrive_auth.sign_in` is the one
function of the package that starts the flow and that command is its one caller.

**Warnings and errors reach standard error.** The package, as a library should, attaches only
a `NullHandler` to its logger, and the server attached nothing else, so the stock server
discarded the package's records, a failed write of the audit record among them (the
`NullHandler` counts as a handler, so Python's last-resort handler stayed silent for them).
The server's own lines, a fired price alert and the line saying where the HTTP transport's
token was written among them, were not discarded: run as `python -m`, the server's logger was
`__main__`, outside the package, and the last-resort handler printed them unscrubbed. Both
measured in a fresh interpreter on 2026-12-01; the first text of this paragraph said all three
were discarded. `mcp_server.main` now puts one handler on the package's logger before it reads
the configuration, and the server logs as `ibkr_core_mcp.mcp_server` whatever name it runs
under. Each record leaves as one line through `redact_text`, an
attached exception through `redact_error`, and no traceback: modules outside the model layer
log an exception as it comes, a `requests` exception carries the request's address, and the
Flex token travels in its query string. (One exception: a record whose own formatting fails
is reported raw by Python's logging, on several lines; no such call is known in the package.)
**Informational records stay off**: the package's
informational lines were never read for what they hold, so this change does not switch them
on. A host that builds its own server or calls `ClaudeToolkit` directly configures logging
itself, as before.

Held by `tests/security/test_protocol_stream.py` and `tests/security/test_drive_sign_in.py`.
Before the change, 23 of the 26 new or rewritten tests went red (19 failed, 4 errors); the
three that passed are controls. Most of the tracebacks the saved run keeps show a name that
did not exist yet rather than the behaviour. Sixteen planted breaks were each caught by the
suite; which test caught each was not recorded. (This said "each test seen failing before the
change" until 2026-12-01.) The follow-up tests of 2026-12-01 were each seen failing for the
behaviour, and their planted breaks record which test caught each.

**Not held.** That each library the server loads keeps quiet on standard error is not this
package's to hold. The warning and error lines themselves are not reviewed one by one here;
among them, a warning carries an account id (`claude_tools`, a P&L partition that is not
numeric), an error carries IBKR's answer to an order that did not attach (`client`), and a
warning carries up to five skipped Flex trade records (`flex_query`). They go to the
operator's own standard error, which by the specification a client "**MAY** capture, forward,
or ignore".

### The per-launch bearer token (2026-09-14)

Host/Origin validation keeps out the browser and the LAN. It does nothing about another
*process* on the same machine, which needs no DNS trick and no browser — a second user
account, or a sandboxed app allowed loopback access, can simply `GET /sse`, read the session
id from the `endpoint` event, and call every tool. OWASP §1 ("if you must use local HTTP …
still utilize explicit authorization/authentication"), the MCP best-practices page ("require
an authorization token", "use unix domain sockets") and the
[transports specification](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http)
("SHOULD implement proper authentication") all name the step.

Every SSE request must now present `Authorization: Bearer <token>`:

| Property | Value |
|---|---|
| Token | `secrets.token_urlsafe(32)`, fresh on every launch — nothing to configure, nothing to rotate, and it stops working when the server does |
| Where it goes | `~/.ibkr_core/mcp_sse_token`, mode 0600, in the directory `SQLiteStore` already holds at 0700. Only the path is logged, never the value: a terminal is scrolled, screen-shared and often captured |
| What is gated | The whole app — `/sse` as well as `/messages/`. Gating only the POST route would leave the half that hands out session ids open |
| Comparison | `hmac.compare_digest` over the entire header value, scheme included, so a prefix of the token is not distinguishable by timing |
| Order | Before the SDK's Host/Origin check, so an unauthenticated caller learns nothing about the loopback policy |
| Mechanism | `_BearerTokenGate`, pure ASGI — a Starlette `BaseHTTPMiddleware` buffers the response and would break the event stream |
| Not optional | `build_sse_app(server, token)` takes the token as a required argument, so an unauthenticated server cannot be built by forgetting one |

This was first written down, the same day, as an accepted residual with the fix "presented for
the owner's decision" on the belief that existing SSE clients would break. The review checked
the premise instead of repeating it: there are no SSE consumers — `claudia_ui` does not run
this server, desktop clients use stdio, nothing starts it from a launch agent — and the SDK's
own `mcp.client.sse.sse_client` already accepts `headers=`. With the cost at zero, the
standing rule applies: fix it rather than document it.

A client reads the token from the file; anything running as the operator can read that file,
which is the same boundary as the `.env` and the browser cookie store. The gate defends
against *other* local principals, not against code running as the operator. stdio remains the
preferred transport and needs none of this.

**The transport behind `--transport sse` is deprecated in the specification (noted 2026-11-30).**
It is the HTTP+SSE transport of protocol version 2024-11-05 (`mcp.server.sse.SseServerTransport`,
with its `/sse` and `/messages/` endpoints). The specification's page for the HTTP transport says
it "has been deprecated since protocol version `2025-03-26`", and adds: "New implementations
**SHOULD NOT** adopt it; existing implementations **SHOULD** migrate to" Streamable HTTP. Its
registry of deprecated features gives the earliest removal, "Three months after SEP-2596 reaches
Final" (https://modelcontextprotocol.io/specification/2026-07-28/deprecated). The security rules
cited above are worded the same on the current page, and the controls of this section are
unchanged. The migration the page asks for is not done, and no replacement is decided. The
option stays as it is: off by default.

## Security Regression Suite — `tests/security/`

The 2026-09-13 audit's conclusion was that the important properties held by convention, and a
lint-clean, fully typed change could violate any of them silently. Each now has a test that
reads the source or drives the code, and a `security` marker (`pytest -m security`, ~20 s).
The last row, and the bearer-token half of the transport row, came from the 2026-09-14 OWASP
recalibration (`docs/audits/owasp-mcp-guide-applicability-2026-09-14.md`); the path-identifier
row from the 2026-09-16 release-readiness audit, which found property **(9)** listed in this
constitution with **no test at all** and false for three methods (findings SEC-03 and SEC-04) —
the constitution had eleven entries and the table ten; the published-identifier row from the
same audit, which found the account holder's account number in eight tracked files and their
legal name, balances, holdings and executed trades in a committed fixture (finding SEC-13);
the rest from the 2026-09-13 audit:

| File | Property held |
|---|---|
| `test_order_write_boundary.py` | The three order-write endpoints are built only inside the gated methods; each runs a gate before its first network call; the model layer never names an order write; `OrderWriteAuthorization` is minted in one function; the body Gate 2 shows is the body sent |
| `test_preview_is_not_execution.py` | `/orders/whatif` is built in exactly one place (`_whatif`); every preview entry point — `get_order_preview` and `get_bracket_preview` — runs no gate; a bracket with an unlinked child is refused; `preview_order` touches no other order method |
| `test_tool_capabilities.py` | Every tool declares capabilities; none declares `ORDER_EXECUTION`; `READ_ONLY` never shares a declaration with a mutating capability; every sink a handler touches is declared; the schemas handed to the model carry neither `capabilities` nor `review` (2.2.0) |
| `test_sandbox_boundary.py` | Strategy code cannot read, write or spawn — by attribute, by string name, by class attribute or by list-like spec; column labels and named aggregation still work; the error channel is one bounded line; sandbox globals, safe namespaces and the builtins a strategy can name are frozen sets; a builtin RestrictedPython adds does not reach a strategy, one it removes leaves, and either turns a test red; RestrictedPython's declared minimum is 9.0, with no ceiling |
| `test_sandbox_cold_path.py` | What the sandbox allows works in the process a strategy really runs in: one statement per kind of C-level import runs in a freshly spawned child, and so does the numpy vocabulary, generated from the allowlists; numpy's own error text reaches the model; a strategy that holds an `import` statement is refused before it is compiled, in a sentence, wherever the statement stands, with nothing of it run and by the child alone, while source without one, or that does not parse, is left to `compile_restricted`; underneath, an `import` that runs is still refused, in five forms; strategy code cannot name its way to the builtins object, in five forms, and the attribute guard refuses the service on it; every builtin a strategy frame resolves is a name and an object of RestrictedPython's set; the import service loads nothing, returns nothing and refuses an unloaded module by name |
| `test_ssrf_boundary.py` | A twenty-row table of local/reserved address forms is blocked; every browser- or seeder-reaching handler validates first; both crawler entry points install the Playwright guard and `search_site` installs the httpx hook |
| `test_error_redaction.py` | Secret-shaped material (20 forms — userinfo, OAuth parameters, the quoted JSON forms, and those forms severed before the closing quote) never survives `redact_error`; no `except … as exc` in the model layer is interpolated, `%`/`.format`ted, `.args`-read, logged, `log.exception`ed or `exc_info`ed raw; the reason a Flex statement was refused (`FlexArchiveResult.reason`), which the Flex tools print, is one line of at most 300 characters with secret shapes scrubbed, on each of the four ways the write can refuse (2.2.0) |
| `test_no_live_io.py` | Name resolution and TCP are blocked in unit tests; no variable the package reads (derived from source) is visible; `Config()` loads no `.env`; `load_dotenv` appears nowhere in the package or `scripts/`, `dotenv_values` only in `config.py` (invariant 12); `keyring` is imported only by `secret_store.py`, and under pytest its backend is the null one from `pytest_configure` on (door 7, 2026-11-09) |
| `test_no_real_data_io.py` | No unit test can reach the operator's data directory (`~/.ibkr_core`, where the trade store, the Drive token, the Drive credentials and the browser profiles default once the scrub has removed the `IBKR_`/`GDRIVE_`/`CRAWL4AI_` variables): an audit hook armed before collection refuses every SQLite open of a database there — by every route to SQLite and every spelling of the path, a `file:` URI read as SQLite reads it, the directory recognised by identity as well as by name — and every file opened, created, changed or removed there, before the operation, with a refusal `except Exception` cannot swallow and a run that fails at session end if one was swallowed anyway. Integration tests are exempt from their setup to their teardown |
| `test_no_human_reached.py` | No unit test can reach a person — a Touch ID prompt or a Gate 2 dialog. From the moment pytest imports `tests/conftest.py`, before any other conftest of the suite, the five doors a gate has to a human are shut: Apple's `LocalAuthentication` framework and `AppKit` are replaced in `sys.modules` by stand-ins that answer a read and refuse a call, `tkinter.Tk` is replaced where tkinter exists, and an audit hook refuses a child process that would run `_order_dialog.py` or `osascript`, or open the Chrome login window (register F44), whichever call asked; the refusal is a `BaseException`, recorded, and the run fails at its end if one was swallowed. Nothing is exempt; a test of a gate places its own double. A person is reached only by a call, and from 9.2.0 pytest's fixture scan reads `_mock_name` off everything it finds in the modules it scans: while the stand-ins refused every read, one found there took that read for a reach and every run ended red. So a read of any name but a dunder is answered, and a call, or a class built on what a read answered, refused; the stand-ins are also held in a dict, not as attributes of the conftest, and no test module may hold one. They are shut that early because a folder named on the command line has its `__init__.py`, its conftest and that conftest's first hooks run before `pytest_configure`, and `tests/scripts/conftest.py` imports the package at its top; what still runs before them, `tests/__init__.py` and the root conftest's statements above the call, has no import statement for a GUI framework or for the package, and a second session in the same process has its `pytest_configure` shut them again. What a read answered refuses a call even when it was made without its `__init__`, as `copy` and `pickle` make objects. Includes the 2026-10-01 incident replayed through the real call chain (Gate 1 skipped, Gate 2 left real → a refusal, nothing sent), and every test is safe on a broken guard |
| `test_gateway_boundary.py` | Constitution (13), register F45: the model layer — `claude_tools.py`, `mcp_server.py` — imports nothing from `ibkr_core_mcp.gateway` (both statement forms, any depth) and names no session write (`logout`, `reauthenticate`, `release_session`, `attempt_soft_recovery`, `GatewaySession`, `SuspendLock`, `GatewayManager`, `get_session`, `read_login_events`, `KeepAwake`, `restart_refusal`), proven on the review's probe M1; the three session endpoints (`ssodh/init`, `/logout`, `reauthenticate`) are *called* only in the owner set — `IBKRClient.logout` / `reauthenticate` until step 2 — by an AST walk that ignores prose; a `GatewayManager` is driven (`start`, `restart`, `stop`, `startup`) and the login page opened only inside the gateway package; and no string literal under `ibkr_core_mcp/gateway/` — docstrings included — names the consumer or one of its commands or documents, so every message the package prints names its own `python -m ibkr_core_mcp.gateway …` and `docs/gateway-auth-reference.md` |
| `test_tls_policy.py` | Every function in the package that disables certificate verification — `verify=False`, `.verify = False`, `check_hostname = False`, `verify_mode = ssl.CERT_NONE` — is one of a declared set, and each calls `config.is_loopback_url` / `require_loopback_url` on a line before its first disabling line; the probe is proven against an unpinned call, a pin placed after the call, each spelling, and verification left on |
| `test_no_desktop_reached.py` | No unit test can start a process that reaches the operator's machine: `docker` (the container holding the live IBKR session), `open` (Docker Desktop) and `caffeinate` are refused by name — each word's last path component — on every process-creation event from `pytest_configure` on, the refusal a `BaseException` recorded for the run's end; integration tests alone are exempt, from setup to teardown, because they read the gateway's own log through `docker exec` by design. Sized to an inventory of every start a full run makes (2026-11-09: 16, all `git`, `python3.11`, `ruff`); every test safe on a broken guard — the `open` and `caffeinate` cases run a decoy linked to `true` |
| `test_run_changing_environment.py` | No test of the suite is collected while the environment would change what the run checks (register F59, 2026-11-18): with `PYTEST_ADDOPTS`, `PYTEST_PLUGINS` or `PYTEST_DISABLE_PLUGIN_AUTOLOAD` set, every import of `tests/__init__.py` is refused, with the conftest switched off, in the prepend and importlib modes, a session that continues after the first error included; a second session in a process that imported the package is refused by `pytest_configure`, a usage error; the pre-push hook refuses each in shell before any gate, a value made only of newlines included, in a scratch repository whose gates are stubs, and runs all four when nothing is set; the message names the variables, never their values, and an empty value is unset, as pytest reads it; pytest's own `resolve_package_path` puts every test module in the `tests` package, and no `test*.txt` doctest file exists. Every test safe on a broken guard: a child that should be refused collects one file that reaches nothing |
| `test_subprocess_boundary.py` | Only `order_confirm`, `gateway/manager` and `backtest` spawn processes; no `shell=True` anywhere |
| `test_documented_controls.py` | The regexes this document presents as the mitigation are character-for-character what `client.py` compiles, in both directions; the documented `order_id` pattern actually rejects Unicode digits; every file running under `-m security` appears in the table above, under both of pytest's file-name patterns, and `-m security` selects every test under `tests/security/`, measured by collecting that folder with and without it; the tool-call limit this document states in bold equals `rate_limiter.TOOL_CALL_LIMIT` (2.2.0) |
| `test_image_scan_accepted_findings.py` | Not an invariant: a CI- and documentation-accuracy check. Every finding the gateway image scan accepts is listed once in `security/trivy-ignores.txt`, under a reason and with no expiry date; the `gateway-image-scan` job reads that list and checks IBKR's zip against `security/gateway-zip.sha256`; its scan step exits 1 on a finding, and neither the job nor a step is `continue-on-error`, so a failed scan fails the run; the gateway's listener is TLS and the gateway is started by IBKR's own script, which eight accepted findings rest on (five in netty's HTTP/2 codec, three in its DNS code). Each rule has a planted case that must be reported (§ Supply Chain — the libraries inside IBKR's zip) |
| `test_path_identifier_validation.py` | Every value interpolated into a URL path in `client.py` is itself passed to a validator, or listed with a reason; the checker fires on an unguarded snippet, ignores prose that merely begins with a path, and holds no exemption for an interpolation that no longer exists |
| `test_published_identifiers.py` | No tracked file in this PUBLIC repository carries the account holder's real account number, and the live-shape fixture carries no owner-scoped value at all — every scalar in it is a placeholder, a flag, or sits under a named structural exemption; the scan is proven non-vacuous against the placeholders it must find, and against the specific values that were once published |
| `test_transport_security.py` | The SSE transport rejects foreign `Host`/`Origin` and accepts loopback, with or without a port; it answers 401 to an absent, wrong, prefix, case-altered or scheme-altered bearer credential on both routes, and lets the real token through |
| `test_tool_input_validation.py` | On the MCP transport an argument set that fails the tool's `inputSchema` never reaches `_dispatch`; a well-formed one does; no call in the package passes `validate_input=False`; every name the dispatcher routes is a listed tool by default (the SDK validates no other; for a `tools=` subset, `test_tool_subset.py`); the probe reaches the handler for all seven sets with validation off. Three of the seven carry an argument the schema does not declare (2026-11-30). Since 2.2.0 the same for `ClaudeToolkit.execute`: the four toolkit sets never reach the handler, are recorded `invalid_input` and are refused in the server's own words; a well-formed set and ClaudIA's own call shapes reach it; every validator is built over its tool's schema with no format checker |
| `test_tool_schema_strictness.py` | Every object in every one of the 46 tool schemas sets `additionalProperties` to false, at any depth; no handler reads an argument its schema does not declare, followed into the helpers it hands its arguments to, and a use the probe cannot follow fails the test rather than passing it; the walk and the read probe are each shown to see what they look for (2026-11-30). Since 2.2.0, every string field carries an `enum`, one kind's anchored `pattern` and `maxLength`, or a `maxLength` alone for free text, each with its reason; every kind refuses a trailing newline and accepts what its handler-side check accepts (generated values, case variants included), the documented values and the live capture's; the narrowings the operator decided stay refused |
| `test_tool_review.py` | Constitution (14), 2.2.0: the 45 tools that skip review are frozen by name, `delete_cache` alone requires it, and a definition without the exact `not_required` value requires it, end to end in `execute()` and in the MCP server's local branch; every answer but `True` (no approver, `False`, `1`, `"yes"`, `None`, a raise) refuses with its decision and runs no handler; `True` runs the handler once with the arguments shown, an approver that changes what it was shown changes nothing, and nothing is stored; a low-risk tool never asks, nor does a call that fails its schema; the actor reaches the approver and the record, and anything but `model` or `host` is refused and recorded `invalid`, never by its value; neither the published schemas nor the MCP list carry `review`; the MCP server refuses `delete_cache` and builds its toolkit with no approver |
| `test_tool_subset.py` | Constitution (15), 2.2.0: `tools=` refuses at construction a name that is not one of the 44 (a case variant and the server's own tools included); `.tools` is exactly the subset, in definition order, computed once, and an empty set offers none; a tool not offered never runs and is recorded `not_offered`, ahead of the schema and the approver, while an unknown name stays `unknown_tool`; the default offers every tool and the server lists all 46; with a subset the server lists it and its two, and a routed name it does not list reaches no handler (invariant 11, restated) |
| `test_tool_call_limit.py` | Constitution (16), 2.2.0: with a fake clock and `time.sleep` patched to fail, 60 calls pass and the 61st is refused at once, its handler never run; a burst of refusals does not push the next admission back; unknown names, schema failures and review refusals use the budget, an invalid actor does not; the server's local tools share the toolkit's budget; each toolkit has its own; a toolkit built as hosts build it has the limit; a refusal is recorded `rate_limited` |
| `test_drive_sign_in.py` | Google's interactive sign-in starts only from the command `python -m ibkr_core_mcp.gdrive_auth`: neither Drive class starts it for a token that is absent or refused on refresh, each raises `DriveSignInRequiredError` instead; a tool call answers with a sentence naming the command, starts no flow and leaves standard output empty; the command writes the token with mode 0600 and never prints it; by reading the source, `run_local_server` is called in one function of the package, that function only by the command, and one module imports the flow; the stand-in flow is shown to print and to be recorded when something does start it (2026-11-30); a token file that cannot be read as a token (not JSON, or an object missing a field) is no usable token in both classes, and the command signs in over one; the command exports nothing of the `.env` it is given but reads its two settings; both messages name `--env-file`, and the library's survives the 300-character cap whole (2026-12-01) |
| `test_protocol_stream.py` | In the stdio transport a stray `print` and a write to file descriptor 1 land on standard error while the transport's stream alone reaches standard output, which is given back when the transport ends, and `_run_stdio` hands the SDK that stream; a warning of the package reaches standard error through the server's handler and not standard output, once however often the handler is asked for, as one scrubbed line with no traceback; informational records stay off; `main` sets this before it reads the configuration; without the handler no other handler writes the same warning, which under pytest is all it shows (2026-11-30; that the package's `NullHandler` silenced it in a real process was measured outside the suite on 2026-12-01); the server's logger is the package's whatever name the module runs under, and the SSE token's line keeps its place and its instruction through the handler (2026-12-01) |

Each structural file also feeds its checker a deliberately-violating snippet, so the guard is
proven able to fire. The properties, as a constitution: **(1)** no order reaches IBKR except
through the seven gated functions — the six public writes plus the private
`_resolve_one_reply` — and the model layer never references them; **(2)** preview is
not execution; **(3)** every tool declares its capabilities and none declares `ORDER_EXECUTION`;
**(4)** strategy code cannot touch the filesystem, processes or network, and its allowlist is
frozen; **(5)** every externally derived URL is checked before the fetch and on every browser
request; **(6)** error text reaching the model or a log passes one redaction function; **(7)**
unit tests cannot open sockets, resolve names, see credentials, reach the operator's data
directory or keychain, or start a desktop command (`docker`, `open`, `caffeinate`), and no test
is collected while the environment would change what the run checks; **(8)** processes are spawned
only from three named modules, never through a shell; **(9)** every value
interpolated into a URL path is validated, or carries a written exemption; **(10)** the HTTP transport validates `Host`
and `Origin` and admits only the holder of this launch's bearer token; **(11)** an argument set
that fails the tool's input schema never reaches a handler, on the MCP transport and, since
2.2.0, through `ClaudeToolkit.execute`;
**(12)** a secret read from `.env` never enters the process environment, and the package
writes none there; **(13)** the model layer imports nothing from the gateway package and names no
session write, the session endpoints are called only in the owner set, and a manager is driven
only inside the gateway package; **(14)** a tool whose definition does not say exactly `not_required` runs
only on the approval of the host's approver, given for that one call, and the approver is shown a copy of
the arguments, never the ones the handler runs with; without an approver it is refused (2.2.0); **(15)** a
tool the toolkit does not offer never runs: `execute()` refuses it before its schema, its review and its
handler, and the MCP server does not list it (2.2.0); **(16)** a toolkit admits at most `TOOL_CALL_LIMIT`
tool calls per `TOOL_CALL_WINDOW_S`, its own tools and the server's local tools together, and refuses
the rest at once, without waiting (2.2.0).

CI adds two gates the four code gates cannot provide: `pip-audit` over a **fresh resolve** of
`.[dev,server,scraper]` (requirements mode — `pip install --dry-run --report` in a throwaway
venv, installing nothing — weekly as well as per push, ignores only from
`security/pip-audit-ignores.txt` with a reason and a re-check date) and `gitleaks` over the
pushed range (`.gitleaks.toml`: default rules plus the Firecrawl and Anthropic key shapes).

Two more since 2026-11-09 (MCP security checklist 1.3 and 2.2, `docs/audits/mcp-security-checklist-2026-11-09.md`):
an **SBOM** of what a user installs — `.[server,scraper]` resolved on the runner — as a CycloneDX
1.6 JSON artifact per push and per week (`sbom` job; the package itself and every dependency,
112 components when generated locally on 2026-11-09), so a vulnerability advisory can be answered
with "do we ship it?" from the artifact; and a **scan of the gateway image** (`gateway-image-scan`
job: the image built from `ibkr_core_mcp/gateway/` exactly as `GatewayManager` builds it, then
`trivy` over its OS packages, Java libraries and Go programs, CRITICAL and HIGH, unfixed findings
ignored).
Its first run found 85 findings, every one in a library jar IBKR ships inside its zip. Since
2026-11-29 each is listed with its reason in `security/trivy-ignores.txt`, and the job is red for
two things only: a finding that is not listed, and a new build of IBKR's zip (§ Supply Chain — the
libraries inside IBKR's zip). Both were seen on 2026-11-29: the scan passed on the list (run
46342096518), and with one id taken off the list on a scratch branch it failed and named that
finding (run 46343105597). In that second run the job failed and the run still concluded
"success": the job was informational (`continue-on-error`) until both had been seen. Since
2026-11-29 it is **blocking**: the setting is gone, and a failed scan or a failed check of IBKR's
zip fails the run. The released artifacts carry PEP 740
provenance attestations from Trusted Publishing (checklist 1.2): `pypi-attestations verify pypi
--repository https://github.com/stephus182/ibkr_core_mcp pypi:ibkr_core_mcp-2.1.0-py3-none-any.whl`
answered `OK` for the wheel and the sdist on 2026-11-09; a consumer verifies its pinned release
that way (`docs/consumers.md`). Dependencies stay version floors, not hashes — a hash-pinned lock
would be the churn the 2026-09-13 decision declined, and PyPI artifacts are immutable, so the
integrity gap it would close is the index serving a different file for the same version, which
the attestation already covers.

Publishing (2.0.1): releases upload through PyPI Trusted Publishing from `.github/workflows/publish.yml`,
behind a reviewed GitHub environment (`pypi`, tag rule `v*`); no PyPI token exists anywhere, and
`id-token: write` is granted only to the two publish jobs (`docs/security-architecture.md` § 7).

The distinction matters and has already cost time: auditing the *installed* tree reports
what this machine happens to have, which is not what CI checks. During this audit a local
installed-tree run showed 50 vulnerabilities and a fix version that does not exist under
OSV, none of which CI sees (2026-09-16 near-miss).

## Session Security

### Gateway Session

The IBKR Client Portal Gateway is bound to `localhost` by design — no cloud deployment is supported. This limits the session hijacking surface: an attacker must have local machine access. That includes code running in a container on the machine, if the container has a network (measured 2026-11-29: § Residual risk — Docker bridge-network sibling containers).

The MCP page's hijacking section (now *State Handle Hijacking*, about server-minted handles presented as tool arguments) does not apply: this server mints no handles and serves one principal. The session that matters locally is IBKR's:

- `BrowserCookieAuth` reads the `localhost` cookies of the configured browser (`IBKR_AUTH_BROWSER`, Chrome by default) when it can, each time the package builds one of its three sessions to the gateway (`IBKRClient`, unless another auth is given; the MCP server's stream; the toolkit's P&L stream), and sends them to the gateway. The session does not rest on them: the gateway serves a request that carries no cookie at all on its authenticated session (measured: "What the cookies are worth" below, and § Residual risk — Docker bridge-network sibling containers).
- `TokenAuth` (headless mode) holds the cookie as a Python `str` in process memory. It is not written to disk.
- The cookie is not logged or included in any `repr()` output, and it is only ever sent to a loopback host: `IBKRClient.__init__` and `IBKRWebSocket.connect` both refuse a non-loopback gateway URL before attaching it.
- A 401 is the gateway answering that it holds no session (`docs/gateway-auth-reference.md`, "HTTP 401 is not a failure"). It is surfaced as `IBKRAuthError` immediately (see rate limiter below — 401 is **never** retried). What a stale or invalid cookie does is not measured.

### The gateway session's owner (register F45, step 2, 2026-11-09)

`ibkr_core_mcp.gateway.session` is the one place in the package that opens a login, posts to a
session endpoint or restarts a container holding a session (`test_gateway_boundary.py`). What it
holds, each by a test a mutation turns red:

- **The suspend lock** (`SuspendLock`, condition E) is written 0600 in a directory created 0700,
  beside the trade store; a lock naming a dead process, a malformed one, or one with a pid below
  1 is ignored — `os.kill(0, 0)` and `os.kill(-1, 0)` succeed, so a lock saying `pid: 0` would
  have suspended every keepalive forever. The liveness check is platform-bound: `os.kill(pid, 0)`
  on POSIX, `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` on Windows, where `os.kill` with any
  signal but the two console events terminates the process (the `os` documentation). Fail-open.
- **`compete` is `COMPETE: Final = False`** (condition F), spelled once: the soft recovery's
  `ssodh/init` never evicts an IBKR Mobile or TWS session, and the constant is held in source and
  on the wire.
- **A restart is guarded inside `GatewayManager.start()`** (condition F): a LIVE, REFUSED or
  VALIDATING session raises `RestartRefusedError` before any Docker command — the consumer's reset
  rule as `manager.restart_refusal`, so no route to a restart can skip it but `force=True`.
- **The two writes pin their URL and redact every exception** (conditions C and G):
  `release_session` and `attempt_soft_recovery` call `require_loopback_url` before sending
  (`test_tls_policy.py`), and every exception rendered in the module — the writes, the poll loop,
  the lock's release warning — passes `redact_error` (`test_error_redaction.py`).
- **Every session write leaves a `session_write` audit record** (§ Audit Record): the logout, the
  soft recovery, the restart or its refusal — the decision and, for a failure, the exception's
  type, never its text.
- **The keepalive honours the lock** (`keepalive_loop`, `python -m ibkr_core_mcp.gateway
  keepalive`): an active lock means `SUSPENDED` and no request; `caffeinate -i` (`KeepAwake`) is
  held only while the gateway answers, with `PATH` alone in its environment.
- **`IBKRClient.logout()` / `reauthenticate()` are deprecated** and removed in 3.0; until then they
  stay in the owner set.

### Browser Allowlist

`BrowserCookieAuth` validates the browser name against an explicit allowlist before `getattr` access on the `browser_cookie3` module:

```python
_ALLOWED_BROWSERS = frozenset({"chrome", "chromium", "firefox", "safari", "edge"})
```

This prevents traversal attacks via arbitrary attribute names on the module.

### Session Extraction Failure Handling

Import and extraction failures are handled distinctly:

- `ImportError` on `browser_cookie3` → silent (expected in CI/headless environments where no browser is present)
- Any other exception → `warnings.warn` with the exception's type (signals a broken Chrome profile or extraction failure to the operator)

The warning's text ends "Session will be unauthenticated". That overstates it: a client that sends no cookie is still served on the gateway's live session (register F46, measured 2026-10-13: "What the cookies are worth", below). The warning's text itself is not changed here.

### The login window's profile — what it keeps at rest, and what its Chrome sends (2026-11-11)

`GatewayManager.open_login_page()` opens the gateway login in a Chrome of its own, on the profile `~/.ibkr_core/login-chrome` (register F44, 2026-10-13). That profile is a store at rest this document did not list until 2026-11-11. Measured that day on the operator's Mac, read-only, after the day's one login (Chrome 157; counts, names and modes only — no cookie value, password or URL parameter value was read):

| What | Measured | Note |
|---|---|---|
| Access | `~/.ibkr_core`, the profile and its `Default/` are `0700`; the cookie, history and login stores are `0600` | **Nothing in this package sets or repairs these modes.** The package never creates the profile directory — Chrome does; the parent is the directory `SQLiteStore`, the audit record and the suspend lock create `0700` |
| Saved passwords, autofill entries, cards | 0, 0, 0 | Chrome's password manager is not configured in this profile, so its default applies; nothing had been saved |
| Cookies | 7 for `localhost`, set by the gateway's login pages — `JSESSIONID`, `x-sess-uuid`, `XYZAB`, `XYZAB_AM.LOGIN` (session cookies), `SBID` (400 days), `device.info` (394 days), `TABID` (1 day) — and 1 for `.google.com`, `NID` (183 days) | Values encrypted by Chrome: the plaintext column is empty in every row. The four session cookies were still on disk after the window had been closed |
| History | 3 URLs, all `https://localhost:5055/…`; one carries three query parameters (`forwardTo`, `RL`, `ip2loc`) | |
| Google account, privacy settings | no account signed in; none of the settings read is set in the profile, so Chrome's defaults apply | |
| Chrome's own lock | `SingletonLock` → `<host>-<pid>`, `SingletonCookie`, and `SingletonSocket` → a socket in the user's private temp directory (`0700`): all three still present after the owner had closed the window — the pid gone, nothing listening | below |

**What the cookies are worth.** The gateway serves data reads on its authenticated session to a client that sends no cookie at all (register F46, measured 2026-10-13), so while the session lives these cookies add nothing to what loopback access already gives, and after it they are stale. What `SBID` and `device.info` mean to IBKR is not known here. Anything running as the operator can read the profile — the same boundary as the `.env`, the SSE token and the browser's own cookie store (`docs/security-architecture.md` § 9).

**The lock that stays — not a vulnerability, and not cleaned up (decision, 2026-11-11).** `LoginWindow.close()` ends its Chrome with `terminate()`, and Chrome's three singleton links stay behind. They disclose a host name, a dead pid, a temp path and a random number — no credential — inside directories only the operator can enter; taking over the socket to intercept the next launch needs write access to those directories, which is already the operator's account. Chromium treats a lock whose pid is not a running Chrome as orphaned and removes it at the next launch (`chrome/browser/process_singleton_posix.cc`: "Orphaned lockfile (no process with pid, or non-chrome process.)"). One edge, read in that source and not measured: had the dead pid been reused by another Chrome *browser* process, the next launch would, after its retries, either refuse the profile as in use or kill that process ("Retries failed. Kill the unresponsive chrome process and continue."). Removing the three links once the owner has reaped its own Chrome would close that edge in about six lines; the operator judged it overkill and it is not built. On Windows the mark is a `lockfile` opened delete-on-close (`process_singleton_win.cc`), so nothing would stay; neither Windows nor Linux was measured.

**What the window's Chrome sends to Google (researched 2026-11-11).** The `NID` cookie was created in the second the window was launched, one second before the gateway's first cookie: Chrome's own contact, not the login page's. The profile directory also holds components Chrome fetched by itself (`Safe Browsing`, `Variations`, `CertificateRevocation`, `OptimizationHints`, `component_crx_cache`, and more). Google's own account of each, retrieved that day:

- **`NID`** is a preferences cookie — "used to remember your preferences and other information, such as your preferred language" — which "expires 6 months from a user’s last use" and "can be used to show ads in Google services for signed-out users" (https://policies.google.com/technologies/cookies). It is not a credential; it lets Google recognise this Chrome profile for six months.
- **The request that set it was not determined.** "To provide suggestions and search results more quickly, Chrome may preconnect to your default search engine in the background" (https://support.google.com/chrome/answer/13730681) is the likeliest origin of a `google.com` request at launch; saying which takes a network capture of a login, and none was made.
- **Safe Browsing**, at the level Chrome applies by default: a visited URL is first checked against lists stored on the device; when it is not on the safe list "Chrome sends an obfuscated portion of the URL to Google through a privacy server that hides your IP address", and "If suspicious behavior is detected, Chrome sends obfuscated or full URLs and bits of page content directly to Google Safe Browsing" (https://support.google.com/chrome/answer/13844634). Whether a `localhost` URL is checked at all is not stated there and was not verified.
- **Updates:** the updater sends the release channel, basic hardware information, the Chrome version and how long it has been installed, and whether Chrome was recently used (https://support.google.com/chrome/answer/14697318).
- **Usage statistics and crash reports:** "Chrome sends usage statistics and crash reports by default", and crash reports "may include site URLs, your activity before the crash, and the contents of the memory at the time of the crash" (https://support.google.com/chrome/answer/14746339). **The profile holds no value for that setting, and which default applies to a profile started with `--user-data-dir` and `--no-first-run` was not determined.** It is the one item here with a real stake: a crash during a login is the only documented path by which page memory could leave the machine.

Chrome has switches for this traffic — `--disable-background-networking` ("Disable various background network services, including extension updating,safe browsing service, upgrade detector, translate, UMA"), `--disable-component-update`, `--disable-breakpad` (crash-dump collection), `--metrics-recording-only` — listed in the Chrome team's own reference (https://github.com/GoogleChrome/chrome-launcher/blob/main/docs/chrome-flags-for-tools.md). **None is passed, by decision (2026-11-11):** the first also turns off the Safe Browsing service on the one window where the credentials are typed, and no switch is added to that window without a login seen through it. If the crash-report question is to be closed, `--disable-breakpad` is the candidate, after a network capture says what the window sends today.

Every retrieval, with its time, method, byte count and SHA-256: `docs/audits/audit-evidence/scrapes/manifest.json`. The pages are not committed; the sentences relied on are quoted above.

---

## Docker Gateway Isolation — GatewayManager

`GatewayManager` (`ibkr_core_mcp/gateway/`) manages the Docker container that runs the IBKR Client Portal Gateway Java process. The following properties are verified:

### Container Isolation Model

The gateway container is started with `-p 127.0.0.1:5055:5055` (fixed 2026-07-11 — the prior `-p 5055:5055` form, with no host-IP prefix, published the container on all host interfaces by Docker's default behavior, not loopback only; see `docs/audits/security-audit-2026-07-11.md` H-3). No host networking (`--network host`) is used, no host volumes are mounted, and no `--privileged` flag is passed. The gateway is unreachable over the network from outside the machine.

**No new privileges (2026-12-12).** The container is also started with `--security-opt
no-new-privileges` (OWASP Docker Security Cheat Sheet, Rule #4: "Always run your docker images
with `--security-opt=no-new-privileges` … This will prevent the container from gaining new
privileges via `setuid` or `setgid` binaries"; Docker: "commands that raise privileges such as
`su` or `sudo` no longer work",
https://docs.docker.com/reference/cli/docker/container/run/#security-opt). The image's Ubuntu
layers hold seven setuid-root programs (`chfn`, `chsh`, `gpasswd`, `mount`, `passwd`, `su`,
`umount`, read from the layers on 2026-12-12), and CVE-2026-136270 (glibc) escalated through such
programs. What it gives, exactly: the option closes the setuid and setgid route for a process
that is not root, which every process of an image built from today's `Dockerfile` is (the next
paragraph). In an image built before that, every process runs as root, and a root process keeps
root's power. It is one of `start()`'s run options, recorded in the label
`ibkr-core-mcp.run-options` (§ Shell Scripts), so a container made without it is recreated at its
next start.

**The gateway's own user (2026-12-12).** The image runs the gateway as `ibkrgw`, uid and gid
10001, set by `USER` in the `Dockerfile` before its `ENTRYPOINT` (OWASP Docker Security Cheat
Sheet, Rule #2: "Configuring the container to use an unprivileged user is the best way to prevent
privilege escalation attacks"; Docker's building best practices: "If a service can run without
privileges, use `USER` to change to a non-root user", and "Consider an explicit UID/GID",
https://docs.docker.com/build/building/best-practices/). The id is explicit, is used by no account
or group of the base image, and is not 1000, which is the base image's `ubuntu` (both read from
the image's layers on 2026-12-12). The account owns two folders and nothing else: `logs/` and
`.vertx/` under `/app/api_gateway`, which are what the running gateway was seen writing there
(`docker diff` of a container running since 2026-11-29: IBKR's log files, and Vert.x's file cache
of the gateway's keystore). The JVM's own files go to `/tmp`, which the base image has at mode
1777. Every other file stays root's; every file of IBKR's zip carries mode 644 or 755 in the
zip, readable by any account. The user belongs to the image and is not a run option:
`docker run -u` would also reach an image built before it, where the two folders do not exist and
the working directory is root's. So an image built before 2026-12-12 runs the gateway as root
until it is rebuilt (`docs/gateway-auth-reference.md` § What a rebuild does), and a rebuild
recreates the container because its image changes. **What it does not do:** a non-root user does
not protect the session, because a foothold in the gateway is inside the process that holds it.
It limits what a foothold can change in the container, and its reach toward the Docker VM. With
`no-new-privileges` (above), the image's setuid programs cannot raise it back to root. Held by
`tests/test_gateway.py::TestTheImageUser`, which reads the `Dockerfile`: the last `USER` is not
root and comes before `ENTRYPOINT`, the account is made there with explicit ids that are neither 0
nor 1000, and it owns exactly the two folders: no other `chown`, `chgrp`, `chmod` or `setfacl` in a
`RUN` line, no `install` or `mkdir` given a mode, and no `--chown` or `--chmod` on `COPY` or `ADD`
(since 2026-12-14; until then a `COPY --chown` passed it). A script the image runs is not read.

### Residual risk — Docker bridge-network sibling containers

The host-loopback binding above closes external/LAN reachability, but does not fully isolate the gateway from *other containers on the same Docker host*. `GatewayManager` attaches the gateway to Docker's implicit default bridge network (no `--network` flag is passed). Verified empirically (2026-07-11): a host process connecting via `127.0.0.1` is NAT'd through the bridge and arrives at the container with a *bridge gateway* source IP (e.g. `172.17.0.1`), not `127.0.0.1` — this is why `conf.yaml`'s `ips.allow` legitimately needs the `172.16.*`–`172.31.*` range (see M-1's fix) for the host's own forwarded traffic to pass at all. That same requirement means a second, completely unrelated container on the same default bridge — launched with no `-p` flag, no special privileges — can reach the gateway directly on its internal bridge IP, bypassing the host-only publish entirely; its connection arrives from an IP the allowlist cannot distinguish from the host's own forwarded traffic (confirmed live: a throwaway sibling container reached the gateway's port and was logged as a plain `172.17.0.x` peer).

**Not closed, and measured (2026-11-29).** This section accepted the risk from 2026-07-12 because
"the practical precondition is steep: exploiting this still requires a valid IBKR session cookie
to do anything against the gateway's API". That was wrong, and feedback from the ClaudIA side said
so: no cookie is needed. The gateway serves a request that carries no cookie at all on its
authenticated session (measured 2026-10-13 and 2026-11-09: "What the cookies are worth" above, and
the row on cross-origin requests in § Security Architecture — Defense in Depth). And on 2026-11-12
IBKR accepted two order modifications and two cancellations from clients that had been given no
cookie from the browser: `BrowserCookieAuth` had warned "Session will be unauthenticated" (the
saved record says so in its header and leaves the warning lines out), and after that warning it
sets no `Cookie` header. Whether those requests then carried a cookie the gateway itself had set
earlier in the same run was not recorded. They were sent from the operator's Terminal. Before
2026-11-29 a container had been seen to reach the port (the look of July 2026 above); what the
gateway answers one while it holds a session had not been measured.

On 2026-11-29 that was done, on the operator's Mac (Docker Desktop, engine 29.9.3) while the
gateway held a session. One request, the package's own reachability probe (`GET /tickle`, with no
cookie), sent once from the host and seven times from throwaway containers made from the gateway's
own image. Only the HTTP status was read. By this package's own notes the probe may renew the
session's keepalive, as it would when the package sends it; nothing else is known of it.

| From | To | Answer |
|---|---|---|
| The host | `localhost:5055` | 200: the reference |
| A container on the default bridge | the gateway container's address, port 5055 | 200 |
| A container on the default bridge | `host.docker.internal:5055` | 200 |
| A container on the default bridge | the gateway container's address, port 5056 | none: the control, nothing listens there |
| A container on a Docker network of its own | the gateway container's address, port 5055 | 200 |
| A container on a Docker network of its own | `host.docker.internal:5055` | 200 |
| A container with no network (`--network none`) | either | none |

What was measured, while the gateway held a session:

- **A container that has a network is answered as the host is,** from the default bridge and from
  a Docker network of its own, the two that were tried. Two addresses answered it. One is the
  gateway container's own. The other is `host.docker.internal:5055`, the name Docker Desktop gives
  a container that has a network for the host ("To connect to services running on your host, use
  the special DNS name": https://docs.docker.com/desktop/features/networking/networking-how-tos/).
- **Putting the other container on a Docker network of its own kept nothing out.** That is not
  what Docker's documentation leads one to expect. Its port-publishing page says of a port
  published with the localhost address, as this one is, "only the Docker host can access the
  published container port", and of containers in other bridge networks that they "can only access
  published ports via the host addresses they are published to. Direct routing from other
  networks is not allowed" (https://docs.docker.com/engine/network/port-publishing/). The second
  sentence did not hold here, and the first did not keep a container out. Why is not established.
- **A container with no network was kept out.**

What follows from it, by reading and not by the measurement:

- **Such a container can use the gateway's API.** Only the probe was sent from a container. The
  gateway answered it as it answers the host's, and it serves the host's requests on its other
  endpoints without a cookie (above). No order write was sent from a container, and none should
  be.
- **Such a request passes neither of this package's two gates.** The gates are in `IBKRClient`:
  they bind a caller that goes through this library, and the gateway cannot tell whether a gate
  ran.
- **Moving the gateway to a network of its own would not close the second address.** A request to
  `host.docker.internal` goes out to the host, by Docker Desktop's pages, so it would come back in
  by the port published there and not by the gateway's network; and the port has to be published,
  for the login page and for every client. The arrangement was not measured. The isolated network
  this section once called cheap is not built.

The second reason given, "It also only matters if the host is *also* running unrelated Docker
workloads", is a condition and not a control: nothing in this package looks for another container.
The condition was not met on the development machine between 2026-11-12 and 2026-11-19, when
containers were run on the default bridge that installed packages from Debian, PyPI and npm.
Whether the gateway held a session at those times was not established. What still holds of that
sentence: `GatewayManager` itself never creates a second container.

**What the guidance asks, and where this stands.** This package's baseline, the OWASP MCP guide,
and its supporting reference, the MCP security best practices, are written for an MCP server. The
gateway is not one, but it is the local HTTP service that holds the session, and they are read
here as applying to it. The OWASP MCP guide, of a local server: "If you must use
local HTTP, bind only to 127.0.0.1, still utilize explicit authorization/authentication, and
validate the Origin header"
(https://genai.owasp.org/resource/a-practical-guide-for-secure-mcp-server-development/). The MCP
security best practices: a local server "may be accessible to other processes running on the
user's machine", and should "prevent unauthorized usage from malicious processes", by the stdio
transport or by restricting access over HTTP, "such as" to "Require an authorization token" or to
use "unix domain sockets or other Interprocess Communication (IPC) mechanisms with restricted
access" (https://modelcontextprotocol.io/docs/tutorials/security/security_best_practices). This
package's own server does what those two sentences ask: stdio by default, and over SSE a loopback
bind, `Host` and `Origin` validated, and this launch's bearer token on every request (invariant
10). **The gateway asks a caller for no credential, and this package cannot change that in the
gateway itself.** It is IBKR's program. The two checks known here are of where a request comes
from: it refuses a foreign `Origin` (403, measured 2026-11-09), and by its settings an address
outside its allowlist. The settings IBKR ships name nothing that identifies a caller. The loopback
publish is of the same kind. The allowlist admits the Docker ranges because the
host's own requests arrive from one of them (above); the separate network of the measurement was
given 172.18.0.0/16, which is inside those ranges. The address the gateway saw each request arrive
from was not read.

**What holds meanwhile is a rule, not a control (the operator, 2026-11-29).** A container that
needs no network runs with `--network none`. A container that needs the network, to install
packages for instance, runs only while the gateway holds no session. Nothing in this package
enforces either, or looks for another container. The case that matters is a container that
installs third-party packages while a session lives. Two other sources bear on it. OWASP's MCP
Top 10, a beta list on 2026-11-29, gives "Dependencies are fetched automatically during runtime or
build" and "No sandboxing isolates third-party components" among the conditions under which an
environment "may be vulnerable" to a supply-chain attack, and, under "Sandbox Third-Party
Plugins", the remedy "Restrict filesystem + network access" (MCP04:2025,
https://owasp.org/www-project-mcp-top-10/): the rule's first half applies that remedy to a helper
container, which is not a plugin. Its item on
authentication names the gateway's condition, "Missing or optional API key or token validation"
(MCP07:2025). NIST SP 800-190 § 4.3.4 asks for more than the rule gives: "a given host kernel
only runs containers of a single sensitivity level"
(https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-190.pdf). The rule keeps the
two apart in time when the other container has a network, and not at all when it has none: that
container still shares the machine.

**Not built:** a way for the gateway to tell its callers apart. The MCP page's first example for
local HTTP is an authorization token; here it would have to stand in front of IBKR's gateway, and
nothing of the kind is designed. **Not measured:** any endpoint other than the probe from a
container, an order write among them; the gateway on another Docker network; a network whose
addresses are outside the gateway's allowlist, or one made with `--internal`; the address the
gateway saw each request arrive from; Docker Engine on Linux or on Windows; and a process of
another account on the same machine, which, by reading, a loopback address does not keep out.

**Read again on 2026-11-30: wider than a container, and more than a matter of networks.** The operator
asked for the issue to be read once more against OWASP and the MCP guidance before anything is
built. The read is `docs/audits/gateway-caller-exposure-2026-11-30.md`. Nothing was run against a
gateway for it. What it adds to this section:

- **By reading, a program on the machine itself is answered too.** The first row of the table
  above is the host, with no cookie: 200. That was one request, typed by the operator. A
  dependency inside any project's environment, an install script, or another MCP server started
  by an MCP client each runs as the operator and has the network, and none needs a container;
  that each would be answered the same way was not tried. The rule above speaks of containers
  only.
- **This package does not see such a caller.** `GatewayManager` lists no other container. It reads
  the gateway's own log for the six phrases of a login, two of which are the lines of two login
  requests, and for nothing else (§ The gateway's own log, read in-container). The audit record
  holds the tool calls this package served and the order and session writes it made, not every
  request it sends (§ Audit Record). What the gateway itself writes is less established than this
  file's notes suggest: that every request it serves is in its log is asserted in the package's
  code and was not verified, IBKR's logging settings define two files of which the package reads
  one, and the first paragraph of this section says a container was "logged as a plain
  `172.17.0.x` peer" in July 2026 without saying in which. Not known: whether every request
  leaves a line, where, and whether it names the caller's address.
- **What kind of weakness it is.** The gates are enforced in `IBKRClient` and the gateway repeats
  neither: CWE-306's mitigation, "For any security checks that are performed on the client side,
  ensure that these checks are duplicated on the server side, in order to avoid CWE-602"
  (https://cwe.mitre.org/data/definitions/306.html), and OWASP ASVS 5.0, 8.3.1, authorization
  enforced "at a trusted service layer". And an address is not, by itself, a credential: "Network
  location alone does not imply trust" (NIST SP 800-207, tenet 2, written for an enterprise's
  network and read here by analogy); the gateway's allowlist is CWE-291, "The product uses an IP
  address for authentication", whose mitigation says such a check "can be a useful part of an
  authentication scheme, but it should not be the single factor". By that read, another Docker
  network or a shorter address list would not close the finding alone. They are not without
  use: the one thing measured to keep a container out, `--network none`, is such a measure. None
  of this is adopted.
- **Who could be shut out, and who could not: all by reading, since nothing is built.** A caller
  without the operator's identity (a container; another account, which was not measured) could be
  shut out by a credential it cannot obtain, provided the gateway's own listener can be confined
  to its container's loopback. That is not known: on 2026-11-29 a container was answered at the
  gateway container's own address. A program running as the operator that merely finds the port
  could be held to what the SSE server above already asks of it: a secret to find and read. A
  program running as the operator and aimed at this setup could not be shut out by this package
  on one account: it can read what the client reads, it can act inside the client's process
  (§ Threat Model), and it can drive Docker, as the look of 2026-11-29 and `GatewayManager` both
  do. From inside the container it would, by reading, be answered on loopback (the allowlist
  admits `127.*`; not measured with a session held). No source read asks for a separate machine
  against that caller; the nearest speak of separated execution environments inside one device
  and of containers of one sensitivity level per host, and the audit document says how far each
  goes.
- **Of the Web API's three authentication methods, IBKR's pages list the gateway alone for an
  individual account.** "Individual Accounts" appear under the gateway and under neither OAuth
  form, and "OAuth 2.0 is not available to Individual account structures"; of the gateway, "All
  API Endpoint calls must be made on the same machine where the Client Portal Gateway was
  authenticated" (https://www.interactivebrokers.com/docs/web-api/authentication/introduction and
  the pages beside it; IBKR's other APIs were not read). The same pages describe a restriction,
  set at IBKR, that can "Block a user from placing trades entirely". Whether an individual
  account has it is not settled there, and whether it blocks modifying and cancelling is not
  stated.
- **An idle gateway is not one without a session, by reading.** By IBKR's FAQ a session "can
  remain authenticated for up to 24 hours", a brokerage session times out "after approximately 6
  minutes" without requests, and one that has timed out while "still connected to the IBKR
  backend" is started again by a call to `/iserver/auth/ssodh/init`. The FAQ does not say who may
  make that call; that a caller the gateway answers could make it is by reading, not measured. And
  logging out is not shown to be enough: on 2026-08-05 `POST /logout` could not clear a session
  that was being kept alive, and a restart could (§ Shell Scripts). For the rule above, "holds no
  session" is a gateway whose probe answers 401, or a container that is stopped.
- **A second local listener of the same kind, by reading.** The reader who reviewed this text
  found it: for a site with a saved login profile, the scraper starts its browser through
  Crawl4AI's managed mode, and Crawl4AI 0.9.2, read in an installed copy, launches that browser
  with a remote-debugging port (9222 unless set otherwise). A program that connects to such a
  port can drive the browser, which here carries the saved login of a subscription site while the
  scrape runs. Nothing was run to confirm it; which address it listens on, whether a container
  reaches it, and which versions of Crawl4AI do this are not known. It does not touch the
  brokerage session. Nothing is changed for it
  (`docs/audits/gateway-caller-exposure-2026-11-30.md` § 9).

**Not built, as of 2026-11-30, and not designed:** a front door for the gateway that asks every
request for a secret; the two gates enforced at that front door for order writes; everyday
sessions under an IBKR user that cannot place orders; a comparison of the gateway's log with this
package's audit record, which could show a foreign order or session write and not a foreign read;
a way of deploying that gives the session a machine or an account of its own. That document
judges each against eight requirements it proposes. The operator has adopted none of it, and
decided on 2026-11-30 that no fix is built before the guidelines a fix is held to are settled.
**Also not measured:** what a container is answered when the gateway holds no session; whether
the gateway's log holds every request and names a caller's address; whether a program running as
the operator can answer Gate 2's dialog; and anything about the scraper's debugging port.

**How this text was checked.** An independent reader was given the change and the saved sources
and asked to find what does not hold. It reported thirty points; all are applied above and in the
audit document, and the corrections were not read a second time.

**Still stale elsewhere in this file.** § Gateway Session and the row "Unauthenticated session on
cookie failure" in § Security Architecture — Defense in Depth describe the session as resting on
the cookie; so does the sentence of § Security Scope and Deployment Model that says the session
"is read from that user's browser cookie store" (added to this list 2026-11-30). The measurements
above say otherwise, and those sentences are not yet corrected.

**Corrected 2026-12-08: what those sentences said, and why each was wrong.** The list above is left
as written. One belief was behind all of them: that the IBKR session travels in the browser's
cookie, so that reading the cookie is what authenticates a client. The measurements above say
otherwise: the gateway process holds the session, and serves a caller that sends no cookie.
Feedback from the ClaudIA side asked for the correction on 2026-11-25. The table also carries two
sentences the feedback named that the list above did not (`docs/security-architecture.md` § 1,
and the opening of § Session Extraction Failure Handling), and one error of fact beside them that
is not this belief (the exception's type).

| Where | It said | Why that was wrong | Now |
|---|---|---|---|
| § Security Scope and Deployment Model, first point | The server runs as the operator because of its "two strongest controls", and then three things were named, the third being that "the IBKR session is read from that user's browser cookie store" | The session is not read from the cookie store: the gateway answered 12 reads over two sessions with no cookie at all (2026-10-13, `docs/gateway-auth-reference.md`). Nor is the session a control of this package | The two gates, and a dated pointer to this note |
| `docs/security-architecture.md` § 1, "The deployment this is drawn for" | The same, with the session called "a third" control | The same | The same |
| § Gateway Session, first point | "`BrowserCookieAuth` re-reads the session cookie from Chrome's store on each client instantiation — there is no persistent server-side session store that can be enumerated or guessed" | It presented the cookie as what carries the session. The browser is the one `IBKR_AUTH_BROWSER` names, Chrome by default. And its last clause claimed a protection that is not there: nothing has to be enumerated or guessed when the gateway asks a caller for nothing, and the login window's profile is a store at rest (§ The login window's profile) | What the reader does, and that the session does not rest on it |
| § Gateway Session, fourth point | "The gateway validates the session server-side on every request; a stale or invalid cookie returns HTTP 401" | What a stale or invalid cookie does was never measured. What was seen is the other way round, twice: a caller with no cookie served while the gateway held a session (2026-10-13), and Chrome's own request, with its cookie, answered 401 after a login that IBKR's side had refused (2026-10-07/08, `docs/gateway-auth-reference.md`) | What a 401 is, by that reference, and what is not measured |
| § Session Extraction Failure Handling, its opening | Failures are handled distinctly "to prevent silent unauthenticated sessions" | A failed cookie read does not leave the session unauthenticated, and the first case listed under it is silent by design | No purpose clause; one sentence on the warning's own text |
| The same section, second point | The warning carries "the exception text" | The code gives the exception's type name only (`type(exc).__name__`, `auth.py`) | "the exception's type" |
| § Security Architecture — Defense in Depth, the row "Unauthenticated session on cookie failure" | Primary control: "`warnings.warn` on extraction error (not silent)". Secondary control: "`browser_cookie3` access restricted to allowlisted browser names" | The threat it names does not arise: that client is still served. The warning tells the operator that the read failed; it is not a control on the session. The allowlist guards something else, a `getattr` on the module (§ Browser Allowlist) | The row is removed |

Not changed: the text of the warning in `auth.py`, which still ends "Session will be
unauthenticated" (parked with register F46); and the audit of 2026-05-25, whose finding H-2 the
removed row answered, which is left as written.

### Subprocess Injection Analysis

All `docker` CLI calls in `manager.py` use list form (`subprocess.run(["docker", ...], ...)`), never `shell=True`. The seven values that appear in their arguments are:

| Value | Type | Source | Injection risk |
|---|---|---|---|
| `self._port` | `int` | Constructor parameter | None — integers cannot carry shell metacharacters |
| `self.IMAGE_NAME` | class constant `"ibkr-core-gateway"` | Hardcoded | None |
| `self.CONTAINER_NAME` | class constant `"ibkr_core_gateway"` | Hardcoded | None |
| `_RUN_OPTIONS_LABEL` | module constant `"ibkr-core-mcp.run-options"` | Hardcoded; the label's value is the run options, built from `self._port` and constants (register F43) | None |
| `_DOCKER_DIR` | `Path` | `Path(__file__).resolve().parent` — the package's own `gateway/` directory, `docker build`'s context | None — one list element, never parsed by a shell |
| `GATEWAY_LOG_DIR` | module constant `"/app/api_gateway/logs"` | Hardcoded — the gateway's own log directory inside the container, `read_login_events`' last argument (register F45, 2026-11-09) | None |
| `LOGIN_PHRASES` | six module constants (`preflight.py`) | Hardcoded; each is its own `-e` argument to `grep -F`, which reads them literally | None — fixed strings, list form |

No user-supplied string reaches any subprocess argument. `read_login_events(timeout=15.0)` has
**no container parameter** — the consumer's version took one — so nothing a caller passes can
reach `docker exec`, where a value beginning with `-` is read as an option (OWASP OS Command
Injection: every command injection is also an argument injection).

### The gateway's own log, read in-container (register F45, 2026-11-09)

The one place a login IBKR refused shows is the gateway's internal log, inside the container
(`/app/api_gateway/logs/gw.<UTC date>.log`); `docker logs` carries none of it. `read_login_events`
reads it with one command and no shell anywhere: `docker exec ibkr_core_gateway grep -rHF
--include=gw.[0-9]*.log -e <phrase>… /app/api_gateway/logs`, the six phrases
`preflight.LOGIN_PHRASES` verbatim, with `env={PATH, HOME, DOCKER_*}` and nothing else of the
host's environment (measured 2026-10-12: `PATH` alone runs `docker exec`; `HOME` holds the
CLI's configuration, `DOCKER_*` select a daemon), and a 15 s timeout as a backstop — the
command ends on its own over finite files. The log carries the username, a numeric user id,
session cookies, a MAC address and device identifiers, verbatim; **only the time, the event
and its code leave the reader** (`preflight.login_events` cuts each matching line to those
three before anything can log, print or store it — OWASP Logging Cheat Sheet, "Data to
exclude"), a phrase line without a leading time is refused rather than guessed, and a partial
read (exit 2) is never parsed. The exit rule is measured: 0 → parse; 1 with empty stderr → no
login recorded; anything else → unreadable, the first line of stderr (≤ 200 chars) the
reason; an `OSError` passes `redact_error`. A unit test that would run it is refused by name
(`tests/conftest.py` door 6).

### The restart guard and the sleep assertion (register F45, step 2, 2026-11-09)

`start()` and `restart()` read the session before any Docker command (`restart_refusal`: two
GETs, and the gateway's log after a FREE reading) and refuse to end a LIVE, REFUSED or VALIDATING
one — `RestartRefusedError` with the verdict's code and reason, nothing run, `ensure_docker_running`
not even called; `force=True` overrides. `KeepAwake` is the manager's second `Popen`:
`caffeinate -i`, resolved with `shutil.which`, `PATH` alone in its environment, all three fds on
`DEVNULL`, one child at a time, terminated and waited for on release. Both are spawn sites in the
one allowed module (`test_subprocess_boundary.py`), and door 6 refuses `docker` and `caffeinate`
in every unit test, so every test of them patches `subprocess.run` / `Popen` by name.

### Shell Scripts (healthcheck.sh, run_gateway.sh)

The two bundled shell scripts receive all configuration via Docker environment variables set by `manager.py`:

| Variable | Set to | How |
|---|---|---|
| `GATEWAY_PORT` | `int` port value | `-e GATEWAY_PORT={self._port}` |

All values originate from `manager.py` constants or the integer `port` parameter. No external input is expanded by the shell inside the container.

`GATEWAY_PORT` is the only variable passed, and the shrink is itself the security change. A third script, `tickler.sh`, ran a `while true` loop POSTing `/tickle` on three `TICKLE_*` variables; it left the image on 2026-08-06 and the tree on 2026-08-07, and the variables stopped being passed the same day. Since 2.2.0 `start()` reuses a container only when it was made with exactly the options it gives today — the loopback-only publish, `--security-opt no-new-privileges` (since 2026-12-12; § Container Isolation Model) and this one variable, recorded on the container as the label `ibkr-core-mcp.run-options` (register F43) — so an option removed from `start()`, as these were, also leaves the running container at the next start, and a container made before 2.2.0 is recreated. An in-container renewal loop is not a neutral convenience — it cannot see the host-side suspend flag that coordinates a login, and on 2026-08-05 three of them kept a **borrowed** SSO session alive through every attempt to clear it (`POST /logout` could not; `docker restart` could). Renewal is the caller's, from the host. `healthcheck.sh` was changed from POST to GET on the same reasoning: `/tickle` is documented as preventing a session from ending, so a POST there is a session-affecting write dressed as a health check.

### conf.yaml Security Decisions

The gateway configuration file (`gateway/conf.yaml`) is a derivative of the IBKR-provided template. Each security-relevant setting is intentional:

| Setting | Value | Rationale |
|---|---|---|
| `cors.origin.allowed` | `"https://localhost:5055"` | The gateway's own origin, since 2026-11-09 (MCP security checklist 5.4). IBKR's template ships `"*"`, which this file kept until then with `allowCredentials: false` as its only mitigation. Nothing legitimate is cross-origin: the login page is served by the gateway itself (same-origin, outside CORS) and every client of this package is a process that sends no `Origin`. IBKR documents the key's presence (a sample `conf.yaml` in its port guide), not its semantics, so the change is held by measurement and in source by `test_documented_controls.py`, which also holds this cell to the file. Measured 2026-11-09 12:52 EST on the live gateway, still on the 2026-08-07 image with `"*"`: a CORS preflight from `https://example.invalid` was answered `204` with `Access-Control-Allow-Origin: *`, methods `POST,GET,OPTIONS,DELETE,PUT`, headers `Content-Type,portal,Cookie`; and a request with **no cookie** and that foreign `Origin` was served on the authenticated session (`/tickle`: `authenticated = True`). The session lives in the gateway process, not in a browser cookie, so `allowCredentials: false` — this row's only stated mitigation until that day, with the claim that a cross-origin request "will receive HTTP 401" — never protected anything: the wildcard approved any web page's cross-origin JSON write, and the gateway would have run it on the operator's session. (Whether a given browser then sends it — a self-signed certificate, a local-network permission prompt — was not measured.) After the rebuild, measured 13:07 EST on the rebuilt image (built 2026-11-09 18:03 UTC) after a fresh login through the gateway's own page, which authenticated: the foreign origin's preflight **and** its plain `GET` are refused by the gateway itself, `403 CORS Rejected - Invalid origin`, so such a request never reaches the session; the gateway's own origin is approved (`204`, `Access-Control-Allow-Origin: https://localhost:5055`); a request with no `Origin` — how every client of this package calls — is served (`200`). |
| `cors.allowCredentials` | `false` | No credentialed cross-origin request. Kept, but it is **not** a control on this gateway: authentication is the gateway process's, not a cookie's (measured 2026-11-09, row above), so a request needs no credential to act on the session. The explicit origin is the control |
| `ips.allow` | `127.*`, `192.168.*`, `172.16.*`–`172.31.*` (16 entries), `131.216.*` | Loopback + the *actual* RFC 1918 private ranges (fixed 2026-07-11 — `192.*`/`172.*` previously matched the full `192.0.0.0/8`/`172.0.0.0/8` blocks, 256×/16× broader than RFC 1918 and including public IPv4 space; see `docs/audits/security-audit-2026-07-11.md` M-1) + IBKR's own proxy infrastructure (`131.216.*`) needed for `proxyRemoteHost: api.ibkr.com`. This allowlist is a compensating control, not the primary defense — see H-3's fix for why the container shouldn't be reachable beyond loopback in the first place. |
| `sslPwd` | `"mywebapi"` | Well-known default password for the IBKR-bundled self-signed JKS keystore. Not a secret — all IBKR Client Portal users share this default cert and password. The certificate is self-signed and localhost-only. |
| `listenSsl` | `true` | Gateway always uses HTTPS, even on loopback |

### Supply Chain — Dockerfile

The Dockerfile downloads the IBKR Client Portal zip at build time:

```dockerfile
RUN curl -O https://download2.interactivebrokers.com/portal/clientportal.gw.zip
```

TLS certificate verification is performed (no `-k` flag). There is no SHA-256 checksum verification of the zip — this is an accepted risk in the same class as `pip install` or `apt-get install` without a separately verified hash. The download source is IBKR's official distribution server over HTTPS.

**Every build downloads it again (since 2026-12-12).** Until then this section said the Docker
layer cache meant the download occurred only on the first `docker build`. `build_image()` now runs
`docker build --pull --no-cache`, so a build takes the base image's latest build and Ubuntu's
latest packages instead of the cached layers (Docker, "Building best practices": "Use both
together to get a fresh base image and re-execute all build steps",
https://docs.docker.com/build/building/best-practices/), and runs the download step every time.
So the accepted risk above applies to every rebuild, not only the first, and a rebuild takes
whatever build IBKR publishes at that moment. A start does not build: `start()` builds only when
no image is under the tag, so starts and restarts use the image already built and download
nothing.

CI does compare the zip IBKR publishes with a recorded checksum, on every run since 2026-11-29
(`security/gateway-zip.sha256`; next section). That watches what IBKR publishes. It does not
verify what a user's own `docker build` downloads: the accepted risk above stands, and CI's
check is the only one.

### Supply Chain — the libraries inside IBKR's zip

**What is there (2026-11-29).** The image carries 27 third-party library jars that IBKR ships
inside its zip, and IBKR has published no build since 24 April 2023
(`docs/gateway-auth-reference.md` § What IBKR ships in the gateway zip). `trivy` reports 85 known
vulnerabilities of critical or high severity in those jars for which a fixed library version
exists: 15 critical and 70 high, under 83 advisory ids (CI run 46333470028). It reports none in the
image's operating-system layer or in its base image's own binary. The job asks for those two
severities and for findings that have a fix: what is below HIGH, or has no fix, is outside what it
reports, and was not counted. This package cannot patch IBKR's jars, and for an individual
account IBKR documents no other way to its Web API than this gateway: OAuth is "for licensed
Financial Advisors, Organizations, IBrokers, and third party services"
(https://www.interactivebrokers.com/docs/web-api/authentication/oauth-1a/introduction). So the
findings cannot be removed here. They are decided one by one instead.

**The operating-system layer (2026-12-12).** The sentence above held until 2026-12-12, when the
scan reported one advisory there: CVE-2026-136270, glibc, HIGH, in four of the image's Ubuntu
packages (`libc6`, `libc-bin`, `libc-gconv-modules-extra`, `locales`; CI run 48931104304). Ubuntu
had published the fix on 2026-12-08 and the base image had last been built on 2026-12-02. It is
fixed, not accepted: since that day the `Dockerfile` upgrades the image's system packages before it
installs its own (`apt-get upgrade`, which never installs or removes a package), and nothing is
listed for it in `security/trivy-ignores.txt`. An image built before that change keeps the old
glibc until it is rebuilt.

**The base image's own binary (2026-12-18).** On 2026-12-17 the scan reported six advisories on one
file of the base image, `usr/bin/pebble`, and rated each HIGH (CVE-2026-97044, -97047, -97048,
-97049, -97050 and -97053; CI runs 50193546620 and 50209827033). The file is Pebble, Canonical's
service manager. Ubuntu builds its 26.04 image with Rockcraft and ships Pebble in it outside any
system package: "For the time being, Pebble isn't delivered via a deb" (Canonical,
https://bugs.launchpad.net/bugs/2153133). No `dpkg` file list in the image holds it, so the upgrade
above cannot reach it. It is a Go program, and the six are in the standard library of the Go
release it was built with (1.27.3; fixed in Go 1.27.5 of 2026-12-08). On 2026-12-17 no build of
the base image carried the fixed Go, and Pebble's newest release (v1.33.4, 2026-12-07) is a day
older than it. The scan had reported the file before, on 2026-11-19, for one advisory that Go
1.27.4 fixes (CVE-2026-97054); Go publishes security releases about once a month, so the finding
would have come back.

Nothing in the image starts it. The `Dockerfile`, the two scripts the image runs, `conf.yaml` and
the base image's entry script do not name it (read 2026-12-17), and no file of IBKR's zip does,
the 4,879 class files in its 29 jars included (searched 2026-12-18). So it is removed, not
accepted: a `RUN` of the `Dockerfile` deletes the file and its state folder, `/var/lib/pebble`,
and nothing is listed for it in `security/trivy-ignores.txt`. The OWASP MCP guide, § 6, asks of a
container to "drop all unnecessary container packages, dependencies, or Linux capabilities to
limit residual attack surface" (written for the server's own container, read here for the
gateway's), and NIST SP 800-40 Rev. 4 § 2.1 names the response: "eliminating the attack surface,
such as by uninstalling the vulnerable software". It is not a path left out of the scan, which was
rejected on 2026-11-29 (`docs/security-architecture.md` § 8): the scan still reads the whole
image, and the file is no longer in it. With the line the scan no longer lists the file (CI run
50227721645: 28 rows and none for the file; run 50193546620, on the same base image, has 29).
`tests/test_gateway.py::TestTheBaseImagesUnusedServiceManager` fails if the line is dropped,
stands in an earlier build stage or after `USER`, or if the `Dockerfile` or a script the image
runs comes to name the program.

What the removal does not do. It takes the file out of the image's file system, not out of the
base image the gateway image is built on: someone who holds the image, or pulls the base image,
can still read the file in that layer (the base layer was read on 2026-12-12; the built image's
own layers were not). Only CI's linux/amd64 build was read and scanned: an image built on another
processor was not, and the line removes the file there too if its Ubuntu layer keeps it at that
path. An image built before the change keeps the file until it is rebuilt. CI builds the image
and scans it; it does not start a container from it, so that the gateway starts without the file
rests on the reading above until a start on a rebuilt image is seen.

**How each was decided.** Every finding was read against its advisory's own words (NVD's record
for each id; the one GitHub advisory under the CVE id it was published as), and against the
gateway as shipped: the names every class file refers to, in IBKR's own two jars and in the 27
libraries, IBKR's launch script and logging configuration, and Vert.x 3.5.0's source for the
options IBKR's code leaves at their defaults.

| Group | Findings | What it means |
|---|---|---|
| A | 56 (13 critical) | The advisory names a condition, and this image does not meet it. 44 are jackson-databind's polymorphic-typing family (11 critical), which needs "Default Typing" switched on: no jar but Jackson's own calls it, and its maintainers write that the attacks "do NOT work against default configuration". Five more in that jar need a switch or a target type that nothing in the zip sets or names. Two in vertx-web, both critical, apply "when running on Windows Operating Systems"; the image is Ubuntu. Two in logback need a receiver, and IBKR's `logback.xml` configures none. Three in SnakeYAML need YAML from an attacker, and the one YAML read is `conf.yaml`. |
| B | 24 (1 critical) | Eleven are in code nothing in the zip refers to: netty's SPDY codec, its Bzip2, Snappy and LZ4 decoders, its IP filter and its trust-manager factory, vertx-web's CSRF handler, and Jackson's non-blocking parser, which only Vert.x's streaming JSON parser creates and nothing refers to that. Thirteen are in a feature IBKR's code does not switch on and Vert.x leaves off: HTTP/2, SNI (the critical one), decompression, pipelining, and the DNS resolver that IBKR's launch script turns off. The one advisory of the 83 that CISA lists as known to be exploited (read 2026-11-29), the HTTP/2 rapid reset, is here. |
| C | 5 (1 critical) | The finding is in code the gateway uses, and no excluding condition was found: netty's HTTP/1.1 decoder (CVE-2019-20444, CVE-2026-33870) and Jackson's JSON parsing (CVE-2025-52999, CVE-2020-36518, CVE-2026-89425). |

**The five of group C are an accepted risk.** Each is a flaw in reading what the gateway is sent,
so each needs a sender: a process that can already reach the gateway's port, or IBKR's own server
in its answers. The port is published on the host's loopback only (`GatewayManager`) and the
listener is TLS. A container on the same machine that has a network reaches the port as well and
is answered without a cookie (measured 2026-11-29 from the default bridge and from a network of
its own, § Residual risk — Docker bridge-network sibling containers). None of the five was tried
against a running gateway.

**What the reading cannot see.** It reads which classes and methods the code names. A class
loaded by name at run time, and what a method does with what it is given, are outside it. And it
holds for the TLS listener this package configures: on a cleartext listener Vert.x 3.5.0 takes
HTTP/2 without ALPN, and three of the five findings in netty's HTTP/2 codec would then belong in
group C (the other two need decompression switched on as well).

**How the acceptance is held.**

- Every accepted id is in `security/trivy-ignores.txt`, on a line of its own under its reason.
  `tests/security/test_image_scan_accepted_findings.py` fails on an id that has none.
- A finding that is not listed fails the `gateway-image-scan` job, which names it: seen on
  2026-11-29 with one id taken off the list (run 46343105597). It is then fixed, or it is read,
  placed and listed with its reason.
- The job's failure fails the run, since 2026-11-29. In the run above the job was still
  informational (`continue-on-error`) and the run concluded "success", so the setting was removed.
  The same test file refuses it on the job or on one of its steps, and refuses a scan step that
  would not exit 1 on a finding. A whole run failed by the scan has not been seen; that a job's
  failure fails its run once the setting is gone is GitHub's documented behaviour (the setting
  "Prevents a workflow run from failing when a job fails",
  https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#jobsjob_idcontinue-on-error).
- The same job checks IBKR's zip against `security/gateway-zip.sha256`. A new build stops it, and
  every entry is then placed again: the list was made for the old build.
- No entry expires by date. A new advisory and a new build are the two things that can change an
  answer, and each stops the job on the weekly run or at the next push. The build's date alone
  would not do: 25 of the 83 advisories were published after it. The list is re-read at each
  release.
- The reasons rest on `listenSsl: true` and on the gateway being started by IBKR's own
  `bin/run.sh`. The same test holds both.

**Where the practice comes from.** The OWASP MCP guide: "monitor for new CVEs", and "Break any
build which exceeds your risk tolerance due to scan findings". OWASP's Vulnerable Dependency
Management Cheat Sheet: "the ignore scope for this dependency must only cover the CVE related to
the vulnerability"
(https://cheatsheetseries.owasp.org/cheatsheets/Vulnerable_Dependency_Management_Cheat_Sheet.html).
NIST SP 800-218, RV.2.1 and RV.2.2: "Analyze each vulnerability", then a recorded risk response.
NIST SP 800-40 Rev. 4 § 3.5.4, on unpatchable assets. NIST SP 800-53 Rev. 5, RA-3: a risk
assessment is updated "when there are significant changes". FedRAMP's "vendor dependency": such a
finding is "tracked as open risks", with a check on the vendor at least once a month
(https://www.fedramp.gov/legacy/playbook/csp/authorization/poam/); here the check runs weekly.

### urllib3.disable_warnings — Scope

`manager.py` calls `urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)` at module import time. This is a **process-global** side effect: it suppresses `InsecureRequestWarning` for all `requests` calls in the same Python process, not only gateway health-check calls.

This is intentional. **Every function that disables certificate verification pins its URL to loopback first — on a line before the disabling one, through the one helper `config.require_loopback_url` / `is_loopback_url` (`localhost`, `127.0.0.1`, `::1`) — and the set of such functions is held by `tests/security/test_tls_policy.py`**: today the gateway health and auth polls in `manager.py` (`requests.get(..., verify=False)`), the `IBKRClient` session (`self._session.verify = False`; the constructor raises `ConfigError` for any non-loopback `gateway_url`) and `IBKRWebSocket.connect` (`ssl.CERT_NONE`; `StreamingError`). Until 2026-11-09 this paragraph read "exactly three code paths … every one pinned to loopback" and nothing held either half: the count was prose, the two pins were inline tuples written twice, and the two polls had no pin at all (register F45, probe M6). No external IBKR or third-party call disables verification; `client.py` also calls `urllib3.disable_warnings` at import. The warning suppression prevents console noise from expected behaviour; it does not weaken any other connection's actual TLS verification.

---

## Audit Record — every tool call and every order or session write, redacted

Since 2026-11-09 (MCP security checklist 8.1, `docs/audits/mcp-security-checklist-2026-11-09.md`)
the package keeps its own record of what it was asked to do and what it did: one JSON object
per line, appended to `~/.ibkr_core/audit.jsonl` by default (`Config.audit_log_path`, env
`IBKR_AUDIT_LOG`; a host calls `audit.configure(path)` once at start — the MCP server's `main()`
does). It supersedes the 2026-09-14 decision not to keep one, whose ground was that a parameter
log would carry model-supplied URLs and paths into a channel the redaction did not cover
(`docs/security-architecture.md` § 8).

| Field | Content |
|---|---|
| `ts`, `id` | UTC time; a correlation id — every record made inside one `audit.call()` shares it, so a tool call and the writes it leads to correlate |
| `kind`, `actor` | `tool_call`, its `actor` the caller's own label: `model` (the default) or `host` (since 2.2.0, `execute(…, actor="host")`), or `invalid` for a call that named anything else, which is refused and never recorded by its value; `order_write` (`actor: operator` — the human at the gates); `session_write` (register F45 step 2) |
| `client`, `agent` | Set by the host through `audit.context(client=…, agent=…)`; the MCP server fills `client` from the initialize handshake's `clientInfo`; the gateway's command line (`python -m ibkr_core_mcp.gateway`) names itself `ibkr_core_mcp.gateway` with `agent` `none`; `unknown` otherwise |
| `tool` / `action` | The tool's name; a write's gated method (`place_order`, `modify_order`, `cancel_order`, `reply_order`, `place_bracket_and_confirm`, `attach_order_and_confirm`, `_resolve_one_reply`) |
| `params` | A tool's inputs, or a write's arguments summarised (an order's recognisable fields and the names of its other keys; a list as its length) — **every string redacted** |
| `decision` | For a tool call `executed`, `rate_limited` (2.2.0: § Rate Limiting and Retry Safety), `unknown_tool`, `not_offered` (2.2.0: `tools=`), `invalid_input` (2.2.0: the schema), `refused_invalid_actor`, `review_no_approver`, `review_denied`, `review_error` (2.2.0: § Capability declarations) or `error`, and an approved call also carries `review: approved`; for a write the gates' own outcome: `sent`, `denied` (Gate 1), `declined` (Gate 2, and any question IBKR was answered no to, its own Touch ID not passed included, since 2026-12-07), `timed_out` (Gate 2), `refused` (the package's own refusal: before any gate; after Touch ID on a modify the child-size rule stops; after both gates on an attach whose parent, read again, is not the working order the dialog showed), `error` (anything else, `ConfirmationFailedError` included — Gate 2's own refusals and failures, filed `denied` until 2026-12-07, feedback A6) |
| `outcome`, `summary`, `duration_ms` | `ok` or the exception's type name — never its text; a result's **length**, never its text; the time taken |

**`actor` is the caller's own label, and the package does not verify it (2.2.0).** A host that calls
`execute()` for its own purposes passes `actor="host"`; nothing checks that it is the host. It is a label
for the record and for the approver to read, not a credential: an approver must not treat `host` as
authority.

**What makes the channel safe to keep.** Every string in a record passes `redaction.redact_text`
— the same secret shapes, query strings and home-directory collapse `redact_error` applies to an
exception — then an account-id mask (`U` and 6–9 digits → `U******`) and a 200-character cap;
nesting is cut at three levels; a response body is never recorded. **It is evidence, not a
gate:** a write that fails is one redacted warning per path and never an exception into the path
it records. The file is `0600` in a `0700` directory, with one `.1` rotation at 20 MB.

**Where it is written from, held by test.** `ClaudeToolkit.execute` records every tool call
(`tests/claude_tools/test_audit_record.py`); `mcp_server._dispatch` records the two server-local
tools; every member of `GATED_OWNERS` carries `@_audited_write("<its name>")`
(`tests/security/test_order_write_boundary.py::test_every_gated_write_records_an_audit_entry`) —
on the gated method itself, beside the gates, for the reason the gates are there. Two public
methods ask for Touch ID outside a gated method: `place_order_and_confirm` and
`modify_order_and_confirm` ask once for the whole chain, then enter `place_order` or
`modify_order`. Until 2026-12-17 a Touch ID refused there left no record, and the test above
could not see it, because it reads the decorator on `GATED_OWNERS` and these two are not in
it. Each now records a write that ends before its gated method is entered, under that method's
name (`client._audited_before_the_gated_write`), and a write that goes on is recorded once, by
the gated method. This one is driven, not read:
`test_a_refused_touch_id_leaves_one_denied_record_on_every_public_way_in` refuses Touch ID on
every public method of `client.py` that calls `require_touch_id` or `_authorize_order_write`
itself; one that asked through another helper would not be seen. The record's own
contract — fields, redaction, permissions, rotation, correlation, fail-open — is `tests/test_audit.py`.

**What it is not.** Not a SIEM, not an alert (checklist 8.2, 8.3: a single-operator workstation
has neither); not tamper-evident beyond the file's mode (an operator-owned file, like every
other under `~/.ibkr_core`). It is the prerequisite for both, and the record a host can ship.
Nor is it a record of the gateway, or of every request (added 2026-11-30). It holds the tool
calls this package served and the order and session writes it made. A read or an alert write a
host makes through `IBKRClient` outside a tool call is not in it, nor a keepalive, nor a request
another program sends straight to the gateway. Nothing here compares it with the gateway's own
log; such a comparison could show an order or session write this package did not make, and could
not show a foreign read (§ Residual risk — Docker bridge-network sibling containers).

## Secrets Management

### API Keys and Tokens in Config

`flex_token` and `firecrawl_api_key` are declared `field(repr=False)` in the `Config` dataclass:

```python
@dataclass
class Config:
    flex_token:        str = field(default="", repr=False)
    firecrawl_api_key: str = field(default="", repr=False)
```

`anthropic_api_key` was the third until 2026-09-17, when the field was removed outright: the
package makes no model call and never read it (TOOL-07), and
`test_config_carries_no_model_vendor_credential` holds that no vendor's model credential returns
under any name. Both remaining fields are excluded from `repr()`, preventing accidental exposure in logs, tracebacks, and debug output. Exception text is the other channel a key can travel through — a `requests` failure carries the full request URL, Flex token included — which is why every exception the model layer shows or logs passes through `redaction.redact_error` (§ Error text and raw payloads reach the model only through redaction).

Since 2026-10-16 (register F48) the two fields are `pydantic.SecretStr`, read by `load_env_file`
from the file into the `Config` and never into `os.environ` — `load_dotenv` is gone from the
package. A `.env` accessible to group or others has its secrets refused on POSIX, with
`chmod 600 <path>` in the message. The environment is still read for a secret the user set
there (the MCP server's `"env"` contract), and never written.

Since 2026-11-09 (MCP security checklist 7.1) the store at rest is the operating system's own
keychain — macOS Keychain, Windows Credential Locker, the Secret Service on Linux — through the
`keyring` library, one entry per secret name under the service `ibkr_core_mcp`
(`ibkr_core_mcp.secret_store`). `Config.from_env` resolves a secret in one order: the
environment the user set, then the keychain, then the `.env` file. `config.py` stays the one
reader of the environment and of files: `load_env_file`, and beside it `_setting`, which reads
one setting's line and exports nothing (feedback A9, 2026-11-27). The keychain, like the
file, is never written back to the environment. A workstation without a usable keychain runs
from the file as before: every keychain error reads as "absent", with one DEBUG line. The
operator's command line never prints a value — `python -m ibkr_core_mcp.secret_store set NAME`
reads it with `getpass` (an argument would land in shell history), `list` prints names and
where each is held, `import-env PATH` moves a file's secrets into the keychain and names the
lines to remove, `delete NAME`; a host's own names come through `--names`, as through
`secret_names` in code. Under pytest the keychain is unreachable: `tests/conftest.py` sets
`keyring`'s null backend from `pytest_configure` on (door 7), and `keyring` is imported in
`secret_store.py` and nowhere else (`test_no_live_io.py`). What stays a 0600 file: the Drive
OAuth token and the SSE token, which the package writes and rotates itself and nobody types,
and the `.env` route itself, for the settings and for a machine without a keychain. This lifts
the operator's 2026-10-16 deferral of encryption at rest (`docs/security-architecture.md` § 8).

### Credentials Never in Version Control

`.env`, `token.json`, and `credentials.json` must never be committed to the repository. The package reads a credential from the environment or from `.env` through `load_env_file` — never from a hardcoded default. Two checks stand behind the rule: `gitleaks` scans every pushed range in CI (`.gitleaks.toml`), and the unit-test suite never sees the operator's values — `tests/conftest.py` cuts the loader's default search, keeps `load_dotenv` a no-op and removes every secret-named variable, so a test cannot pass on a real key by accident (`tests/security/test_no_live_io.py`).

### OAuth Token File Permissions

The Google Drive OAuth refresh token file is written with `0o600` permissions immediately after creation:

```python
fd = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as fh:
    fh.write(creds.to_json())
os.chmod(token_path, 0o600)   # O_CREAT's mode applies only on creation; the chmod covers an existing file
```

(`gdrive_auth.persist_credentials` — **the one place it exists.** Since 2026-11-30 it has two
callers, both in `gdrive_auth`: the refresh of an expired token, and `sign_in`, the function
behind the command `python -m ibkr_core_mcp.gdrive_auth`. `cache.GDriveCache` and
`web_scraper.WebDocsStore` read the token through `gdrive_auth.require_credentials` and write
none; until that day each of them could start Google's sign-in and wrote the token it
returned.)

The same `O_CREAT … 0o600` idiom writes two other files, each its own control and none a
copy of this one: `mcp_server._issue_sse_token` (the per-launch SSE token, § Transport
Security) and, since 2026-11-09, `gateway.session.SuspendLock.acquire` (the gateway suspend
lock, created in a 0700 directory when none exists — not a secret but a flag beside the trade
store, private because that directory is; register F45, condition E).
`tests/security/test_documented_controls.py` holds the three as an inventory, so a fourth
writer, or a copy of the token write, is red there.

> This read "and the same sequence in `cache.GDriveCache._get_service` and
> `web_scraper.WebDocsStore._get_service`" until 2026-09-16, and was stale in one direction
> and about to be stale in the other. `cache.py` had already been refactored to delegate, so
> the sequence had not been there for some time; `web_scraper.py` still had its own copy, and
> that copy was the defect — it called `creds.refresh(Request())` with no handler, so a
> revoked Google refresh token raised instead of re-running the interactive flow (WEB-03).
> Three implementations of one control is how a fix reaches two of them: `b1a4efb` added
> `RefreshError` handling on 2026-07-13 and its file list has no `web_scraper.py`.
> `tests/security/test_documented_controls.py` now fails if this claim and the tree disagree.

This restricts read access to the file owner, preventing other local users from reading the refresh token.

### In-Memory Secrets

The IBKR session cookie is held in process memory as a Python `str`. Core dumps or heap inspections could expose it. This is unavoidable in Python without native memory management — no practical mitigation exists short of OS-level memory protection. Operators should ensure core dumps are disabled in production environments. Since 2026-10-16 the Flex token and the Firecrawl key are held in `Config` as `pydantic.SecretStr` — masked in `repr`, `str` and any log line that formats them — and unwrapped only at the one place each is sent (register F48); the session cookie stays a plain `str`.

---

## Network Security

### SSRF Prevention (Flex Web Service)

The IBKR Flex Web Service returns a `<Url>` element used in a subsequent HTTP request. A MitM attacker or compromised IBKR endpoint could return `<Url>https://attacker.com/</Url>`, causing the Flex token to be sent as a query parameter to an attacker-controlled server.

Mitigation — strict allowlist prefix check before any request is made:

```python
_ALLOWED_URL_PREFIXES = ("https://ndcdyn.interactivebrokers.com/", ...)   # IBKR's Flex hosts, https only

if not any(url.startswith(p) for p in _ALLOWED_URL_PREFIXES):
    raise FlexQueryError(f"Flex SendRequest returned unexpected URL: {url!r}")
```

The MCP best-practices page's [SSRF section](https://modelcontextprotocol.io/docs/tutorials/security/security_best_practices#server-side-request-forgery-ssrf) is the specific reference for this class — attacker-influenced metadata redirecting a request — and its notes on redirect targets, encoding tricks and DNS time-of-check/time-of-use are why the browser path below has a second, per-request layer. (The OWASP guide has no SSRF section; this is the one place the MCP page is the more specific source.)

### SSRF Prevention (Web Scraping — the local browser)

Three of the four web tools fetch **from the host machine**: `fetch_page` and `crawl_site` drive
a local Chromium via Playwright, and `search_site` drives crawl4ai's httpx sitemap seeder. That
is a materially different risk profile from `firecrawl_search`, where a remote API does the
fetching and no local network is reachable at all.

The exposure is not only the URL the operator typed. `crawl_site` follows same-host links it
discovers as it goes, and `search_site` resolves a domain the model supplied — attacker-
influenceable inputs that nobody pre-approved.

> **Restructured 2026-07-30.** This section previously described the guard as sitting inside a
> Firecrawl→Crawl4AI *fallback* ladder (`_assess_fallback_need`, `_apply_crawl4ai_fallback_batch`,
> `_scrape_with_fallback`). That ladder and all three functions were deleted when the browser
> became the primary engine. **The two layers below are unchanged and were never weakened** —
> only the call sites moved.

Mitigation — `ClaudeToolkit._validate_public_url` (`claude_tools.py`) is called before **every**
URL or host that can reach the local browser:

```python
def _validate_public_url(self, url: str) -> str | None:
    # Blocks non-http/https schemes, missing hostnames, localhost/link-local
    # hostnames, and literal or DNS-resolved private/loopback/reserved IPs
    # (including decimal/hex-encoded IP literals, e.g. http://2130706433/).
```

Three call sites, one per browser-driving tool, each **before** the browser is constructed —
a late check has already made the request it was meant to prevent:

| Handler | What is validated |
|---|---|
| `_handle_fetch_page` | the page URL |
| `_handle_crawl_site` | the crawl root URL |
| `_handle_search_site` | the domain, as `https://{domain}/` |

Covered by `test_web_tools_live.py::test_private_hosts_are_refused_before_any_request`,
parametrized across all three, which asserts the refusal happens with `crawl4ai` absent as well
— rejection must not depend on the browser being installed.

**Defense in depth — two independent SSRF layers, not one.** A single validate-then-fetch check has a structural gap: it resolves DNS once, in one process, and the actual browser fetch happens moments later, in a different process, with its own independent DNS resolution — vulnerable to DNS rebinding (attacker serves a public IP at validation time, a private IP at fetch time via TTL=0) and to redirect-based bypass (a URL that passes validation responds with a redirect to a private address, which is never re-checked). This was identified during the 2026-07-01 audit and closed with a second, independent layer rather than left as an accepted gap:

1. **Pre-fetch check** — `ClaudeToolkit._validate_public_url`, above. Cheap, runs before a browser is even launched, blocks the common case.
2. **Per-request browser-level check** — `local_browser._reject_private_requests`, a Playwright request-interception handler installed via Crawl4AI's `on_page_context_created` hook on every scrape:

```python
async def _reject_private_requests(route, request):
    host = (urllib.parse.urlparse(request.url).hostname or "").lower()
    if _is_private(url):
        await route.abort()
        return
    headers = None  # set at the first cross-origin hop, then kept
    for _ in range(_MAX_REDIRECT_HOPS):
        response = await route.fetch(url=url, method=method, max_redirects=0, **({"headers": headers} if headers else {}))
        if response.status not in _REDIRECT_STATUSES:
            await route.fulfill(response=response)
            return
        previous, url = url, urllib.parse.urljoin(url, response.headers.get("location"))
        if headers is None and _origin(url) != _origin(previous):
            headers = {k: v for k, v in request.headers.items() if k not in ("authorization", "proxy-authorization")}
        if _is_private(url):
            await route.abort()
            return
    await route.abort()
```

**Following by hand also means doing what the browser does to the headers on the way.** The
Fetch standard's HTTP-redirect step deletes `Authorization` when a hop leaves the current
URL's origin, and Chromium does so when it follows a 3xx itself; `route.fetch` does not.
Measured 2026-09-17 with real Chromium against two loopback echo servers: a header a page's
own script set on its fetch arrived at the other origin whole by default, and an explicit
`headers=` override without it arrived with the same header set minus that one. So from the
first cross-origin hop on, the walker passes the intercepted request's headers without
`Authorization` and `Proxy-Authorization`, and never restores them; same-origin hops pass no
override. Cookies are not in `request.headers` and are applied per hop from the context's own
jar, which the same measurement confirmed. Raised by the pre-tag review of 2026-09-17 as
`SEC-R9`; held by three tests in `tests/test_local_browser.py` (cross-origin drops, same-origin
keeps, a default-port spelling is the same origin), the first watched failing.

This handler intercepts every request Chromium makes during the page load — the initial
navigation and every subresource — and re-resolves + re-checks each one at the moment it's
actually about to be sent, inside the same browser process. **Redirect hops are resolved by the
handler itself**, one at a time with `max_redirects=0`, so every URL in a chain is checked and
not merely the one the caller supplied.

> **This paragraph was wrong until 2026-09-16, and the gap it described as closed was open.**
> The handler ended in `route.continue_()`, which hands the request to Chromium — and Chromium
> follows a 3xx *internally*, emitting no second route event. Subresources did fire the hook
> (45 route events measured on an asset-heavy page), so the glob was never the problem; the hop
> was simply invisible. `https://<public-host>/redirect-to?url=http://127.0.0.1:<port>/` fetched
> the loopback page and returned it to the model, reproduced with a canary server whose own
> access log recorded the connection. The claim below — that this was "verified … against the
> Chromium/Playwright network stack, which routes redirects … through the same
> request-interception path as the initial navigation" — was the specific sentence that was
> false. `search_site`'s httpx half was correct throughout, because httpx runs its request hook
> per hop. The test that was meant to hold this asserted only that a handler had been
> *registered*, on a fake page object, so it stayed green the whole time; it is now backed by
> `tests/test_web_tools_live.py::test_a_public_url_that_redirects_to_loopback_never_reaches_it`,
> which uses real Chromium, a real redirector and a real server whose request counter is the
> assertion.

DNS rebinding is narrowed but not eliminated: the check that matters is the one immediately
before Chromium connects rather than an earlier check in a different process, but
`is_private_host` still performs its own resolution, so a TTL-0 flip between that lookup and
Chromium's remains theoretically possible. Redirects to a private address are now aborted
regardless of what the original URL looked like. Both layers share one implementation (`local_browser.is_private_host`) so they cannot silently drift apart. Since 2026-09-13 that implementation also parses every
non-canonical literal locally with `socket.inet_aton` before asking DNS — decimal, hex,
**octal** (`0177.0.0.1`, which the system resolver reads as public 177.0.0.1 and Chromium as
127.0.0.1) and short forms — and blocks the RFC 6598 shared range `100.64.0.0/10` (CGNAT,
Tailscale) and the IPv4 inside an IPv4-mapped IPv6 address. `tests/security/test_ssrf_boundary.py`
holds a table of twenty forms, none needing DNS. **`search_site` gets the same per-request layer in httpx form**: `_reject_private_httpx_request`
is installed as a request hook on the seeder's own client, so every robots/sitemap/`<head>`
fetch and every redirect hop is re-checked at the moment it is sent (fresh-eye review 2026-09-13;
until then the seeder had layer 1 only, and a sitemap listing a loopback URL was fetched). Verified 2026-09-13 against `crawl4ai==0.9.0` source (`async_crawler_strategy.py`), and re-verified 2026-09-17 against the now-installed **0.9.2**, where the hook is still called with the live context (`async_crawler_strategy.py:615`) and the live redirect-SSRF test passed against real Chromium. The extra floats (`crawl4ai>=0.5.0`), so this citation is dated on purpose — it read as a claim about what *is* installed until `SEC-R3` confirming the `on_page_context_created` hook receives the live Playwright `page` object, and against the Chromium/Playwright network stack — where subresources do route through the request-interception path but **redirects do not**, which is why the handler resolves them itself (see the correction above).

**Path-traversal hardening (defense in depth):** the domain extracted from a URL is used to build a filesystem path (`profiles_dir / domain`, for locating and writing saved login profiles). `local_browser._safe_domain` explicitly rejects any domain containing `..`, `/`, or `\`, or that is empty, before it reaches a path join — independent of upstream URL validation, so it can't be silently reopened by a future change elsewhere.

**Own-subscriptions-only design:** paywall access via Crawl4AI never stores credentials. `python -m ibkr_core_mcp.local_browser create-profile <site>` opens a real (human-driven) browser for a one-time interactive login; only the resulting cookie/session profile is saved locally under `Config.crawl4ai_profiles_dir`, one subdirectory per domain. This is a manual, operator-only CLI path — not reachable from any LLM tool input.

### TLS Policy

| Connection | TLS verification |
|---|---|
| IBKR Client Portal Gateway (`localhost:5055`) — Python REST (`IBKRClient`, `GatewayManager` polls) | `verify=False` — intentional; self-signed cert on loopback only; each function pins its URL through `config.require_loopback_url` on a line before (`test_tls_policy.py`, 2026-11-09) |
| IBKR Client Portal Gateway — WebSocket (`IBKRWebSocket`) | `ssl.CERT_NONE` — same certificate; `connect()` refuses any non-loopback URL before sending the cookie; its context pins `minimum_version = TLSVersion.TLSv1_2` itself (`test_tls_policy.py`, 2026-11-09) |
| IBKR Client Portal Gateway — container-internal (`healthcheck.sh`) | `curl -sk` — verification disabled; self-signed cert on loopback within the Docker network |
| IBKR Flex Web Service (`ndcdyn.interactivebrokers.com`) | Standard TLS, no overrides |
| Google Drive API | Standard TLS via Google client library |

No external IBKR or third-party connections are made with verification disabled. The set of functions that disable it, and that each pins its URL first, is held by `tests/security/test_tls_policy.py` (register F45, 2026-11-09).

**TLS 1.2 or later, everywhere.** Every HTTP connection goes through `requests`, and so through
urllib3, whose floor here is `urllib3>=2.2.2`; urllib3 v2 "Changed the default minimum TLS
version to TLS 1.2 (previously was TLS 1.0)" and documents why — "Dropping TLS 1.0 and 1.1 by
default means you won't be vulnerable to TLS downgrade attacks if a vulnerability in TLS 1.0
or 1.1 were discovered in the future" (v2 migration guide, § HTTPS requires TLS 1.2+, read
2026-11-09). The one `SSLContext` this package builds itself, `IBKRWebSocket.connect`'s, sets
`minimum_version = ssl.TLSVersion.TLSv1_2` rather than inheriting the interpreter's default —
which was already TLS 1.2 on the day it was measured (Python 3.11.18, OpenSSL 3.5.9) and is
held in source by `test_tls_policy.py` so a host's OpenSSL configuration cannot lower it.
Cipher suites are the platform's; nothing in the package widens them. (MCP security
checklist 5.1, `docs/audits/mcp-security-checklist-2026-11-09.md`.)

### Rate Limiting and Retry Safety

`rate_limiter.py` provides these properties relevant to security:

0. **Requests are paced before they are sent** — `EndpointPacer` holds each endpoint to
   IBKR's published limit using a sliding window, so the package does not earn the 429 in
   the first place. This matters beyond politeness: a 429 puts the **IP** in a
   fifteen-minute penalty box covering every endpoint, so one component's burst denies
   service to all the others. Added 2026-09-16, after `get_market_history_paginated` was
   measured at 284 requests/minute against a published ceiling of 50. It is bounded — see
   `_MAX_PACING_WAIT` — so it degrades to a warning rather than becoming a self-inflicted
   hang.

The `with_retry` wrapper adds:

1. **401 is never retried** — an unauthenticated response raises `IBKRAuthError` immediately. This prevents credential stuffing or accidental brute-force against the gateway.
2. **429/503 use exponential backoff** — bounded at `max_retries` (default 3) with `backoff = 1.0 × 2^attempt` seconds, on a 429 and on a 503 with no message of IBKR's (one carrying IBKR's message is its answer and is raised at once). This protects IBKR from accidental DoS. **A gated order write's own request is not retried** (2026-11-28, feedback A8): it passes `max_retries=0` and is sent once. An empty 503 does not say whether IBKR took the order, so a second request after one Touch ID and one dialog could be an order nobody authorised. The one exemption is the reply chain's decline, `{"confirmed": false}` — sent when a question's dialog is not confirmed, and since 2026-12-07 (feedback A3) when the question's own Touch ID is not passed — which can place, change or cancel nothing. `tests/security/test_order_write_boundary.py` holds the seven call sites and names the exemption; two controls in `tests/test_client.py` hold the decline's retries, one for each case.
3. **All 2xx are accepted as success** — `200 ≤ status < 300` avoids treating HTTP 201 (Created) or 204 (No Content) as errors, which could cause write endpoints to be retried unnecessarily.

**The tool-call limit (2.2.0).** A toolkit admits **60 tool calls a minute**, its own tools and, on
MCP, the server's two local tools together: one budget per toolkit (`rate_limiter.ToolCallLimit`),
so one per MCP server. The MCP specification asks for it: "Servers **MUST**: … Rate limit tool
invocations" (2026-07-28, Tools § Security Considerations).
- A call over the limit is refused at once, with a text that names the limit and says to wait. It
  runs nothing and is recorded `rate_limited`. It never waits: measured on 2026-12-01, a wait
  inside a tool call holds the whole MCP server.
- A refused call is not counted, so a burst of refusals does not push the next admission back. A
  call admitted is counted whatever happens to it next: an unknown name, a tool not offered, a
  schema failure or a review refusal uses the budget.
- **Not counted:** on MCP, a call that fails its schema is refused by the SDK before `_dispatch`,
  so it is neither counted nor recorded. A call with an invalid `actor` is refused before the
  count.
- Per toolkit and per process, like the pacer: two toolkits, or two processes, have two budgets.
- **A host's own calls share it.** `actor` labels a call for the record and does not change the
  count: a host's calls through the toolkit are counted with the model's, and once the model has
  spent the budget they are refused with the same sentence. One budget, as agreed on 2026-12-01.
- **Why 60.** In ClaudIA's record, core tools only (471 rows, pre-production), the busiest second
  held 4 calls and the busiest minute 10; 60 is six times that. The operator, 2026-12-01: "agree
  to 60 per minute which seems enough for now, and can revisit in the future".
- **To change it:** `rate_limiter.TOOL_CALL_LIMIT` (and `TOOL_CALL_WINDOW_S`) and the figure in
  bold above, in one commit. `tests/security/test_documented_controls.py` reads both and fails when
  they differ; `tests/security/test_tool_call_limit.py` pins the figure, so it changes too.
- **Revisit if** a host reaches the limit in normal use, production bursts measure higher, or a
  second tenant appears.

---

## Data Security

### SQL Injection Prevention

All SQL queries in `SQLiteStore` use parameterized queries with `?` placeholders — never f-strings or string concatenation with user-supplied values:

```python
query = "SELECT * FROM trades WHERE 1=1"
params: list[Any] = []
if symbol:
    query += " AND symbol = ?"
    params.append(symbol.upper())
...
conn.execute(query, params)
```

LLM-supplied `symbol`, `start`, and `end` values from `get_trades` are passed as bind parameters only. `account_id` is validated via regex before reaching any query.

### External API Response Handling

`IBKRClient` returns IBKR's JSON — as plain dicts from most endpoints, and through a Pydantic model from 29 of them (`client.py`'s module docstring names each, and a test derives the list from `models.py`). Every model derives from `IBKRResponse`, which keeps the payload as sent and serves it through the mapping protocol, so a typed return narrows nothing; `bars_to_dataframe` normalises history bars. **Two claims in this paragraph were false until 2026-09-17** (API-R3): it said `IBKRClient` returns plain dicts, which stopped being true when API-11's first tranche landed on 2026-09-16, and that *nothing in the package calls `model_validate`* — `models.parse_one` does, which is how a payload that fails validation is handed back untouched instead of raising. Before 2026-09-13 it claimed the opposite, that every response was validated; that was false too. **Neither correction makes response validation a boundary control.** `parse_one` catches `ValidationError` and returns the payload exactly as it arrived — measured 2026-09-17: a malformed `accountId` comes back as the original `dict`, not as a rejection — so nothing is refused on validation and the list that follows is still the whole of it. The actual boundary controls on response data are: identifiers that come *back* from IBKR and are re-used in URLs pass the same regexes as model-supplied ones; reply messages rendered on Gate 2 are HTML-stripped; `IBKRAPIError` carries at most 400 bytes of a gateway body and never reaches the model except through `_safe_error` (status code only); web content is never parsed as instructions by this package — it is returned to the model, which is why the four web tools flag thin or blocked pages (`assess_quality`) rather than presenting them as content.

### XML Parsing

`defusedxml.ElementTree` replaces stdlib `xml.etree.ElementTree` for all Flex XML parsing:

```python
import defusedxml.ElementTree as ET
root = ET.fromstring(resp.content)
```

The stdlib parser does not resolve external entities (no XXE) but does process entity expansion, making it vulnerable to billion-laughs-style memory exhaustion. `defusedxml` blocks both classes of XML attack.

### SQLite Store

Trades, signals, backtest results, and position snapshots are stored in a local SQLite database. No encryption at rest is applied — **OS filesystem permissions are the primary control**, which makes them a control this package must enforce rather than recommend.

Until 2026-08-05 this section read *"should be stored in a user-owned directory with `0o600` permissions"* and nothing implemented it. The live store was `0644` — 53 MB holding every trade the account had ever made, readable by any user on the machine. It was found by the `claudia_ui` security audit, not by this package. A documented control with no enforcement is the failure mode being fixed here, not the file mode itself.

`SQLiteStore` now holds the permissions itself:

| Path | Mode | Where |
|---|---|---|
| `~/.ibkr_core/` (the `sqlite_path` parent) | `0700` | `__init__` — `mkdir(mode=0o700)` for the create case, plus an explicit `_restrict` for the far more common existing-directory case |
| `store.db` | `0600` | `_connect()` |
| `store.db-wal`, `store.db-shm` | `0600` | `_connect()` |

Three properties are deliberate and should not be "simplified" away:

- **The WAL sidecars are in scope.** `store.db-wal` holds committed transactions that have not been checkpointed, so it carries the same content as the database. Securing the main file alone would leave the most recent writes readable.
- **The repair is self-healing, not create-time-only.** `sqlite3.connect()` creates the database with `0666 & ~umask`, and neither `mkdir(mode=…)` nor an `O_CREAT` mode affects a path that already exists. Every install predating this code has a `0644` database and a `0755` directory, so a create-time fix would reach none of them. This is why the chmod lives in `_connect()` and runs unconditionally.
- **It never raises.** A failed chmod logs a warning and continues. Refusing to open the database because a permission repair failed would trade a confidentiality gap for an availability outage; a read that would have succeeded at `0644` still succeeds. It is logged rather than swallowed, because a chmod that silently never lands is indistinguishable from a control that was never written.

The mode is compared before chmod'ing, so the steady state is three `stat` calls per connection and no syscall churn.

Guarded by four tests in `tests/test_store.py` (`test_database_file_is_not_world_readable`, `test_wal_sidecars_are_not_world_readable`, `test_permission_repair_is_self_healing`, `test_parent_directory_is_owner_only`). The last two assert against a path deliberately set back to `0644`/`0755` first — the create path is the easy half and a temp-dir fixture exercises it for free, so a test that only covered creation would have passed against the unfixed code. It was written that way first, and did.

### Google Drive Parquet Cache

Market data parquet files are stored in a user-specified Google Drive folder. The OAuth token file is `chmod 0o600` after write. `GDRIVE_TOKEN_FILE` and `GDRIVE_CREDENTIALS_FILE` paths must never be committed to version control.

The OAuth grant is `https://www.googleapis.com/auth/drive`, the whole Drive of the account that
signs in: the package reads files the operator places in its folder by hand, and Google offers no
permission limited to one folder. **Use a Google account for nothing else** (decided 2026-12-01;
the README, and the decision log of `docs/security-architecture.md`): the grant then reaches
nothing personal.

---

## Security Architecture — Defense in Depth

No single control is the sole barrier. Each threat has layered mitigations:

| Threat | Primary control | Secondary control |
|---|---|---|
| LLM triggers order execution | No order-write tools in `ClaudeToolkit` — asserted by `test_tool_capabilities.py` (no `ORDER_EXECUTION`) and `test_order_write_boundary.py` (no reference in the model layer) | Two-gate human auth enforced at innermost call site, its shape read from the source by the same test |
| LLM supplies malicious account ID | `_validate_account_id` regex (`^[A-Z0-9]{4,12}$`) | `_safe_error` prevents exception details reaching LLM |
| Prompt injection via exception messages | `_safe_error` maps all exceptions to controlled strings | `redact_error` bounds and scrubs the channels that need detail; `test_error_redaction.py` finds any raw `{exc}` |
| Sandbox escape via file I/O | Attribute allowlist on every pandas/numpy object and class (`_sandboxed_getattr`) — no `to_*` writer, no `style`, no `plot` | Safe `SimpleNamespace` wrappers for `pd`/`np`; `_write_guard` blocks namespace mutation; child process; canary tests |
| Browser tab drives the MCP server (DNS rebinding) | SSE transport bound to `127.0.0.1` | `TransportSecuritySettings`: foreign `Host` → 421, foreign `Origin` → 403 |
| Another local process drives the SSE server | `_BearerTokenGate`: every request to `/sse` and `/messages/` presents this launch's token or gets 401, checked with `hmac.compare_digest` before Host/Origin | stdio is the default and has no HTTP surface at all; SSE is opt-in and loopback-only; order execution and credentials stay unreachable through this server whatever the caller. The gateway's own port is another matter: § Residual risk — Docker bridge-network sibling containers |
| A fetched page instructs the model to send account data to an attacker's host | No credential or order capability is reachable by any chain (`test_tool_capabilities.py`, `test_order_write_boundary.py`) | Every fetch tool carries `openWorldHint=true` for clients that confirm outbound calls; the URL is visible in the transcript — accepted composition risk (§ Tool composition) |
| Malformed tool arguments reach a handler, over MCP or through `ClaudeToolkit.execute` | `inputSchema` validation before `_dispatch`, `validate_input=True` stated explicitly and held by `test_tool_input_validation.py`, which also holds that every routed name is a listed one; since 2.2.0 the same schemas checked again inside `execute()`, so a host's direct call is held as well (same file); every schema closed with `additionalProperties: false` since 2026-11-30, so an undeclared argument is malformed too (`test_tool_schema_strictness.py`); since 2.2.0 every string field carries its format, an `enum`, one kind's anchored `pattern` and `maxLength`, or a `maxLength` for free text (same file) | Handlers coerce what they read and `_safe_error` bounds any failure |
| Sandbox DoS (infinite loop / large allocation) | 10-second execution timeout | 4,096-character code length cap |
| SSRF via Flex URL field | Domain allowlist prefix check | HTTPS enforced on all external connections |
| SSRF via the local browser (`fetch_page` / `crawl_site`) or the seeder (`search_site`) | `_validate_public_url` blocks private/loopback/link-local/reserved/shared-range hosts before anything is constructed, parsing decimal/hex/octal literals locally; the validate-before-reach order is asserted by `test_ssrf_boundary.py` | `_reject_private_requests` re-checks every request Chromium actually makes (navigation, redirects, subresources) at the Playwright level; `_reject_private_httpx_request` does the same on the seeder's httpx client for `search_site`. Crawl4AI is also an opt-in extra (`pip install ibkr_core_mcp[scraper]`) — base install has no local-fetch surface at all |
| Path traversal via crafted domain (`profiles_dir / domain`) | `_safe_domain` explicitly rejects `..`, `/`, `\`, and empty domains before any path join, in both `Crawl4AIScraper.scrape_batch()` and `create_profile()` | `create_profile()` is CLI-only (human-typed argument, no LLM/tool-input path) |
| The operator's username leaks through a path in a tool result **or a log line** | `redaction.collapse_home` rewrites the home directory as `~`, applied by `redact_error`, by `_import_flex_file`'s refusal, — since 2026-09-17, SEC-10 — by the SSE token-file line and `store._restrict`'s chmod warning, — since 2026-10-16, F48 — by `config.load_env_file`'s refusal warning, and — since 2026-11-09 — by `audit.record`'s could-not-write warning; every string inside an audit record passes `redact_text` | Canaries in `test_error_redaction.py`: the real handler's blocked-path message, plus all four log surfaces driven under a throwaway `HOME` |
| Credential exposure in logs or tool results | `repr=False` on `flex_token` and `firecrawl_api_key` (no model credential exists in `Config` to expose, by test); every logged or shown exception passes `redact_error` | Credentials loaded from env vars only, never hardcoded; `gitleaks` in CI; unit tests never load `.env` |
| Vulnerable dependency in the resolved tree | `pip-audit` over `[dev,server,scraper]`, per push and weekly, fixable findings block | Dependabot alerts on the manifest's direct dependencies |
| OAuth token readable by other users | `os.chmod(token_file, 0o600)` after write | Token file path user-configurable, not world-accessible by default |
| Trade store readable by other users | `SQLiteStore._connect()` holds `store.db` and both WAL sidecars at `0600` on every connection — self-healing, so installs created before 2026-08-05 are repaired rather than left at `0644` | `__init__` holds the `~/.ibkr_core/` parent at `0700`, covering the Flex XML archive and the Drive OAuth token in the same directory |
| XML bomb DoS | `defusedxml` blocks entity expansion | Flex polling bounded to 5 retries |
| SQL injection | Parameterized queries throughout `store.py` | LLM input validated before reaching query construction |
| Session credential exposure in 401 retry | 401 raises `IBKRAuthError` immediately, never retried | — |
| Docker supply chain (IBKR zip download) | HTTPS with server cert verification from IBKR's official distribution server | Accepted risk: same class as `pip install` without a separately-verified hash |
| Cross-origin browser requests to gateway | `cors.origin.allowed` is the gateway's own origin (2026-11-09, checklist 5.4), and the gateway refuses a request carrying any other origin with `403` before it reaches the session (measured 2026-11-09, preflight and plain `GET` alike). `allowCredentials: false` is not a control here: a request with no cookie is served on the authenticated session (measured 2026-11-09) | IP allowlist (`127.*`, `192.168.*`, `172.16.*`–`172.31.*`, `131.216.*`, fixed 2026-07-11) restricts inbound connections to loopback and the actual RFC 1918 private ranges |
| Gateway container compromise / escape | Loopback-only port exposure (`-p 127.0.0.1:5055:5055`, fixed 2026-07-11), no `--privileged`, no host volume mounts, `--security-opt no-new-privileges`, and the gateway runs as its own non-root account, `ibkrgw` (both 2026-12-12; an image built before runs it as root until it is rebuilt, § Container Isolation Model) | Standard Docker isolation: the gateway has no access to the host filesystem. That is not network isolation: a container made from the gateway's image was answered at another container's address and at `host.docker.internal` (measured 2026-11-29, § Residual risk — Docker bridge-network sibling containers). The non-root user does not protect the session: a foothold in the gateway is inside the process that holds it. |

---

## Contributor Security Rules

The following rules are enforced at PR review. Any PR that violates them will be rejected:

1. **Never add a bypass flag or a session cache** to `require_touch_id` or any order confirmation function. An `OrderWriteAuthorization` is not a cache: it is bound to one write's account and body, expires in 300 s, is verified at the write and at every reply, and fails closed — never widen it.
2. **Never move the gates out of `IBKRClient`** — enforcement must be at the innermost call site inside `place_order`, `modify_order`, `cancel_order`, `reply_order`, `place_bracket_and_confirm`, `attach_order_and_confirm`.
3. **Never make an authorization global or persistent, and never let a reply skip its dialog** — one biometric per order write, one dialog per message. The device-password fallback under `LAPolicyDeviceOwnerAuthentication` is Apple's recovery path and stays.
4. **Never add order-write tools to `ClaudeToolkit`** — the LLM must not have a path to order execution. Every new tool declares its `capabilities`; `ORDER_EXECUTION` may never appear, and a handler that touches a sink its declaration omits fails `tests/security/test_tool_capabilities.py`.
5. **Never forward raw exception messages to the LLM or a log** — `_safe_error` for tool error returns; `redact_error` wherever detail is needed. `tests/security/test_error_redaction.py` fails on a bare `{exc}`, `str(exc)` or `log.warning(..., exc)` in `claude_tools.py` / `mcp_server.py`.
6. **Never pass unsanitized LLM input to URLs or SQL** — validate with `_validate_account_id` or equivalent before use.
7. **Never use string concatenation in SQL queries** — all user-supplied values must be passed as bind parameters.
8. **Never use stdlib `xml.etree.ElementTree` for external XML** — use `defusedxml.ElementTree`.
9. **Never widen the sandbox by accident** — a name added to `backtest._PANDAS_ALLOWED_ATTRS` / `_NUMPY_ALLOWED_ATTRS`, or an object added to `build_sandbox()`, is a security change: check it accepts no path, buffer, callable or string resolved as a name, and update the frozen sets in `tests/security/test_sandbox_boundary.py` in the same commit. The same holds for a name added to `backtest._SANDBOX_BUILTIN_NAMES`, pinned in `tests/security/test_sandbox_boundary.py`, for a module added to `backtest._PRELOADED_FOR_C_CODE`, pinned in `tests/security/test_sandbox_cold_path.py`, and for lowering `RestrictedPython>=9.0` in `pyproject.toml`; and a test of what a strategy *can* do runs in a fresh child, not in the pytest process.
10. **Never spawn a process outside `order_confirm`, `gateway/manager` and `backtest`** without adding the module to `tests/security/test_subprocess_boundary.py` with the reason; never `shell=True`.
11. **Never let a fetch reach a model-supplied host before `_validate_public_url`**, and install `_install_ssrf_guard` on every browser this package opens.
12. **Never register the MCP call handler with `validate_input=False`**, and add every new server-local tool to `_ALL_TOOL_DEFS` as well as to `_dispatch` — the SDK validates only tools it has listed. Give any future tool that returns structured content an `outputSchema`. `tests/security/test_tool_input_validation.py` holds the first two; the third is a rule until a structured tool exists. **Close every schema** — `"additionalProperties": False` on the schema and on any object nested in it — **and declare every argument the handler reads** (2026-11-30): `tests/security/test_tool_schema_strictness.py` fails on an open object and on a key read but not declared.
13. **Never give `build_sse_app`'s `token` a default, and never print the token** — a default makes an unauthenticated server reachable by forgetting an argument, and a terminal is not a secret store. The file is 0600 under `~/.ibkr_core/`; only its path is logged.
14. **Never show the model an absolute path built from `Path.home()`** — pass it through `redaction.collapse_home` so the message names the root, not the account.
15. **Never add a gated write without `@_audited_write("<its name>")`, and never record a result's text or an unredacted parameter** — a record passes `redaction.redact_text` on every string; `tests/security/test_order_write_boundary.py` and `tests/test_audit.py` hold both. A method that asks for Touch ID before it enters a gated write records what ends there (`_audited_before_the_gated_write`, as `place_order_and_confirm` and `modify_order_and_confirm` do), and has a case in `_REFUSED_TOUCH_ID_CASES`, which is checked against the public methods of `client.py` that call `require_touch_id` or `_authorize_order_write` themselves.

---

## Audit History

| Date | Commit | Scope | Outcome |
|---|---|---|---|
| 2026-11-30 | `release/2.2.0`, `d9ad00a` | OWASP's *MCP Security Cheat Sheet* (twelve practices, 69 bullets) and the security requirements of the MCP specification at its current revision, `2026-07-28`, read against the whole package for the first time, on the operator's word that a full assessment comes before any plan of fixes. One point measured in-process (the tool schemas); nothing run against a server or a gateway; nothing built: `docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md` | Cheat sheet: 10 YES, 19 PARTIAL, 8 NO, 32 not applicable. Specification, 16 lines selected: 6 YES, 2 PARTIAL, 5 NO, 3 not applicable. Twenty-five gaps listed once; two bear directly on an order and both rest on IBKR. In no document before: a tool's path can run Google's interactive sign-in, which prints to standard output and opens a browser; the stock server discards the package's log records; the tool schemas are not strict (measured); the server is what the specification calls a legacy one, at revision `2025-11-25` at most. On record only as a commit message: why the Drive grant is the whole Drive. An independent reader reported twenty-eight points on the first text, all of which held and are applied. Nothing changed for any gap |
| 2026-11-30 | `release/2.2.0`, `8d5d14b` | The gateway's callers, read again before any fix, on the operator's word: what kind of weakness the finding of 2026-11-29 is, who it lets in, what the package sees of it, IBKR's own pages on authentication, and whether the guidance has changed. Nothing was run against a gateway and nothing was built: `docs/audits/gateway-caller-exposure-2026-11-30.md` | The gates are enforced in `IBKRClient` and the gateway authenticates nobody (CWE-306, CWE-602). By reading, a program on the machine itself is answered, not only a container. By reading, a caller without the operator's identity could be shut out by a credential, on a condition not yet known; a program running as the operator and aimed at this setup could not, by this package on one account. Of the Web API's three authentication methods IBKR's pages list the gateway alone for an individual account. The two baselines and the MCP Top 10 are unchanged; four sources never read were found. Corrected in passing: a link to the MCP transports specification two revisions old, and a cell that still called the client transcript the audit trail. Noted: `--transport sse` is the transport the specification deprecated and asks implementations to migrate from. Eight requirements and six designs are proposed, none adopted, none built. An independent reader reported thirty points on the text, all applied, and found by reading a second local listener of the same kind: the debugging port of the browser the scraper starts on a saved login profile |
| 2026-11-29 | — (the operator's running gateway) | Who reaches the gateway's port from another container on the same machine: the package's reachability probe, `GET /tickle` with no cookie, once from the host and seven times from throwaway containers made from the gateway's own image, on Docker Desktop (engine 29.9.3) with a session held; HTTP statuses only. Nothing was built | Answered 200 from the default bridge and from a Docker network of its own, at the gateway container's address and through `host.docker.internal`; the control port and a container with no network got no answer. Only the probe was sent. By reading, such a container can use the gateway's API while a session lives, and its requests pass neither gate. A network of its own for the other container kept nothing out; one for the gateway was not measured, would by reading not close the way in through the host, and is not built. A rule stands in (`--network none`, or no session held). The gateway asks a caller for no credential, and nothing is built in front of it. § Residual risk — Docker bridge-network sibling containers |
| 2026-11-29 | `release/2.2.0`, `a74034f` | The gateway image scan's 85 findings (15 critical, 70 high, 83 advisory ids), all in library jars IBKR ships inside its gateway zip: each read against its advisory's own words and against the gateway as shipped (the names its class files refer to, its launch script and logging configuration, Vert.x 3.5.0's source). Nothing was run | 56 name a condition this image does not meet; 24 are in code nothing refers to, or in a feature left off; 5 are in code the gateway uses and are an accepted risk. Each accepted id is listed with its reason in `security/trivy-ignores.txt`; the scan fails for a finding that is not listed (seen: run 46343105597) and for a new build of IBKR's zip, and since the same day its failure fails the run. § Supply Chain — the libraries inside IBKR's zip |
| 2026-11-09 | `release/2.2.0`, F45 step 1 | An enterprise MCP security checklist — 29 items in 8 sections (origin, application security, environment, authentication, communications, action security, secrets, monitoring), each scored 2–4 — answered against this package with the test or file behind each answer: `docs/audits/mcp-security-checklist-2026-11-09.md` | 4 YES, 16 PARTIAL, 2 NO, 7 N/A. No item scored 4 is a NO; the NOs are monitoring (8.1 a dated decision, 8.3). PyPI holds a PEP 740 provenance attestation for 2.1.0 (verified). Deep dive ordered: a redacted per-call record of order and session writes, attestation verification and an SBOM in CI, a gateway image scan, a measured TLS minimum, the gateway's wildcard CORS measured |
| 2026-05-25 | `4dbe6ad` | All production modules | 2 Critical, 5 High, 5 Medium resolved. 3 Low/Info accepted. |
| 2026-05-25 | `5f7b5ab` | `flex_query.py` | URL validation, datetime error handling hardened. |
| 2026-06-10 | `bc8032b` | `gateway/` module — `GatewayManager`, `Dockerfile`, `tickler.sh`, `healthcheck.sh`, `conf.yaml` | 5 Low/Informational findings (GW-01 – GW-05) accepted. No code changes required. All subprocess calls use list form; no user input reaches shell. Docker container exposed on localhost only, no privileged mode. |
| 2026-06-10 | `015e379` | All 14 production modules — full codebase audit (security + code quality) | 3 High, 7 Medium, 9 Low resolved. 5 Informational (dead code, style) cleaned up. 4 code-quality refactors (duplicate patterns extracted). |
| 2026-06-10 | `6d246ab` | Publish readiness pass | 3 new Medium findings resolved (stream-loop logger leak S-1, `max_results` unbound S-2, `urllib3` CVE floor S-3). Backtest sandbox docstring corrected (S-4). PyPI metadata complete; LICENSE added; CI workflow added; GatewayManager tests added; account_id and PineScript injection tests added. |
| 2026-06-27 | `pending` | v1.0 pre-release full audit — all 22 source files across 12 attack categories | 6 findings: 4 Medium, 2 Low. 4 fixed in code (path traversal in `import_flex_file`, SSRF decimal/hex IP bypass, `FlexQueryError` message leakage, `preview_order` input validation). 1 documented residual (backtest thread non-termination — architectural, tracked for v2.0). 1 confirmed mitigated (DataFrame I/O in sandbox — write-only OHLCV, already in residual risk section). No Critical or High findings. All SQL injection, command injection, shell=True, pickle, credential logging, and MCP order gate bypass checks passed. |
| 2026-07-01 | `eece77b` | New Crawl4AI fallback surface — `local_browser.py` (new), `claude_tools.py` (`_validate_public_url`, `_scrape_with_fallback`) | 2 candidate SSRF findings identified, each independently re-verified against the actual code by a separate filtering pass: DNS-rebinding TOCTOU between `_validate_public_url`'s validation-time DNS resolution and Crawl4AI/Chromium's independent fetch-time resolution (confidence 7/10); unvalidated-redirect-based bypass (confidence 3/10, downgraded per open-redirect precedent but confirmed as a real code gap on read-through). Both fixed in code rather than accepted as residual risk — see `_reject_private_requests` in the SSRF Prevention section above (Playwright-level per-request guard via Crawl4AI's `on_page_context_created` hook, closing both gaps at the actual fetch layer). Path-traversal via a crafted hostname (`profiles_dir / domain`) also hardened: `_safe_domain` now explicitly rejects `..`/`/`/`\`, replacing what had been an incidental block via `_validate_public_url`'s IDNA-encoding failure. No credential exposure or command injection issues found. |
| 2026-09-13 | `c4b4ba8..e57aabb` | Security *architecture* audit — whether the boundaries are enforceable and whether a lint-clean, typed, green change (possibly by a coding agent) could violate one silently. Read-only trace of every tool to its sinks, then live probes. | 3 confirmed: sandbox arbitrary file **read** (`Styler.from_custom_template` through the un-redacted error channel) and **write** (`to_csv` and five by-name forms) from strategy code — both demonstrated by execution, fixed with an attribute allowlist; SSE transport without Host/Origin validation (SDK default) — fixed. 9 architectural weaknesses closed with structural tests: `tests/security/` (9 files, 138 tests, each structural checker proven to fire on a violating snippet), `capabilities` on all 46 tools, `redact_error`, `.env` isolation, `inet_aton` literal parsing + `100.64.0.0/10`, dict copy before the gates, subprocess allowlist. CI gained `pip-audit` (first run caught nltk PYSEC-2026-3740, no fix, ignored with re-check) and `gitleaks`. GitHub's default CodeQL setup evaluated on its record and kept as a non-gate. Design written up as `docs/security-architecture.md`. A fresh-eye multi-angle code review the same day found the first sandbox fix still reachable through the exposed classes (`pd.Series.apply(series, 'to_csv', …)`) and through dict views, and two pandas idioms it had broken (`df.close`, named aggregation); the transport allowlist refusing a port-less `Host`; the redaction rules letting `refresh_token=` through; the seeder with no per-request guard; the session-wide socket block skipping the first live module's fixtures; and the `mcp` floor too low for `transport_security`. All fixed the same day with the reproducing tests first (audit Addendum D). |
| 2026-09-14 | `c03e038` | Security guidance recalibration against the OWASP GenAI Security Project's *A Practical Guide for Secure MCP Server Development* v1.0 (Feb 2026), retrieved in full with Firecrawl and archived under `docs/audits/audit-evidence/scrapes/`; the official MCP best-practices page re-read as served (2026-07-28 revision) | 49 OWASP items classified: 21 apply and are covered or exceeded, 8 apply in part, 20 do not apply to a local single-operator deployment. OWASP adopted as the principal external baseline; the six-row MCP mapping retired — two of its rows had come to cite sections that now mean something else (OAuth token scopes; a renamed hijacking section about server-minted handles). Three changes, each test-first. **Invariant 11** (new): MCP argument validation against `inputSchema` held only by SDK default and untested, with `mcp<2` capped because 2.0 removes the decorator carrying that default — now asserted through `_dispatch`, together with the fact the SDK validates only listed tools. **Invariant 10** (widened): the SSE transport gained a per-launch bearer token, first written down as an accepted residual and implemented the same day once the review found no consumer that would break. **Path disclosure**: `redaction.collapse_home` rewrites the operator's home directory as `~` for every model-facing message, closing something the 2026-07-11 audit had noted and left. The read-then-fetch exfiltration chain under prompt injection was investigated and accepted, with what bounds it named. Full matrix, including everything rejected and why: `docs/audits/owasp-mcp-guide-applicability-2026-09-14.md`. |
| 2026-09-17 | branch `audit/release-readiness-2026-09-16`, session 14 | Pre-tag security audit: the two open `SEC-R` findings of the release-readiness register closed test-first (`SEC-R6` — the committed-file account-number guard covered one length of the class the redactor masks; `SEC-R7` — one numeric path rule compiled under two names), then a diff-wide review of every package and script file the branch changed against this document's threat model, plus CI's two network gates run locally in their exact form (`pip-audit --strict` over a fresh resolve: no known vulnerabilities, 1 recorded ignore; `gitleaks` over the 64-commit range: no leaks) | No finding met the review's bar. Its two below-bar observations were reproduced rather than taken on trust, both real, both fixed test-first: `SEC-R8` (a quoted secret severed before its closing quote passed `redact_error` whole — 20 shapes held now) and `SEC-R9` (the hand-walked redirect chain forwarded `Authorization` across origins, which the browser deletes per the Fetch standard — measured with real Chromium before it was written; live browser suite 13/13 after). Register: `docs/audits/release-readiness-audit-2026-09-16.md` Phase 5 — 175 findings, 115 closed, 10 open (one Medium, eight Low, one Nit, none security), 50 written off. |
| 2026-07-11 | `4e38655..e587695` | Full codebase — 6-agent parallel audit (one per risk cluster: auth/order gates; backtest sandbox + store; network/SSRF/Drive/Flex; IBKR client + MCP server; `claude_tools.py` LLM-tool layer; gateway Docker/shell infra), every finding independently re-verified by a second adversarial agent before inclusion | 6 findings, all fixed: 4 High — RCE via `DataFrame.eval`/`.query` in the backtest sandbox (H-1); `order_id`/`alert_id` path traversal letting the ungated `delete_alert` tool's URL collapse to `cancel_order`'s (bypassing Touch ID + confirmation dialog) (H-2); gateway Docker container published on all host interfaces instead of loopback (H-3); SSRF guard's IPv4-only DNS resolution failing open on AAAA-only hosts (H-4). 2 Medium — gateway IP allowlist matching full `/8` blocks instead of actual RFC 1918 ranges (M-1); `import_flex_file`'s path-prefix check admitting sibling directories via string-prefix matching instead of a path-boundary check (M-2). 1 candidate finding (Gate-2 dialog/order-dict TOCTOU in `place_order`/`modify_order`) investigated and dropped at verification — no reachable caller in this repo. Each fix went through implementer + independent spec-compliance + independent code-quality review before acceptance; two review rounds found real follow-up issues (a Unicode-digit regex gap in H-2's `_ORDER_ID_RE`, a second stale doc reference for H-3), both fixed forward in separate commits rather than folded silently into the original ones. |

Full audit reports: [`docs/audits/security-audit-2026-05-25.md`](docs/audits/security-audit-2026-05-25.md) · [`docs/audits/security-audit-2026-06-10.md`](docs/audits/security-audit-2026-06-10.md) · [`docs/audits/security-audit-2026-07-11.md`](docs/audits/security-audit-2026-07-11.md) · [`docs/audits/security-architecture-audit-2026-09-13.md`](docs/audits/security-architecture-audit-2026-09-13.md) · [`docs/audits/owasp-mcp-guide-applicability-2026-09-14.md`](docs/audits/owasp-mcp-guide-applicability-2026-09-14.md). The living design behind these controls: [`docs/security-architecture.md`](docs/security-architecture.md).
