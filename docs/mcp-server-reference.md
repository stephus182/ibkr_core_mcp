# MCP Server — Full Reference

`ibkr_core_mcp` ships a built-in MCP server exposing 46 tools and 4 resources.
Any MCP-compatible client — Claude Desktop, a custom chatbot, a dashboard, or an
ML pipeline — connects without requiring the `anthropic` SDK.

## Install

```bash
pip install "ibkr_core_mcp[server]"
```

## stdio — Claude Desktop

```bash
python -m ibkr_core_mcp.mcp_server
```

Claude Desktop config (`~/Library/Application Support/Claude/claude_desktop_config.json`):
```json
{
  "mcpServers": {
    "ibkr": {
      "command": "/path/to/.venv/bin/python",
      "args": ["-m", "ibkr_core_mcp.mcp_server"],
      "env": {
        "IBKR_GATEWAY_URL": "https://localhost:5055/v1/api",
        "GOOGLE_DRIVE_FOLDER_ID": "...",
        "IBKR_SQLITE_PATH": "~/.ibkr_core/store.db",
        "GDRIVE_TOKEN_FILE": "~/.ibkr_core/token_core_dedicated.json",
        "GDRIVE_CREDENTIALS_FILE": "~/.ibkr_core/credentials_core_dedicated.json"
      }
    }
  }
}
```

**One IP, one rate budget — and the server is one of the processes.** The server paces its own
IBKR requests against IBKR's published per-endpoint limits, but that budget is per process and
IBKR's limit is per IP: a script or a test run against the same gateway while the server is up
shares the limit without sharing the pacer, and breaking it earns HTTP 429 plus a fifteen-minute
penalty box on the IP for every endpoint — all 46 tools included. Details and the practical rule:
[`gateway-auth-reference.md`](gateway-auth-reference.md) § Rate limits.

### What the server writes where (2026-11-30)

- **While the stdio transport runs, standard output carries protocol messages only.**
  Anything else written to standard output then, by this package, a library it loads or a
  child process, is sent to standard error instead. Not covered: start-up before the
  transport and shutdown after it (by reading, nothing of this package prints there);
  output a library had buffered before the transport started; a write to `sys.__stdout__`
  during the transport, which reaches the client when the process ends; and a server started
  with standard error closed, where nothing is redirected (those three measured).
- **Standard error carries the package's warnings and errors**, one line each
  (`time LEVEL logger: message`), scrubbed of secrets and of the home directory, with no
  traceback. (One exception: a record whose own formatting fails is reported raw by Python's
  logging, on several lines; no such call is known in the package.) A fired price alert is
  one of these lines. Informational records are not
  written. What becomes of a server's standard error is the client's choice: by the
  specification it "**MAY** capture, forward, or ignore" it.
- **Google Drive must be signed in beforehand.** A tool that reads the Drive cache and finds
  no usable token answers `Google Drive is not signed in on this machine` and names the
  command to run in a terminal: `python -m ibkr_core_mcp.gdrive_auth`. Run it with the same
  `GDRIVE_TOKEN_FILE` and `GDRIVE_CREDENTIALS_FILE` the server has. The command takes each
  from its own environment first, then from the `.env` that `--env-file <path>` names (or the
  one it finds by search), then the defaults; a server configured in a client's `env` block,
  as above, needs the two exported in that terminal or written to a `.env` given with
  `--env-file`. Otherwise it signs in to another token file. `crawl_site` and the Flex sync's
  backup line carry the same error's text; `firecrawl_search` notes only that its Drive
  snapshot failed. The server never opens a browser for it. Python prints a `RuntimeWarning`
  (`'ibkr_core_mcp.gdrive_auth' found in sys.modules …`) before the command starts: the
  package imports that module before running it as the command, and the warning is harmless.

## HTTP/SSE — dashboard and chatbots

```bash
# No live push (ibkr://pnl/live resource stays empty; the 46 tools are unaffected)
python -m ibkr_core_mcp.mcp_server --transport sse --port 5174

# With WebSocket live quotes and price alerts
python -m ibkr_core_mcp.mcp_server --transport sse --port 5174 --stream
```

The server binds to `127.0.0.1` only — never exposed to external networks.
Connect MCP clients to `http://localhost:5174/sse`.

## Tools (46)

All 44 `ClaudeToolkit` tools plus:
- `add_price_alert` — register a threshold alert (persisted to SQLite)
- `get_price_alerts` — list active or all alerts

`delete_cache` is listed and refused: since 2.2.0 it runs only on the approval of a host's
approver, and this server has none (`SECURITY.md` § Capability declarations).

## Resources

| URI | Content |
|---|---|
| `ibkr://accounts` | All IBKR accounts |
| `ibkr://positions/current` | Current positions for primary account |
| `ibkr://trades/recent` | The 100 newest statement executions (Flex, T+1), in the legacy key set plus `trade_date` |
| `ibkr://pnl/live` | Latest account P&L snapshot (WebSocket `spl` topic, `--stream` only) |

### How `--stream` drives alerts

The stream loop reconciles its market-data subscriptions against the active alert rows —
before the listen loop starts, and again on every message it receives, whatever the type.
Both matter:

- **Before the loop**, because a `LiveQuote` is parsed only from an `smd+` frame and the
  gateway sends `smd+` only after an `smd+{conid}` subscription. Until 2026-09-16 the
  reconcile lived *inside* the `LiveQuote` branch, so no subscription meant no quote and no
  quote meant no subscription — every price alert was silently dead under `--stream`. The
  only subscriptions made up front are executions and P&L, neither of which is a quote.
  (The programmatic example below never had this problem: it subscribes before it listens.)
- **On every message**, so an alert added while the server is running is picked up by the
  next tick rather than only by a quote for a contract nobody is watching yet. P&L ticks
  alone are enough to drive it.

A triggered or deleted alert releases its subscription, so a long-lived server does not
accumulate stale ones.

## Price alerts (programmatic)

```python
import asyncio
from ibkr_core_mcp import Config, IBKRWebSocket, AlertManager, SQLiteStore
from ibkr_core_mcp.auth import BrowserCookieAuth
import requests

async def main():
    cfg = Config.from_env()
    store = SQLiteStore(cfg)

    session = requests.Session()
    BrowserCookieAuth().apply(session)
    cookie = session.headers.get("Cookie", "")

    ws = IBKRWebSocket(cfg.gateway_url, cookie)
    await ws.connect()
    await ws.subscribe(265598)  # AAPL conid

    store.add_alert(265598, "AAPL", 185.0, "above")
    manager = AlertManager(store)

    async for quote in ws.listen():
        for alert in manager.check_quote(quote):
            print(f"ALERT: {alert['symbol']} hit {alert['threshold']}")

asyncio.run(main())
```

## TradingView integration

`tradingview-mcp` (MIT, Node.js) connects to TradingView Desktop via Chrome
DevTools Protocol and exposes 78 tools: chart reading, PineScript injection,
drawings, and replay. Run it alongside ibkr-core-mcp so Claude can read live
charts and query your IBKR account in the same conversation:

```json
{
  "mcpServers": {
    "ibkr":        { "command": "python", "args": ["-m", "ibkr_core_mcp.mcp_server"], "env": { "..." : "..." } },
    "tradingview": { "command": "npx",    "args": ["-y", "tradingview-mcp"] }
  }
}
```

See: https://github.com/tradesdontlie/tradingview-mcp


---

## SSE transport security (2026-09-13)

`--transport sse` binds `127.0.0.1` and, since 2026-09-13, validates `Host` and `Origin` through
the MCP SDK's `TransportSecuritySettings` (loopback on any port). Without those settings the SDK
disables its DNS-rebinding protection, which would let a web page in the operator's browser
drive every tool once its DNS answer flipped to 127.0.0.1. A foreign `Host` receives 421, a
foreign `Origin` 403, and loopback passes with or without a port; `tests/security/test_transport_security.py`
exercises all three. Detail: `SECURITY.md` § MCP Transports.

## SSE bearer token (2026-09-14)

Host/Origin validation keeps out the browser and the LAN, not another process on the machine —
which needs no DNS trick, just the port. Every SSE request must therefore present this launch's
bearer token:

```bash
python -m ibkr_core_mcp.mcp_server --transport sse --port 5174
# ibkr-core-mcp: SSE token for this launch written to ~/.ibkr_core/mcp_sse_token — clients
#   send it in the Authorization header, scheme Bearer. It is replaced on every launch.
```

The token is a fresh `secrets.token_urlsafe(32)` per launch, written 0600 and never printed.
A client reads the file and sends the header:

```python
from mcp.client.sse import sse_client

token = (Path.home() / ".ibkr_core" / "mcp_sse_token").read_text().strip()
async with sse_client("http://localhost:5174/sse", headers={"Authorization": f"Bearer {token}"}) as (r, w):
    ...
```

Anything else gets 401 on both `/sse` and `/messages/`, checked before Host and Origin so an
unauthenticated caller learns nothing about the loopback policy. SSE is still the lower-trust
transport — prefer stdio, where the client is the process that spawned the server, and start SSE
only for a local consumer that needs it. Reasoning and sources: `SECURITY.md` § MCP Transports;
applicability decision: `docs/audits/owasp-mcp-guide-applicability-2026-09-14.md` § Phase 3 A.

## What a call passes through before it reaches a handler

```mermaid
flowchart TB
    classDef pass fill:#e3f5e8,stroke:#1a7f37,color:#111827
    classDef stop fill:#fde3e1,stroke:#b42318,color:#111827
    classDef guard fill:#fff3d6,stroke:#b54708,color:#111827

    STDIO["stdio — the default.<br/>The client is the process<br/>that spawned the server"] --> V
    SSE["--transport sse<br/>binds 127.0.0.1"] --> T{"Bearer token for<br/>this launch?"}
    T -->|"absent or wrong"| E401["401 — checked FIRST, so a caller<br/>learns nothing about loopback policy"]
    T -->|"ok"| H{"Host is loopback?"}
    H -->|"no"| E421["421"]
    H -->|"yes"| O{"Origin is loopback?"}
    O -->|"no"| E403["403"]
    O -->|"yes"| V

    V{"Arguments valid against<br/>the tool's inputSchema?"}
    V -->|"no"| EV["Rejected by the SDK"]
    V -->|"yes"| L{"Under the<br/>tool-call limit?"}
    L -->|"no"| EL["Refused: over the limit"]
    L -->|"yes"| R{"Requires review?"}
    R -->|"yes: delete_cache"| ER["Refused: this server<br/>has no approver"]
    R -->|"no"| HAN["The handler"]

    class HAN,STDIO pass
    class E401,E421,E403,EV,EL,ER stop
    class T,H,O,V,L,R guard
```

The order is deliberate: the token is checked **before** `Host` and `Origin`, so an
unauthenticated caller cannot learn the loopback policy from the response it gets. stdio skips
all three because the client is the process that spawned the server — which is why it stays the
preferred transport, and SSE is started only for a local consumer that needs it.

## Tool annotations (2026-09-13)

`tools/list` carries MCP `ToolAnnotations` for every tool, derived from its declared
`capabilities`: `readOnlyHint` when the tool touches nothing but reads and in-process compute,
`destructiveHint` when it writes or deletes on Drive or mutates IBKR account state,
`openWorldHint` when it reaches a remote service or the web. Clients that gate confirmation
prompts on those hints (Claude Desktop and others) therefore see the same classification the
test suite enforces.
