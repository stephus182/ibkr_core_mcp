# The gateway asks its callers for no credential — what kind of weakness, who it lets in, the guidance, and the designs judged — 2026-11-30

**Kind.** A read, not an audit and not a fix. On 2026-11-29 it was measured that a container on the
operator's machine is answered by the IBKR Client Portal Gateway while a session lives
(`SECURITY.md` § Residual risk — Docker bridge-network sibling containers). On 2026-11-30 the
operator asked for the issue to be read again against OWASP and the MCP security guidance, and
then: "Before juming on an easy fix and patch, let's reflect and research carefully on security
guidelines we should use". This document is that read. **Nothing is built, nothing was run against
a gateway, and no behaviour of the package changes.** Like every file in `docs/audits/`, it is
dated evidence and is not edited retroactively.

**What it finds, in short.**

1. The weakness is not that a port can be reached from Docker. It is that the two human gates are
   enforced in this package's client, and the last program before IBKR, the gateway,
   authenticates nobody (§ 1).
2. By reading, it is wider than Docker: the host's own request was answered with no cookie, and a
   program on the machine itself would be answered the same way (§ 2).
3. By reading, a caller without the operator's identity could be shut out by a credential, on a
   condition that is not yet known. A program running as the operator and aimed at this setup
   could not be, by this package on one account (§ 2).
4. The package does not see such a caller (§ 3).
5. Of the Web API's three authentication methods, IBKR's pages list the gateway alone for an
   individual account. They also describe a restriction, set at IBKR, that blocks a user from
   placing orders; whether an individual account has it is not settled there (§ 5).
6. The package's two baselines and the OWASP MCP Top 10 are unchanged. Three OWASP sources and
   one OpenSSF baseline have never been read by it (§ 4).
7. Nothing in the repository watches the guidance itself (§ 8).
8. The review of this document found a second local listener of the same kind, by reading: the
   browser the scraper starts on a saved login profile opens a debugging port (§ 9).

Sections 6 and 7 are a proposal to the operator. **They are not adopted**, and § 8's design is not
built.

**How to read the sources.** The OWASP MCP guide, the MCP pages, OWASP's MCP cheat sheet and its
MCP Top 10 are written for an MCP server, and *Securing Agentic Applications* for an agent's
execution environment. NIST SP 800-207 is written for an enterprise's network and calls its
tenets "the ideal goal". Regulation (EU) 2018/389 is a payments rule. The gateway is none of
these. They are read here as applying to it by analogy, and where a passage is cited for
something it was not written for, the text says so.

**Sources.** Quotations were read in saved copies: fetched on 2026-11-30 unless the table at the
end says otherwise (the OWASP guide's PDF, 2026-09-14; NIST SP 800-190 and SP 800-218,
2026-11-29). Each is in `docs/audits/audit-evidence/scrapes/manifest.json`. Every batch of
fetches carried an address made up on the spot, which had to come back as "not found", and did.
The copies themselves are not committed: several are IBKR's and NIST's pages, kept in the
operator's records.

**Reviewed.** An independent reader was given this change and the saved sources and asked to find
what does not hold. It reported thirty points, among them inferences written as facts, three
sources stretched beyond what they say, and § 9's finding. All thirty are applied in this text.
The corrections were not read a second time.

---

## 1. What kind of weakness this is

| As catalogued | Its words | Here |
|---|---|---|
| CWE-306, Missing Authentication for Critical Functionality | "The product does not perform any authentication for functionality that requires a provable user identity or consumes a significant amount of resources." | IBKR's gateway, towards any program that reaches it once a session lives |
| CWE-602, Client-Side Enforcement of Server-Side Security | "The product includes a server that relies on the client to implement a protection mechanism that is intended to protect the server." CWE-306's own mitigation names it: "For any security checks that are performed on the client side, ensure that these checks are duplicated on the server side, in order to avoid CWE-602." | Read with `IBKRClient` as the client and the gateway as the server: the two gates are in the first, and the second repeats neither. (Elsewhere in this repository "server-side" means this package as against an MCP client; that is a different pair.) |
| CWE-291 | "The product uses an IP address for authentication." Its mitigation: "While IP address verification can be a useful part of an authentication scheme, but it should not be the single factor required for authentication." | The two checks of a caller that the gateway's settings hold are an address allowlist and an origin list |
| OWASP ASVS 5.0, 8.3.1 (level 1) | "Verify that the application enforces authorization rules at a trusted service layer and doesn't rely on controls that an untrusted consumer could manipulate, such as client-side JavaScript." | The permission for an order write is enforced one layer before the last |
| NIST SP 800-207, tenet 2 (an enterprise architecture) | "All communication is secured regardless of network location. Network location alone does not imply trust." | Loopback, a Docker network and an allowlisted address are each a network location |

By this read, a measure that only narrows who can reach the port (another Docker network, a
shorter address list) is not a credential, and would not close the finding by itself. The sources
still count such measures as a useful part: CWE-291's mitigation above, and ASVS 8.2.4, which
lists "IP address" among the attributes for authorization decisions. The only thing measured to
keep a container out, `--network none`, is such a measure, and § 6's proposed requirements keep
them (G4, G5). What the read proposes is that they do not stand alone.

## 2. Who it lets in, and who could be shut out

| | Caller | Today | Could it be closed? |
|---|---|---|---|
| 0 | Another machine on the network | Closed by setting: the port is published on the host's loopback only (`SECURITY.md` § Container Isolation Model; a test holds the argument). Not measured from another machine in this read | — |
| 1 | A page in a browser | Closed for a request that carries a foreign `Origin`: 403, for the preflight and for a plain `GET` (measured 2026-11-09; `SECURITY.md`, the row on cross-origin requests). A request with no `Origin` is served, by the same measurement; whether a page in a browser can make one reach the gateway was not looked at | — |
| 2 | The model, through the tools | Closed and machine-checked: no tool can name an order write (`tests/security/test_order_write_boundary.py`), and the web tools refuse loopback, link-local and private addresses (`SECURITY.md` § SSRF Prevention; `tests/security/test_ssrf_boundary.py`) | — |
| 3 | A program without the operator's identity: a container that has a network; another account on the machine | **Open** for the container: measured 2026-11-29 with the reachability probe. Another account: not measured | By reading, yes, by a credential it cannot obtain, **provided** the gateway's own listener can be confined to its container's loopback. That is not known (§ 7, B): on 2026-11-29 a container was answered at the gateway container's own address |
| 4 | A program running as the operator that is not aimed at this setup and finds an open port | **Open, by reading.** The first row of the 2026-11-29 look is the host itself with no cookie: 200. That was one request typed by the operator | By reading, it could be raised to the bar the package's own SSE server meets since 2026-09-14: such a program would have to find and read a secret, or drive Docker |
| 5 | A program running as the operator and aimed at this setup | Open, by reading | By reading, not by this package on one account |

Row 4 is what widens the finding of 2026-11-29. A dependency inside any project's virtual
environment, an install script of an npm package, or another MCP server that an MCP client starts
each runs as the operator and has the network. That each would be answered as the operator's own
request was is by reading; none was tried. None needs a container, and the operator's rule of
2026-11-29 (`--network none`, or no session held) speaks of containers only.

**Why row 5 could not be closed here, by reading.** Such a program can read any file the
operator's client reads. It can act inside the client's own process, which `SECURITY.md` § Threat
Model already sets aside ("In-process code … is not a principal this package defends against").
And it can drive Docker: the look of 2026-11-29 did, and `gateway/manager.py` does to read the
gateway's log (`docker exec`). From inside the container it would, by reading, be answered on
loopback: the allowlist admits `127.*`, and `gateway/healthcheck.sh` shows a listener there. That
was not measured with a session held. Docker's own page: "only trusted users should be allowed to
control your Docker daemon". The package draws the same line for the SSE token, which "defends
against *other* local principals, not against code running as the operator" (`SECURITY.md` § MCP
Transports).

What the sources offer against that caller is of another kind, and none of it is exact:

- **Intent.** NIST SP 800-63B-4 defines *authentication intent* for an authentication event
  (recommended at AAL2, required at AAL3): "An authentication process demonstrates intent if it
  requires the claimant to respond explicitly to each authentication or reauthentication request.
  The goal of authentication intent is to make it more difficult for authenticators (e.g.,
  multi-factor cryptographic authenticators) to be used without the claimant’s knowledge, such as
  by malware on the endpoint." The package applies the idea to each order write, for a caller that
  goes through its gates. Whether a program running as the operator can answer Gate 2's dialog was
  not looked at.
- **Separation.** No source read asks for a separate machine against that caller. The nearest:
  Article 9 of Commission Delegated Regulation (EU) 2018/389 asks that, where an element of
  authentication is used "through a multi-purpose device", the measures include "the use of
  separated secure execution environments through the software installed inside the multi-purpose
  device". That is separation inside one device. NIST SP 800-190 § 4.3.4 gives as a best practice
  for containers that "a given host kernel only runs containers of a single sensitivity level".
  Design F of § 7 extends both by analogy.
- **A credential that can do less, and a record:** designs D and E of § 7.

## 3. The package does not see such a caller

Read in the code at `8d5d14b`:

- `ibkr_core_mcp/gateway/manager.py` holds twelve `docker` commands: `info`, and eleven on its own
  image or its own container. None lists another container: there is no `docker ps` and no
  `docker network`.
- One of them reads the gateway's own log, for one purpose. `read_login_events` runs `grep` inside
  the container over `gw.<date>.log` for the six phrases a login leaves, and cuts each line to
  time, event and code (`SECURITY.md` § The gateway's own log, read in-container). Two of the six
  are the lines of two requests of a login, `sso/validate` and `ssodh/init`, with their status. It
  reads those and no line of any other request, and nothing about who sent one.
- The package's audit record (`SECURITY.md` § Audit Record, since 2026-11-09) holds the tool calls
  the package served, its gated order writes and its session owner's writes. It does not hold
  every request the package sends: a read or an alert write a host makes through `IBKRClient`
  outside a tool call, and every keepalive, leave no record. A request another program sends
  straight to the gateway is not in it either.
- What the gateway writes is less established than it looks. The module's note (`manager.py`,
  `GATEWAY_LOG_DIR`) asserts that every request the Java process serves is written to that log;
  what it verified on 2026-08-06 is that `docker logs` holds no line for one request. Measured
  since: the log holds the lines of the two login requests named above. IBKR's logging settings
  as shipped define two files, `gw.<date>.log` and `gw.message.<date>.log`, and
  `read_login_events` reads the first only. `SECURITY.md` says of the look of July 2026 that a
  sibling container "was logged as a plain `172.17.0.x` peer", without saying in which log.
  **Not known:** whether every request leaves a line, in which of the two files, and whether it
  names the caller's address.

So a comparison of the gateway's log with the audit record could show an order write or a session
write the package did not make. It could not show a foreign read, because the package does not
record its own reads. Nothing makes the comparison today.

## 4. The guidance: what has changed, and what the package has never read

**The package's two baselines and the OWASP MCP Top 10 are unchanged.** The other standards the
package cites (NIST SP 800-63B-4, SP 800-53, SP 800-40, SP 800-218, SP 800-190, Regulation (EU)
2018/389, OWASP's cheat sheets) were not checked for change.

| Source | Read by the package | State on 2026-11-30 | How checked |
|---|---|---|---|
| OWASP GenAI Security Project, *A Practical Guide for Secure MCP Server Development* (the principal baseline) | v1.0, February 2026, on 2026-09-14 | Its page still shows February 16, 2026, the same download link and the same stamp on it; the page's own modification time is 2026-02-17. The PDF, where the version is printed, was not fetched again | The landing page against the archived one |
| MCP security best practices (the supporting reference) | the `2026-07-28` revision, on 2026-09-14 | Unchanged in what it asks of a local server. Still served as `2026-07-28`, which the specification's versioning page calls the current protocol version. Against the archive: two sentences added ("Dynamic Client Registration is [deprecated] as of protocol version `2026-07-28`. The attack still applies to MCP proxy servers that support it.", an OAuth matter this deployment does not have) and "MCP servers intending" reworded to "MCP server developers intending" | The page's prose against `audit-evidence/scrapes/mcp-security-best-practices.md`, line by line, links removed; the comparison refuses a page that is not that page |
| OWASP MCP Top 10 (cited for MCP04 and MCP07; not a baseline) | 2026-11-29 | Unchanged, and still a beta: "Phase 3 – Beta Release and Pilot Testing - We are here right now". Its repository last changed on 2026-07-29 | The page against the copy of the day before; the repository's commits |

**One link was two revisions behind.** The package cited the MCP transports specification at its
`2025-06-18` revision. The current one is `2026-07-28`. There the three rules stand under
"Security & Endpoint", introduced by "When implementing Streamable HTTP transport:" — "Servers
**MUST** validate the `Origin` header on all incoming connections", "When running locally,
servers **SHOULD** bind only to localhost (127.0.0.1)", "Servers **SHOULD** implement proper
authentication for all connections". They are stated for the Streamable HTTP transport; the
package applies them to its SSE server, as it did before. `SECURITY.md` and
`docs/external-docs-reference.md` now cite the current page. What the package does is unchanged.

**The HTTP transport the package offers is the one the specification has deprecated.** The
specification's registry of deprecated features lists the "HTTP+SSE transport", deprecated in
`2025-03-26`, migration path Streamable HTTP, earliest removal "Three months after SEP-2596
reaches Final". Its page for the HTTP transport adds: "New implementations **SHOULD NOT** adopt
it; existing implementations **SHOULD** migrate to" Streamable HTTP. `--transport sse` is that
transport, by its class and its two endpoints (`mcp.server.sse.SseServerTransport`, `/sse` and
`/messages/`). It is optional and stdio is the default. The migration the page asks for is not
done and no replacement is decided. No document of the package said so before this read, which is
§ 8's point.

**Never read by the package.**

| Source | What it is | On this issue |
|---|---|---|
| OWASP Cheat Sheet Series, *MCP (Model Context Protocol) Security Cheat Sheet* | Twelve practices for MCP clients and servers. Eleven commits in all, the first, on 2026-03-02, being its publication; nine after 2026-09-14, the newest on 2026-11-25 | § 3, on sandboxing an MCP server: "Disable network access unless explicitly needed." and "Separate sensitive servers (payment, auth, PII) from general-purpose ones." § 10, on tool invocations: "Log all MCP tool invocations with full parameters, user context, and timestamps." § 1, added 2026-11-25: "Enforce read-only access at the data source, with a read-only database role or API token, instead of filtering the queries or requests the model sends.", and "After enabling a read-only mode, verify that it actually took effect". Its § 6 asks a local server for the loopback bind and the `Origin` and `Host` checks and does not itself ask for a token; its § 3 sends the reader to the MCP page's section on local servers, which gives one as an example. The OWASP guide stays the stricter text on that point |
| OWASP GenAI Security Project, *Securing Agentic Applications V2: A Builder & Defender's Guide* | Version 2.0, October 2026 on its title page; published on the project's site 2026-11-10. Searched for these passages, not read whole | § 3.2.3, on hardening the environment an agent runs in: "the execution sink must authenticate the caller, reauthorize against current state and policy, and reject expired, replayed, revoked, stale, or materially changed artifacts." The sink there is the component that performs an agent's approved action. On sandboxing code an agent runs, the same section lists "OS-level Containers: Docker, Podman - Good balance for many applications" and, further on, "kernel isolation (gVisor, Firecracker, QEMU/KVM microVMs) rather than plain containers where the threat model warrants it" |
| OWASP GenAI Security Project, *A Practical Guide for Securely Using Third-Party MCP Servers* | v1.0, October 23, 2025. For whoever runs other people's servers | "Docker containers provide a standardized, isolated environment, preventing a compromised server from accessing the host system's resources, files, or network." **The measurement of 2026-11-29 does not bear that sentence out for the network:** a container that has a network reached a port Docker itself had published on the host's loopback. Its files and other resources were not looked at. The same guide's sentence on clients is the one the measurement agrees with: "containers with limited filesystem/network access" |
| OpenSSF, *Open Source Project Security Baseline* | v2026.08.28, the current version: 24 controls at level 1, 19 more at level 2, 21 more at level 3. Level 1 is "for any code or non-code project with any number of maintainers or users"; level 2 "for any code project that has at least 2 maintainers and a small number of consistent users"; level 3 for one "that has a large number of consistent users" | Three controls bear on this, and none is at level 1, where a one-maintainer project sits. From level 2: OSPS-SA-03.01, at a release, "perform a security assessment to understand the most likely and impactful potential security problems"; OSPS-VM-04.01, "publicly publish data about discovered vulnerabilities". At level 3 only: OSPS-SA-03.02, "perform a threat modeling and attack surface analysis" |

Whether any of these becomes a source the package is read against as a whole is the operator's
decision. Here they are read on this issue only.

## 5. What IBKR's own pages say

Read in the plain-text form IBKR serves for each page, with a made-up page in the same batch.
Only the Web API's pages on authentication were read; IBKR's other APIs were not.

- **Of the Web API's three ways to authenticate, the pages list one for an individual account.**
  "The Interactive Brokers Web API offers three unique ways to authenticate." "Individual
  Accounts" appear under the gateway and under neither OAuth form. OAuth 1.0a is "for licensed
  Financial Advisors, Organizations, IBrokers, and third party services". And: "**OAuth 2.0 is not
  available to Individual account structures**." Both OAuth forms permit "requests to be made
  directly to `https://api.ibkr.com`, without the need for any intermediary software such as the
  Client Portal Gateway". Whether the operator's account is an individual one is assumed here,
  not asked.
- **A limitation IBKR states, from which an assumption is read.** "All API Endpoint calls must be
  made on the same machine where the Client Portal Gateway was authenticated." The pages read
  say nothing of another program on that machine.
- **A user can be blocked from placing orders, at IBKR.** The page of additional security features
  tells the reader to "review **Availability** for each section". Its section on Pre-Trade
  Compliance says the tool can "Block a user from placing trades entirely", with the example of "a
  new user on your IBKR account" given "access to the `/iserver` market data endpoints only (i.e.,
  a "market data" user), while blocking that user from placing orders". The page on sessions gives
  the principle: permissions "are carried by usernames, not the underlying accounts". **Not
  settled:** that section opens "IBKR's Pre-Trade Compliance (PTC) tool is available to
  institutional clients", and its Availability line reads "Available to all IBKR customers,
  including CP Gateway, OAuth 1.0a, and OAuth 2.0 clients". IBKR's guide pages on the tool speak
  of employees throughout. Whether an individual account has it was not established. The page
  says "placing trades" and "order placement"; whether modifying and cancelling are blocked too
  is not stated.
- **An idle session is not an absent one, by reading.** IBKR's FAQ: a session "can remain
  authenticated for up to 24 hours"; "Sessions will time out after approximately 6 minutes
  without sending new requests or maintaining the /tickle endpoint at least every 5 minutes"; and
  "If the brokerage session has timed out but the session is still connected to the IBKR backend",
  "Calling the /iserver/auth/ssodh/init endpoint will initialize a new brokerage session." The FAQ
  does not say who may make that call. By reading, and not measured: a caller the gateway answers
  could make it. `SECURITY.md` records that on 2026-08-05 `POST /logout` could not clear a session
  that was being kept alive, and a restart of the container could. So for the operator's rule,
  "holds no session" is a gateway whose probe answers 401, or a container that is stopped.

## 6. The requirements proposed for any fix (not adopted)

Proposed to the operator on 2026-11-30 as what a design is judged against. The "From" column
gives where each comes from; most of those sources ask it of an MCP server or of an agent's
environment, and it is carried over to the gateway here.

| | Requirement | From |
|---|---|---|
| G1 | A caller is authenticated; where it stands is not, by itself, a credential. Every request to the service that holds the session carries proof of who sends it | OWASP MCP guide § 1 ("still utilize explicit authorization/authentication"); MCP security best practices; the transports specification; NIST SP 800-207 tenets 2 and 6; NIST SP 800-53 IA-9; ASVS 13.2.1; CWE-306; CWE-291 |
| G2 | The permission for an order write is enforced by the last component this project controls before the action, and is bound to that action | ASVS 8.3.1; CWE-602; *Securing Agentic Applications V2* § 3.2.3, which asks it of the execution sink itself, where this project controls only what stands before the sink; Regulation (EU) 2018/389 Article 5 (a code "specific to the amount of the payment transaction and the payee"); NIST SP 800-63B-4 on intent |
| G3 | The credential in use can do no more than the work needs, enforced where the data lives | OWASP MCP Security Cheat Sheet § 1; NIST SP 800-53 AC-6; ASVS 13.2.2 |
| G4 | The smallest listening surface: no endpoint where one can be avoided, restricted IPC before a network socket, loopback before anything wider | OWASP MCP guide § 1; MCP security best practices |
| G5 | Workloads of different sensitivity are kept apart, and third-party code runs without what it does not need | NIST SP 800-190 § 4.3.4; OWASP MCP Security Cheat Sheet § 3; OWASP MCP Top 10, MCP04 (beta) |
| G6 | Every request to the session leaves a record the project reads, and one the project did not send is noticed | An extension, not a quotation. OWASP MCP Security Cheat Sheet § 10 and MCP08 (beta) ask it of tool invocations, which the audit record already gives; ASVS 16.3.3 asks that "attempts to bypass the security controls" be logged, and ASVS puts "alerting and correlation" out of its scope. No source read asks for a record of requests another program sends to a third party's service |
| G7 | Safe by default: the protection does not depend on the operator remembering a rule | The precedent below; the package's own SSE token, which cannot be left out (`build_sse_app(server, token)`) |
| G8 | Each control has a test that can fail and a live look that showed it, and what stays open is written down | This repository's own rule |

G4 and G5 are measures that narrow who can reach the port. They stay; G1 says they do not stand
alone.

A precedent for G1 and G7 together. Jupyter runs a local web server that can execute code, and its
documentation says: "Since access to the Jupyter Server means access to running arbitrary code, it
is important to restrict access to the server. For this reason, Jupyter Server uses a token-based
authentication that is **on by default**." (The same page notes that with a password enabled,
"token authentication is not enabled by default".) The package's SSE server took the same step on
2026-09-14. The gateway does not have it. Whether any other local listener exists in a deployment
of this package was not surveyed; the review found one (§ 9).

## 7. The candidate designs, judged (none built, none designed)

Every "closes" below is by reading. Nothing here was tried.

| | Design | Against the requirements | Would close | Not known, or not closed |
|---|---|---|---|---|
| A | Do without the gateway, by IBKR's OAuth | G4 outright: no local port | Everything about the port | **Not listed for an individual account** (§ 5). It changes if IBKR changes that page, or for another account type |
| B | A front door that authenticates every request: the gateway admits only its own container's loopback, and a small proxy in the same container is the only thing published and refuses a request without a per-start secret | G1 in part: the caller holds the secret, and callers are not told apart. G7 yes. G2 **no**, since a caller that holds the secret still places an order without a gate | Row 3, if the gateway's own listener can be so confined; raises row 4 | Whether IBKR's allowlist refuses as written when narrowed to loopback; the login pages, redirects and the WebSocket through a proxy; how the login window is given the secret; every consumer (a breaking change) |
| C | The front door also enforces the gates: it passes an order-write request only with a one-time approval bound to that request's account and body, made after the fingerprint and the dialog | G2: the gates move to the last component the project controls, so a program that has the secret for reads still cannot trade | Row 4 for order writes | The approval must be made by something a mere caller cannot imitate: where its key rests, and how the operating system ties its use to a touch, is a design of its own. Row 5 stays (§ 2) |
| D | A session that can do less, enforced by IBKR: everyday sessions log in as a user that cannot place orders, and the trading user is used only when an order is meant | G3. By reading, the one design that would hold against row 5, for the sessions that use it, because IBKR enforces it | By IBKR's page, order placement in a restricted session. Whether modification and cancellation are blocked is not stated | Whether an individual account has it (§ 5). The cheat sheet's second sentence then applies: confirm that a write is refused |
| E | A record to compare: what the gateway served against what the package sent (§ 3) | G6 for order and session writes only, unless the client comes to record every request it sends | Nothing; it would make a foreign order or session write visible | Whether the gateway's log holds every request and names a caller's address: one look by the operator |
| F | A separate place for the session: the gateway on a machine, a virtual machine or an account the everyday account does not control | G5 in full. An extension by analogy of the two passages of § 2; no source read asks for it | Row 5, as far as the separation goes | It is a way of deploying. The package can document and support it and cannot enforce it |

**Proposed order,** each step with its own design, plan and live look: the operator's look for D
and a question to IBKR; one design covering B and C, so that B is not built in a way C has to
undo; B first, with E, since the front door sees every request; C after B has run live; F as a
documented way of deploying.

## 8. Nothing watches the guidance itself

**What the sources ask, and what they do not.** No source read says in so many words that
guidance must be watched for change. The nearest is NIST SP 800-218 (SSDF), PO.1: "Ensure that
security requirements for software development are known at all times", with its task PO.1.1,
"maintain the requirements over time". RV.1.1 ("Gather information from software acquirers,
users, and public sources on potential vulnerabilities in the software and third-party components
that the software uses") and NIST SP 800-53 Rev. 5.2.0 SI-5 ("Receive system security alerts,
advisories, and directives from" external organizations "on an ongoing basis") ask it of
vulnerability reports and advisories, which this repository already tracks. The OpenSSF baseline
asks for an assessment at each release from level 2 (§ 4).

**What the repository tracks.** On a push or a pull request to `main`, and every Monday for all
but the secret scan: its Python dependencies against known vulnerabilities, the gateway image and
IBKR's zip, an SBOM (`docs/security-architecture.md` § 7); Dependabot and CodeQL beside them.

**What it does not.** This read found four things that had drifted unseen: a cheat sheet on MCP
security nine months old and never read; a specification link two revisions back; a transport
deprecated in the specification; the OpenSSF baseline, never read. And the exposure itself stood
in `SECURITY.md` as an accepted risk from 2026-07-12 to 2026-11-29 on a reason that was false.

**A design proposed, not built.** It follows what was decided for the image scan on 2026-11-29: a
change is what stops the job, not a date.

1. A list of watched sources in the repository: for each, its role (baseline, supporting
   reference, watched only), how its fingerprint is read, the fingerprint as last read, and the
   dated document that records the reading.
2. A weekly job that compares. A fingerprint that changed turns it red and names the source; so
   does a source that cannot be read. It turns green by a commit that updates the fingerprint
   together with a dated note of what was read and what follows. A test holds the list to the
   documents: every source `SECURITY.md` cites as a baseline is on it.
3. Two steps at a release: no release while the watch is red, and the known limits and accepted
   risks re-read, each against the evidence that still supports it.

**Shown feasible on 2026-11-30:** one read of a public API or page gives an exact fingerprint for
each of the MCP page (the file's hash in the specification's repository, where a new dated folder
is a new revision), the cheat sheet (its file hash), the MCP Top 10 (its repository's head), the
OpenSSF baseline (its newest release) and the OWASP guide (the download stamp on its page). The
first four were read with GitHub's command-line client, which sends the operator's login; only
the OWASP page was read without one. A made-up source failed. The watch would tell that a source
changed, not what the change means, and it would not find a source nobody has listed: the cheat
sheet was found by a search.

## 9. A second local listener of the same kind, found by the review (by reading)

The first version of § 6 said the gateway is the one local service left without authentication.
The reviewer checked that sentence against the package and it does not hold.

- For a URL whose site has a saved login profile, `local_browser._browser_config` builds
  Crawl4AI's `BrowserConfig(headless=False, use_managed_browser=True, user_data_dir=<profile>)`.
- Crawl4AI 0.9.2, read in an installed copy, then launches Chromium with
  `--remote-debugging-port=<port>` and that `--user-data-dir`; the port defaults to 9222 and no
  code read chooses another.
- A browser's remote-debugging port lets a program that connects to it drive the browser. Here
  that browser carries the saved login of a subscription site, for as long as the scrape runs.

**All of this is by reading.** Nothing was run. Not known: whether the port is open in practice
and on which address; whether a container reaches it; which versions of Crawl4AI do this (the
package's floor is 0.5.0, and the release worktree's environment has none installed); what
Chrome itself now refuses on such a port. It concerns the web tools' saved logins, not the
brokerage session, and only while a profiled scrape runs. No document of the package mentions a
debugging port. It is recorded here as found, and nothing is changed for it.

## 10. Not done in this read

- No endpoint other than the reachability probe was sent from a container on 2026-11-29, and no
  order write should be.
- *Securing Agentic Applications V2* and NIST SP 800-207 were searched for the passages quoted,
  not read whole. ASVS was read from the `5.0/en` folder of its repository as it stood that day.
- Apple's documentation on tying a key's use to a touch, which design C would rest on, was not
  read. Nor was whether a program running as the operator can answer Gate 2's dialog.
- Why a Docker network of its own kept nothing out on 2026-11-29 is still not established.
- § 9 was read, not run.

## Sources

Fetched on 2026-11-30 unless a row says otherwise.

| Source | URL | By |
|---|---|---|
| OWASP MCP guide, landing page | https://genai.owasp.org/resource/a-practical-guide-for-secure-mcp-server-development/ | Firecrawl. The guide's own text is quoted from the PDF archived on 2026-09-14 |
| MCP security best practices | https://modelcontextprotocol.io/docs/tutorials/security/security_best_practices | Firecrawl |
| MCP specification, versioning | https://modelcontextprotocol.io/specification/versioning | Firecrawl |
| MCP specification, Streamable HTTP | https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http | Firecrawl |
| MCP specification, deprecated features | https://modelcontextprotocol.io/specification/2026-07-28/deprecated | Firecrawl |
| OWASP MCP Top 10 | https://owasp.org/www-project-mcp-top-10/ | Firecrawl; its items and commits by the GitHub API |
| OWASP MCP Security Cheat Sheet | https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet.html | Firecrawl; its history by the GitHub API |
| OWASP, *Securing Agentic Applications V2* | https://genai.owasp.org/resource/securing-agentic-applications-v2/ | Firecrawl, the PDF behind the page's Download link |
| OWASP, *Securely Using Third-Party MCP Servers* v1.0 | https://genai.owasp.org/resource/cheatsheet-a-practical-guide-for-securely-using-third-party-mcp-servers-1-0/ | Firecrawl, the PDF behind the page's Download link |
| OWASP ASVS 5.0, chapters V8, V13, V16 | https://github.com/OWASP/ASVS/tree/master/5.0/en | GitHub API |
| CWE-306; CWE-602; CWE-291 | https://cwe.mitre.org/data/definitions/306.html ; https://cwe.mitre.org/data/definitions/602.html ; https://cwe.mitre.org/data/definitions/291.html | Firecrawl. CWE-602's own entry was fetched after the review; until then it was named from CWE-306's |
| NIST SP 800-207 | https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-207.pdf | Firecrawl |
| NIST SP 800-63B-4 | https://pages.nist.gov/800-63-4/sp800-63b.html | Firecrawl |
| NIST SP 800-53 Rev. 5.2.0, the OSCAL catalogue | https://github.com/usnistgov/oscal-content/tree/main/nist.gov/SP800-53/rev5 | GitHub API |
| NIST SP 800-218 (SSDF); NIST SP 800-190 | https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-218.pdf ; https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-190.pdf | Firecrawl, on 2026-11-29 |
| Commission Delegated Regulation (EU) 2018/389 | https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:32018R0389 | Firecrawl |
| OpenSSF OSPS Baseline v2026.08.28 | https://baseline.openssf.org/versions/2026-08-28 | Firecrawl |
| Jupyter Server, security | https://jupyter-server.readthedocs.io/en/latest/operators/security.html | Firecrawl |
| Docker Engine security | https://docs.docker.com/engine/security/ | Firecrawl |
| IBKR Web API: authentication introduction; sessions; FAQ; additional security features; the gateway's limitations; OAuth 1.0a introduction; OAuth 2.0 introduction and registration | https://www.interactivebrokers.com/docs/web-api/authentication/introduction and the pages beside it | plain HTTP, each page's `.md` form |
| Crawl4AI 0.9.2, `browser_manager.py` and `async_configs.py` | the installed package, in the operator's other environment | read on disk |
