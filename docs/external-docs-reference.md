# Official Documentation URLs — All External APIs

> **IBKR relocated their Web API documentation (found 2026-07-25).** Every link below is
> already repointed. The old base — `interactivebrokers.com/campus/ibkr-api-page/cpapi-v1/`,
> a single ~800 KB page — is now a Fern-hosted site at `interactivebrokers.com/docs/web-api/`.
>
> **The old URLs still return HTTP 200.** They redirect to the new Introduction page and drop
> the `#anchor` en route, so a stale deep link looks healthy to a link checker while sending
> the reader to the wrong page. Treat any surviving `cpapi-v1/#…` reference as broken
> regardless of its status code.
>
> **Second move, found 2026-08-11 — the path shape changed too.** The endpoint prefix
> `docs/web-api/web-api-v-1-0-documentation/…` is superseded by `docs/web-api/v1/…`, and the
> WebSocket segment `websockets/` is now `ws/`. 93 links across the living docs and source
> were repointed on 2026-08-11; every target was checked for membership in `llms.txt` before
> rewriting, and then **all 72 unique URLs were live-fetched — 72/72 real**, with a fabricated
> control URL in the same batch returning `# Page Not Found` to show the check could still
> fail. **Zero clickable links on the old prefix remain anywhere in the repo.** The string
> still appears as prose — in this file, in `CLAUDE.md` and in `docs/web-scraper-reference.md`,
> all naming it as superseded — and as real URLs inside `docs/plans/`, a dated record
> deliberately left unrewritten.
>
> **How this one was caught, since a link checker cannot catch it.** `llms.txt` contains 469
> entries and **zero** `web-api-v-1-0-documentation` paths. Appending `.md` returns a real
> page on the `v1/` form (~6,400 B) and a `# Page Not Found` body on the old form (~1,000 B) —
> the same size as a deliberately-fabricated control URL. That control is the point: the
> plain HTML page is JavaScript-rendered, so fetching it returns an empty body for a real page
> and a fabricated one *alike*, which is why the `.md` variant, not the HTML page, is the
> oracle. Never grade one of these URLs on status code or byte count.
>
> Fastest ways to verify a claim against the new site:
>
> | Method | URL |
> |---|---|
> | Clean markdown of any page | append `.md` to the page URL |
> | Full documentation index (469 pages, measured 2026-08-07) | https://www.interactivebrokers.com/docs/web-api/llms.txt |
> | MCP server (Claude Code, Cursor, …) | https://ibkrcampus.com/docs/web-api/_mcp/server — **not available on 2026-10-05**: that host answered HTTP 403 with a Cloudflare error 1000 on every page, and the same path on `www.interactivebrokers.com` answers `{"error":"MCP is disabled for this docs site"}`. Use `.md` and `llms.txt` on `www.interactivebrokers.com` |
>
> **Which host to cite (2026-10-05).** The site is served on two hosts, `www.interactivebrokers.com/docs/…` and
> `ibkrcampus.com/docs/…`, with the same paths; IBKR's own `llms.txt` lists its pages on the second. On 2026-10-05
> `ibkrcampus.com/docs/…` answered HTTP 403 with a Cloudflare error 1000 ("DNS points to prohibited IP") for every page
> tried, while `www.interactivebrokers.com/docs/…` served them. **Cite `www.interactivebrokers.com/docs/…`.** The 189
> links in this repository that used the other host were repointed that day, by path — each target checked by its `.md`
> variant, against `llms.txt`, and beside a fabricated control — and ten of them turned out to carry page names that
> never existed (`contract/contract-rules` for `contract/search-contract-rules`, and nine more in `models.py`); they
> were corrected from the index and each replacement confirmed to name its endpoint. Whether the first host returns is
> not known. Released sections of the CHANGELOG and `docs/audits/` keep the URLs they were written with.
>
> `FirecrawlClient.crawl()` used to return 0 pages on `interactivebrokers.com` — that method was
> removed on 2026-07-30 with the rest of the crawl ladder, and `crawl_site` (the local browser)
> took its job. The advice stands for a different reason: the `.md` / `llms.txt` routes cost
> nothing and cannot be edge-blocked, so never scrape this host at all.

## Verifying a documentation URL before citing it

```mermaid
flowchart TB
    classDef ok fill:#e3f5e8,stroke:#1a7f37,color:#111827
    classDef guard fill:#fff3d6,stroke:#b54708,color:#111827

    Q["A URL you are about to cite"] --> A{"Its PATH is in llms.txt?<br/>compare by path, not by host"}
    A -->|"yes"| REAL["Real. Cite the v1/ form."]
    A -->|"no"| B["Absence proves nothing —<br/>changelog is real and not indexed"]
    B --> C{"Fetch the URL + .md<br/>v1/ prefix only"}
    C -->|"a real body"| REAL
    C -->|"# Page Not Found"| D["firecrawl_search — the one job<br/>the local browser cannot do"]
    CTRL["Every batch carries a fabricated control<br/>URL that must come back Not Found"] -.-> C

    class REAL,D ok
    class A,C,CTRL guard
```

**The control URL is the method, not a nicety.** A check that cannot fail proves nothing — one
that could not once graded 73 of 74 links "broken" on a parser bug, and the fabricated control
is what exposes it. Put one in every batch.

**Three signals look like they answer the question and do not.**

| Signal | Why it cannot decide |
|---|---|
| The **HTML page** | JavaScript-rendered, so a real page and a URL invented on the spot return byte-identical empty output |
| The **HTTP status** | The new site answers 200 for pages that do not exist; old `cpapi-v1` URLs also answer 200, while silently dropping the `#anchor` |
| The **byte size** | A weak proxy at best — `unread-bulletins` is a real page at 576 B, and a `# Page Not Found` body is ~1,000 B |

Only the `.md` body discriminates, and only on the `v1/` prefix — appending `.md` to an
old-prefix URL fails even for a page that genuinely exists.

**IBKR Client Portal API** (`client.py`, `rate_limiter.py`, `claude_tools.py`)

| Topic | URL |
|---|---|
| **Client Portal API reference** (all CP endpoints — cited per-endpoint throughout `client.py`, see `docs/api-reference.md`) | https://www.interactivebrokers.com/docs/web-api/v1/introduction |
| **Pacing limitations** (global 10 req/s + the per-endpoint table; backs `rate_limiter.py`) | https://www.interactivebrokers.com/docs/web-api/v1/pacing-limitations |
| **Web API changelog** (field/behavior changes, e.g. Dec 2025 snapshot fields, May 2025 FUT/FOP `manualIndicator`/`extOperator` requirement) | https://www.interactivebrokers.com/docs/web-api/changelog |
| **Orders / modify / cancel** (two-call pattern, field names) | https://www.interactivebrokers.com/campus/trading-lessons/request-modify-orders/ |
| **GTC order lifecycle** (quarter-end auto-cancel behavior) | https://www.interactivebrokers.com/campus/trading-lessons/mosaic-good-till-cancelled-gtc-order-type/ |
| **IBKR Campus** (general) | https://www.interactivebrokers.com/campus/ibkr-api-page/ |
| **Historical market data limitations** (TWS API — 50 concurrent request cap, BID_ASK 2x weighting) | https://interactivebrokers.github.io/tws-api/historical_limitations.html |

**IBKR Flex Web Service** (`flex_query.py`)

| Topic | URL |
|---|---|
| **Flex Web Service setup** (endpoints, params, headers) | https://www.ibkrguides.com/clientportal/performanceandstatements/flex3.htm |
| **Flex Web Service error codes** (20 official codes — 1001, 1003-1021, no 1002 — last updated 2025-08-18, re-verified live 2026-07-14; `flex_query.py`'s `_FLEX_ERROR_CODES` carries a 21st entry, 1025, explicitly commented as observed in practice but not in this official table) | https://www.ibkrguides.com/clientportal/performanceandstatements/flex3error.htm |
| **Enable Flex Web Service** (one-time token + query setup) | https://www.ibkrguides.com/clientportal/performanceandstatements/flex-web-service.htm |
| **Configure Flex with AI** (natural-language Flex Query builder, last updated 2026-05-07) | https://www.ibkrguides.com/clientportal/configure-flex-with-ai.htm |
| **Flex Queries — landing page** (navigation index only: Run/Create/Edit Flex Query links, delivery settings, 4-year retention note — live-fetched 2026-07-14; kept as a general Flex-Queries pointer, no longer cited as the source for the "all trade origins" claim below; institutional equivalent at `orgportal/performanceandstatements/flex.htm` if this package ever needs to support orgportal accounts) | https://www.ibkrguides.com/clientportal/performanceandstatements/flex.htm |
| **Activity Statements** (account-level reports, not per-platform logs — backs `flex_query.py`'s "What Flex covers" claim) | https://www.interactivebrokers.com/campus/glossary-terms/activity-statements/ |
| **Statement cutoff times** (what a day's statement *includes*: commodities 5:15 PM EST, securities 8:20 PM EST, IB-JP ~6:00 AM ET; no retrieval time is published — `store.newest_statement_day` rests on this page plus the measured `toDate`s) | https://www.ibkrguides.com/clientportal/performanceandstatements/statements.htm |

**Citation fix (2026-07-14):** `flex_query.py`'s "## What Flex covers" docstring (and two copies
of the same claim in `claude_tools.py`) previously cited the orgportal landing page above as
`Source:` for "all trade origins are included (CP API, mobile app, TWS, web portal)." Live-fetching
that URL showed it's only a generic navigation index page — it never made an origin-completeness
claim, so the citation didn't back the text next to it. Reworded the claim to what's actually
sourced (Activity Statements are account-level reports, not per-platform logs — confirmed by the
Activity Statements glossary page above) and re-pointed `Source:` to that page; the specific
enumeration of origins (CP API, mobile, TWS, web portal) is attributed to this repo's own
separately-verified claim instead (`get_trades()`'s "Origin coverage — verified live 2026-07-06"
note in `client.py`), not re-presented as independently sourced from the glossary page.

**IBKR WebSocket Streaming** (`streaming.py`)

| Topic | URL |
|---|---|
| **WebSocket API reference** (connection, subscriptions, message format — also covers market-data `smd`/`umd` subscriptions, which IBKR does not document under a separate anchor) | https://www.interactivebrokers.com/docs/web-api/v1/ws/introduction |
| **Trades subscription** (`str`/`utr`, execution fields) | https://www.interactivebrokers.com/docs/web-api/v1/ws/order-position-operations/request-trades-data |
| **P&L subscription** (`spl`/`upl`, account P&L fields) | https://www.interactivebrokers.com/docs/web-api/v1/ws/order-position-operations/request-profit-loss |
| **Authentication status** (`sts`, unsolicited — "when initially connecting" and on every change; `connect()` returns only after it reports `authenticated: true`) | https://www.interactivebrokers.com/docs/web-api/v1/ws/unsolicited-messages/authentication-status |
| **System connection messages** (`system`: the username on connect, then a heartbeat every 10 s) | https://www.interactivebrokers.com/docs/web-api/v1/ws/unsolicited-messages/system-connection-messages |
| **Send a topic** (IBKR's own example sleeps 3 s after the open before its first topic) | https://www.interactivebrokers.com/docs/web-api/v1/ws/connection-guide/send-a-websocket-topic |
| **Which topics need a brokerage session** (`str`, `smd`, `act`, `sts` do; `spl`, `system` do not) | https://www.interactivebrokers.com/docs/web-api/v1/ws/introduction |

**Google Drive API v3** (`cache.py`)

| Topic | URL |
|---|---|
| **Drive API v3 reference** (files, upload, download; `cache.py` also cites the `files.list` sub-page directly) | https://developers.google.com/drive/api/reference/rest/v3 , https://developers.google.com/drive/api/reference/rest/v3/files/list |
| **Python quickstart** (OAuth flow, `InstalledAppFlow`) | https://developers.google.com/drive/api/quickstart/python |
| **OAuth2 credentials** (token refresh, scopes) | https://google-auth.readthedocs.io/en/stable/reference/google.oauth2.credentials.html |

**macOS LocalAuthentication** (`human_auth.py` — Gate 1) **and AppleScript** (`order_confirm.py` — Gate 2)

| Topic | URL |
|---|---|
| **LAPolicy reference** (biometric policy constants, incl. `LAPolicyDeviceOwnerAuthentication`) | https://developer.apple.com/documentation/localauthentication/lapolicy |
| **evaluatePolicy** (method, error codes) | https://developer.apple.com/documentation/localauthentication/lacontext/evaluatepolicy(_:localizedreason:reply:) |
| **AppleScript `display dialog`** (Gate 2's visual confirmation mechanism) | https://developer.apple.com/library/archive/documentation/AppleScript/Conceptual/AppleScriptLangGuide/reference/ASLR_cmds.html |

`human_auth.py` itself has no inline `Source:` comment citing these — the two URLs above are the
correct canonical references for `LAPolicyDeviceOwnerAuthentication` and the pyobjc-bound
`evaluatePolicy_localizedReason_reply_` it calls, but that mapping currently lives only here,
not in the code.

**Anthropic API** (`claude_tools.py`)

| Topic | URL |
|---|---|
| **Tool use** (schema conventions `TOOL_DEFINITIONS` follows) | https://platform.claude.com/docs/en/docs/build-with-claude/tool-use |
| **Messages API** (request/response shape `ClaudeToolkit.execute()` is designed around) | https://platform.claude.com/docs/en/api/messages |

`docs.anthropic.com` now 301-redirects to `platform.claude.com` for both pages above
(re-verified live 2026-07-14) — updated to the new canonical domain.

**Web Scraping — Firecrawl + Crawl4AI local** (`web_scraper.py`, `local_browser.py`)

| Topic | URL |
|---|---|
| **Firecrawl API reference — v1** (`web_scraper.py`'s `BASE_URL` is `https://api.firecrawl.dev/v1`; **it calls only `POST /v1/search`** — the `/v1/crawl` + `GET /v1/crawl/{id}` pair went with `FirecrawlClient.crawl()` on 2026-07-30, and this row still listed them until 2026-09-17; the two crawl links are kept as the record of what was once called, and it never calls `/v1/scrape`. The bare `docs.firecrawl.dev/api-reference/endpoint/...` paths now render **v2** docs — use the `/v1/...`-prefixed paths below, re-verified live 2026-07-14, to match what this repo actually targets) | https://docs.firecrawl.dev/v1/api-reference/endpoint/search , https://docs.firecrawl.dev/v1/api-reference/endpoint/crawl-post , https://docs.firecrawl.dev/v1/api-reference/endpoint/crawl-get |
| **Crawl4AI docs — home** (OSS library — the local browser behind `fetch_page`, `crawl_site` and `search_site`; "rung 2" until 2026-07-30, when the ladder went. No built-in confidence score on the Firecrawl side — confirmed 2026-06-30. Site is labelled **v0.9.x**, matching PyPI 0.9.2) | https://docs.crawl4ai.com/ |
| **Crawl4AI — `llms-full.txt`** (243,158 B of `text/plain`. **Start here** for any OSS-library question. The same directory holds 13 modular topic files — `simple_crawling`, `config_objects`, `deep_crawling`, `extraction-llm`, `extraction-no-llm`, `docker`, `installation`, `cli`, `url_seeder`, `multi_urls_crawling`, `http_based_crawler_strategy`, `deep_crawl_advanced_filters_scorers` — plus `diagrams/` variants; mirrored in the repo under `docs/md_v2/assets/llm.txt/`) | https://docs.crawl4ai.com/assets/llm.txt/txt/llms-full.txt |
| **Crawl4AI — complete SDK reference** (same material as `llms-full.txt` but served as ~988 KB of HTML, not plain text — prefer the file above) | https://docs.crawl4ai.com/complete-sdk-reference/ |
| **Crawl4AI — docs sitemap** (the machine-readable index: 87 pages) | https://docs.crawl4ai.com/sitemap.xml |
| **Crawl4AI identity-based crawling** (`BrowserProfiler`, `BrowserConfig(use_managed_browser, user_data_dir)`) | https://docs.crawl4ai.com/advanced/identity-based-crawling/ |
| **Crawl4AI anti-bot / fallback, undetected browser, proxy & security** (section index. ⚠️ **Returns HTTP 403 to an automated browser — verified 2026-08-11.** Its child pages below serve fine; go straight to them, or open the index in a normal browser) | https://docs.crawl4ai.com/advanced/ |
| **Crawl4AI undetected browser** (the three anti-bot tiers — regular / `enable_stealth` / `UndetectedAdapter` — and the vendor's progressive-enhancement advice. Names **Cloudflare and DataDome** explicitly. **This project stops at tier 1 by choice**; see `web-scraping-methodology.md` §3, which is careful to call that a scope decision rather than an impossibility. Also the source of `headless=False  # Better for avoiding detection`, which independently corroborates the 2026-07-30 FT measurement without explaining it) | https://docs.crawl4ai.com/advanced/undetected-browser/ |
| **Crawl4AI anti-bot detection & retries** (`proxy_config`, `max_retries`, `fallback_fetch_function` on `CrawlerRunConfig`; block detection keyed on *structural* HTML markers rather than keywords, covering 403/429 short bodies, Cloudflare "Just a moment", Akamai, PerimeterX, captcha injection, Imperva/Sucuri. **We use none of it** — `assess_quality` predates it. Read before adding any retry logic) | https://docs.crawl4ai.com/advanced/anti-bot-and-fallback/ |
| **Crawl4AI installation** (`crawl4ai-setup` post-install step) | https://docs.crawl4ai.com/core/installation/ |
| **Crawl4AI CHANGELOG** (confirms `BrowserProfiler`'s introduction — see below) | https://github.com/unclecode/crawl4ai/blob/main/CHANGELOG.md |
| **Crawl4AI migration guides** (webscraping-strategy, and table extraction v0.7.3. **Neither affects this repo** — `local_browser.py` uses only `AsyncWebCrawler`, `BrowserConfig` and `BrowserProfiler`, none of the migrated APIs. Checked 2026-07-28 so a future reader need not re-check) | https://docs.crawl4ai.com/migration/webscraping-strategy-migration/ , https://docs.crawl4ai.com/migration/table_extraction_v073/ |

⚠️ **Four products share the name "Crawl4AI".** Only the first is used here: the **OSS
library** (PyPI `crawl4ai`, behind `fetch_page`, `crawl_site` and `search_site`). The others are **Crawl4AI Cloud**
(`api.crawl4ai.com`, a hosted credit-billed REST API), **`crawl4ai-cloud-sdk`** (PyPI, the
vendor's client for it), and the **`janbuchar/crawl4ai` Apify Actor**. Cloud was built and
then removed on 2026-07-28 — see §5.1 of `docs/web-scraper-reference.md` for why, and for
the API facts learned before it went, which are recorded there rather than here because
nothing in this repo calls that API any more.

`crawl4ai>=0.5.0` is a hard floor, verified against the published wheels on PyPI
(2026-06-30): `BrowserProfiler` does not exist in the 0.4.x series (checked 0.4.248,
the newest 0.4.x release) — it was introduced in 0.5.0. `crawl4ai<0.5.0` will import
successfully but raise `Crawl4AIUnavailableError` with a misleading "not installed"
message when `create_profile()` is actually called, since that message is only
generated from an `ImportError` on `BrowserProfiler`. Confirmed 2026-07-14 (follow-up
plan Task 5) against Crawl4AI's own CHANGELOG (fetched via `FirecrawlClient.crawl()`
from `raw.githubusercontent.com/unclecode/crawl4ai/main/CHANGELOG.md`): the entry for
**Version 0.5.0 (2025-03-02)** lists under "Added" — `*(profiles)* Add BrowserProfiler
class for dedicated browser profile management` — matching the PyPI-wheel finding
exactly and dating the introduction precisely.

**Security baselines** (`SECURITY.md`, `docs/security-architecture.md`, `mcp_server.py`)

| Topic | URL |
|---|---|
| **OWASP GenAI Security Project — *A Practical Guide for Secure MCP Server Development*, v1.0, February 2026** (the principal external security baseline since 2026-09-14; the guide is the PDF behind the page's *Download* link — retrieved in full with Firecrawl on 2026-09-14, 8 sections + a minimum-bar checklist; mapped item by item in `docs/audits/owasp-mcp-guide-applicability-2026-09-14.md`) | https://genai.owasp.org/resource/a-practical-guide-for-secure-mcp-server-development/ |
| **MCP security best practices** (supporting, protocol-specific reference — a companion to the MCP Authorization spec; served as the `2026-07-28` revision on 2026-09-14, in which *Session Hijacking* became *State Handle Hijacking* and *Scope Minimization* concerns OAuth token scopes; cited here only for SSRF and local-server hardening) | https://modelcontextprotocol.io/docs/tutorials/security/security_best_practices |
| **MCP transports specification — security rules** (Origin validation MUST; loopback bind SHOULD; authentication SHOULD — the requirements behind `build_sse_app`). The current revision is `2026-07-28`, where the three rules stand on the Streamable HTTP page under "Security & Endpoint" and are stated for that transport; this row pointed at the `2025-06-18` revision's "Security Warning" until 2026-11-30 | https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http |
| **MCP specification — deprecated features** (lists the HTTP+SSE transport, the one behind `--transport sse`, as deprecated since `2025-03-26`, migration path Streamable HTTP; the transport's page says existing implementations SHOULD migrate; noted 2026-11-30, not done, no replacement decided) | https://modelcontextprotocol.io/specification/2026-07-28/deprecated |
| **OWASP Cheat Sheet Series — *MCP Security Cheat Sheet*** (first published 2026-03-02, last changed 2026-11-25; found 2026-11-30 and read that day against the whole package, bullet by bullet: `docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`; whether it becomes a baseline is not decided) | https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet.html |
| **OWASP GenAI Security Project — *Securing Agentic Applications V2*** (v2.0, October 2026; found 2026-11-30, searched for its passages on isolation and on the caller's authentication, not read whole; not a baseline) | https://genai.owasp.org/resource/securing-agentic-applications-v2/ |
| **OWASP GenAI Security Project — *A Practical Guide for Securely Using Third-Party MCP Servers*** (v1.0, October 2025; found 2026-11-30, read for one sentence on Docker containers and the host's network, which the measurement of 2026-11-29 does not bear out; not a baseline) | https://genai.owasp.org/resource/cheatsheet-a-practical-guide-for-securely-using-third-party-mcp-servers-1-0/ |
| **OpenSSF — *Open Source Project Security Baseline*** (v2026.08.28; found 2026-11-30, read for three controls on security assessment and on publishing vulnerabilities, which apply from its level 2; the package has not been read against it) | https://baseline.openssf.org/versions/2026-08-28 |
| **IBKR Web API — authentication methods** (of its three methods the pages list the gateway alone for individual accounts; OAuth 1.0a and 2.0 are listed for other account types; the page of additional security features describes the Pre-Trade Compliance restriction that blocks a user from placing orders, with two statements of who has it; read 2026-11-30) | https://www.interactivebrokers.com/docs/web-api/authentication/introduction |

**Checking the principal baseline again.** OWASP can change the guide without changing its
address, so each check is recorded as a row below and the next one has something exact to
compare with. The steps, as made on 2026-12-08:

1. Scrape the guide's page (the first URL in the table above) with Firecrawl and the
   subscription's key: `firecrawl scrape <URL> -f markdown,links`. In the same batch scrape a
   made-up address on the same site. It must come back 404, "Page not found"; if it does not,
   the check proves nothing.
2. Compare three things with the last row below: the date under the title, the *Download* link,
   and the `tmstv` stamp on that link.
3. Scrape the PDF behind the *Download* link, `firecrawl scrape <link>`, and read the version
   and the date printed on its first page.
4. Look for a newer guide under another address: OWASP's own search,
   `https://genai.owasp.org/?s=MCP`.
5. If all of it is as in the last row: add a row, add each retrieval to
   `docs/audits/audit-evidence/scrapes/manifest.json` (time, method, bytes, SHA-256), and stop.
6. If anything differs: archive the new copy beside the old one, compare the two texts by
   their words (the PDF parser's markup changes from one date to the next, so the bytes always
   differ), read every row of `docs/audits/owasp-mcp-guide-applicability-2026-09-14.md` against
   what changed, and record the result there as a dated addendum. The rows of that document
   are never rewritten.

| Checked | Page date | *Download* link and stamp | Printed in the PDF | Result | Record |
|---|---|---|---|---|---|
| 2026-09-14 | February 16, 2026 | `/download/52676/?tmstv=1771286427` | Version 1.0, February, 2026 | Retrieved in full and archived | the applicability document, its table of sources |
| 2026-11-30 | February 16, 2026 | the same | not fetched | The page is unchanged | that document's addendum of 2026-11-30 |
| 2026-12-08 | February 16, 2026 | the same | Version 1.0, February, 2026 | Unchanged: the same words as the archived copy, apart from how the parser renders them; OWASP's search lists no newer guide for building MCP servers. The PDF itself, downloaded directly, is 637,801 bytes, 17 pages, SHA-256 `e0681dc7f64074f9dfceedda90533cf6db1cc3566508d28f77c69cc3cc2307b0` | that document's addendum of 2026-12-08 |

---

## Missing URLs / known gaps (live-verification pass, 2026-07-14)

Pages this repo's citations point at, or should plausibly point at, but that this pass could not
fully resolve — listed for a future pass rather than guessed at now:

- **A clientportal-scoped Flex Queries overview page — resolved 2026-07-14 (follow-up plan
  Task 4).** `https://www.ibkrguides.com/clientportal/performanceandstatements/flex.htm` exists
  (HTTP 200, fetched via `FirecrawlClient.crawl()`) and is the exact retail-portal equivalent of
  the orgportal page previously cited: identical structure and prose (same "Instructions", "About
  Flex Queries", "Additional Resources" sections and last-updated date), with only the sub-page
  links (`clientportal/...` vs `orgportal/...`) and the institutional-specific "Proprietary
  Interface"/"Proprietary Trading Groups" resource links (present on the orgportal page, replaced
  by "Client Portal" resource links on this one) differing. Since `ibkr_core_mcp` talks to
  individual brokerage accounts via the CP API (not institutional orgportal accounts), the
  clientportal page is the better fit and now **replaces** the orgportal row above for consistency
  with every other Flex citation in this table — both pages carry equivalent information, so
  listing both was judged unnecessary.
- **An official IBKR page that explicitly enumerates "Activity Statements include trades placed
  via CP API, mobile, TWS, and web portal."** The Activity Statements glossary page (line 20)
  confirms statements are account-level (not per-platform), but no single fetched page spells out
  all four origins together for Flex specifically — the enumeration currently rests on this
  repo's own live-verified `get_trades()` observation, not an IBKR citation. See the "Citation
  fix" note above.

  **Follow-up search, still empty (2026-07-14, follow-up plan Task 3):** re-searched specifically
  for this enumeration via `FirecrawlClient.search()` (the same sanctioned method
  `ClaudeToolkit.firecrawl_search` wraps), using these query phrasings:
  - "IBKR Flex Activity Statement all order origins TWS mobile API"
  - "Interactive Brokers Activity Statement trade origin completeness"
  - "Interactive Brokers Flex Query includes trades from all trading platforms"
  - "IBKR Activity Statement CP API mobile TWS web portal trades included"
  - "IBKR trade confirmation report all order entry platforms consolidated"
  - "Interactive Brokers statements reflect trades regardless of order entry method"
  - "IBKR API trades endpoint origin mobile TWS web CP API"
  - "Interactive Brokers Client Portal API trades vs TWS mobile consolidated reporting"

  Fetched full markdown (via `FirecrawlClient.crawl()`) of every plausible result:
  - `interactivebrokers.com/campus/ibkr-api-page/flex-web-service/` (Flex Web Service page)
  - `interactivebrokers.com/campus/glossary-terms/activity-flex-query/`
  - `interactivebrokers.com/campus/glossary-terms/trade-confirmation-flex-query/`
  - `interactivebrokers.com/campus/glossary-terms/default-trades-flex-query/`
  - `interactivebrokers.com/campus/glossary-terms/statement-type/`
  - `interactivebrokers.com/campus/glossary-terms/trade-confirmation-report/` (glossary
    definition, distinct from the instructions page below)
  - `ibkrguides.com/orgportal/performanceandstatements/typestatement.htm` ("Types of Statements")
  - `ibkrguides.com/orgportal/performanceandstatements/activityflex.htm` ("Create an Activity
    Flex Query")
  - `ibkrguides.com/orgportal/performanceandstatements/tradeflex.htm` ("Trade Confirmation Flex
    Queries")
  - `ibkrguides.com/adminportal/performanceandstatements/runtradeconfirm.htm` ("Trade
    Confirmation Report" — step-by-step run instructions, distinct from the glossary entry above)
  - `interactivebrokers.com/campus/trading-lessons/client-portal-reporting/` ("Reporting Tools"
    trading lesson)
  - `interactivebrokers.ie/en/whyib/reporting.php` (reporting overview)
  - `interactivebrokers.com/webinars/Statements_Trade_Confirmations.pdf` (older webinar deck —
    its closest hit, "Trade Confirmation Reports: intraday trade confirmations for all orders,"
    says "all orders" but never names CP API, mobile, TWS, or web portal, and the deck predates
    the CP API entirely: no `API`, `TWS`, or `platform` keyword occurs anywhere in its text)

  None of the above enumerate the four origins together. Conclusion unchanged — see the parent
  bullet and the "Citation fix" note above; no citation was replaced with a guessed URL.
- **`docs.firecrawl.dev/v1/api-reference/endpoint/scrape`** — not fetched (code never calls
  `/v1/scrape`, so not needed for verification), but would complete the picture if ever added as a
  contrast citation explaining why this repo doesn't use it.
- **Re-tested 2026-07-14 (follow-up plan Task 1, `docs/plans/archive/docs/2026-07-14-doc-improvement-upgraded-scraper-plan.md`)
  through the upgraded `ClaudeToolkit.firecrawl_crawl`** (retry-with-backoff and the Drive
  read-cache were both exercised — the latter via `get_cached_crawl`'s pre-check on every call, the
  former by an observed `HTTP 429` on one call that retried and succeeded moments later. Crawl4AI
  fallback was *available* but not shown to have fired: its loop only runs over pages `crawl()`
  actually returned, which was empty for 4 of the 5 URLs, and for the one URL that did succeed
  (`platform.claude.com/docs/en/api/messages`) the tool output had no
  `"Crawl4AI fallback used for N page(s)..."` line — the large real-markdown yield suggests
  Firecrawl's own result was already complete and `assess_quality` never routed it to fallback;
  `max_pages=1` throughout), the "likely JS-rendered" guess above was wrong — the retry/cache
  upgrade didn't touch the actual cause, and it isn't JS rendering. `crawl()`'s poll loop
  (in `web_scraper.py` at the time; **`FirecrawlClient.crawl` was deleted in the 2026-07-30
  rewrite, so this reference no longer resolves — kept because the reasoning below still
  explains how the root causes were established**) never surfaced Firecrawl's internal
  `total`/`completed` job-progress fields to its caller, only the final page list, so those
  weren't usable as sanctioned evidence —
  root cause for each URL below was instead confirmed with a plain, non-Firecrawl HTTP check
  (`curl -I -L` for redirects, a plain fetch of `robots.txt`) to find where the URL actually leads,
  then that destination was re-confirmed as fetchable via `ClaudeToolkit.firecrawl_crawl` itself
  (sanctioned, no raw Firecrawl API calls):
  - `developers.google.com/drive/api/reference/rest/v3/files/list` and
    `developers.google.com/drive/api/quickstart/python` — `curl -I -L` shows both return `HTTP 301`
    with `Location: /workspace/drive/api/...`, i.e. both permanently redirect to a
    `developers.google.com/workspace/drive/api/...` path (Google's Workspace-docs migration;
    confirmed live 2026-07-14). `ClaudeToolkit.firecrawl_crawl` still returns 0 pages for the
    pre-redirect seed URL, but called directly on the post-redirect URLs
    (`.../workspace/drive/api/reference/rest/v3/files/list` and
    `.../workspace/drive/api/quickstart/python`) it reports `"Crawl complete: saved 1 page(s) from
    {url} to Drive."` for both (verified live 2026-07-14). The doc citations above still point at
    the pre-redirect URLs deliberately — they're not broken links (a browser or `WebFetch` follows
    the redirect fine) — but `FirecrawlClient.crawl()` cannot resolve them without either following
    the redirect itself before calling `/v1/crawl`, or being pointed at the canonical post-redirect
    URL.
  - `google-auth.readthedocs.io/en/stable/reference/google.oauth2.credentials.html` — a plain fetch
    of `google-auth.readthedocs.io/robots.txt` shows an explicit `Disallow: /en/stable/` line (and
    `/en/master/`, both marked "Hidden version"; confirmed live 2026-07-14). `ClaudeToolkit.firecrawl_crawl`
    still returns 0 pages for this URL. The equivalent un-disallowed path,
    `google-auth.readthedocs.io/en/latest/reference/google.oauth2.credentials.html` (not matched by
    any `Disallow` rule), returns `"Crawl complete: saved 1 page(s) from {url} to Drive."` via the
    same sanctioned call (verified live 2026-07-14) — same underlying content, no robots block.
    This is a genuine, working robots.txt restriction, not a bug in this repo's code; `WebFetch`
    doesn't honor `robots.txt` the same way, which is why it got content anyway last pass.
  - `platform.claude.com/docs/en/docs/build-with-claude/tool-use` — `curl -I -L` shows two chained
    `HTTP 307` redirects (`/docs/en/docs/build-with-claude/tool-use` →
    `/docs/en/build-with-claude/tool-use` → `/docs/en/agents-and-tools/tool-use/overview`; confirmed
    live 2026-07-14), same out-of-scope-redirect cause as the Drive URLs above. Called directly on
    the final `/docs/en/agents-and-tools/tool-use/overview` target, `ClaudeToolkit.firecrawl_crawl`
    reports `"Crawl complete: saved 1 page(s) from {url} to Drive."` (verified live 2026-07-14);
    its content (tool-use overview, schema/round-trip conventions) matches this repo's existing
    citation description — no doc change needed. The pre-redirect URL cited above is still correct
    to keep citing (it's a working, permanent redirect for a browser or `WebFetch`), just not
    resolvable by `FirecrawlClient.crawl()` as-is.
  - `platform.claude.com/docs/en/api/messages` — **now succeeds directly**: `curl -I -L` shows a
    plain `HTTP 200`, no redirect involved. `ClaudeToolkit.firecrawl_crawl` returned
    `"Crawl complete: saved 1 page(s) from {url} to Drive."` (~1.39MB of real markdown, verified
    live 2026-07-14); content is the Messages API schema reference, consistent with the existing
    citation's description — no discrepancy found.

  Net: of the original 5, 1 now succeeds outright (Messages API — no redirect to trip over) and the
  other 4 have a confirmed, specific cause (redirect-scope or robots.txt), not a vague JS-rendering
  guess. None of these are addressed by the retry-with-backoff/Drive-cache upgrade, since none of
  them were rate-limit or repeat-fetch problems — fixing the redirect-scope gap (if ever prioritized)
  would mean either following the seed URL's redirect chain before calling `/v1/crawl`, or having
  callers pass the canonical post-redirect URL directly; the robots.txt block is not something to
  "fix" at all — it's a real crawling restriction to respect, not this repo's error.

**Resolved 2026-07-14 (follow-up plan Task 2):** `FirecrawlClient.crawl()`'s poll loop previously
never followed the `next` pagination cursor Firecrawl's `GET /crawl/{id}` response includes for
crawls whose completed result exceeds 10MB, silently truncating large crawls to the first chunk
despite the method's own "returns all pages collected" docstring claim. Fixed via TDD, bounded by
a chunk cap, a seen-URL cycle guard, and the caller's own `timeout_s` deadline.
