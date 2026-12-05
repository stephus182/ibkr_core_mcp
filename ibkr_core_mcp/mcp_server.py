"""ibkr_core_mcp MCP server.

Run:
    python -m ibkr_core_mcp.mcp_server                   # stdio (Claude Desktop)
    python -m ibkr_core_mcp.mcp_server --transport sse   # HTTP/SSE on localhost:5174
    python -m ibkr_core_mcp.mcp_server --transport sse --stream  # + WebSocket streaming
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hmac
import json
import logging
import os
import secrets
import sys
from collections.abc import Iterator
from io import TextIOWrapper
from typing import TYPE_CHECKING, Any, TextIO

from mcp.server import NotificationOptions, Server
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.models import InitializationOptions
from mcp.types import Resource, TextContent, Tool, ToolAnnotations
from pydantic import AnyUrl

from ibkr_core_mcp import __version__, audit
from ibkr_core_mcp.claude_tools import (
    _RATE_LIMITED,
    _RATE_LIMITED_TEXT,
    _REVIEW_NO_APPROVER,
    _REVIEW_REFUSALS,
    _STRING_KINDS,
    READ_LIKE_CAPABILITIES,
    TOOL_DEFINITIONS,
    ClaudeToolkit,
    _requires_review,
    _safe_error,
)
from ibkr_core_mcp.flex_dataset import FlexDataset, FlexExecution
from ibkr_core_mcp.models import json_default
from ibkr_core_mcp.redaction import collapse_home, redact_error, redact_text

if TYPE_CHECKING:
    from ibkr_core_mcp.config import Config
    from ibkr_core_mcp.store import SQLiteStore

# Named, not `__name__`: the server is started as `python -m ibkr_core_mcp.mcp_server`, where
# `__name__` is `__main__`, a logger outside the package that `_send_package_logs_to_stderr`'s
# handler never sees (tests/security/test_protocol_stream.py).
logger = logging.getLogger("ibkr_core_mcp.mcp_server")

_ADD_ALERT_DEF: dict[str, Any] = {
    "name": "add_price_alert",
    "capabilities": frozenset({"DATABASE"}),
    "review": "not_required",
    "description": (
        "Create a price alert that fires when a symbol crosses a threshold. direction must be 'above' or 'below'."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "conid": {"type": "integer", "description": "IBKR contract ID"},
            "symbol": {**_STRING_KINDS["symbol"], "description": "Ticker symbol, e.g. 'AAPL'"},
            "threshold": {"type": "number", "description": "Price threshold"},
            "direction": {"type": "string", "enum": ["above", "below"]},
        },
        "required": ["conid", "symbol", "threshold", "direction"],
        "additionalProperties": False,
    },
}

_GET_ALERTS_DEF: dict[str, Any] = {
    "name": "get_price_alerts",
    "capabilities": frozenset({"READ_ONLY"}),
    "review": "not_required",
    "description": "List price alerts. active_only=true returns only untriggered alerts.",
    "input_schema": {
        "type": "object",
        "properties": {
            "active_only": {"type": "boolean", "default": True},
        },
        "additionalProperties": False,
    },
}

_ALL_TOOL_DEFS: list[dict[str, Any]] = [*TOOL_DEFINITIONS, _ADD_ALERT_DEF, _GET_ALERTS_DEF]
_EXISTING_TOOL_NAMES: frozenset[str] = frozenset(str(t["name"]) for t in TOOL_DEFINITIONS)
#: The two server-local tools by name, the same dict objects, so `_dispatch` reads their `review`
#: declaration at call time.
_LOCAL_DEFS: dict[str, dict[str, Any]] = {str(d["name"]): d for d in (_ADD_ALERT_DEF, _GET_ALERTS_DEF)}

_DESTRUCTIVE_CAPABILITIES = frozenset({"GOOGLE_DRIVE", "ACCOUNT_STATE"})
_OPEN_WORLD_CAPABILITIES = frozenset({"NETWORK", "WEB_FETCH"})


def tool_annotations(capabilities: frozenset[str]) -> ToolAnnotations:
    """The MCP-native hints derived from a tool's declared capabilities.

    MCP clients gate their own confirmation prompts on `readOnlyHint` / `destructiveHint`;
    until 2026-09-13 the declaration existed only for this package's test suite and the
    protocol field stayed empty (review). Deriving both from one set keeps the internal
    vocabulary and the protocol-native one from drifting.
    """
    return ToolAnnotations(
        readOnlyHint=capabilities <= READ_LIKE_CAPABILITIES,
        destructiveHint=bool(capabilities & _DESTRUCTIVE_CAPABILITIES),
        openWorldHint=bool(capabilities & _OPEN_WORLD_CAPABILITIES),
    )


def _legacy_trade_row(e: FlexExecution) -> dict[str, Any]:
    """One statement execution in the key set `ibkr://trades/recent` has always served.

    Until 2.2.0 the resource listed rows of the legacy `trades` table. Its keys and their
    conventions for a statement row are kept, so a client reading the resource sees no
    change of shape: `execution_id` is IBKR's `tradeID` (what the legacy table keyed a
    statement row by), `size` is signed as the statement signs it, `time` is the statement's
    ISO `dateTime`, `commission` is a positive cost, `realized_pnl` is `fifoPnlRealized`.
    What changes is the content: each execution appears once (the live-captured duplicates
    are gone), and `asset_class` and `realized_pnl` are always filled — the legacy table held
    neither for its rows imported before 2026-05-26. `trade_date` (IBKR's trade date) is new.
    """
    return {
        "execution_id": str(e.trade_id) if e.trade_id is not None else e.execution_id,
        "symbol": e.symbol,
        "side": "BUY" if e.quantity > 0 else "SELL",
        "size": e.quantity,
        "price": e.price,
        "time": e.time,
        "commission": e.commission,
        "account": e.account,
        "asset_class": e.asset_class,
        "realized_pnl": e.realised,
        "trade_date": e.trade_date.isoformat() if e.trade_date else None,
    }


def _local_tool(name: str, args: dict[str, Any], store: SQLiteStore) -> str | None:
    """The two server-local tools; None for a name that is neither."""
    if name == "add_price_alert":
        aid = store.add_alert(
            int(args["conid"]),
            str(args["symbol"]),
            float(args["threshold"]),
            str(args["direction"]),
        )
        sym = str(args["symbol"]).upper()
        return f"Alert #{aid} created: {sym} {args['direction']} {args['threshold']}."
    if name == "get_price_alerts":
        alerts = store.get_alerts(active_only=bool(args.get("active_only", True)))
        if not alerts:
            return "No price alerts."
        return "\n".join(
            f"#{a['id']} {a['symbol']} {a['direction']} {a['threshold']} "
            f"{'[triggered]' if a['triggered_at'] else '[active]'}"
            for a in alerts
        )
    return None


def _dispatch(name: str, args: dict[str, Any], toolkit: ClaudeToolkit, store: SQLiteStore) -> str:
    """Route a tool call to the right handler. Never raises — always returns str.

    A toolkit tool records its own audit entry in `execute()`; the two server-local tools record
    theirs here, the same way (`audit.py`; MCP security checklist 8.1).

    The server has no approver (`main()` passes none), so a toolkit tool whose definition
    requires review is refused by `execute()`, and a local one is refused here. Neither local
    tool requires review today; the check makes their declaration fail closed too.

    All 44 toolkit names are routed to `execute()`, listed or not; one the toolkit does not offer
    is refused there (`not_offered`).

    The tool-call limit is one budget: `execute()` counts a toolkit call, and a local call counts
    through the same toolkit's counter here, first, as `execute()` counts first (`rate_limited`).
    """
    if name in _EXISTING_TOOL_NAMES:
        text, _ = toolkit.execute(name, args)
        return text
    definition = _LOCAL_DEFS.get(name)
    with audit.call():
        if not toolkit._call_limit.try_acquire():
            audit.record("tool_call", actor="model", tool=name, params=args, decision=_RATE_LIMITED)
            return _RATE_LIMITED_TEXT
        if definition is not None and _requires_review(definition):
            audit.record("tool_call", actor="model", tool=name, params=args, decision=_REVIEW_NO_APPROVER)
            return _REVIEW_REFUSALS[_REVIEW_NO_APPROVER].format(name=name)
        try:
            local = _local_tool(name, args, store)
        except Exception as exc:
            audit.record(
                "tool_call", actor="model", tool=name, params=args, decision="error", outcome=type(exc).__name__
            )
            return _safe_error(name, exc)
        if local is None:
            audit.record("tool_call", actor="model", tool=name, params=args, decision="unknown_tool")
            return f"Unknown tool: {name!r}"
        audit.record(
            "tool_call", actor="model", tool=name, params=args, decision="executed", summary=audit.summary_of(local)
        )
        return local


def _client_label(server: Server) -> str:
    """The MCP client's name and version from the initialize handshake, for the audit record;
    `mcp` when the request carries none."""
    try:
        params = server.request_context.session.client_params
    except Exception:  # outside a request, or a session that has not initialised
        return "mcp"
    info = getattr(params, "clientInfo", None)
    return f"{info.name} {info.version}" if info is not None else "mcp"


def build_server(toolkit: ClaudeToolkit, store: SQLiteStore) -> Server:
    """Build and return a configured MCP Server instance.

    It lists the tools the toolkit offers, by the names in `toolkit.tools` (all 44 unless the
    toolkit was built with `tools=`), and its own two. `_dispatch` still routes all 44 names to
    `execute()`, and the SDK does not validate a name it did not list, so a call to an unlisted
    toolkit tool is refused by `execute()` (`not_offered`) before any handler (invariant 11).
    """
    server = Server("ibkr-core-mcp")
    offered = {str(t["name"]) for t in toolkit.tools}
    listed = [t for t in _ALL_TOOL_DEFS if t["name"] in offered or t["name"] in _LOCAL_DEFS]

    @server.list_tools()
    async def handle_list_tools() -> list[Tool]:
        return [
            Tool(
                name=t["name"],
                description=t["description"],
                inputSchema=t["input_schema"],
                annotations=tool_annotations(frozenset(t["capabilities"])),
            )
            for t in listed
        ]

    # `validate_input=True` is the SDK's default; it is written out so the property is this
    # package's own statement rather than an inherited one, and so a reader of `build_server`
    # sees that arguments are schema-checked before `_dispatch` runs (invariant 11,
    # tests/security/test_tool_input_validation.py).
    @server.call_tool(validate_input=True)
    async def handle_call_tool(name: str, arguments: dict[str, Any] | None) -> list[TextContent]:
        with audit.context(client=_client_label(server)):
            text = _dispatch(name, arguments or {}, toolkit, store)
        return [TextContent(type="text", text=text)]

    @server.list_resources()
    async def handle_list_resources() -> list[Resource]:
        return [
            Resource(uri=AnyUrl("ibkr://accounts"), name="IBKR Accounts", mimeType="application/json"),
            Resource(uri=AnyUrl("ibkr://positions/current"), name="Current Positions", mimeType="application/json"),
            Resource(
                uri=AnyUrl("ibkr://trades/recent"),
                name="Recent Trades (Flex statements, T+1)",
                mimeType="application/json",
            ),
            Resource(
                uri=AnyUrl("ibkr://pnl/live"), name="Live P&L (WebSocket, --stream only)", mimeType="application/json"
            ),
        ]

    @server.read_resource()
    async def handle_read_resource(uri: AnyUrl) -> list[ReadResourceContents]:
        path = str(uri)
        # An error OBJECT, not "[]". `text` used to be initialised to an empty array
        # before the try, so a down gateway or an expired session produced a perfectly
        # successful resource response whose body said "you have no positions" — and
        # only type(exc).__name__ was logged, so even the reason was thrown away. The
        # mimeType contract is preserved; the model can read this and say what broke.
        text = json.dumps({"error": "resource handler did not run", "resource": path}, default=json_default)
        try:
            if path == "ibkr://accounts":
                text = json.dumps(toolkit._client.get_accounts(), indent=2, default=json_default)
            elif path == "ibkr://positions/current":
                # `_first_account_id`, not an inlined `get_accounts()[0]["accountId"]`.
                # IBKR varies that key by endpoint — the helper applies the documented
                # "accountId" -> "id" fallback, and CLAUDE.md requires using it for exactly
                # this reason. Reading only "accountId" was the package's single violation
                # of that rule: a row carrying just "id" fell into the branch below and
                # reported a resolution failure for an account that resolved fine
                # everywhere else (audit finding TOOL-06, 2026-09-16).
                account_id, account_err = toolkit._first_account_id()
                if account_id:
                    # default=json_default: get_positions returns Position models, and this
                    # handler catches every exception — a serialisation failure would answer
                    # with an error object rather than crash, so the resource would look
                    # healthy while carrying nothing.
                    # get_all_positions, not page 0 alone — see API-17 in client.py.
                    positions = toolkit._client.get_all_positions(account_id)
                    text = json.dumps(positions, indent=2, default=json_default)
                else:
                    # Not silent: no exception, but nothing was read either, and the
                    # reason the helper gave is carried out rather than discarded.
                    text = json.dumps(
                        {
                            "error": account_err or "no account could be resolved, so positions were never read",
                            "resource": path,
                        },
                        default=json_default,
                    )
            elif path == "ibkr://trades/recent":
                # The statement executions, newest first — the executions every other reader
                # reports (register F20). It listed the legacy `trades` table until 2.2.0,
                # where a fill captured live and later delivered by Flex appears twice. The
                # key set and its conventions are unchanged (`_legacy_trade_row`).
                with FlexDataset.open(toolkit._config.sqlite_path) as flex:
                    recent = [_legacy_trade_row(e) for e in flex.executions()[:100]]
                text = json.dumps(recent, indent=2, default=json_default)
            elif path == "ibkr://pnl/live":
                # Only populated if the server was started with --stream; otherwise
                # pnl_snapshots stays empty and this always returns {}.
                latest = store.get_latest_pnl()
                text = json.dumps(latest if latest is not None else {}, indent=2, default=json_default)
            else:
                text = json.dumps({"error": f"unknown resource: {path}", "resource": path}, default=json_default)
        except Exception as exc:
            logger.warning("read_resource %s failed: %s", path, redact_error(exc))
            text = json.dumps({"error": redact_error(exc), "resource": path}, indent=2, default=json_default)
        return [ReadResourceContents(content=text, mime_type="application/json")]

    return server


class _RedactedLine(logging.Formatter):
    """One line per record, through the package's redaction, with no traceback.

    Modules outside the model layer log an exception as it comes, and one asks for its
    traceback; a `requests` exception carries the request's address, and the Flex token
    travels in its query string. Whatever a record holds, what leaves on standard error is
    one line: the message through `redact_text`, then the exception through `redact_error`.
    One exception: a record whose own formatting fails (arguments that do not fit its format)
    is reported by Python's logging as it always is, raw and on several lines. No such call
    is known in the package.
    """

    def format(self, record: logging.LogRecord) -> str:
        """`time LEVEL logger: message [Exception: text]`, scrubbed."""
        line = redact_text(record.getMessage(), limit=None)
        exc = record.exc_info[1] if record.exc_info else None
        if exc is not None:
            line = f"{line} [{redact_error(exc)}]"
        return f"{self.formatTime(record)} {record.levelname} {record.name}: {line}"


class _ToStandardError(logging.Handler):
    """Writes each record to whatever `sys.stderr` is at that moment."""

    def emit(self, record: logging.LogRecord) -> None:
        """Write one formatted line; like every logging handler, never raise."""
        try:
            sys.stderr.write(self.format(record) + "\n")
            sys.stderr.flush()
        except Exception:
            self.handleError(record)


def _send_package_logs_to_stderr() -> None:
    """Put one handler on the package's logger: warnings and errors, to standard error.

    The package, as a library should, attaches only a `NullHandler` to its logger, and until
    2026-11-30 this server attached nothing else, so the package's records were discarded, a
    failed write of the audit record among them (the `NullHandler` counts as a handler, so
    Python's last-resort handler stayed silent). The server's own lines, a fired price alert
    and the line that says where the HTTP transport's token was written among them, were not:
    run as `python -m`, this module's logger was `__main__`, outside the package, and the
    last-resort handler printed them unscrubbed. It is named for the package now (`logger`).

    Warnings and errors only. The informational lines were never read for what they hold, so
    this does not switch them on. Standard error is where the MCP specification lets a stdio
    server log; standard output belongs to the protocol (`_stdout_reserved_for_the_protocol`).
    Asking twice adds nothing.
    """
    package = logging.getLogger("ibkr_core_mcp")
    if any(isinstance(handler, _ToStandardError) for handler in package.handlers):
        return
    handler = _ToStandardError(logging.WARNING)
    handler.setFormatter(_RedactedLine())
    package.addHandler(handler)


@contextlib.contextmanager
def _stdout_reserved_for_the_protocol() -> Iterator[TextIO]:
    """Keep the real standard output for the transport; send every other write to standard error.

    MCP specification, stdio transport: "The server **MUST NOT** write anything to its `stdout`
    that is not a valid MCP message." This package can keep its own code from printing; it
    cannot keep every library at every version from doing so, nor a child process that
    inherits the descriptor. So for as long as the transport runs, file descriptor 1 and
    `sys.stdout` both point where standard error points, and the transport writes through the
    stream yielded here, a duplicate of the descriptor taken first.

    Not covered (the independent review of 2026-11-30; the buffered output, the
    `sys.__stdout__` write and the closed descriptor 2 measured on 2026-12-01): what is
    written before the transport starts or after it ends, the server's start-up included (by
    reading, nothing of this package prints there); output already buffered in `sys.stdout`
    when this is entered, which the first flush sends to the real standard output; a write to
    `sys.__stdout__`, or into a C library's own buffer, that is flushed after the descriptor is
    given back; and a server started with descriptor 2 closed, where the duplicate takes
    descriptor 2 and nothing is redirected.

    Yields:
        A UTF-8 text stream on the process's real standard output, for the transport alone.
    """
    sys.stdout.flush()
    real = os.dup(1)
    python_stdout = sys.stdout
    protocol = TextIOWrapper(os.fdopen(real, "wb"), encoding="utf-8")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    try:
        yield protocol
    finally:
        protocol.flush()
        sys.stderr.flush()
        os.dup2(real, 1)
        sys.stdout = python_stdout
        protocol.close()


async def _run_stdio(server: Server) -> None:
    import anyio
    from mcp.server.stdio import stdio_server

    with _stdout_reserved_for_the_protocol() as protocol:
        await _serve_stdio(server, stdio_server(stdout=anyio.wrap_file(protocol)))


async def _serve_stdio(server: Server, transport: Any) -> None:
    async with transport as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            InitializationOptions(
                server_name="ibkr-core-mcp",
                server_version=__version__,
                capabilities=server.get_capabilities(
                    notification_options=NotificationOptions(),
                    experimental_capabilities={},
                ),
            ),
        )


class _BearerTokenGate:
    """ASGI middleware requiring `Authorization: Bearer <token>` on every HTTP request.

    Wraps the whole SSE app — `/sse`, where a client reads its session id, and `/messages/`,
    where it posts JSON-RPC — so an unauthenticated caller is refused before any MCP
    machinery runs, the SDK's own Host/Origin check included. Gating only `/messages/` would
    leave the more interesting half open.

    Pure ASGI on purpose: a Starlette `BaseHTTPMiddleware` buffers the response, which breaks
    the `/sse` event stream. This reads `scope["headers"]` directly (ASGI guarantees
    lowercased byte names) and either passes the call through untouched or writes the 401
    itself. Non-HTTP scopes — lifespan — pass through.

    The comparison is `hmac.compare_digest` over the entire header value, scheme included, so
    a prefix of the token is not distinguishable from a wrong one by response timing.
    """

    def __init__(self, app: Any, token: str) -> None:
        """Wrap `app`, admitting only requests that present `token` as a bearer credential."""
        self._app = app
        self._expected = f"Bearer {token}".encode()

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        """Answer 401, or hand the call to the wrapped app unchanged."""
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return
        presented = b""
        for name, value in scope.get("headers", ()):
            if name == b"authorization":
                presented = bytes(value)
                break
        if not hmac.compare_digest(presented, self._expected):
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8"), (b"www-authenticate", b"Bearer")],
                }
            )
            await send({"type": "http.response.body", "body": b"Unauthorized"})
            return
        await self._app(scope, receive, send)


def _issue_sse_token(config: Config) -> str:
    """Mint this launch's SSE bearer token and write it to a 0600 file for local clients.

    A fresh `secrets.token_urlsafe(32)` every launch: nothing to configure, nothing to
    rotate, and a credential that stops working when the server does. It is written under
    `~/.ibkr_core/` — the directory `SQLiteStore` already holds at 0700 — rather than printed,
    because a terminal is scrolled, screen-shared and often captured; only the path is logged,
    never the value.

    Why it exists: the loopback bind and the Host/Origin check stop the LAN and the browser,
    not another process on this machine, which needs no DNS trick — it can simply open the
    port. OWASP §1 ("if you must use local HTTP … still utilize explicit
    authorization/authentication"), the MCP best-practices page ("require an authorization
    token") and the transports specification ("SHOULD implement proper authentication") all
    name the step. See SECURITY.md § MCP Transports.

    Args:
        config: Supplies `sqlite_path`, whose parent is the `~/.ibkr_core/` directory.

    Returns:
        The token to hand to `build_sse_app`.
    """
    token = secrets.token_urlsafe(32)
    path = config.sqlite_path.parent / "mcp_sse_token"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # O_CREAT's mode applies only when the file is created, so a token file left by an
    # earlier launch would keep its old mode — hence the explicit chmod, as in gdrive_auth.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(token + "\n")
    os.chmod(path, 0o600)
    logger.warning(
        # Worded for the scrub every logged line passes (`redaction._SECRET_PATTERNS`): "bearer"
        # before a word, and "Authorization:" before a value, are taken for a credential.
        "ibkr-core-mcp: SSE token for this launch written to %s — clients send it in the "
        "Authorization header, scheme Bearer. It is replaced on every launch.",
        collapse_home(str(path)),
    )
    return token


def build_sse_app(server: Server, token: str) -> Any:
    """The Starlette app behind `--transport sse`: `/sse` for the stream, `/messages/` for posts.

    `token` is this launch's bearer credential (`_issue_sse_token`). It is a required
    argument rather than an optional one so that an unauthenticated server cannot be built by
    forgetting to pass it — the same reasoning that removed `ORDER_EXECUTION` from the
    capability vocabulary instead of asserting that nobody declares it.

    Factored out of `_run_sse` so the transport's construction is a testable value
    (tests/security/test_transport_security.py) rather than a line inside a coroutine that
    only runs under uvicorn.

    Args:
        server: The configured MCP server to serve.
        token: The bearer token every request must present.

    Returns:
        An ASGI application: the bearer gate wrapping the Starlette routes.
    """
    from mcp.server.sse import SseServerTransport
    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.applications import Starlette
    from starlette.responses import Response
    from starlette.routing import Mount, Route

    init_opts = InitializationOptions(
        server_name="ibkr-core-mcp",
        server_version=__version__,
        capabilities=server.get_capabilities(
            notification_options=NotificationOptions(),
            experimental_capabilities={},
        ),
    )

    # DNS-rebinding protection (2026-09-13, audit A3) — the browser half of the transport's
    # defence; `_BearerTokenGate` above is the local-process half (2026-09-14). Without
    # `security_settings` the SDK
    # substitutes `enable_dns_rebinding_protection=False` "for backwards compatibility",
    # so Host and Origin were never checked. uvicorn's 127.0.0.1 bind stops the LAN, not
    # the operator's own browser: a page whose DNS answer flips to 127.0.0.1 becomes
    # same-origin with this server and can drive every tool from an unattended tab. The
    # allowed values are the only ones a real local client ever sends; any port, because
    # `--port` is a flag.
    sse_transport = SseServerTransport(
        "/messages/",
        security_settings=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            # Bare entries as well as `:*` wildcards: the SDK matches a wildcard with
            # `startswith(base + ":")`, so a port-less Host or Origin (`--port 80`) needs
            # its own entry (review 2026-09-13).
            allowed_hosts=["127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*", "[::1]", "[::1]:*"],
            allowed_origins=[
                "http://127.0.0.1",
                "http://127.0.0.1:*",
                "http://localhost",
                "http://localhost:*",
                "http://[::1]",
                "http://[::1]:*",
            ],
        ),
    )

    async def handle_sse(request: Any) -> Response:
        async with sse_transport.connect_sse(request.scope, request.receive, request._send) as streams:
            await server.run(streams[0], streams[1], init_opts)
        return Response()

    return _BearerTokenGate(
        Starlette(
            routes=[
                Route("/sse", endpoint=handle_sse),
                Mount("/messages/", app=sse_transport.handle_post_message),
            ]
        ),
        token,
    )


async def _run_sse(server: Server, port: int, streaming: bool, toolkit: ClaudeToolkit, store: SQLiteStore) -> None:
    import uvicorn

    app = build_sse_app(server, _issue_sse_token(toolkit._config))
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    uv_server = uvicorn.Server(config)

    uv_task = asyncio.create_task(uv_server.serve())
    if streaming:
        # Run the stream loop as an independent background task so that a
        # WebSocket error does not propagate to gather() and cancel the HTTP
        # server.  The loop retries internally; we only cancel it on clean exit.
        stream_task = asyncio.create_task(_stream_loop_with_retry(toolkit, store))
        try:
            await uv_task
        finally:
            stream_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await stream_task
    else:
        await uv_task


async def _stream_loop_with_retry(toolkit: ClaudeToolkit, store: SQLiteStore) -> None:
    """Background task wrapper: reconnect on transient errors with exponential backoff."""
    _RETRY_DELAYS = [5, 10, 30, 60]  # seconds between reconnect attempts
    attempt = 0
    while True:
        try:
            await _stream_loop(toolkit, store)
            # _stream_loop only returns without exception if the WebSocket closed
            # cleanly (e.g. gateway shutdown).  Retry after a short delay.
            logger.info("ibkr-core-mcp: WebSocket closed cleanly; reconnecting in 5s")
            await asyncio.sleep(5)
            attempt = 0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            delay = _RETRY_DELAYS[min(attempt, len(_RETRY_DELAYS) - 1)]
            logger.error(
                "WebSocket stream error (attempt %d), retrying in %ds: %s",
                attempt + 1,
                delay,
                type(exc).__name__,
            )
            await asyncio.sleep(delay)
            attempt += 1


async def _reconcile_alert_subscriptions(ws: Any, store: SQLiteStore, subscribed: set[int]) -> None:
    """Make the live market-data subscriptions match the active price alerts.

    Subscribes to conids that gained an alert and unsubscribes from those that lost one,
    mutating `subscribed` in place. Unsubscribing matters on a long-lived server: a
    triggered or deleted alert would otherwise leave its subscription behind for the life
    of the process.

    Args:
        ws: Connected `IBKRWebSocket`.
        store: SQLite store holding the alert rows written by `add_price_alert`.
        subscribed: Conids currently subscribed; updated in place.
    """
    active = {int(a["conid"]) for a in store.get_alerts(active_only=True)}
    for conid in active - subscribed:
        await ws.subscribe(conid)
        subscribed.add(conid)
    for conid in subscribed - active:
        await ws.unsubscribe(conid)
        subscribed.discard(conid)


async def _stream_loop(toolkit: ClaudeToolkit, store: SQLiteStore) -> None:
    """Single-attempt WebSocket loop: connect, stream quotes/executions/P&L, fire alerts."""
    import requests as _requests

    from ibkr_core_mcp.auth import BrowserCookieAuth
    from ibkr_core_mcp.streaming import (
        AlertManager,
        IBKRWebSocket,
        LiveQuote,
        PnLUpdate,
        TradeExecution,
        _parse_stream_execution,
    )

    session = _requests.Session()
    BrowserCookieAuth().apply(session)
    cookie = session.headers.get("Cookie", "")

    ws = IBKRWebSocket(toolkit._config.gateway_url, cookie)
    manager = AlertManager(store)

    try:
        await ws.connect()
        logger.info("ibkr-core-mcp: WebSocket connected")
        await ws.subscribe_executions()
        await ws.subscribe_pnl()
        subscribed: set[int] = set()
        # Before the loop, not inside it. Reconciling only on a LiveQuote was a deadlock:
        # a LiveQuote is parsed only from an `smd+` frame, and the gateway sends `smd+`
        # only after an `smd+{conid}` subscription — so no subscription meant no quote,
        # and no quote meant no subscription. The two subscriptions made above are
        # executions and P&L, neither of which is a LiveQuote. Every price alert was
        # therefore silently dead under `--stream` (audit finding API-09, 2026-09-16).
        await _reconcile_alert_subscriptions(ws, store, subscribed)
        async for item in ws.listen():
            # On every message, whatever its type, so an alert added while the server is
            # running is picked up by the next tick rather than only by a quote for a
            # contract we are not yet watching. P&L ticks alone are enough to drive this.
            await _reconcile_alert_subscriptions(ws, store, subscribed)
            if isinstance(item, LiveQuote):
                triggered = manager.check_quote(item)
                for alert in triggered:
                    logger.warning(
                        "PRICE ALERT #%d: %s %s %.4f (last=%.4f)",
                        alert["id"],
                        alert["symbol"],
                        alert["direction"],
                        alert["threshold"],
                        item.last or 0,
                    )
            elif isinstance(item, TradeExecution):
                execution = _parse_stream_execution(item)
                store.upsert_trades([execution])
                # And into the Flex dataset as a placeholder, keyed by IBKR's exec id, so the
                # activity report sees the fill and the T+1 statement lands on this row —
                # what `get_trades(source='live')` has done since 2026-08-04. The stream's
                # conid and security type ride along: the legacy row shape has no place for
                # them, and a placeholder keyed by contract is what a later reader can use.
                store.upsert_flex_trades_from_live([{**execution, "conid": item.conid, "secType": item.sec_type}])
            elif isinstance(item, PnLUpdate):
                store.record_pnl_snapshot(
                    account=item.account,
                    row_type=item.row_type,
                    dpl=item.dpl,
                    nl=item.nl,
                    upl=item.upl,
                    uel=item.uel,
                    mv=item.mv,
                )
    finally:
        await ws.disconnect()


def main() -> None:
    """Console-script entry point for the MCP server.

    Parses `--transport` (stdio or sse), `--port`, and `--stream`, builds the
    toolkit from environment configuration, and serves until interrupted.
    """
    parser = argparse.ArgumentParser(description="ibkr-core-mcp MCP server")
    parser.add_argument("--transport", choices=["stdio", "sse"], default="stdio")
    parser.add_argument("--port", type=int, default=5174, help="Port for SSE transport")
    parser.add_argument("--stream", action="store_true", help="Enable WebSocket live streaming")
    args = parser.parse_args()
    _send_package_logs_to_stderr()  # first: reading the configuration can already warn

    from ibkr_core_mcp import ClaudeToolkit, Config, GDriveCache, IBKRClient, SQLiteStore

    cfg = Config.from_env()
    audit.configure(cfg.audit_log_path)  # the record's one configuration, by the process that owns it
    store = SQLiteStore(cfg)
    toolkit = ClaudeToolkit(IBKRClient(cfg), GDriveCache(cfg), store, cfg)
    server = build_server(toolkit, store)

    if args.transport == "stdio":
        asyncio.run(_run_stdio(server))
    else:
        asyncio.run(_run_sse(server, args.port, args.stream, toolkit, store))


if __name__ == "__main__":
    main()
