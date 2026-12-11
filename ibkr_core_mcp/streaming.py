"""IBKRWebSocket and AlertManager — live push data from the gateway.

Subscribes to the gateway's WebSocket for streaming quotes (`smd`), live order
updates (`str`), and P&L (`spl`), so consumers are pushed changes instead of
polling REST endpoints and burning pacing budget.

Quote payloads arrive as numeric IBKR field codes; `_FIELD_MAP` translates the
subset used here (31 last, 84 bid, 86 ask, 87 volume, 55 symbol, 70 high, 71 low)
into readable names. `_parse_message` is kept pure so the parsing logic is unit
testable without a live socket — only the I/O methods need a gateway.

`AlertManager` layers price-threshold alerts over the quote stream. These are
notifications only and never place orders, which is why they carry none of the
order-write security gates.

https://www.interactivebrokers.com/docs/web-api/v1/ws/introduction
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import ssl
from collections import deque
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from ibkr_core_mcp.config import is_loopback_url

if TYPE_CHECKING:
    from ibkr_core_mcp.store import SQLiteStore

log = logging.getLogger(__name__)

SNAPSHOT_FIELD_NAMES: dict[str, str] = {
    "31": "last",
    "84": "bid",
    "86": "ask",
    "70": "high",
    "71": "low",
    "82": "change",
    "83": "change_pct",
    "87": "volume",
    "87_raw": "volume_raw",
    "55": "symbol",
}
"""IBKR's numeric market-data field codes -> the names ClaudIA and the model read.

The one definition in the package: `_FIELD_MAP` below (the streaming `Quote` attributes)
and `claude_tools._get_market_snapshot` (the tool result) both draw from it. Source:
https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/market-data-fields
(`87_raw` is the client's own numeric companion to the formatted volume).

Why the tool names them (2026-09-11): with the raw codes in its result the model swapped
the pairs live — the day's low/high (`71`/`70`) reported as "Bid / Ask", the bid/ask
(`84`/`86`) as "Day High / Low". Anthropic's tool-writing guidance: resolving arbitrary
identifiers to meaningful names "significantly improves Claude's precision … by reducing
hallucinations".
"""

_FIELD_MAP = {code: SNAPSHOT_FIELD_NAMES[code] for code in ("31", "84", "86", "87", "55", "70", "71")}
_DEFAULT_FIELDS = ["31", "55", "84", "86", "87"]

#: Field 31's documented prefixes. "C" = previous day's closing price, "H" = trading
#: has halted. Source:
#: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/market-data-fields
_PRICE_QUALIFIERS = ("C", "H")

#: Field 87's documented multipliers — "Volume for the day, formatted with 'K' for
#: thousands or 'M' for millions." Same source.
_VOLUME_SUFFIXES = {"K": 1_000.0, "M": 1_000_000.0, "B": 1_000_000_000.0}


def _parse_price(raw: object) -> tuple[float | None, str | None]:
    """Parse an IBKR price field, separating a documented prefix from the number.

    IBKR types every market-data field as a *string*, and field 31 "may contain one of
    the following prefixes: C - Previous day's closing price. H - Trading has halted."
    `float("C213.50")` raises, and the parser used to swallow that with a bare `pass` —
    so on a closed or halted market the price vanished, `LiveQuote.last` stayed None, and
    every downstream consumer read a perfectly valid-looking tick with no price in it.

    Args:
        raw: The field value as IBKR sent it.

    Returns:
        `(value, qualifier)`. `qualifier` is "C" or "H" when the prefix was present and
        None otherwise. `(None, None)` when the value cannot be parsed at all — the
        caller logs that rather than discarding it silently.
    """
    text = str(raw).strip()
    if not text:
        return None, None
    qualifier: str | None = None
    if text[0].upper() in _PRICE_QUALIFIERS:
        qualifier = text[0].upper()
        text = text[1:]
    try:
        return float(text), qualifier
    except (TypeError, ValueError):
        return None, None


def _parse_volume(raw: object) -> float | None:
    """Parse field 87, which IBKR formats with a K/M multiplier suffix.

    "Volume for the day, formatted with 'K' for thousands or 'M' for millions." So
    `float("1.2M")` raises on any reasonably traded name, and volume silently vanished
    for exactly the symbols anyone would be watching.

    Args:
        raw: The field value as IBKR sent it.

    Returns:
        The expanded float, or None if it cannot be parsed.
    """
    text = str(raw).strip().replace(",", "")
    if not text:
        return None
    multiplier = _VOLUME_SUFFIXES.get(text[-1].upper())
    if multiplier is not None:
        text = text[:-1]
    try:
        return float(text) * (multiplier or 1.0)
    except (TypeError, ValueError):
        return None


@dataclass
class LiveQuote:
    """A single parsed IBKR WebSocket market data tick for one contract."""

    conid: int
    symbol: str = ""
    last: float | None = None
    bid: float | None = None
    ask: float | None = None
    volume: float | None = None
    high: float | None = None
    low: float | None = None
    #: IBKR's field-31 prefix when present: "C" = previous day's close, "H" = halted.
    #: None for an ordinary live trade. Consumers that act on `last` must check this —
    #: a "C" price is yesterday's and is not evidence of anything happening today.
    last_qualifier: str | None = None


@dataclass
class TradeExecution:
    """A single parsed IBKR WebSocket trade execution (str topic).
    Source: https://www.interactivebrokers.com/docs/web-api/v1/ws/subscribing-to-websocket-topics
    """

    execution_id: str
    conid: int | None = None
    symbol: str = ""
    side: str = ""
    size: float | None = None
    price: float | None = None
    trade_time: str = ""  # raw "YYYYMMDD-HH:mm:ss" UTC, as IBKR sends it
    trade_time_epoch: int | None = None  # IBKR's trade_time_r
    order_ref: str = ""
    exchange: str = ""
    net_amount: float | None = None
    account: str = ""
    account_code: str = ""  # IBKR's accountCode
    company_name: str = ""
    contract_description_1: str = ""
    contract_description_2: str = ""
    sec_type: str = ""
    conid_ex: str = ""  # IBKR's conidEx
    open_close: str = ""  # "???" if opening trade
    liquidation_trade: str = ""
    is_event_trading: str = ""
    supports_tax_opt: str = ""
    order_description: str = ""


@dataclass
class PnLUpdate:
    """A single parsed IBKR WebSocket account P&L tick (spl topic).
    Source: https://www.interactivebrokers.com/docs/web-api/v1/ws/subscribing-to-websocket-topics
    NOTE: IBKR's docs page mislabels this response section "Order Updates Response"
    (duplicate of the real order-updates heading earlier on the page) — the field
    content here is unambiguously P&L. Confirmed via a fresh targeted re-scrape, 2026-07-06.
    Only the first account key in a message is parsed (confirmed doc example shows
    exactly one); extend to list[PnLUpdate] if multi-account traffic is ever observed.
    """

    account: str  # raw key as sent, e.g. "DU1234567.Core"
    row_type: int | None = None
    dpl: float | None = None
    nl: float | None = None
    upl: float | None = None
    uel: float | None = None
    mv: float | None = None


_SIDE_MAP = {"B": "BUY", "S": "SELL", "BUY": "BUY", "SELL": "SELL"}


def _parse_stream_execution(execution: TradeExecution) -> dict[str, Any]:
    """Normalise a WS str-topic TradeExecution into the ten-key live-fill record `upsert_flex_trades_from_live` takes."""
    raw_side = (execution.side or "").upper()
    return {
        "execution_id": execution.execution_id,
        "symbol": execution.symbol,
        "side": _SIDE_MAP.get(raw_side, raw_side),
        "size": execution.size or 0.0,
        "price": execution.price or 0.0,
        "time": execution.trade_time,
        "commission": 0.0,  # str payload has no commission field
        "account": execution.account,
        "asset_class": (execution.sec_type or "").upper(),
        "realized_pnl": None,  # str payload has no realized P&L field (same gap
        # claude_tools._parse_live_trades already documents
        # for the REST trades endpoint)
    }


#: How long `connect()` waits for IBKR's `sts` frame before giving the socket up. IBKR's own
#: example sleeps three seconds after the open before it sends a first topic, and the `system`
#: heartbeat arrives every ten seconds — so a socket that has said nothing about its
#: authentication after ten is not going to. The deadline bounds the whole wait, not each frame.
_AUTH_TIMEOUT_S = 10.0


def _decode_frame(raw: str) -> dict[str, Any] | None:
    """One WebSocket frame as the JSON object IBKR sent, or None when it is not one."""
    try:
        msg = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    return msg if isinstance(msg, dict) else None


def _sts_authenticated(msg: dict[str, Any]) -> bool | None:
    """IBKR's verdict from an `sts` frame; None when `msg` is some other topic.

    `sts` ("Authentication Status") is the unsolicited frame IBKR sends "when initially
    connecting to the websocket endpoint" and again on every change, "for example those
    resulting from competing sessions". Its one documented field is `args.authenticated`
    (bool), so that field alone decides; an `sts` that does not say `true` reads as not
    authenticated — fail closed.
    Source: https://www.interactivebrokers.com/docs/web-api/v1/ws/unsolicited-messages/authentication-status
    """
    if msg.get("topic") != "sts":
        return None
    args = msg.get("args")
    return isinstance(args, dict) and args.get("authenticated") is True


class IBKRWebSocket:
    """Async WebSocket client for IBKR real-time market data.

    Source: https://www.interactivebrokers.com/docs/web-api/v1/ws/connection-guide/establishing-the-websocket-with-client-portal-gateway
    Endpoint: wss://localhost:{port}/v1/api/ws

    `connect()` returns only once IBKR has reported the socket authenticated (its `sts`
    frame), because a topic sent before that is dropped without a word — see its docstring.

    Usage::
        ws = IBKRWebSocket("https://localhost:5055", session_cookie)
        await ws.connect()
        await ws.subscribe(265598)
        async for quote in ws.listen():
            print(quote.last)
        await ws.disconnect()
    """

    def __init__(self, gateway_url: str, session_cookie: str) -> None:
        """Derive the WebSocket URL from a REST gateway URL.

        Args:
            gateway_url: The REST base URL. A trailing `/v1/api` is stripped
                before the WebSocket path is appended, because callers usually
                pass `config.gateway_url`, which already carries that prefix —
                without this the path would be doubled.
            session_cookie: The `Cookie` header value for the upgrade request. IBKR's
                documented form is `api=<session>`, the `session` value `POST /tickle`
                returns (connection guide, "Establishing the Websocket with Client Portal
                Gateway"). Measured 2026-09-24: the gateway reported the socket authenticated
                (`sts authenticated: true`) with that cookie and with none at all, so today
                the cookie decides nothing about delivery — the handshake in `connect()`
                does. Held in memory only and never logged.
        """
        base = gateway_url.rstrip("/")
        if base.endswith("/v1/api"):
            # Callers commonly pass config.gateway_url, which already carries
            # the /v1/api REST prefix — strip it so it isn't doubled below.
            base = base[: -len("/v1/api")]
        self._ws_url = base.replace("https://", "wss://").replace("http://", "ws://") + "/v1/api/ws"
        self._cookie = session_cookie  # not logged anywhere
        self._ws: Any = None
        #: Frames `connect()` read while waiting for `sts`, handed to `listen()` first.
        self._pending: deque[str] = deque()

    async def connect(self, *, auth_timeout: float = _AUTH_TIMEOUT_S) -> None:
        """Open the WebSocket and return once IBKR has reported it authenticated.

        Opening the socket is not enough to use it. IBKR completes a handshake of its own
        over the open socket — `system` (the username), `act` (the account properties) and
        `sts` (the brokerage-session authentication status, sent "when initially
        connecting") — and a topic sent before that handshake is done is **dropped without a
        word**: the socket stays open, heartbeats flow, and no frame ever answers. Measured
        live 2026-09-24 (claudia_ui gap #68, register F5): a `str` subscription sent the
        instant the socket opened produced zero frames, twice; the same subscription sent
        after the `sts` frame reporting `authenticated: true` produced 37 executions. IBKR's
        own example sleeps three seconds before sending its first topic. So this method reads
        frames until that `sts` arrives and only then returns — a consumer cannot subscribe
        early, because the call that would let it has not returned. Frames read on the way
        are queued for `listen()`, so nothing IBKR said during the handshake is lost.

        Args:
            auth_timeout: Seconds to wait for the `sts` frame, over the whole wait — a
                heartbeat does not reset it.

        Raises:
            ModuleNotFoundError: If `websockets` is not installed.
            StreamingError: If the configured URL is not loopback — the security-relevant
                failure, undocumented until 2026-08-07: the gateway must run on the same
                machine, so a non-localhost host means the session cookie would be sent
                somewhere it does not belong. Also if no `sts` frame arrives within
                `auth_timeout`, or if it reports the brokerage session as not authenticated:
                `str`, `smd` and `act` all need one (IBKR, ws/introduction), so such a socket
                would deliver none of them; log in at the gateway and connect again. On
                either of those two the socket is closed before the error is raised.

        Sources:
            https://www.interactivebrokers.com/docs/web-api/v1/ws/unsolicited-messages/authentication-status
            https://www.interactivebrokers.com/docs/web-api/v1/ws/connection-guide/send-a-websocket-topic
            https://www.interactivebrokers.com/docs/web-api/v1/ws/introduction
        """
        try:
            import websockets  # base dependency — imported lazily to keep import-time cost out of the hot path
        except ModuleNotFoundError as exc:
            raise ModuleNotFoundError(
                "websockets is required for IBKRWebSocket. "
                "It's a base dependency of ibkr_core_mcp — try: pip install --upgrade ibkr_core_mcp"
            ) from exc

        # The one pin for every certificate-exempt call (register F45, condition C): a line before
        # `CERT_NONE`, held there by tests/security/test_tls_policy.py. `StreamingError`, as before.
        if not is_loopback_url(self._ws_url):
            from ibkr_core_mcp.exceptions import StreamingError

            raise StreamingError(f"IBKRWebSocket only connects to localhost; got {urlparse(self._ws_url).hostname!r}")

        ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        # The package's own statement, not the interpreter's default (which was TLS 1.2 on
        # 2026-11-09, Python 3.11 / OpenSSL 3.5): held by tests/security/test_tls_policy.py.
        ssl_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ssl_ctx.check_hostname = False  # self-signed cert on localhost
        ssl_ctx.verify_mode = ssl.CERT_NONE

        self._ws = await websockets.connect(
            self._ws_url,
            ssl=ssl_ctx,
            additional_headers={"Cookie": self._cookie},
            ping_interval=20,
            ping_timeout=10,
        )
        self._pending.clear()
        try:
            await self._await_authentication(auth_timeout)
        except BaseException:
            await self.disconnect()
            raise

    async def _await_authentication(self, timeout: float) -> None:
        """Read frames until `sts` says `authenticated: true`; queue the rest for `listen()`."""
        from ibkr_core_mcp.exceptions import StreamingError

        try:
            async with asyncio.timeout(timeout):
                while True:
                    raw = await self._ws.recv()
                    msg = _decode_frame(raw)
                    authenticated = None if msg is None else _sts_authenticated(msg)
                    if authenticated is None:
                        self._pending.append(raw)
                        continue
                    if authenticated:
                        return
                    raise StreamingError(
                        "IBKR reports the brokerage session as not authenticated on this WebSocket "
                        "(sts authenticated=false): str, smd and act need one and would not "
                        "deliver. Log in at the gateway, then connect again."
                    )
        except TimeoutError as exc:
            raise StreamingError(
                f"IBKR sent no authentication status (sts) within {timeout:g}s of the WebSocket "
                "opening; the gateway drops every topic sent before that frame, so the socket is "
                "not usable"
            ) from exc

    async def subscribe(self, conid: int, fields: list[str] | None = None) -> None:
        """Subscribe to real-time market data for a contract.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/ws/connection-guide/establishing-the-websocket-with-client-portal-gateway
        Message format: smd+{conid}+{"fields": [...]}
        """
        if self._ws is None:
            raise RuntimeError("Call connect() first")
        await self._ws.send(f"smd+{conid}+{json.dumps({'fields': fields or _DEFAULT_FIELDS})}")

    async def unsubscribe(self, conid: int) -> None:
        """Unsubscribe from real-time market data for a contract.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/ws/connection-guide/establishing-the-websocket-with-client-portal-gateway
        Message format: umd+{conid}+{}
        """
        if self._ws is not None:
            await self._ws.send(f"umd+{conid}+{{}}")

    async def subscribe_executions(self, realtime_updates_only: bool = False, days: int = 1) -> None:
        """Subscribe to live trade executions.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/ws/subscribing-to-websocket-topics
        Message format: str+{"realtimeUpdatesOnly": bool, "days": int}
        """
        if self._ws is None:
            raise RuntimeError("Call connect() first")
        await self._ws.send(f"str+{json.dumps({'realtimeUpdatesOnly': realtime_updates_only, 'days': days})}")

    async def unsubscribe_executions(self) -> None:
        """Unsubscribe from live trade executions. Message format: utr"""
        if self._ws is not None:
            await self._ws.send("utr")

    async def subscribe_pnl(self) -> None:
        """Subscribe to live account P&L ticks.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/ws/subscribing-to-websocket-topics
        Message format: spl+{}
        """
        if self._ws is None:
            raise RuntimeError("Call connect() first")
        await self._ws.send("spl+{}")

    async def unsubscribe_pnl(self) -> None:
        """Unsubscribe from live account P&L ticks. Message format: upl"""
        if self._ws is not None:
            await self._ws.send("upl")

    async def listen(self) -> AsyncGenerator[LiveQuote | TradeExecution | PnLUpdate, None]:
        """Yield parsed messages until the socket closes.

        Unparseable frames are skipped rather than raised, so one malformed
        message cannot kill a long-lived stream. Frames carrying several records
        are flattened, so consumers always receive one object at a time. The frames
        `connect()` read during IBKR's handshake come first, then the live socket.

        Raises:
            RuntimeError: If called before `connect()`.
        """
        if self._ws is None:
            raise RuntimeError("Call connect() first")
        async for raw in self._frames():
            parsed = self._parse_message(raw)
            if parsed is None:
                continue
            if isinstance(parsed, list):
                for item in parsed:
                    yield item
            else:
                yield parsed

    async def _frames(self) -> AsyncGenerator[str, None]:
        """Every raw frame: the ones read during the handshake first, then the live socket."""
        while self._pending:
            yield self._pending.popleft()
        async for raw in self._ws:
            yield raw

    async def disconnect(self) -> None:
        """Close the socket if open. Safe to call more than once."""
        self._pending.clear()
        if self._ws is not None:
            await self._ws.close()
            self._ws = None

    def _parse_message(self, raw: str) -> LiveQuote | list[TradeExecution] | PnLUpdate | None:
        msg = _decode_frame(raw)
        if msg is None:
            return None
        topic = msg.get("topic", "")
        if topic.startswith("smd+"):
            return self._parse_market_data(topic, msg)
        if topic == "str":
            return self._parse_trade_executions(msg)
        if topic == "spl":
            return self._parse_pnl(msg)
        if topic == "sts":
            # IBKR relays every status change here, "for example those resulting from
            # competing sessions" — the moment this socket stops being able to deliver `str`.
            if _sts_authenticated(msg):
                log.debug("sts: IBKR reports the brokerage session authenticated")
            else:
                log.warning(
                    "sts: IBKR reports the brokerage session as not authenticated on this "
                    "WebSocket (a competing session?) — str, smd and act stop delivering"
                )
            return None
        # By topic only: `system` carries the username and `act` the session id. A silently
        # dropped `sts` is how the handshake defect stayed invisible for three weeks (F5).
        log.debug("dropping WebSocket frame with topic %r: no parser for it", topic)
        return None

    def _parse_market_data(self, topic: str, msg: dict[str, Any]) -> LiveQuote | None:
        data_list = msg.get("data", [])
        # IBKR may send data as a list or as a bare dict; normalise to a dict.
        if isinstance(data_list, list):
            if not data_list:
                return None
            data = data_list[0]
        elif isinstance(data_list, dict):
            data = data_list
        else:
            return None
        if not isinstance(data, dict):
            return None
        try:
            conid = int(data.get("conid", topic.split("+")[1]))
        except (ValueError, IndexError):
            return None
        kwargs: dict[str, Any] = {"conid": conid}
        for code, attr in _FIELD_MAP.items():
            if code not in data:
                continue
            val = data[code]
            if attr == "symbol":
                kwargs[attr] = str(val)
            elif attr == "volume":
                parsed = _parse_volume(val)
                if parsed is None:
                    log.warning("dropping unparseable volume for conid %s: %r", conid, val)
                else:
                    kwargs[attr] = parsed
            else:
                price, qualifier = _parse_price(val)
                if price is None:
                    # Logged, not swallowed. A dropped field used to be indistinguishable
                    # from a field IBKR never sent, which is how C-prefixed prices went
                    # missing for a year without anything recording it.
                    log.warning("dropping unparseable %s for conid %s: %r", attr, conid, val)
                    continue
                kwargs[attr] = price
                if attr == "last" and qualifier:
                    kwargs["last_qualifier"] = qualifier
        return LiveQuote(**kwargs)

    def _parse_trade_executions(self, msg: dict[str, Any]) -> list[TradeExecution] | None:
        args = msg.get("args", [])
        if isinstance(args, dict):
            args = [args]
        if not isinstance(args, list) or not args:
            return None
        executions = []
        for record in args:
            if not isinstance(record, dict):
                continue
            execution_id = record.get("execution_id")
            if not execution_id:
                continue
            kwargs: dict[str, Any] = {
                "execution_id": str(execution_id),
                "symbol": str(record.get("symbol", "")),
                "side": str(record.get("side", "")),
                "trade_time": str(record.get("trade_time", "")),
                "order_ref": str(record.get("order_ref", "")),
                "exchange": str(record.get("exchange", "")),
                "account": str(record.get("account", "")),
                "account_code": str(record.get("accountCode", "")),
                "company_name": str(record.get("company_name", "")),
                "contract_description_1": str(record.get("contract_description_1", "")),
                "contract_description_2": str(record.get("contract_description_2", "")),
                "sec_type": str(record.get("sec_type", "")),
                "conid_ex": str(record.get("conidEx", "")),
                "open_close": str(record.get("open_close", "")),
                "liquidation_trade": str(record.get("liquidation_trade", "")),
                "is_event_trading": str(record.get("is_event_trading", "")),
                "supports_tax_opt": str(record.get("supports_tax_opt", "")),
                "order_description": str(record.get("order_description", "")),
            }
            for field, attr in (
                ("size", "size"),
                ("price", "price"),
                ("net_amount", "net_amount"),
                ("conid", "conid"),
            ):
                if field not in record:
                    continue
                with contextlib.suppress(TypeError, ValueError):
                    kwargs[attr] = float(record[field]) if field != "conid" else int(record[field])
            if "trade_time_r" in record:
                with contextlib.suppress(TypeError, ValueError):
                    kwargs["trade_time_epoch"] = int(record["trade_time_r"])
            executions.append(TradeExecution(**kwargs))
        return executions or None

    def _parse_pnl(self, msg: dict[str, Any]) -> PnLUpdate | None:
        args = msg.get("args", {})
        if not isinstance(args, dict) or not args:
            return None
        account, data = next(iter(args.items()))
        if not isinstance(data, dict):
            return None
        kwargs: dict[str, Any] = {"account": str(account)}
        if "rowType" in data:
            with contextlib.suppress(TypeError, ValueError):
                kwargs["row_type"] = int(data["rowType"])
        for field in ("dpl", "nl", "upl", "uel", "mv"):
            if field not in data:
                continue
            with contextlib.suppress(TypeError, ValueError):
                kwargs[field] = float(data[field])
        return PnLUpdate(**kwargs)


class AlertManager:
    """Check live quotes against active price alerts; mark triggered ones in SQLite."""

    def __init__(self, store: SQLiteStore) -> None:
        """Bind the alert manager to the store holding alert definitions.

        Args:
            store: SQLite store read for active alerts and written to when one
                triggers, so a trigger survives a restart and cannot re-fire.
        """
        self._store = store

    def check_quote(self, quote: LiveQuote) -> list[dict[str, Any]]:
        """Return newly-triggered alerts and mark them triggered.

        Returns [] if there is no usable last price. Two cases are deliberately
        different, because conflating them is what made this silent:

          * `last is None` — nothing to compare against.
          * `last_qualifier == "C"` — the price is IBKR's *previous day's close*, not a
            trade. Comparing a threshold to yesterday's close would fire every alert
            still sitting on the wrong side of it, every morning before the open.

        `"H"` (halted) is **not** excluded: the venue has stopped, but that last price is
        a real trade that really happened, so an alert on it is a true statement. It is
        logged so a triggered-but-untradeable alert can be explained afterwards.

        Args:
            quote: The parsed tick to evaluate.

        Returns:
            The alert rows that newly triggered, already marked in the store.
        """
        if quote.last is None:
            return []
        if quote.last_qualifier == "C":
            log.debug("conid %s: ignoring previous-close price %s for alerts", quote.conid, quote.last)
            return []
        if quote.last_qualifier == "H":
            log.warning("conid %s: evaluating alerts against a halted price %s", quote.conid, quote.last)
        active = [a for a in self._store.get_alerts(active_only=True) if a["conid"] == quote.conid]
        triggered = []
        for alert in active:
            hit = (alert["direction"] == "above" and quote.last >= alert["threshold"]) or (
                alert["direction"] == "below" and quote.last <= alert["threshold"]
            )
            if hit:
                self._store.mark_alert_triggered(alert["id"])
                triggered.append(alert)
        return triggered
