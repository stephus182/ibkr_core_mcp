"""IBKRClient — the IBKR Client Portal Web API surface (78 public methods).

Wraps market data, contracts, portfolio, orders, alerts, watchlists, and session
management. Rate limiting and 429/503 backoff are handled transparently by
`rate_limiter.py`, except on a gated order write's own request, which is sent once and raises
on a 429 or a bodyless 503 (`_post`).

**Return types.** 29 endpoints return models from `models.py` — `search_contract` and
`get_secdef` (`Contract`), `get_positions` and `get_all_positions` (`Position`),
`get_trades` (`Trade`), `get_live_orders` (`Order`), `get_account_summary`
(`AccountSummary`), `get_notifications` (`Notification`), `get_accounts`,
`get_account_meta` and `get_subaccounts` (`Account`), `get_auth_status` (`AuthStatus`), `get_alerts` (`Alert`),
`get_mta_alert` (`MTAAlert`), `get_watchlists` (`Watchlist`), `get_watchlist`
(`WatchlistDetail`), `get_currency_pairs` (`CurrencyPair`), `get_secdef_info`
(`SecDefInfo`), `get_contract_info` and `get_contract_info_and_rules` (`ContractDetails`),
`get_contract_rules` (`ContractRules`), `get_futures` (`FutureContract`), `get_stocks`
(`StockSearchResult`), `get_contract_algos` (`Algo`), `get_trading_schedule`
(`TradingSchedule`), `get_market_history` and `get_market_history_paginated`
(`MarketHistory`), `get_option_chain` (`OptionChain`) and `get_brokerage_accounts`
(`BrokerageSession`). The rest are not untyped by accident: every endpoint in
`tests/fixtures/ibkr_live_shapes.json` either returns a model or carries a recorded reason
why it does not, and `test_every_captured_endpoint_is_typed_or_reasoned` fails when a new
capture belongs to neither set. This said "Six"
while naming seven, against a real eight, until 2026-09-17: the paging helper added for
API-17 never reached the list (API-12). Its name is deliberately not repeated in this
sentence — a mutation that removed it from the list above survived while the prose still
carried it. The point of naming them is that the claim can be checked rather than believed,
which only works if something checks it —
`test_the_module_docstring_names_every_method_that_returns_a_model` now does, over a model
set **derived from `models.py`**: its first version froze the six models that existed when
it was written, so the six methods added on 2026-09-17 were invisible to it and this
paragraph would have gone stale with the suite green. The rest return the decoded response as-is, and
their annotations say so. This file claimed to return "typed models from `models.py`
where the shape is stable" from the day it was written until 2026-09-16, when not one
method did (audit finding API-11); the claim is now a list, so it can be checked.

Those models never replace the payload. Each one is also a mapping over exactly what
IBKR sent — `position["mktValue"]`, `dict(position)`, `len(position)` — so a typed
return cannot narrow a 51-key position to seven fields. A record that will not validate
is passed through as the plain dict it arrived as rather than dropped, which is why the
annotations are `list[Position | dict[str, Any]]` and not `list[Position]`. See
`models.py` for the reasoning and `tests/fixtures/ibkr_live_shapes.json` for the
captured responses both are checked against.

**Security invariant.** Every order write method — `place_order`, `modify_order`,
`cancel_order`, `reply_order`, and the `*_and_confirm` variants — runs two
sequential human gates (Touch ID, then a visual confirmation dialog) *before* any
**order-write request** reaches IBKR. One read precedes them, deliberately:
`_ensure_accounts_initialized()` issues IBKR's documented order prerequisite
`GET /iserver/accounts` once per session, so a dead session fails before the human is
asked rather than after. Nothing else does, and no write does — checked transitively by
`tests/security/test_order_write_boundary.py` (SEC-02, 2026-09-16). The gates are
enforced here, at the innermost call site,
precisely so that no caller can route around them; they must never be moved
outward, cached, or made bypassable. Read-only methods (`get_order_preview`, the
order-status readers, alert management) are deliberately ungated. See the Security
section of `CLAUDE.md` before touching any of this.

Endpoint reference: https://www.interactivebrokers.com/docs/web-api/
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import logging
import math
import re
import time
import warnings
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar, cast

import requests
import urllib3

from ibkr_core_mcp import audit
from ibkr_core_mcp.auth import AuthStrategy, BrowserCookieAuth
from ibkr_core_mcp.config import Config, require_loopback_url
from ibkr_core_mcp.exceptions import (
    ConfigError,
    ConfirmationDeclinedError,
    ConfirmationFailedError,
    ConfirmationTimeoutError,
    HumanAuthError,
    IBKRAPIError,
    IBKRCoreError,
    OrderValidationError,
    ReplyNotConfirmedError,
)
from ibkr_core_mcp.human_auth import (
    ORDER_WRITE_AUTHORIZATION_TTL_S,
    OrderWriteAuthorization,
    require_touch_id,
)
from ibkr_core_mcp.models import (
    Account,
    AccountSummary,
    Alert,
    Algo,
    AuthStatus,
    BrokerageSession,
    Contract,
    ContractDetails,
    ContractRules,
    CurrencyPair,
    FutureContract,
    MarketHistory,
    MTAAlert,
    Notification,
    OptionChain,
    Order,
    Position,
    SecDefInfo,
    StockSearchResult,
    Trade,
    TradingSchedule,
    Watchlist,
    WatchlistDetail,
    parse_many,
    parse_one,
)
from ibkr_core_mcp.order_confirm import (
    MULTIPLIER_ASSET_CLASSES,
    child_tif_defect,
    confirm_bracket_dialog,
    confirm_cancel_dialog,
    confirm_modify_dialog,
    confirm_order_dialog,
    confirm_reply_dialog,
    reply_message_text,
)
from ibkr_core_mcp.rate_limiter import _DEFAULT_MAX_RETRIES, with_retry

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Account IDs are uppercase alphanumeric, 4–12 chars (e.g. "U1234567", "DU12345").
# This prevents path traversal in URLs and matches the claude_tools validator.
_ACCOUNT_ID_RE = re.compile(r"^[A-Z0-9]{4,12}$")

# Every numeric path segment: order and alert IDs (CP API reference: order/status example
# ".../order/status/1234567890"; alertId documented as "int. Required"), conids, positions
# page indices and FYI notification IDs — all non-negative integers in IBKR's
# documentation. `[0-9]` rather than `\d`, which matches Unicode digits that int() accepts
# and a URL path does not (SECURITY.md § confused deputy). One rule, one regex: until
# 2026-09-17 a byte-identical `_ORDER_ID_RE` sat six lines above this one behind its own
# validator and message (SEC-R7); `_require_numeric` is now the single validator.
_NUMERIC_PATH_SEGMENT_RE = re.compile(r"^[0-9]+$")

# The two delivery channels IBKR documents, and the only two values that form a real path.
_DELIVERY_OPTIONS = frozenset({"device", "email"})

# IBKR reply IDs are documented as "String. Required" with example value
# "a12b34c5-d678-9e012f-3456-7a890b12cd3e" — hex + hyphens, non-standard
# UUID grouping (not 8-4-4-4-12), so match on charset/length, not exact
# segment structure. Source: docs/audits/audit-evidence/scrapes/cpapi-v1.md
# (https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order-reply-confirmation)
#
# **Measured 2026-09-16 against 24 reply IDs IBKR actually sent**, recovered from the
# persisted `ibkr_replies` reply logs of real orders placed 2026-09-10/11 (claudia_ui's
# decision store, which is not part of this repository). All 24 matched. Every one was a
# standard lowercase UUID — 36 characters, 8-4-4-4-12 — which the *documented example is
# not*: its third group is six characters. Matching on charset rather than on UUID
# structure is what lets this accept both, and tightening it to a UUID pattern would
# reject the only example IBKR publishes. The IDs themselves are deliberately not
# reproduced here: this repository is public and they are the account holder's.
_REPLY_ID_RE = re.compile(r"^[0-9a-fA-F-]{1,64}$")

# ---------------------------------------------------------------------------
# Market history pagination helpers
# /iserver/marketdata/history is capped at 1000 data points per request.
# Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/historical-market-data
# ---------------------------------------------------------------------------

_PERIOD_RE = re.compile(r"^(\d+)(min|h|d|w|m|y)$", re.IGNORECASE)
_UNIT_TO_DAYS: dict[str, float] = {
    "min": 1 / 1440,
    "h": 1 / 24,
    "d": 1,
    "w": 7,
    "m": 30,
    "y": 365,
}
# Bars per calendar day, used only for pagination chunk sizing — not exposed to callers.
#
# These are deliberately the WORST CASE: a continuously-traded instrument (a ~24h futures
# session) with `outsideRth=true`. Sizing for US equity regular hours under-counts a futures
# day by ~3.7x, and an under-count is what silently loses data.
#
# The previous table claimed "US equity trading hours" and was wrong for every intraday
# size. Measured live 2026-09-15 (GLD, outsideRth=true), requesting exactly one chunk width
# and comparing what arrived:
#
#     bar     old value   chunk asked   actually spanned   implied true bpd
#     1min    135.0       7d            1.03d              ~971
#     5min    27.0        29d           7.14d              ~140
#     30min   4.5         177d          43.15d             ~23
#     1h      3.25        246d          89.25d             ~11
#     4h      0.8         1000d         331d               ~3
#     1d      0.69        1000d         1456d              0.687   <- correct
#     1w      0.143       1000d         1454d              0.144   <- correct
#
# Only the daily and weekly entries were right. Note also that bars-per-*calendar*-day is
# not a constant: it falls as a window covers more weekends. That is why correctness cannot
# rest on this table at all — `get_market_history_paginated` advances its cursor by the data
# it actually received, and these values only decide how many requests that takes.
_BARS_PER_CALENDAR_DAY: dict[str, float] = {
    "1min": 1440.0,
    "2min": 720.0,
    "3min": 480.0,
    "5min": 288.0,
    "10min": 144.0,
    "15min": 96.0,
    "30min": 48.0,
    "1h": 24.0,
    "2h": 12.0,
    "3h": 8.0,
    "4h": 6.0,
    "8h": 3.0,
    "1d": 0.69,
    "1w": 0.143,
    "1m": 0.033,
}

# The largest `period` for which IBKR permits each `bar`, in calendar days.
#
# From the official Step Size table ("the permitted minimum and maximum bar size for any
# given period"), scraped 2026-09-15 from
# https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/historical-market-data
#
#     period      1min  1h        1d        1w          1m       3m       6m       1y      2y/3y    15y
#     bar         1min  1min-8h   1min-8h   10min-1w    1h-1m    2h-1m    4h-1m    8h-1m   1d-1m    1w-1m
#
# A request outside the table is NOT rejected. Measured 2026-09-15, `7d/1min` returned real
# 1-minute bars, merely capped at 1000 — but the documented contract does not promise that,
# and the same class of out-of-range input (uppercase units) is already known to make this
# endpoint silently substitute a different bar size. Staying inside the table is what keeps
# the returned bar size the one that was asked for.
_MAX_PERIOD_DAYS_FOR_BAR: dict[str, float] = {
    "1min": 1,
    "2min": 1,
    "3min": 1,
    "5min": 1,
    "10min": 7,
    "15min": 7,
    "30min": 7,
    "1h": 30,
    "2h": 90,
    "3h": 90,
    "4h": 180,
    "8h": 365,
    "1d": 1095,
    "1w": 5475,
    "1m": 5475,
}
# Seconds in one bar of each size `get_market_history_paginated` pages. Used to anchor the
# next window one bar AFTER the oldest bar held (see the loop). A month is taken as 31 days:
# on daily and longer bars IBKR ends an anchored window one bar before the anchor, so any
# anchor inside the following bar is lossless and at worst repeats the oldest bar, which the
# de-duplication removes.
_BAR_SECONDS: dict[str, int] = {
    "1min": 60,
    "2min": 120,
    "3min": 180,
    "5min": 300,
    "10min": 600,
    "15min": 900,
    "30min": 1800,
    "1h": 3600,
    "2h": 7200,
    "3h": 10800,
    "4h": 14400,
    "8h": 28800,
    "1d": 86400,
    "1w": 7 * 86400,
    "1m": 31 * 86400,
}
_MAX_POINTS = 1000
_CHUNK_SAFETY = 0.80  # target 80% of limit per chunk
_MAX_CHUNKS = 120  # runaway guard; a stalled cursor must not loop forever

# How many times one window may be doubled after IBKR answers it with `points: 0`. Four
# doublings take a 1-day chunk to 16 days, far past any weekend or market holiday, and the
# broken case measured on 2026-09-22 needed exactly one.
_MAX_WIDENINGS = 4


_SECOND_BAR_RE = re.compile(r"^\d+\s*s$", re.IGNORECASE)


def _whole_or_fraction(value: Any) -> int | float:
    """A quantity as IBKR should see it: an int when it is whole, the fraction itself otherwise.

    JSON carries `10` and `10.0` alike; both are the whole number 10 and go out as `10`, as every
    order and preview was sent until 2026-11-07. `1000.5` stays `1000.5` (register F37). An int
    stays an int without a trip through float, so a quantity above 2**53 keeps its exact value
    (review, 2026-11-07); a bool is a number here only in the sense it always was (`True` → 1).
    Not finite (`inf`, `nan` — `1e400` is valid JSON and parses to `inf`) is the CALLER's refusal:
    this function only shapes the number.
    """
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    number = float(value)
    return int(number) if number.is_integer() else number


def _bar_problem(bar: Any) -> str | None:
    """Why `bar` is refused, or None.

    Second bars exist at IBKR — `bar=1S` returns genuine one-second bars, `barLength: 1` —
    but their `t` is 60 seconds apart: the last of 300 bars ending 13:59:58 ET is stamped
    18:53:59 (measured 2026-09-25 and 2026-10-05, register F22). This package never changes a
    stamp (operator, 2026-10-05), so this package refuses them with that reason — naming itself as
    the one refusing and IBKR as the one returning them (register F39: a passive "are refused" let a
    model tell the user "IBKR refuses them") — rather than lowercasing them into IBKR's HTTP 500 for `1s`. Any other size outside the step table is refused with the
    table: IBKR answers a size it does not know with a size of its own, silently.
    """
    text = str(bar).strip()
    offered = ", ".join(_BAR_SECONDS)
    if _SECOND_BAR_RE.match(text):
        return (
            f"bar {bar!r}: this package does not offer second bars — IBKR does return them, but with stamps "
            f"60 seconds apart (the last of 300 one-second bars ending 13:59:58 ET is stamped 18:53:59), and "
            f"this package never changes a stamp. Bars offered: {offered}."
        )
    if text.lower() not in _BAR_SECONDS:
        return f"bar {bar!r} is not a size IBKR offers: {offered}."
    return None


def _bar_seconds(bar: str) -> int:
    """Seconds in one bar, for a bar size IBKR's step table offers; ValueError otherwise."""
    if problem := _bar_problem(bar):
        raise ValueError(problem)
    return _BAR_SECONDS[bar.lower()]


def _parse_period_days(period: str) -> float | None:
    """Return approximate calendar days for a period string, or None if unparseable."""
    m = _PERIOD_RE.match(period)
    if not m:
        return None
    return float(m.group(1)) * _UNIT_TO_DAYS[m.group(2).lower()]


def _period_days(period: str) -> float:
    """Approximate calendar days of a period, or ValueError if IBKR's grammar does not hold it.

    The grammar is a whole number and a unit — "{1-30}min, {1-8}h, {1-1000}d, {1-792}w,
    {1-182}m, {1-15}y"
    (https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/historical-market-data).
    **A period outside it is not rejected by IBKR**: the endpoint answers with a window of its
    own and nothing in the response says so (measured 2026-07-06: `6M` returned four months of
    dailies before the unit was lowercased here; the model sent `ytd` twice in 2026-09 and was
    told it had its year to date). So the refusal has to be this side of the request.

    The shape is what is checked — a number of at least one, and a unit. The per-request
    ranges are not: `get_market_history_paginated` reaches past them by design.
    """
    days = _parse_period_days(period) if isinstance(period, str) else None
    if not days:
        raise ValueError(
            f"period {period!r} is not in IBKR's grammar — a whole number and a unit: min, h, d, w, "
            "m (months) or y, e.g. '30d', '6m', '1y'; a span like year-to-date is given in days. "
            "IBKR does not reject such a period: it answers with a window of its own."
        )
    return days


def _period_problem(period: Any) -> str | None:
    """The sentence `_period_days` refuses `period` with, or None — for a caller that answers
    in words (the tool layer, which may not put an exception's text in a result)."""
    try:
        _period_days(period)
    except ValueError as refusal:
        return str(refusal)
    return None


def _chunk_days_for_bar(bar: str) -> int:
    """Calendar days per request chunk: under the point cap AND inside IBKR's step table.

    Two independent ceilings, both of which the previous version ignored:

    1. **The 1000-point cap.** Exceeding it does not error — the endpoint returns the newest
       1000 bars and drops the rest silently.
    2. **The permitted period for this bar size** (`_MAX_PERIOD_DAYS_FOR_BAR`). A 1-minute
       bar is only offered for periods up to 1d, however few points that is.

    The old floor of `max(7, ...)` made the result at least a week for every bar size, which
    for `1min` is ~10,000 points against a 1000-point cap — so every intraday chunk asked for
    roughly an order of magnitude more than could come back. Now floored at one day, which is
    the smallest period this function can express.
    """
    b = bar.lower()
    bpd = _BARS_PER_CALENDAR_DAY.get(b, 0.69)
    by_points = int(_MAX_POINTS * _CHUNK_SAFETY / bpd)
    by_step = int(_MAX_PERIOD_DAYS_FOR_BAR.get(b, 1000))
    return max(1, min(1000, by_points, by_step))


def _fits_in_one_call(total_days: float, bar: str) -> bool:
    """Whether a whole request can be served by a single un-paginated call.

    The pagination loop's cursor advances to the oldest bar that actually ARRIVED, so once
    inside it correctness no longer depends on any size estimate. The fast path skips that
    loop, and therefore does depend on one — which is only safe when the estimate says the
    request fits inside the endpoint's 1000-point cap with the same safety margin every
    chunk width uses.

    Guarding the fast path on `total_days <= chunk_days` alone was not enough: chunk widths
    are floored at one day, and one day of 1-minute bars is 1440 points. `1min` is the only
    bar size whose floor exceeds the cap, and `period="1d", bar="1min"` therefore returned
    the newest 1000 bars — 69.4% of the day — with no error (found 2026-09-16; the loop
    itself was fixed in 2a228d7, whose live checks used 5d/1min and 30d/5min, both of which
    take the loop).

    Under-estimating is the safe direction here: it costs an extra request, never data.

    Source for the cap: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/historical-market-data
    """
    return total_days * _BARS_PER_CALENDAR_DAY.get(bar.lower(), 0.69) <= _MAX_POINTS * _CHUNK_SAFETY


log = logging.getLogger(__name__)


def _order_write_scope(kind: str, account_id: str, body: Mapping[str, Any], order_id: str | None = None) -> str:
    """The transaction's own data as a scope string — what one Gate 1 is bound to.

    The canonical body is exactly what reaches IBKR: display-only `_`-prefixed keys are
    dropped (they never leave the machine), keys are sorted, values serialised with
    `default=str`. Hashed so the scope is opaque and fixed-length; a body altered after the
    fingerprint — a price, the quantity, the conid — hashes differently and the
    authorization no longer covers it (EU RTS 2018/389 Art. 5(1)(d), in code). The scope is
    of the body *as sent*, not of its economics: `7900` and `7900.0` are different bodies,
    which is right, because a chain always carries one body object end to end.

    The account is part of the scope. It was not until 2026-09-17: the scope held the body
    and the order id only, so an authorization earned for one account covered a
    byte-identical body sent to another, and a human who approved a write against account A
    could have had it carried to account B without a second prompt (audit finding SEC-07).
    `account_id` is required rather than optional so a call site that forgets it fails
    loudly instead of quietly minting the weaker scope.

    Args:
        kind: "place", "modify", "cancel", "place_bracket" or "attach". It is part of the
            scope, so an authorization earned for one kind can never cover another — a
            bracket's authorization is not a single order's, even where the parent body
            matches. An attach's scope also carries the parent's id, so an authorization
            earned for one parent never covers a child of another.
        account_id: The account the write is aimed at — part of the transaction.
        body: The order body about to be sent. For a bracket this is the whole ticket array
            wrapped as `{"orders": [...]}`, so every leg is inside the scope; bound to the
            parent alone, a child could be altered after the fingerprint and still ride it.
        order_id: The live order's id for modify/cancel, part of the scope.

    Returns:
        `"<kind>:<account>:<digest>"`, or `"<kind>:<account>:<order_id>:<digest>"` when an
        order id is given.
    """
    canonical = {k: v for k, v in body.items() if not str(k).startswith("_")}
    digest = hashlib.sha256(json.dumps(canonical, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]
    head = f"{kind}:{account_id}"
    return f"{head}:{order_id}:{digest}" if order_id is not None else f"{head}:{digest}"


def _order_label(order: Mapping[str, Any]) -> str:
    """`BUY 1 ES` — the one line every Gate 1 prompt and every dialog names an order by.

    Read once here so the prompt, the authorization and the reply dialogs cannot disagree
    about which order they are for. `ticker` is IBKR's field; `symbol` is what a caller
    may still say; either is accepted, as `place_order` always has.
    """
    symbol = order.get("ticker", order.get("symbol", "UNKNOWN"))
    return f"{order.get('side', '?')} {order.get('quantity', '?')} {symbol}"


_F = TypeVar("_F", bound=Callable[..., Any])


def _write_decision(exc: BaseException) -> str:
    """The audit record's `decision` for a write that raised: the gates' own outcomes by type.

    `ConfirmationFailedError` is `error`, ahead of the `HumanAuthError` line it would otherwise
    meet: Gate 2 ended with no human decision after Touch ID was passed, and `denied` is Gate 1's
    word (feedback A6, 2026-12-07).
    """
    if isinstance(exc, ConfirmationTimeoutError):
        return "timed_out"
    if isinstance(exc, (ConfirmationDeclinedError, ReplyNotConfirmedError)):
        return "declined"
    if isinstance(exc, ConfirmationFailedError):
        return "error"
    if isinstance(exc, HumanAuthError):
        return "denied"
    if isinstance(exc, (OrderValidationError, ConfigError, ValueError)):
        return "refused"
    return "error"


def _audited_write(action: str) -> Callable[[_F], _F]:
    """Every gated write leaves one redacted audit record — sent, denied, declined, timed out,
    refused or in error — with the call's arguments summarised (`audit.summarise`: the order's
    recognisable fields, the account id masked at record time) and the human as the actor
    (MCP security checklist 8.1, 2026-11-09). On the gated method itself, beside the gates, for
    the reason the gates are there: a wrapper one level up can be bypassed by calling what it
    wraps. `tests/security/test_order_write_boundary.py` holds that every `GATED_OWNERS` member
    carries it under its own name."""

    def wrap(fn: _F) -> _F:
        @functools.wraps(fn)
        def run(self: Any, *args: Any, **kwargs: Any) -> Any:
            started = time.monotonic()
            try:
                result = fn(self, *args, **kwargs)
            except BaseException as exc:
                audit.record(
                    "order_write",
                    actor="operator",
                    action=action,
                    params=audit.summarise(args, kwargs),
                    decision=_write_decision(exc),
                    outcome=type(exc).__name__,
                    duration_ms=int((time.monotonic() - started) * 1000),
                )
                raise
            audit.record(
                "order_write",
                actor="operator",
                action=action,
                params=audit.summarise(args, kwargs),
                decision="sent",
                duration_ms=int((time.monotonic() - started) * 1000),
            )
            return result

        return cast(_F, run)

    return wrap


@contextlib.contextmanager
def _audited_before_the_gated_write(action: str, *args: Any) -> Iterator[None]:
    """The record of a chained write that ends before it reaches its gated method.

    `place_order_and_confirm` and `modify_order_and_confirm` ask for Touch ID themselves, once
    for the whole chain, and only then enter `place_order` / `modify_order`, which carry
    `_audited_write`. A Touch ID refused there ended the write with no record at all, on the two
    calls a host normally places and modifies through (review of 2026-12-17, segment S1,
    finding 1). What ends inside this block is recorded under the gated method's name
    (`action`), with the arguments of a direct call to it (`args`), the decision read from the
    exception: for a Touch ID not passed, the line that method writes when called directly.

    Nothing is recorded when the block ends normally: the gated method is entered next and
    records the write itself, and a second record would count one order twice. So this is a
    block around the steps before that call, and not `_audited_write` on the entry point.
    """
    started = time.monotonic()
    try:
        yield
    except BaseException as exc:
        audit.record(
            "order_write",
            actor="operator",
            action=action,
            params=audit.summarise(args, {}),
            decision=_write_decision(exc),
            outcome=type(exc).__name__,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        raise


def _authorize_order_write(
    reason: str, scope: str, label: str, ttl_s: float = ORDER_WRITE_AUTHORIZATION_TTL_S
) -> OrderWriteAuthorization:
    """Gate 1 for one order write: Touch ID, then the authorization it grants.

    Lives here, beside the standalone prompts, so that every Gate 1 in the package goes
    through the one `require_touch_id` reference this module holds — one seam to reason
    about, one seam a test doubles. (A first cut put it in `human_auth`, where it called
    that module's own reference and slipped past every existing double; 2026-09-11.)

    Args:
        reason: The Touch ID prompt text, completing "Python is trying to …".
        scope: The transaction's own data, from `_order_write_scope`.
        label: The order's one-line description, for the reply dialogs' title.
        ttl_s: Validity window; `ORDER_WRITE_AUTHORIZATION_TTL_S` unless a test shortens it.

    Returns:
        The authorization. Raises `HumanAuthError` (from `require_touch_id`) on any denial.
    """
    require_touch_id(reason)
    return OrderWriteAuthorization(scope, label, time.monotonic(), ttl_s)


def _validate_account_id(account_id: str) -> None:
    """Raise ConfigError if account_id is not a valid IBKR account ID."""
    if not account_id or not _ACCOUNT_ID_RE.fullmatch(account_id):
        raise ConfigError(f"Invalid account_id {account_id!r}: must be 4–12 uppercase alphanumeric chars.")


def _validate_order_id(order_id: str) -> None:
    """Raise ConfigError if order_id/alert_id is not a valid IBKR numeric ID.

    Prevents path traversal in URLs built by f-string interpolation — the same
    threat _validate_account_id addresses for account_id. Applies to order_id
    and alert_id (IBKR reuses the same numeric ID namespace for both — see
    docs/audits/security-audit-2026-07-11.md H-2). The rule is `_require_numeric`'s,
    shared with conids, page indices and notification IDs (SEC-R7).

    It also keeps out IBKR's cancel-all id. IBKR's Cancel Order page: "Submitting '-1' will
    cancel all open orders", measured true on 2026-11-12: one DELETE of `-1` cancelled every
    working order, one placed through this package and one placed on IBKR Mobile. And IBKR
    itself returns order_id "-1" for a bracket child it failed to place. So the rule must never
    admit a sign (register F51; `test_cancel_order_refuses_ibkrs_cancel_all_id_before_any_gate`).
    """
    _require_numeric(order_id, "order_id/alert_id")


def _validate_reply_id(reply_id: str) -> None:
    """Raise ConfigError if reply_id is not a plausible IBKR reply ID."""
    if not reply_id or not _REPLY_ID_RE.fullmatch(reply_id):
        raise ConfigError(f"Invalid reply_id {reply_id!r}: must be a hex/hyphen string.")


def _require_numeric(value: object, label: str) -> None:
    """Raise ConfigError unless `value` is a non-negative integer, or text spelling one.

    Type annotations do not survive into the interpolation. `get_contract_info(conid: int)`
    renders whatever it is handed, and `/iserver/secdef/search` returns `conid` as a
    **string** ("265598"), so a string here is an ordinary value rather than a hypothetical
    misuse. Invariant 9 asks that every path-interpolated identifier pass a regex; these
    are identifiers, so they do.
    """
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ConfigError(f"Invalid {label} {value!r}: must be a non-negative integer.")
    text = str(value)
    if not _NUMERIC_PATH_SEGMENT_RE.fullmatch(text):
        raise ConfigError(f"Invalid {label} {value!r}: must be a non-negative integer.")


def _validate_conid(conid: int | str) -> None:
    """Raise ConfigError if conid is not a non-negative integer."""
    _require_numeric(conid, "conid")


def _validate_page(page: int | str) -> None:
    """Raise ConfigError if a positions page index is not a non-negative integer."""
    _require_numeric(page, "page")


def _validate_notification_id(notification_id: str) -> None:
    """Raise ConfigError if notification_id is not a non-negative integer.

    IBKR's own 400 for this endpoint reads "Missing, empty, **non-numeric**, or
    out-of-range parameter", so numeric is the documented shape, not an inference.
    Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-fy-is-and-notifications/read-fyi-notification.md
    """
    _require_numeric(notification_id, "notification_id")


def _validate_delivery_option(option: str) -> None:
    """Raise ConfigError unless `option` is one of the two documented delivery channels.

    IBKR publishes exactly two, and they are different endpoints rather than one
    parameterised path — see `update_delivery_option` for what differs between them.
    """
    if option not in _DELIVERY_OPTIONS:
        raise ConfigError(f"Invalid delivery option {option!r}: must be one of {sorted(_DELIVERY_OPTIONS)}.")


def _reply_not_confirmed_message(question: str, refusal: HumanAuthError, *, at_touch_id: bool) -> str:
    """What happened and why, for a reply IBKR was answered no to (register F34).

    One sentence a consumer can show as it is: IBKR asked, why it was not confirmed — declined
    at the dialog, nobody answered in time, or the dialog's own reason — and the question,
    cleaned as the dialog showed it and folded onto one line. Never "nothing was sent" (the
    write had been posted when IBKR asked), never "cancelled", and not the words "timed out",
    which a consumer may still read as the Gate 2 timeout.

    `at_touch_id` (feedback A3, 2026-12-07): the reply's own Touch ID was not passed, so no
    dialog was shown. One reason, "Touch ID was not passed for it", whether it was refused,
    not answered in 60 s or unavailable; the detail stays in `__cause__`.
    """
    if at_touch_id:
        why = "Touch ID was not passed for it"
    elif isinstance(refusal, ConfirmationDeclinedError):
        why = "it was declined at the dialog"
    elif isinstance(refusal, ConfirmationTimeoutError):
        why = "nobody answered the dialog in time"
    else:
        why = f"the dialog could not be completed ({refusal})"
    sentence = f"IBKR asked for a confirmation before accepting the request, and {why} — IBKR was answered no."
    asked = " ".join(reply_message_text(question).split())
    return f'{sentence} IBKR\'s question: "{asked}"' if asked else sentence


def _as_reply_list(data: Any) -> list[dict[str, Any]]:
    """Normalize a /iserver/reply/{replyId} JSON body to list[dict] (place_order's shape)."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return [data]
    return []


def _as_reply_dict(data: Any) -> dict[str, Any]:
    """Normalize a /iserver/reply/{replyId} JSON body to dict (modify_order's shape)."""
    if isinstance(data, dict):
        return data
    if isinstance(data, list) and data:
        return data[0]
    return {}


def _flatten_buckets(data: Any, path: str) -> list[Any]:
    """The rows of a response that is either a bare array or an object of arrays.

    `/trsrv/futures` and `/trsrv/stocks` answer `{"ES": [...], "CL": [...]}` keyed by
    symbol, `/iserver/currency/pairs` keyed by currency and `/portfolio/positions/{conid}`
    keyed by account id; each is flattened to one list, and a bare array is itself. Four
    methods spelled this four ways until 2026-09-17, and three of them iterated the VALUES
    of whatever object arrived — so a 2xx `{"error": "…"}`, the shape IBKR uses for a
    rejection, became the characters of its message and `parse_many` was handed
    one-character rows with IBKR's words discarded (API-R10). An object with no array in it
    is not a set of buckets: one carrying `error` is raised as `IBKRAPIError` with IBKR's
    message, and any other is no rows.
    """
    if isinstance(data, list):
        return data
    if not isinstance(data, dict):
        return []
    buckets = [bucket for bucket in data.values() if isinstance(bucket, list)]
    if not buckets and "error" in data:
        raise IBKRAPIError(f"{path} returned an error: {data['error']}")
    return [row for bucket in buckets for row in bucket]


def _decode(resp: requests.Response, path: str) -> Any:
    """IBKR's JSON body — or `IBKRAPIError`, never a `requests` exception.

    `with_retry` has already raised on every non-2xx status, so everything arriving here
    answered 200..299. That is not a promise of JSON: the Client Portal Gateway serves an
    HTML page once its session lapses, and an empty 200 is what a proxy in front of it
    returns. `resp.json()` then raises `requests.exceptions.JSONDecodeError`, which is
    **outside this package's hierarchy** — so a caller doing exactly what `exceptions.py`
    tells it to do, `except IBKRCoreError`, did not catch it, and the message it got
    ("Expecting value: line 1 column 1") named neither the endpoint nor what arrived.
    Measured 2026-09-17; audit finding API-15.

    One function rather than a `try` repeated at six call sites, for the reason API-10
    recorded: when a rule has to be spelled out in N places, it ends up holding in N-1.
    `ping` is the single exemption — a liveness probe that answers False rather than
    raising — and `test_every_client_request_helper_decodes_through_the_same_guard` fails
    if a seventh decode appears beside this one instead of through it.

    Args:
        resp: A response `with_retry` has already accepted as 2xx.
        path: The request path, for the error message.

    Returns:
        The decoded body, exactly as IBKR sent it.

    Raises:
        IBKRAPIError: The body did not decode. Carries the status and, as `with_retry`
            does for an error status, at most 400 characters of what arrived.
    """
    try:
        return resp.json()
    except (ValueError, requests.exceptions.InvalidJSONError) as exc:
        try:
            preview = resp.text[:400]
        except Exception:  # a body that cannot even be read is still an API error, not a crash
            preview = ""
        raise IBKRAPIError(
            f"IBKR gateway returned HTTP {resp.status_code} for {path} with a body that is not JSON: {preview}",
            status_code=resp.status_code,
        ) from exc


@dataclass(frozen=True)
class BracketPairing:
    """Which terminal entry belongs to which bracket ticket, and what did not add up.

    `place_bracket_and_confirm` returns IBKR's terminal entries in IBKR's order. **That order
    is not the order the tickets were submitted in** — measured live 2026-09-21 on two separate
    sends, both of which returned `[child, parent]` for a `[parent, child]` submission. Any
    read-back pairing `entries[i]` with `tickets[i]` is therefore wrong, and this exists so no
    caller has to rediscover that.

    Matching is by identifier: the parent is the entry whose `local_order_id` echoes the
    `cOID` we chose, and a child is an entry whose `parent_order_id` is the parent's
    `order_id`.

    **A specific submitted child cannot be mapped to a specific returned entry**, and this
    deliberately does not pretend otherwise. IBKR echoes no identifier of ours on a child: the
    parent carries `local_order_id`, a child carries only its own `order_id` plus
    `parent_order_id`, and a `cOID` on a child is forbidden (`_bracket_tickets` refuses one).
    So `children` is the SET of child entries, not a per-ticket list. With v1's single child
    that distinction is invisible; with two it is the difference between a fact and a guess.

    `problems` is empty when every ticket got an entry and every child names the parent. It is
    prose for a human, because the caller's job is to decide what to tell one.
    """

    # `Mapping`, not `dict`: a typed IBKR row is a `collections.abc.Mapping` and is NOT a
    # `dict` (see `models.IBKRResponse`). Declared this way from the release that first
    # publishes this type, because widening it later would be the breaking change — a
    # consumer annotating `dict[str, Any]` would go red, which is exactly what happened to
    # claudia_ui's Protocols on 2026-09-17 (API-R6). Raw wire dicts satisfy it unchanged.
    parent: Mapping[str, Any] | None
    children: tuple[Mapping[str, Any], ...]
    unmatched: tuple[Mapping[str, Any], ...]
    problems: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """Every ticket accounted for and every child linked to the parent."""
        return not self.problems


def pair_bracket_response(tickets: Sequence[Mapping[str, Any]], entries: Sequence[Mapping[str, Any]]) -> BracketPairing:
    """Pair a bracket's terminal entries to the tickets that were sent. Pure, no network.

    Closes three gaps found on 2026-09-21, all of which a read-back would otherwise carry:

    * nothing confirmed IBKR had actually **attached** the child — we validated our own intent
      twice before the POST and never checked the result, so an accepted-but-unattached child
      would be a live independent opposite-side order that every check reported as success;
    * nothing asserted **one entry per ticket**, so a dropped leg was invisible;
    * the response order is not the submission order (see `BracketPairing`).

    `tickets` is the list `_bracket_tickets` produced — parent first, then children.

    **Public on purpose** (decided 2026-09-21, before the 2.1.0 release pinned it). What it
    encodes is IBKR's wire format, which is this package's job; `place_bracket_and_confirm`
    already calls it, so moving it to the caller would either duplicate the rule or lose the
    check; and a protocol rule living in two repositories drifts silently with nothing able to
    see it. The alternative considered was keeping it private until a consumer existed — it was
    rejected because a frozen dataclass can GAIN fields without breaking anyone, so being
    slightly incomplete is cheap to fix while being duplicated is not.
    """
    if not tickets:
        return BracketPairing(None, (), tuple(entries), ("no tickets were submitted",))
    parent_ticket, child_tickets = tickets[0], tickets[1:]
    coid = str(parent_ticket.get("cOID") or "")
    # `Mapping`, not `dict`. This is public API, so `entries` may be rows a caller already
    # holds — and a typed IBKR row is a Mapping and is not a dict, so a `dict` filter
    # discarded every one of them and reported the whole bracket missing rather than
    # raising. Silent, and in the direction of a false alarm about live orders.
    rows = [e for e in entries if isinstance(e, Mapping)]

    parent_entry = next((e for e in rows if str(e.get("local_order_id") or "") == coid), None)
    problems: list[str] = []
    if parent_entry is None:
        problems.append(f"no terminal entry carries the parent's cOID ({coid!r})")
    parent_oid = str(parent_entry.get("order_id") or "") if parent_entry else ""

    children: list[Mapping[str, Any]] = []
    unmatched: list[Mapping[str, Any]] = []
    for entry in rows:
        if entry is parent_entry:
            continue
        link = entry.get("parent_order_id")
        if link is None:
            unmatched.append(entry)
        elif parent_oid and str(link) != parent_oid:
            # The catastrophic shape: a child attached to SOMETHING ELSE.
            problems.append(f"a child names parent_order_id {link!r}, which is not this parent ({parent_oid!r})")
            unmatched.append(entry)
        else:
            children.append(entry)

    if len(children) != len(child_tickets):
        problems.append(f"{len(child_tickets)} child ticket(s) submitted, {len(children)} linked back")
    if len(rows) != len(tickets):
        problems.append(f"{len(tickets)} ticket(s) submitted, {len(rows)} terminal entry/entries returned")
    for entry in unmatched:
        # IBKR's own words, when it gave any — a refused leg says why, and that sentence is
        # the most useful thing a human can be shown.
        said = entry.get("text") or entry.get("order_status")
        problems.append(f"an entry matched no ticket: {said!r}" if said else "an entry matched no ticket")

    return BracketPairing(parent_entry, tuple(children), tuple(unmatched), tuple(problems))


# The states in which IBKR will take a child on an existing order. A parent in any other
# state — filled, cancelled, inactive — is refused before any gate (design 2026-10-17 § 1).
_ATTACHABLE_PARENT_STATUSES = frozenset({"PreSubmitted", "Submitted", "PendingSubmit", "ApiPending"})
# IBKR's order-status read spells the side as a letter (measured 2026-09-22); a body wants the word.
_STATUS_SIDE = {"B": "BUY", "S": "SELL", "BUY": "BUY", "SELL": "SELL"}
# The status read names the type in IBKR's long form; the body takes the short one.
_STATUS_ORDER_TYPE = {
    "LIMIT": "LMT",
    "MARKET": "MKT",
    "STOP": "STP",
    "STOP_LIMIT": "STOP_LIMIT",
    "STP LMT": "STOP_LIMIT",
}


def _children_count(status: Mapping[str, Any]) -> int:
    """How many children IBKR already reports on a parent.

    `children_order_ids` is a STRING on the status read, **semicolon**-separated — measured
    2026-10-18 with two children attached to one Ford parent: `"<id>;<id>"`
    (`docs/ibkr-api-behaviors-reference.md`). The 2026-09-22 reading saw one child, so the
    separator was unmeasured and a comma was assumed until the live session showed otherwise.
    A comma is still accepted; a list is accepted in case IBKR ever changes its mind; an
    absent field is zero.
    """
    raw = status.get("children_order_ids")
    if isinstance(raw, list | tuple):
        return len(raw)
    return len([x for x in re.split(r"[;,]", str(raw or "")) if x.strip()])


def _parent_from_status(order_id: str, status: Mapping[str, Any], *, multiplier: Any = None) -> dict[str, Any]:
    """A working IBKR order as a parent ticket for the bracket rules and the bracket dialog.

    Everything a child derives — contract, side, size, TIF — comes from IBKR's record, never
    from a caller's copy. The parent is never re-sent: `cOID` here is the link a child carries
    as `parentId` (IBKR's own order id), which is what makes `_bracket_tickets`' link rule
    apply unchanged. A parent in any state but working is refused before any gate.

    The display-only key `_working_at_ibkr` is the bracket dialog's extra row for an attach:
    the parent is IBKR's, in this state, already carrying this many children. `_`-prefixed,
    like every display key here, so `_bracket_tickets` strips it and it never reaches the wire.

    **A future names its contract (claudia_ui's feedback of 2026-11-25, A2).** Seen live
    2026-11-06 on one MES lot: no row of the Parent section named the month, and the size
    read `1 (multiplier unknown)`. Two display keys, on a `FUT` parent only:

    - `_current_description`, IBKR's own sentence for the order with its state
      (`_described_with_status`, as the cancel dialog shows it). It names the month and is in
      the read already made.
    - `_multiplier`, when `multiplier` is given: the one fact about the contract this read
      never carries. The caller of the attach states it for the child, and the ticket sent is
      this contract by construction (`_complete_child`); a child that names another contract
      states it for that one and lends nothing (`_stated_multiplier`). Without it the parent
      says `_multiplier_unknown`, as before. It is the host's statement, shown as on the place
      and bracket dialogs; nothing here checks its value.

    A stock parent's rows are the ones accepted live on 2026-10-18 and gain nothing; an
    option parent is left as it was, for the options work (the feedback's A).

    Raises:
        ValueError: The parent is not working, or IBKR's record lacks a side, a size or a
            conid — a child cannot be derived from what is not there, and nothing is guessed.
    """
    state = str(status.get("order_status") or status.get("status") or "").strip()
    if state not in _ATTACHABLE_PARENT_STATUSES:
        raise ValueError(
            f"Order {order_id} is {state or 'in an unknown state'}, not working — nothing can be attached to it"
        )
    side = _STATUS_SIDE.get(str(status.get("side") or "").strip().upper())
    if side is None:
        raise ValueError(f"Order {order_id}: IBKR reports no side, so a child's side cannot be derived")
    quantity = status.get("total_size", status.get("size"))
    conid = status.get("conid")
    if quantity in (None, "") or conid in (None, ""):
        raise ValueError(f"Order {order_id}: IBKR reports no size or no conid, so a child cannot be derived")
    size = float(quantity)
    raw_type = str(status.get("order_type") or "").strip().upper()
    parent: dict[str, Any] = {
        "conid": int(float(conid)),
        "side": side,
        "quantity": _whole_or_fraction(size),
        "orderType": _STATUS_ORDER_TYPE.get(raw_type, raw_type or "MKT"),
        "tif": str(status.get("tif") or "DAY").strip().upper(),
        "ticker": str(status.get("symbol") or status.get("ticker") or ""),
        "cOID": str(order_id),
        "_working_at_ibkr": f"order {order_id} · {state} · {_children_count(status)} attached",
    }
    # The body's price fields, by type: a stop-limit carries the limit as `price` and the
    # stop as `auxPrice`; a stop carries its trigger as `price`; a limit its limit.
    limit, stop = status.get("limit_price"), status.get("stop_price")
    if parent["orderType"] == "STOP_LIMIT":
        if limit not in (None, ""):
            parent["price"] = float(limit)
        if stop not in (None, ""):
            parent["auxPrice"] = float(stop)
    elif parent["orderType"] == "STP" and stop not in (None, ""):
        parent["price"] = float(stop)
    elif limit not in (None, ""):
        parent["price"] = float(limit)
    # The display keys the cancel dialog derives from the same read (`_cancel_dialog_details`):
    # the company name and the currency, so the parent's rows read "F — FORD MOTOR CO" and
    # "7.39 USD" rather than "F" and "7.39" (live 2026-10-18).
    for key, field in (("_companyName", "company_name"), ("_currency", "currency")):
        if status.get(field):
            parent[key] = status[field]
    asset_class = str(status.get("sec_type") or "").strip().upper()
    if asset_class in ("FUT", "FOP"):  # CME Rule 536-B: futures and futures options only
        parent["manualIndicator"] = True
    if asset_class == "FUT":  # A2: the month, in IBKR's own words
        parent["_current_description"] = _described_with_status(status)
    if asset_class == "FUT" and multiplier is not None:  # A2: the host's, stated for the child
        parent["_multiplier"] = multiplier
    elif asset_class in MULTIPLIER_ASSET_CLASSES:  # a status read carries no multiplier
        parent["_multiplier_unknown"] = True
    return parent


# How a refusal names a fact of an attach's parent, by the key `_parent_from_status` gives it.
_PARENT_FACT_WORDS = {
    "conid": "contract",
    "side": "side",
    "quantity": "size",
    "orderType": "order type",
    "price": "price",
    "auxPrice": "stop price",
    "tif": "time in force",
    "ticker": "symbol",
    "_working_at_ibkr": "at IBKR",
    "_current_description": "IBKR's description",
    "_companyName": "company name",
    "_currency": "currency",
    "_multiplier": "multiplier",
    "_multiplier_unknown": "multiplier unknown",
    "manualIndicator": "manual order indicator",
}
# The last sentence of every refusal an attach makes after its gates: both were passed, so the
# human is owed the one fact a refusal before them never had to state.
_ATTACH_NOT_SENT = "The attached order was not sent."


def _parent_changes(shown: Mapping[str, Any], now: Mapping[str, Any]) -> list[str]:
    """What differs between the parent an attach's dialog showed and the parent read after it.

    Both are `_parent_from_status` of the same order, so the comparison covers every fact the
    child is derived from (contract, side, size, time in force) and every fact the dialog's
    Parent section states (type, prices, state, the children already attached, IBKR's own
    sentence on a future). One entry per fact that differs, as "size: 2, now 1"; a fact one read
    has and the other lacks reads "absent". Empty when the two agree. Pure, no network.
    """
    changes = []
    for key in dict.fromkeys([*shown, *now]):  # the shown parent's order, then anything new
        was, is_now = shown.get(key, "absent"), now.get(key, "absent")
        if was != is_now:
            changes.append(f"{_PARENT_FACT_WORDS.get(key, key.lstrip('_'))}: {was}, now {is_now}")
    return changes


def _stated_multiplier(child: Any, conid: Any) -> Any:
    """The multiplier a caller states on an attach's child for the contract `conid`, else None.

    Display only. `conid` is the parent's, as IBKR's record spells it.

    A child that names ANOTHER contract states its multiplier for that one. Its conid is
    overridden and never sent (`_complete_child`), so it is not refused as on a bracket placed
    at entry; but an ES multiplier of 50 lent to an MES parent would print 353,500.00 USD under
    IBKR's record (the independent review of 2026-12-06). Nothing is lent then. Only a STATED
    mismatch withholds it, the test `_bracket_tickets` applies: a child with no conid is normal.

    A child that also carries `_multiplier_unknown` contradicts itself and the unknown wins,
    the rule `order_confirm._order_rows` applies to its own total. Anything that is not a
    mapping states nothing: `_complete_child` is where such a child is refused or read, as
    before, and this must not get there first.
    """
    if not isinstance(child, Mapping) or child.get("_multiplier_unknown"):
        return None
    named = child.get("conid")
    if named is not None and str(named).strip() != str(conid).strip():
        return None
    return child.get("_multiplier")


def _complete_child(parent: Mapping[str, Any], child: Mapping[str, Any]) -> dict[str, Any]:
    """The child as IBKR defines an attached order: the parent's contract and size, the
    opposite side, the parent's TIF unless the child states its own.

    The caller's values for the derived fields are overridden, not merged — a caller's
    conid, side or quantity never reaches the wire. What the caller does own stays as
    given: the order type, the prices, a stated TIF, `outsideRTH`.
    """
    kid = dict(child)
    kid["conid"] = parent["conid"]
    kid["quantity"] = parent["quantity"]
    kid["side"] = "SELL" if parent["side"] == "BUY" else "BUY"
    kid["parentId"] = parent["cOID"]
    kid.pop("cOID", None)
    if not str(kid.get("tif") or "").strip():
        kid["tif"] = parent["tif"]
    if parent.get("manualIndicator"):
        kid["manualIndicator"] = True
    # Display-only keys travel to the dialog and are stripped before the wire. `ticker` is
    # NOT copied: the contract on the wire is the conid, as in this package's own documented
    # bracket example, and the dialog inherits the parent's `ticker` for the screen itself.
    for key in ("_companyName", "_multiplier", "_multiplier_unknown", "_currency"):
        if key in parent and key not in kid:
            kid[key] = parent[key]
    return kid


def attached_entry(parent_order_id: str, entries: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """The terminal entry IBKR reports as attached to `parent_order_id`, else None. Pure, no network.

    IBKR's response order is arbitrary (measured 2026-09-21/22), so the link is found by the
    `parent_order_id` IBKR echoes, never by position. Public for the same reason
    `pair_bracket_response` is: it encodes IBKR's wire shape, and the caller that words the
    outcome for a human needs the same reader the write used.
    """
    for entry in entries:
        if str(entry.get("parent_order_id") or "") == str(parent_order_id):
            return dict(entry)
    return None


def _described_with_status(status: Mapping[str, Any]) -> str | None:
    """IBKR's own description of an order, with its status when that adds something.

    `order_description_with_contract` reads "Sell 1 ES Dec18'26 Limit 8332.50, Day" and says
    nothing about whether the order is working, held or inactive — which is the fact a human
    about to cancel most needs.
    """
    described = status.get("order_description_with_contract")
    if not described:
        return None
    state = str(status.get("order_status") or "").strip()
    return f"{described} ({state})" if state else str(described)


def _as_bracket_quantity(value: Any, leg: str) -> float:
    """A bracket leg's quantity as a number, or refuse.

    A value that cannot be compared must not pass the "child is never larger than the parent"
    check by default — that would leave a hard rule any malformed input walks through.

    **`NaN` is the purest such value and defeated this until 2026-09-21.** `float("nan")`
    parses, so it arrived here as a number and `nan > 1.0` is `False` — an "uncomparable
    quantity is refused" rule walked through by the one quantity that is literally
    uncomparable, on both reachable paths at once, which is why the parity harness between
    this and `confirm_bracket_dialog` could not have found it either. Infinities go the same
    way: `inf` would refuse correctly but `-inf` would not, and neither is an order size.
    """
    try:
        quantity = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"A bracket {leg}'s quantity must be a number, not {value!r}") from None
    if not math.isfinite(quantity):
        raise ValueError(f"A bracket {leg}'s quantity must be a finite number, not {value!r}")
    return quantity


class IBKRClient:
    """Wraps all IBKR Client Portal API endpoints. Returns raw dicts.

    All endpoints connect only to localhost. Any non-localhost gateway URL raises
    ConfigError at construction time.

    Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/introduction
    All docs pages are fully public (no login required). Endpoint behavior
    is verified against official documentation per the "Docs First" rule.
    """

    def __init__(
        self,
        config: Config,
        auth: AuthStrategy | None = None,
    ) -> None:
        """Build a client bound to a local gateway.

        Args:
            config: Supplies `gateway_url`.
            auth: Authentication strategy; defaults to `BrowserCookieAuth()`.

        Raises:
            ConfigError: If `gateway_url` is not a loopback host. TLS verification
                is disabled for this session because the gateway ships a
                self-signed certificate, so the host is pinned to localhost to keep
                that exemption from ever applying to a remote server.
        """
        # The one pin for every certificate-exempt call (register F45, condition C): a line before
        # `verify = False`, held there by tests/security/test_tls_policy.py.
        self._base = require_loopback_url(config.gateway_url).rstrip("/")
        self._session = requests.Session()
        self._session.verify = False
        auth = auth or BrowserCookieAuth()
        auth.apply(self._session)
        self._accounts_initialized = False

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        url = f"{self._base}{path}"
        resp = with_retry(lambda: self._session.get(url, params=params, timeout=30), path=path)
        return _decode(resp, path)

    def _post(self, path: str, body: dict[str, Any] | None = None, *, max_retries: int = _DEFAULT_MAX_RETRIES) -> Any:
        """POST a JSON body. `max_retries=0` sends it once, and every gated order write passes it
        but the reply chain's decline (feedback A8, operator 2026-11-28): an empty 503 does not
        say whether IBKR took the order, so a second request could be a second order that one
        Touch ID and one dialog never authorised. `tests/security/test_order_write_boundary.py`
        holds it at each call site.
        """
        url = f"{self._base}{path}"
        resp = with_retry(lambda: self._session.post(url, json=body or {}, timeout=30), max_retries, path=path)
        return _decode(resp, path)

    def _put(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """PUT with an empty JSON body — the shape both FYI write endpoints document.

        Added 2026-09-16 with the API-20/21 fixes. `tests/security/test_order_write_boundary.py`
        names it alongside `_post` and `_session`, so a new order-write call site cannot
        reach the network through it either.
        """
        url = f"{self._base}{path}"
        resp = with_retry(lambda: self._session.put(url, params=params, json={}, timeout=30), path=path)
        return _decode(resp, path)

    # ------------------------------------------------------------------
    # Session
    # ------------------------------------------------------------------

    def ping(self) -> bool:
        """Quick connectivity check. Returns True if gateway is reachable and authenticated.

        Uses a 5-second timeout and never raises — returns False on any error.
        Retries once after tickle() to work around an IBKR gateway quirk where
        the first /iserver/auth/status call of a new session returns authenticated=false
        even when fully logged in.

        Note: official docs list this endpoint as POST /iserver/auth/status, but this
        method calls it via GET, which has worked reliably in production (this method
        is the live 60s ConnectivityChecker poll path). Not changed without a live-gateway
        test confirming POST behaves identically — see get_auth_status() for the same
        discrepancy on a code path with no production callers.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/session/authentication-status
        """
        # /iserver/auth/status returns authenticated=false on the very first request of a new
        # gateway session (IBKR quirk) even when the user is fully logged in.
        # Retry once after a tickle() to let the gateway warm up.
        for attempt in range(2):
            try:
                resp = self._session.get(f"{self._base}/iserver/auth/status", timeout=5)
            except Exception:
                return False
            if resp.status_code == 401:
                return False
            try:
                if resp.json().get("authenticated", False):
                    return True
            except Exception:
                return False
            if attempt == 0:
                self.tickle()
                time.sleep(1)
        return False

    def get_auth_status(self) -> AuthStatus | dict[str, Any]:
        """Full authentication status including authenticated, competing, connected fields.

        Note: official docs document this endpoint as POST /iserver/auth/status (request
        object: empty JSON body). This method calls it via GET, matching ping()'s
        production-verified behavior (see ping() docstring) rather than the documented
        method, since no live test has been run to confirm POST is required. This method
        itself has no callers elsewhere in the codebase as of 2026-06-30.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/session/authentication-status
        Endpoint: GET /iserver/auth/status (see Note above)
        """
        return parse_one(AuthStatus, self._get("/iserver/auth/status"))

    def tickle(self) -> bool:
        """Keep the session alive. Returns True on HTTP 200. Never raises.

        Call every few minutes during idle periods. ConnectivityChecker calls this
        every 60s as a side effect of its /tickle poll, preventing IBKR auto-logout.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/session/ping-the-server
        Endpoint: POST /tickle
        """
        try:
            resp = self._session.post(f"{self._base}/tickle", timeout=5)
            return resp.status_code == 200
        except Exception:
            return False

    def reauthenticate(self) -> dict[str, Any]:
        """Request a new authentication session.

        Officially marked (Deprecated) — IBKR docs state all interest in
        reauthenticating the gateway session should be handled via
        POST /iserver/auth/ssodh/init instead. That endpoint is not implemented in
        this client: it is described as "essential for using all endpoints besides
        /portfolio" and is invoked by the browser-based Client Portal Gateway login
        flow (https://localhost:5055) itself, not by application code — claudia_ui's
        GatewayManager relies on that browser flow rather than calling it directly.

        Use only when get_auth_status() shows authenticated=false and the user
        has not recently logged in. Do NOT call proactively — it terminates any
        active authenticated session, including fresh logins.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/session/re-authenticate-the-brokerage-session-deprecated
        Endpoint: POST /iserver/reauthenticate (Deprecated)

        **Deprecated in this package too (register F45, step 2; removed in 3.0).** The gateway
        session has one owner, `ibkr_core_mcp.gateway.session`: a soft timeout is recovered by
        its poll (`attempt_soft_recovery`, `ssodh/init` with `compete: false`), and nothing else
        re-establishes a session. A `DeprecationWarning` is emitted; the request is still sent.
        """
        warnings.warn(
            "IBKRClient.reauthenticate() is deprecated and will be removed in 3.0: the gateway session's "
            "one owner is ibkr_core_mcp.gateway.session (a soft timeout is recovered by its poll).",
            DeprecationWarning,
            stacklevel=2,
        )
        return self._post("/iserver/reauthenticate")

    def validate_sso(self) -> dict[str, Any]:
        """Validate the SSO token. Used after initial login to confirm the session is active.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/session/validate-sso
        Endpoint: GET /sso/validate
        """
        return self._get("/sso/validate")

    # ------------------------------------------------------------------
    # Market Data
    # ------------------------------------------------------------------

    def get_market_history(
        self, conid: int, period: str = "1y", bar: str = "1d", outside_rth: bool = False
    ) -> MarketHistory | dict[str, Any]:
        """OHLCV bars via iserver/marketdata/history.

        ## Case sensitivity (verified live 2026-07-06)
        IBKR period/bar units are lowercase. Uppercase inputs are NOT rejected —
        the API silently substitutes a ~84-bar default (period='6M' returned 4
        months of dailies; '6m' returned the true 6 months). Inputs are therefore
        lowercased here before the request.

        Returns {"startTime": "...", "data": [{"o":..., "h":..., "l":..., "c":..., "v":..., "t":...}, ...]}.

        ## Data point limit (officially documented)
        Maximum 1000 data points per request. Pacing: 10 requests/second and 50 per
        minute on this endpoint (`rate_limiter.ENDPOINT_LIMITS`, paced before the request
        goes out). This line said "Concurrent request limit: 5" until 2026-09-17 — the value
        IBKR replaced at its 2026-08 documentation move (API-03), surviving here as a third
        prose copy after the two in `docs/` were corrected.
        Exceeding either limit returns HTTP 429.

        ## Valid period and bar values (from official docs, verified 2026-06-26)
        period: {1-30}min, {1-8}h, {1-1000}d, {1-792}w, {1-182}m, {1-15}y. Default: 1w.
        bar: 1min, 2min, 3min, 5min, 10min, 15min, 30min, 1h, 2h, 3h, 4h, 8h, 1d, 1w, 1m

        Step size — valid bar range and default for each period:
          period 1min → bar 1min       default 1min
          period 1h   → bar 1min-8h    default 1min
          period 1d   → bar 1min-8h    default 1min
          period 1w   → bar 10min-1w   default 15min
          period 1m   → bar 1h-1m      default 30min
          period 3m   → bar 2h-1m      default 1d
          period 6m   → bar 4h-1m      default 1d
          period 1y   → bar 8h-1m      default 1d
          period 2y   → bar 1d-1m      default 1d
          period 3y   → bar 1d-1m      default 1w
          period 15y  → bar 1w-1m      default 1w

        For requests that may exceed 1000 data points, use get_market_history_paginated()
        which chunks the request automatically using the startTime parameter.

        Raises:
            ValueError: If `period` is not in the grammar above — IBKR would not reject it,
                it would answer with a window of its own (`_period_days`) — or `bar` is not a
                size in the step table, second bars included (`_bar_problem`: IBKR stamps
                them 60 seconds apart, and no stamp is changed here).

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/historical-market-data
        Endpoint: GET /iserver/marketdata/history
        """
        _period_days(period)
        _bar_seconds(bar)  # the step table, before any request
        return parse_one(
            MarketHistory,
            self._get(
                "/iserver/marketdata/history",
                {"conid": conid, "period": period.lower(), "bar": bar.lower(), "outsideRth": str(outside_rth).lower()},
            ),
        )

    def get_market_history_paginated(
        self,
        conid: int,
        period: str = "1y",
        bar: str = "1d",
        outside_rth: bool = False,
    ) -> MarketHistory | dict[str, Any]:
        """Fetch OHLCV bars, assembling several requests when one cannot hold the span.

        A single request is capped at ~1000 data points, so a long lookback has to be
        pulled in chunks and merged. Results are merged, sorted by timestamp and
        deduplicated. This is the primary entry point for ClaudeToolkit.fetch_market_data().

        ## `startTime` is the END of the window, not the start

        The parameter that makes chunking work is also the one that is easy to read
        backwards. IBKR's OpenAPI spec (https://api.ibkr.com/gw/api/v3/api-docs) defines it
        as "a fixed UTC date-time reference point for the historical data request, **from
        which the specified period extends**" — and `direction` decides which way:

          -1  "data will begin away from the start time, ending at the current time/startTime"
           1  "begins at the start time, moving towards the current time"

        Measured against the live gateway 2026-08-05, conid 756733 (SPY), anchor
        `20231109-00:00:00`, `period=100d`:

          direction omitted  ->  99 pts, 2023-06-20 -> 2023-11-07
          direction=-1       ->  99 pts, 2023-06-20 -> 2023-11-07   (identical)
          direction=1        ->  {"error": "Chart data unavailable"}

        So the window **ends** at the anchor, the default is backwards, and the documented
        forward direction does not work on this endpoint even though `startTime` is
        supplied — exactly the condition the spec says it requires. `direction=-1` is now
        sent explicitly: relying on an undocumented default means a change at IBKR silently
        reverses every paged request.

        **This method read the parameter as the start until 2026-08-05.** Each chunk was
        therefore requested a full chunk-width too early and the newest chunk was never
        fetched at all. The failure was silent and plausible: SPY `5y`/`1w` returned 291
        well-formed weekly bars covering 2018-04-19 → 2023-10-30, while the raw endpoint
        returned 2021-08-09 → 2026-08-03. Nothing errored; the data was simply 1,010 days
        stale, and any analysis run on it would have been confidently wrong. It affected
        every request wider than one chunk — `3y`/`5y` on most bars, and `1y`/`2y` on `1h`.

        ## Where the next window is anchored: one bar after the oldest bar held

        IBKR ends an anchored window *before* the anchor — two bars before it on intraday
        bars, one bar before it on daily and weekly bars (measured 2026-10-05: `1min` anchor
        14:00:00 → newest bar 13:58; `1h` 14:00 → 12:00; `1d` any time on Friday → Thursday;
        `1w` a bar's own stamp → the bar before). Anchored ON the oldest bar held, as this
        method was until that day, the next window ended two bars back and the bar just
        before the oldest was never requested — one 1-minute bar lost at every seam the
        1000-point cap cuts inside a futures session (ESZ6 `5d`/`1min`: 3 of 5,140 bars,
        all three real; register F23). Anchored one bar later (`_BAR_SECONDS`), the window
        ends exactly on that bar; on daily bars it ends on the oldest bar itself, a repeat
        the de-duplication removes. Two bars later was measured too: consecutive pages then
        share a bar, at the price of one extra request at every session boundary, where IBKR
        answers with a single bar.

        The newest chunk sends **no** `startTime`: "If omitted, the current time is used".
        Measured the same day on SPY `30d`/`1d` — omitted reached 2026-08-05, an explicit
        timestamp of that same moment reached 08-04, and midnight-today reached 08-03. Only
        the omitted form returns today's bar.

        Chunk sizes by bar, from `_chunk_days_for_bar` (80% of the 1000-point cap,
        against the worst-case continuously-traded day in `_BARS_PER_CALENDAR_DAY`):
          1min  → 1-calendar-day chunks
          2min  → 1-calendar-day chunks
          3min  → 1-calendar-day chunks
          5min  → 1-calendar-day chunks
          10min → 5-calendar-day chunks
          15min → 7-calendar-day chunks
          30min → 7-calendar-day chunks
          1h    → 30-calendar-day chunks
          2h    → 66-calendar-day chunks
          3h    → 90-calendar-day chunks
          4h    → 133-calendar-day chunks
          8h    → 266-calendar-day chunks
          1d    → 1000-calendar-day chunks
          1w    → 1000-calendar-day chunks
          1m    → 1000-calendar-day chunks

        Until 2026-09-17 the hourly row carried the width from *before* the 2026-09-15 live
        re-measurement — eight times the real one — and the table listed four bars of
        fifteen (API-08). The superseded number is deliberately not written in this
        paragraph in row form: a sentence that restates a checkable line can satisfy, or
        spuriously trip, the check that guards it. It is no longer maintained by hand:
        `test_the_documented_chunk_table_matches_what_the_code_computes` fails if any row
        disagrees with the function.

        **The assembled span is a floor, not an exact match.** IBKR sizes each chunk's
        response by its own bar alignment, so the union can reach further back than asked:
        measured 2026-08-05, SPY `5y`/`1w` returned 316 bars spanning 6.0 years and
        `3y`/`1w` returned 209 spanning 4.0. Callers get *at least* the requested period,
        ending at the present. Trimming to an exact window is deliberately not done here —
        silently discarding real bars a caller may want is the worse failure, and the
        DataFrame carries its own index for anyone who needs a precise slice.

        Endpoint: GET /iserver/marketdata/history
        """
        from datetime import datetime, timedelta

        total_days = _period_days(period)
        _bar_seconds(bar)  # the step table, before any request
        bar = bar.lower()  # the single call lowercases too; IBKR substitutes for a unit it does not know
        chunk_days = _chunk_days_for_bar(bar)

        # The fast path is an optimisation and is only sound when ONE call can carry the
        # whole span: a width that fits in a chunk still overflows the 1000-point cap for
        # 1-minute bars (see _fits_in_one_call). When in doubt, take the loop — it costs a
        # request and cannot lose data.
        if total_days <= chunk_days and _fits_in_one_call(total_days, bar):
            return self.get_market_history(conid, period, bar, outside_rth)

        all_bars: list[dict[str, Any]] = []
        envelope: dict[str, Any] = {}
        now = datetime.utcnow()
        target = now - timedelta(days=total_days)

        # The cursor is the END of the next window, and it advances with the OLDEST bar that
        # actually arrived — never by the width that was requested. That distinction is the
        # whole correctness argument: a chunk that hits the 1000-point cap covers less ground
        # than it asked for, and the endpoint says so only by returning fewer bars. Advancing
        # by the request width opened an unannounced hole between every pair of chunks
        # (measured 2026-09-15: 30d/1min returned ~15% of its bars, in five islands).
        # Advancing by the response cannot lose data whatever the size estimate does — it
        # only takes more requests. Where exactly the cursor sits relative to that oldest
        # bar is decided below, by where IBKR ends an anchored window.
        cursor: datetime | None = None  # None == "now"
        oldest_seen: datetime | None = None
        truncation_warning: str | None = None
        # How many times the CURRENT window has been doubled after coming back empty. Reset
        # the moment a chunk delivers bars — see the `if not stamps` branch below.
        widenings = 0
        for _ in range(_MAX_CHUNKS):
            params: dict[str, Any] = {
                "conid": conid,
                "period": f"{chunk_days * (2**widenings)}d",
                "bar": bar,
                "outsideRth": str(outside_rth).lower(),
            }
            if cursor is not None:
                # `startTime` is the END of the window (see the method docstring), so the
                # anchor is where this chunk stops, not where it starts.
                params["startTime"] = cursor.strftime("%Y%m%d-%H:%M:%S")
                params["direction"] = -1
            # The first chunk sends NO startTime: "If omitted, the current time is used"
            # (IBKR's OpenAPI spec). Measured 2026-08-05 on SPY 30d/1d — omitted reached
            # 2026-08-05, an explicit timestamp of the same moment reached 08-04, and
            # midnight-today reached 08-03. Only the omitted form returns today's bar,
            # and on a trading surface today is the bar that matters most.
            result = self._get("/iserver/marketdata/history", params)
            if not result:
                break
            if not envelope:
                envelope = {k: v for k, v in result.items() if k != "data"}
            bars = result.get("data") or []
            if not bars:
                break
            all_bars.extend(bars)

            stamps = [b["t"] for b in bars if b.get("t") is not None]
            if not stamps:
                # An empty WINDOW, not the end of the data. IBKR answers a window it has
                # nothing for with `points: 0` and a single placeholder bar carrying no
                # `t` — `{"o": 0.0, "c": 0.0}` — so `data` is non-empty and the `if not
                # bars` guard above does not fire. Breaking here treated "this window is
                # empty" as "there is no more history".
                #
                # Measured live 2026-09-22, AAPL 5d/1min with outside_rth=True: the first
                # chunk returns today's partial session, the cursor anchors on its oldest
                # bar at 08:04 UTC — the 04:00 ET pre-market open — and an equity "1
                # trading day" window ENDING at pre-market open contains nothing. The walk
                # stopped there and returned 653 bars spanning 10.9 h of a requested 5
                # days, with no warning of any kind.
                #
                # Widening is the measured fix, not a guess. The SAME anchor with a wider
                # period returned 960 bars of the previous session, and across all four
                # instrument/session combinations widening left the three already-correct
                # ones byte-identical (same bars, same request count) while taking the
                # broken one from 657 bars/10.9 h to 3,537 bars/131 h. Stepping the cursor
                # back instead was measured and REJECTED: it still lost all 343 bars on
                # the broken combination and lost one on futures.
                #
                # Narrow by nature: only an equity with `outside_rth=True` has a
                # pre-market boundary to anchor into. A future trades nearly round the
                # clock, so its cursor lands mid-session and every window is full.
                #
                # Bounded so a genuinely empty instrument terminates rather than doubling
                # forever; `_MAX_CHUNKS` bounds it too, and the truncation warning below
                # still fires if the target is never reached.
                # Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/historical-market-data.md
                if widenings < _MAX_WIDENINGS:
                    widenings += 1
                    continue
                break
            widenings = 0
            oldest = datetime.utcfromtimestamp(min(stamps) / 1000)
            if oldest_seen is not None and oldest >= oldest_seen:
                # No progress: the window did not move back. Stopping beats looping.
                log.warning("market history pagination stalled at %s (conid=%s bar=%s)", oldest, conid, bar)
                break
            oldest_seen = oldest
            # The next window must END on the bar just before `oldest`. IBKR ends an
            # anchored window two bars before the anchor on intraday bars and one bar before
            # it on daily and weekly bars (measured 2026-10-05 — 1min: anchor 14:00:00 →
            # newest 13:58; 1h: 14:00 → 12:00; 1d: any time on Friday → Thursday; 1w: a bar's
            # own stamp → the bar before). Anchored ON `oldest`, as this loop was until that
            # day, the window ended two bars back and the bar before `oldest` was never
            # requested: one 1-minute bar lost at every seam a futures session forces
            # (1,380 bars against the 1000-point cap; ESZ6 5d/1min lost 3, all three real,
            # register F23). One bar later, the window ends exactly on it; on daily bars it
            # ends on `oldest` itself, a repeat the de-duplication below removes.
            cursor = oldest + timedelta(seconds=_bar_seconds(bar))
            if oldest <= target:
                break
        else:
            # The loop ran to exhaustion: every chunk returned data and the target was
            # never reached, so the answer is well-formed and covers less than was asked.
            # A log line reaches no caller, no model and no cache — measured against the
            # truncating stub, `180d/1min` comes back with 46% of its span and `1y/5min`
            # with 33%, and a backtest labelled "1 year" that silently saw four months
            # draws a conclusion about a period it never had. So the response says so, in
            # the response (audit finding API-02, 2026-09-16).
            truncated_at = oldest_seen.strftime("%Y-%m-%d") if oldest_seen is not None else "an unknown date"
            truncation_warning = (
                f"INCOMPLETE: asked for {period} of {bar} bars but stopped at the "
                f"{_MAX_CHUNKS}-chunk safety guard. The data returned goes back only to "
                f"{truncated_at}, not the full {period}. Request a shorter period, or a "
                f"larger bar size, to cover the whole span."
            )
            log.warning(
                "market history pagination hit the %d-chunk guard (conid=%s period=%s bar=%s); "
                "returned data starts at %s, not the full requested span",
                _MAX_CHUNKS,
                conid,
                period,
                bar,
                oldest_seen,
            )

        if not all_bars:
            return {}

        seen: set[int] = set()
        unique: list[dict[str, Any]] = []
        for b in sorted(all_bars, key=lambda x: x.get("t", 0)):
            t = b.get("t")
            if t is not None and t not in seen:
                seen.add(t)
                unique.append(b)

        result_envelope = dict(envelope)
        if truncation_warning is not None:
            # Namespaced so it can never collide with a field IBKR adds to its own envelope.
            result_envelope["ibkr_core_warning"] = truncation_warning
        return parse_one(MarketHistory, {**result_envelope, "data": unique})

    def get_market_snapshot(self, conids: list[int], fields: list[str] | None = None) -> list[dict[str, Any]]:
        """Live quote snapshot for one or more contracts. Returns [] if response is not a list.

        Default fields:
          31  Last Price    — may be prefixed C (prev close) or H (halted)
          55  Symbol
          70  High          — current day high
          71  Low           — current day low
          82  Change        — price change vs prior close
          83  Change %      — change as percentage
          84  Bid Price     — highest bid
          86  Ask Price     — lowest ask
          87  Volume        — day volume (K/M suffix for thousands/millions)
          6509 Availability — first char: R=RealTime, D=Delayed, N=NotSubscribed,
                              Z=Frozen, Y=FrozenDelayed, O=API agreement incomplete

        Subscription note: field 6509 starting with 'N' = no market data subscription for
        that exchange. Different exchanges require separate IBKR subscriptions — NYSE, NASDAQ,
        NYSE Arca (ETFs) are each distinct. Without a subscription, price fields are absent
        and 6509 returns 'N'. Check Account Management → Settings → Market Data Subscriptions.

        Note: per official docs, /iserver/accounts is documented as required only before
        order writes/reads (see get_brokerage_accounts()), not before market data snapshots.
        This method does not call it.

        First snapshot call for a new conid initialises the subscription but returns no
        price fields — caller should retry after ~1s.

        Limits: max 100 conids per request, max 50 fields per request.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/live-market-data-snapshot
        Changelog: https://www.interactivebrokers.com/campus/ibkr-api-page/web-api-changelog/
        Endpoint: GET /iserver/marketdata/snapshot
        """
        field_str = ",".join(fields or ["31", "55", "70", "71", "82", "83", "84", "86", "87", "6509"])
        data = self._get(
            "/iserver/marketdata/snapshot", {"conids": ",".join(str(c) for c in conids), "fields": field_str}
        )
        return data if isinstance(data, list) else []

    def unsubscribe_market_data(self, conid: int) -> dict[str, Any]:
        """Unsubscribe a specific contract from streaming market data.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/unsubscribe-single
        Endpoint: POST /iserver/marketdata/unsubscribe
        """
        return self._post("/iserver/marketdata/unsubscribe", {"conid": conid})

    def unsubscribe_all_market_data(self) -> dict[str, Any]:
        """Cancel all active streaming market data subscriptions.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/unsubscribe-all
        Endpoint: GET /iserver/marketdata/unsubscribeall
        """
        return self._get("/iserver/marketdata/unsubscribeall")

    # ------------------------------------------------------------------
    # Contract / Security Definition
    # ------------------------------------------------------------------

    def search_contract(self, symbol: str, sec_type: str = "STK") -> list[Contract | dict[str, Any]]:
        """Resolve a symbol to one or more contracts. Returns [] if no match.

        Returns [{"conid", "companyHeader", "companyName", "symbol", "description",
        "restricted", "sections", "secType"}]. Corrected 2026-08-05 — this previously
        documented `exchange` and `currency` keys, and **neither exists**: the endpoint
        returns no currency at all, and the exchange appears only as `description`
        ("Primary exchange of the contract", a bare code like "BATS" or "MEXI") and inside
        `sections`. A caller reading a currency off this response reads `None`, which is
        the one field that separates a US listing from its foreign twin.

        **The order of the returned list is not documented as meaningful**, so `[0]` is not
        "the best match". It is the Mexican listing for IGV. Callers that need *the* conid
        for a symbol must use `ClaudeToolkit._resolve_stock_conid` (`/trsrv/stocks`, which
        carries `isUS`), never this.

        sec_type: officially documented valid values are "STK", "IND", "BOND" only.
        FUT and CASH (FX) are NOT supported here — use get_futures() (/trsrv/futures)
        and get_currency_pairs() (/iserver/currency/pairs) respectively. OPT requires
        the separate secdef/search -> secdef/info flow (see get_secdef_info()).

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-contract-by-symbol
                (read 2026-08-05; the old cpapi-v1 anchor redirects and drops the fragment)
        Endpoint: GET /iserver/secdef/search
        """
        data = self._get("/iserver/secdef/search", {"symbol": symbol, "secType": sec_type})
        return parse_many(Contract, data)

    def get_contract_info(self, conid: int) -> ContractDetails | dict[str, Any]:
        """Full contract metadata: exchange, currency, primary exchange, trading class, multiplier.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/contract-information-by-contract-id
        Endpoint: GET /iserver/contract/{conid}/info
        """
        _validate_conid(conid)
        return parse_one(ContractDetails, self._get(f"/iserver/contract/{conid}/info"))

    def get_contract_info_and_rules(self, conid: int) -> ContractDetails | dict[str, Any]:
        """Contract info plus trading rules (min tick, valid order types, etc.).

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/find-all-info-and-rules-for-a-given-contract
        Endpoint: GET /iserver/contract/{conid}/info-and-rules
        """
        _validate_conid(conid)
        return parse_one(ContractDetails, self._get(f"/iserver/contract/{conid}/info-and-rules"))

    def get_contract_algos(self, conid: int) -> list[Algo | dict[str, Any]]:
        """Available algorithmic order types for a contract: [{id, name, parameters}, ...].

        The response is an OBJECT wrapping the array — ``{"algos": [...]}`` — matching the
        endpoint's documented "algos: Array of objects". Corrected 2026-09-16: this method
        read ``data if isinstance(data, list) else []``, which cannot match an object, so it
        returned ``[]`` on every call; a live gateway returned 10 algos for GLD. Same shape
        and cause as ``get_currency_pairs`` (2026-06-30), ``get_secdef`` (2026-07-28) and
        ``get_watchlists`` (2026-08-11) — see ``docs/ibkr-api-behaviors-reference.md``.

        A bare list is still accepted; the only cost is tolerating a shape IBKR does not
        currently publish, and the alternative is another silent empty.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-algo-params-by-contract-id
        Endpoint: GET /iserver/contract/{conid}/algos
        """
        _validate_conid(conid)
        data = self._get(f"/iserver/contract/{conid}/algos")
        if isinstance(data, dict):
            return parse_many(Algo, data.get("algos"))
        return parse_many(Algo, data)

    def get_secdef_info(self, conid: int) -> SecDefInfo | dict[str, Any]:
        """Security definition info: type, symbol, currency, exchange, listing exchange.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-sec-def-information-by-conid
        Endpoint: GET /iserver/secdef/info
        """
        return parse_one(SecDefInfo, self._get("/iserver/secdef/info", {"conid": conid}))

    def get_option_strikes(
        self, conid: int, sec_type: str, month: str, exchange: str = "SMART"
    ) -> dict[str, list[float]]:
        """Available strikes for one expiry month, split into call/put arrays.

        month format per the official spec: {3-char month}{2-char year}, e.g. "JAN26".
        Returns {"call": [...], "put": [...]} — the documented response shape (there
        is no "strike" key; earlier code read one and always got []). Always returns
        empty arrays unless /iserver/secdef/search was called for the same underlying
        beforehand (without the `name` field).

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-strikes-by-underlying-contract-id
        Endpoint: GET /iserver/secdef/strikes
        """
        data = self._get(
            "/iserver/secdef/strikes", {"conid": conid, "sectype": sec_type, "month": month, "exchange": exchange}
        )
        return {"call": data.get("call", []), "put": data.get("put", [])}

    def get_option_chain(
        self, symbol: str, month: str | None = None, exchange: str = "SMART"
    ) -> OptionChain | dict[str, Any]:
        """Option chain for an underlying via the documented two-step flow.

        1. GET /iserver/secdef/search?symbol=<sym> — required first call (primes the
           session; strikes returns empty arrays otherwise) and source of the OPT
           section's expiry months ("JAN26;FEB26;...").
        2. GET /iserver/secdef/strikes for the requested month (format "JAN26"),
           defaulting to the nearest available expiry.

        Returns {"symbol", "conid", "months": [all expiries], "month": <queried>,
        "call": [strikes], "put": [strikes]}. Raises IBKRAPIError when the underlying
        has no OPT section or no expiry months.

        Reimplemented 2026-07-07 (audit register item 6) — replaces the previous call
        to /trsrv/secdef/chains, which is absent from the documented CP API and 404'd
        on every call.
        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-contract-by-symbol
        Endpoints: GET /iserver/secdef/search + GET /iserver/secdef/strikes
        """
        results = self._get("/iserver/secdef/search", {"symbol": symbol})
        conid: int | None = None
        months: list[str] = []
        for entry in results or []:
            sections = entry.get("sections") or []
            opt = next((s for s in sections if s.get("secType") == "OPT"), None)
            if opt is not None and entry.get("conid"):
                conid = int(entry["conid"])
                months = [m for m in (opt.get("months") or "").split(";") if m]
                break
        if conid is None:
            raise IBKRAPIError(f"No options available for {symbol!r} — secdef/search returned no OPT section.")
        if not months:
            raise IBKRAPIError(f"No option expiry months listed for {symbol!r} (conid {conid}).")
        chosen = month.upper() if month else months[0]
        strikes = self._get(
            "/iserver/secdef/strikes",
            {"conid": conid, "sectype": "OPT", "month": chosen, "exchange": exchange},
        )
        return parse_one(
            OptionChain,
            {
                "symbol": symbol.upper(),
                "conid": conid,
                "months": months,
                "month": chosen,
                "call": strikes.get("call", []),
                "put": strikes.get("put", []),
            },
        )

    def get_bond_filters(self, symbol: str, issue_id: str) -> dict[str, Any]:
        """Available filter criteria for bond search.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-bond-filter-information
        Endpoint: GET /iserver/secdef/bond-filters
        """
        return self._get("/iserver/secdef/bond-filters", {"symbol": symbol, "issuerId": issue_id})

    def get_futures(self, symbols: list[str]) -> list[FutureContract | dict[str, Any]]:
        """Futures contracts for root symbols, flattened to one list.

        IBKR returns {"CL": [...], "ES": [...]} — `_flatten_buckets` concatenates the
        arrays, raises `IBKRAPIError` on a 2xx `{"error": …}` object, and answers [] for
        any other shape.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/security-future-by-symbol
        Endpoint: GET /trsrv/futures
        """
        data = self._get("/trsrv/futures", {"symbols": ",".join(symbols)})
        return parse_many(FutureContract, _flatten_buckets(data, "/trsrv/futures"))

    def get_stocks(self, symbols: list[str]) -> list[StockSearchResult | dict[str, Any]]:
        """Stock contracts for symbols. Same dict-flattening behaviour as get_futures().

        The response is keyed by symbol; each value is a list of company records carrying
        `name`, `assetClass` and a `contracts` list, and each contract carries `conid`,
        `exchange` and **`isUS`** — *"States whether the contract is hosted in the United
        States or not"*. That boolean is why this endpoint, and not
        `/iserver/secdef/search`, is the one that can answer "which listing did they mean".

        Flattening drops the symbol key, so callers resolving more than one symbol at a
        time cannot tell the records apart — pass one symbol per call when that matters.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/security-stocks-by-symbol
                (read 2026-08-05; the old cpapi-v1 anchor redirects and drops the fragment)
        Endpoint: GET /trsrv/stocks
        """
        data = self._get("/trsrv/stocks", {"symbols": ",".join(symbols)})
        return parse_many(StockSearchResult, _flatten_buckets(data, "/trsrv/stocks"))

    def get_trading_schedule(
        self,
        asset_class: str,
        symbol: str = "",
        exchange: str = "",
        exchange_filter: str = "",
        conid: int | str = "",
    ) -> list[TradingSchedule | dict[str, Any]]:
        """Trading hours, sessions, and timezone for a contract.

        **IBKR publishes three pages for "trading schedule" and they do not agree.** The
        API Reference below is the one this method follows; it was confirmed against a live
        gateway on 2026-09-16, key for key.

        - `api-reference/.../get-trading-schedule.md` — **authoritative for this endpoint.**
          `assetClass` and `symbol` required, `exchange`/`exchangeFilter` optional. It
          documents **no `conid` parameter at all**, and its response object matches the
          wire exactly, all six keys.
        - `v1/endpoints/contract/trading-schedule-by-symbol.md` — the older narrative page.
          It lists **both** `conid` and `symbol` as *Required*, which no gateway accepts,
          and its response object omits `exchange` and `description`. Do not follow it.
        - `v1/endpoints/contract/trading-schedule-new.md` — a **different endpoint**,
          `GET /contract/trading-schedule`, keyed by `conid` and returning a different
          shape. Not implemented here.

        `conid` is accepted as an undocumented alternative to `symbol`: the gateway refuses
        both together and refuses neither, with

            {"error":"Bad Request: assetClass and exactly one of symbol/conid are required"}

        so this method requires exactly one and refuses the other two cases locally rather
        than spending a request to be told. Prefer `symbol`, which is the documented one.

        `exchange` matters more than it looks, and **omitting it returns the most**:
        measured on AAPL, no exchange **141 rows**, `ISLAND` 125, `SMART` **0**.

        SMART is IBKR's smart-routing destination and the right default nearly everywhere —
        `get_option_chain`, secdef strikes and the alert condition all pass it correctly.
        Here it is the exception: this `exchange` means *a venue with published trading
        hours*, not a route, and SMART has none, so the endpoint returns an empty list
        rather than an error. The fixture's `trading_schedule` was that empty list until
        the 2026-09-17 re-capture, which dropped the `exchange` argument and recorded the
        141 rows the endpoint really returns — so this paragraph described a fixture that
        no longer existed for a day. The empty case is reproduced by passing
        `exchange="SMART"`, not by reading the fixture.

        Returns IBKR's rows unchanged: `id`, `tradeVenueId`, `exchange`, `description`,
        `timezone`, `schedules[]`. There is no `regularTradingHours` or `liquidHours` —
        `docs/tools-reference.md` promised both until 2026-09-16 and neither exists.

        Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-contracts/get-trading-schedule
        Endpoint: GET /trsrv/secdef/schedule
        """
        has_conid = conid != ""
        if has_conid == bool(symbol):
            raise ConfigError(
                "get_trading_schedule needs exactly one of symbol or conid — IBKR returns "
                'HTTP 400 "assetClass and exactly one of symbol/conid are required" for '
                "both together and for neither."
            )
        params = {"assetClass": asset_class}
        if has_conid:
            _validate_conid(conid)
            params["conid"] = str(conid)
        else:
            params["symbol"] = symbol
        if exchange:
            params["exchange"] = exchange
        if exchange_filter:
            params["exchangeFilter"] = exchange_filter
        return parse_many(TradingSchedule, self._get("/trsrv/secdef/schedule", params))

    def get_secdef(self, conids: list[int]) -> list[Contract | dict[str, Any]]:
        """Batch security definitions for up to 200 conids: [{conid, currency, ...}, ...].

        The response is an OBJECT wrapping the array — ``{"secdef": [{...}, {...}]}`` —
        not a bare list. Corrected 2026-07-28: this method previously returned
        ``data if isinstance(data, list) else []``, so it discarded every result and
        returned ``[]`` on every call, silently. Identical in shape and cause to the
        ``get_currency_pairs`` defect fixed 2026-06-30; both endpoints key their array
        under a name, and both were read as if the array were the whole body.

        A bare list is still accepted, since the only cost is tolerating a response IBKR
        does not currently document and the alternative is another silent empty.

        Each record carries ``currency``, ``listingExchange``, ``countryCode``, ``isUS``,
        ``name``, ``assetClass`` and more — the same facts
        ``/iserver/secdef/info`` returns one conid at a time. This is the batch path for
        them (200 conids/request per IBKR's usage limits), so prefer it over a loop.

        **Live-verified 2026-09-16** (the gateway was offline when this was written, and
        this note used to say the fix rested on the documentation alone):
        `get_secdef([265598, 272093])` returned 2 records carrying `conid`, `currency`,
        `assetClass`, `countryCode`, `fullName`, `allExchanges` and the rest.
        `tests/test_client_live.py::test_get_secdef_batch` covers it.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-the-security-definition-by-contract-id
                (scraped 2026-07-28: "Returns a list of security definitions for the
                given conids `GET /trsrv/secdef`", Response Object "secdef: array")
        Endpoint: GET /trsrv/secdef?conids=<comma-separated>
        """
        data = self._get("/trsrv/secdef", {"conids": ",".join(str(c) for c in conids)})
        if isinstance(data, dict):
            data = data.get("secdef")
        return parse_many(Contract, data)

    def get_currency_pairs(self, currency: str) -> list[CurrencyPair | dict[str, Any]]:
        """Available FX pairs for a target currency: [{symbol, conid, ccyPair}, ...].

        Response is keyed by the requested currency, e.g. {"USD": [{"symbol": "USD.SGD",
        "conid": 37928772, "ccyPair": "SGD"}, ...]} — flattened to a list here, same
        dict-flattening behaviour as get_futures()/get_stocks().

        Corrected 2026-06-30: previously called the undocumented /iserver/secdef/currency
        (always returned [] — response is a dict, not a list, so the old isinstance(list)
        check silently discarded every result). /iserver/secdef/search also does not
        document CASH as a valid secType (only STK, IND, BOND) — this is the only
        documented FX resolution path.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/currency-pairs
        Endpoint: GET /iserver/currency/pairs
        """
        data = self._get("/iserver/currency/pairs", {"currency": currency})
        return parse_many(CurrencyPair, _flatten_buckets(data, "/iserver/currency/pairs"))

    def get_contract_rules(self, conid: int, is_buy: bool = True) -> ContractRules | dict[str, Any]:
        """Order rules for a contract: min tick, valid order types, size constraints.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-contract-rules
        Endpoint: POST /iserver/contract/rules
        """
        return parse_one(ContractRules, self._post("/iserver/contract/rules", {"conid": conid, "isBuy": is_buy}))

    # ------------------------------------------------------------------
    # Portfolio
    # ------------------------------------------------------------------

    def get_accounts(self) -> list[Account | dict[str, Any]]:
        """All accounts associated with the authenticated session. Returns [] if not a list.

        Returns [{"accountId": "U1234567", ...}].

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/portfolio-accounts
        Endpoint: GET /portfolio/accounts
        """
        return parse_many(Account, self._get("/portfolio/accounts"))

    def get_subaccounts(self) -> list[Account | dict[str, Any]]:
        """Sub-accounts for IB Family accounts and advisors. Returns [] if not a list.

        Returns `Account` rows: this endpoint's records were measured key-for-key identical
        to `/portfolio/accounts` (24 keys, 2026-09-17), so it shares that model rather than
        getting a second one that would drift from it.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/portfolio-subaccounts
        Endpoint: GET /portfolio/subaccounts
        """
        return parse_many(Account, self._get("/portfolio/subaccounts"))

    def get_account_meta(self, account_id: str) -> Account | dict[str, Any]:
        """Account metadata: display name, status, type.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/specific-accounts-portfolio-information
        Endpoint: GET /portfolio/{accountId}/meta
        """
        _validate_account_id(account_id)
        return parse_one(Account, self._get(f"/portfolio/{account_id}/meta"))

    def get_account_summary(self, account_id: str) -> AccountSummary | dict[str, Any]:
        """Net liquidation and cash. Response uses nested {"amount": value} objects.

        **This endpoint publishes no profit-and-loss key.** Its page documents none, and
        a 108-key capture on 2026-09-16 contained none; `AccountSummary.unrealized_pnl`
        and `.realized_pnl` accordingly read `None`, not `0.0`. P&L comes from
        `get_pnl()` (/iserver/account/pnl/partitioned), as `upnl.{account}.{upl,dpl}`.
        The docstring here said "Net liquidation, cash, P&L" until 2026-09-16.

        The returned `AccountSummary` keeps the whole response: `summary["netliquidation"]`
        is IBKR's own `{"amount", "currency", "isNull", "timestamp", "value"}` object,
        including the currency the four typed attributes drop.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/portfolio-summary
        Endpoint: GET /portfolio/{accountId}/summary
        """
        _validate_account_id(account_id)
        return parse_one(AccountSummary, self._get(f"/portfolio/{account_id}/summary"))

    def get_account_ledger(self, account_id: str) -> dict[str, Any]:
        """Cash balances by currency with detailed ledger fields.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/portfolio-ledger
        Endpoint: GET /portfolio/{accountId}/ledger
        """
        _validate_account_id(account_id)
        return self._get(f"/portfolio/{account_id}/ledger")

    def get_account_allocation(self, account_id: str) -> dict[str, Any]:
        """Portfolio breakdown by asset class, sector, and industry.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/portfolio-allocation-single
        Endpoint: GET /portfolio/{accountId}/allocation
        """
        _validate_account_id(account_id)
        return self._get(f"/portfolio/{account_id}/allocation")

    def get_positions(self, account_id: str, page: int = 0) -> list[Position | dict[str, Any]]:
        """Open positions, one page at a time (page 0 = first 100). Returns [] if not a list.

        The page size is **100**, not 30. IBKR's cited page says so twice — "The endpoint
        supports paging, each page will return up to 100 positions" and "One page contains a
        maximum of 100 positions" (audit finding API-05, corrected 2026-09-16). Nothing in
        this package chunked by 30, so the figure was a docstring claim only.

        Documentation-confirmed, live-indeterminate: the gateway build here returns no
        `pageSize` field at all (measured 2026-09-16 — every row had `pageSize: None`), and
        the test account holds 2 positions, so the boundary cannot be observed directly.

        **Use `get_all_positions` unless you specifically want one page.** Both callers —
        `ClaudeToolkit._get_positions` and the `ibkr://positions/current` resource — took
        this method's default and stopped, so an account past one page was reported with
        its first page and no indication there were more (API-17, fixed 2026-09-16).

        Returns [{"conid": ..., "contractDesc": ..., "position": ..., "mktPrice": ...,
        "mktValue": ..., "unrealizedPnl": ..., "realizedPnl": ...}].

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/positions
        Endpoint: GET /portfolio/{accountId}/positions/{page}
        """
        _validate_account_id(account_id)
        _validate_page(page)
        data = self._get(f"/portfolio/{account_id}/positions/{page}")
        return parse_many(Position, data)

    def get_all_positions(self, account_id: str, max_pages: int = 50) -> list[Position | dict[str, Any]]:
        """Every open position, paging until the account runs out.

        `get_positions` returns one page and every caller took the default, so an account
        with more than one page of positions was reported with its first page and no
        indication there were more — API-17, the same silently-incomplete shape as API-02.

        **This does not need to know the page size**, which is what makes it safe to ship
        without an account big enough to test the boundary. Measured live 2026-09-16 on a
        2-position account: page 0 returned both rows, and pages 1, 2 and 5 each returned
        `[]` rather than an error. So "read until a page comes back empty" is correct
        whether IBKR's page holds 30 or 100 — the unresolved half of API-05.

        A page shorter than the one before it is the last page, so no confirming request is
        spent on a rate-limited endpoint.

        `max_pages` is a runaway guard, and hitting it **raises**. Returning a quietly
        truncated list would be exactly the defect API-02 was: an incomplete answer that
        looks complete. There is no response envelope here to carry a warning in.
        """
        collected: list[Position | dict[str, Any]] = []
        previous = -1
        for page in range(max_pages):
            rows = self.get_positions(account_id, page=page)
            if not rows:
                return collected
            collected.extend(rows)
            if previous >= 0 and len(rows) < previous:
                return collected
            previous = len(rows)
        raise IBKRAPIError(
            f"get_all_positions stopped at max_pages={max_pages} with {len(collected)} "
            f"positions and more still available. Raise max_pages if this account really "
            f"holds that many; otherwise this is a paging bug, not a large account."
        )

    def get_positions_by_conid(self, conid: int) -> list[dict[str, Any]]:
        """Position data for a specific contract across all accounts, flattened to one list.

        The gateway returns an **account-keyed object** — ``{"U1234567": [...],
        "U1234567C": [...]}``, one bucket per account holding the contract. The keys are
        account ids, so no fixed key name can find them; every bucket is concatenated.

        This **diverges from the endpoint's own documentation**, whose sample is a bare
        array, so both shapes are accepted and the divergence is recorded (verified live
        2026-09-16, ``docs/ibkr-api-behaviors-reference.md``). Until then the method read
        ``data if isinstance(data, list) else []`` and reported no position for a contract
        the account actually held.

        Note the cited page is the one that declares this endpoint. ``positions-by-conid.md``
        is a similarly-named page documenting ``GET /portfolio/{acctId}/position/{conid}`` —
        a different endpoint — and reading the shape off it gives the wrong answer.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/position-contract-info
        Endpoint: GET /portfolio/positions/{conid}
        """
        _validate_conid(conid)
        data = self._get(f"/portfolio/positions/{conid}")
        # Keyed by account id, one bucket per account holding the contract, so the key
        # names are account-specific and cannot be looked up by a fixed name.
        rows = _flatten_buckets(data, "/portfolio/positions/{conid}")
        return [row for row in rows if isinstance(row, dict)]

    def get_position(self, account_id: str, conid: int) -> dict[str, Any]:
        """Position for a specific account + contract pair.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/positions-by-conid
        Endpoint: GET /portfolio/{accountId}/position/{conid}
        """
        _validate_account_id(account_id)
        _validate_conid(conid)
        return self._get(f"/portfolio/{account_id}/position/{conid}")

    def get_combo_positions(self, account_id: str) -> list[dict[str, Any]]:
        """Combo/spread positions for an account. Returns [] if not a list.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/combination-positions
        Endpoint: GET /portfolio/{accountId}/combo/positions
        """
        _validate_account_id(account_id)
        data = self._get(f"/portfolio/{account_id}/combo/positions")
        return data if isinstance(data, list) else []

    def get_portfolio_allocation(self, account_ids: list[str]) -> dict[str, Any]:
        """Aggregated allocation across multiple accounts.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/portfolio-allocation-all
        Endpoint: POST /portfolio/allocation
        """
        return self._post("/portfolio/allocation", {"acctIds": account_ids})

    def invalidate_positions_cache(self, account_id: str) -> dict[str, Any]:
        """Force-refresh the IBKR position cache. Call before get_positions() if data looks stale.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/invalidate-backend-portfolio-cache
        Endpoint: POST /portfolio/{accountId}/positions/invalidate
        """
        _validate_account_id(account_id)
        return self._post(f"/portfolio/{account_id}/positions/invalidate")

    # ------------------------------------------------------------------
    # Orders (read-only)
    # ------------------------------------------------------------------

    # Statuses that indicate an order is still active in the market.
    # Filled/Cancelled orders are executions, not live orders.
    #
    # `Inactive` is deliberately NOT here, and a future reader should not "fix" that.
    #
    # **IBKR publishes two definitions of this status that disagree** (both re-fetched
    # 2026-09-22, each with a fabricated control URL in the same batch that returned a
    # ~390-byte "Page Not Found"). The TWS API page lists FOUR possible reasons: the order
    # "is invalid or triggered an error"; it "is to short shares but the order is being held
    # while shares are being located"; it was "placed manually in TWS while the exchange is
    # closed"; or it is "blocked by TWS due to a precautionary setting" and sits untransmitted.
    # The Web API page gives a different single definition — "you are in the process of
    # creating an order and you have not yet activated or transmitted it" — which corresponds
    # to the fourth of those and to none of the first three.
    #
    # This comment claimed "two situations at once" until 2026-09-22. That understated the
    # page it cited and ignored the page that contradicts it. **No count is asserted here now**,
    # because none can be: the status string carries no reason code, so no live test can say
    # which reason produced a given `Inactive`, and no experiment can show an enumeration is
    # complete. What matters does not depend on the count — under EVERY published reason, at
    # least one is a state that can still become working, so filtering the status out of the
    # live book would hide a live order, and the status alone cannot tell the cases apart.
    # Source: https://interactivebrokers.github.io/tws-api/order_submission.html
    #         https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/order-status-value.md
    #
    # Measured 2026-09-21: the dead branch is genuinely dead — a bracket parent left `Inactive`
    # when its child was refused answers `HTTP 400 {"error":"OrderID ... doesn't exist"}` to a
    # cancel while still listing here. It is shown because it exists; it is excluded from
    # `_CONFIRMED["place"]` because existing is not working. Both are correct, and neither is
    # a reason to filter it.
    _TERMINAL_STATUSES = frozenset(
        {
            "Filled",
            "Cancelled",
            "ApiCancelled",
            "Expired",
        }
    )

    def _read_live_orders(self) -> Any:
        """One plain read of /iserver/account/orders, unwrapped from its envelope."""
        data = self._get("/iserver/account/orders")
        return data.get("orders", data) if isinstance(data, dict) else data

    def _prime_orders_subscription(self) -> None:
        """Instantiate the orders subscription, for a session that has not read yet.

        "A fresh brokerage session returns an EMPTY list on the first call" — the same
        warmup `get_trades` handles by re-reading. `force=true` is IBKR's documented way
        to "clear saved information and make a fresh request for orders", and its own
        response is expected to be blank:

            "Force the system to clear saved information and make a fresh request for
             orders. Submission will appear as a blank array."
            https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/live-orders

        This used to run before EVERY read, which spent two slots of a 1-req/5-secs
        endpoint to answer one question. Measured live 2026-09-16 on a warm session,
        three consecutive plain reads each returned the open order without it, while the
        unconditional pair made `get_live_orders()` take 5.17 s and 10.07 s back to back
        once pacing was honoured (audit finding API-14).
        """
        self._get("/iserver/account/orders?force=true")
        time.sleep(1)

    def get_live_orders(self) -> list[Order | dict[str, Any]]:
        """Working orders only (PreSubmitted, Submitted, ApiPending, PendingSubmit, PendingCancel, Inactive).

        Two-call pattern required: first call with ?force=true instantiates the subscription;
        second call returns the actual live order list.
        Inactive = order exists on IBKR but is stalled (e.g. failed risk check).

        **An unrecognisable response raises rather than returning `[]`.** The documented
        body is `{"orders": [...], "snapshot": bool}`. Until 2026-08-07 anything else —
        an error object returned with HTTP 200, a scalar, a dict with no `orders` key —
        fell through to `return []`, which answers "do I have working orders?" with a
        confident *no*. That is the one wrong answer this method must never give, and
        `get_orders_raw` existing as a diagnostic escape hatch is the sign the shape was
        already known to surprise. An empty *list* from IBKR is still returned as `[]`:
        that empty is an answer.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/live-orders
                https://www.interactivebrokers.com/campus/trading-lessons/request-modify-orders/
        Endpoint: GET /iserver/account/orders

        Returns:
            Working orders only, terminal statuses filtered out.

        Raises:
            IBKRAPIError: If the response body is not the documented shape, so the
                caller can tell "the gateway did not answer" from "nothing is working".
        """
        self._ensure_accounts_initialized()
        orders = self._read_live_orders()
        if isinstance(orders, list) and not orders:
            # Empty may mean "no live orders" or "subscription not primed yet", and the
            # two are indistinguishable in the response. Prime and read once more; if it
            # was genuinely empty this costs one extra call and still returns [].
            self._prime_orders_subscription()
            orders = self._read_live_orders()
        if not isinstance(orders, list):
            raise IBKRAPIError(
                f"/iserver/account/orders returned {type(orders).__name__}, not the documented "
                f"orders array. Refusing to report this as 'no live orders'. Use get_orders_raw() "
                f"or the diagnose_orders tool to see what the gateway actually sent.",
                status_code=0,
            )
        working = [o for o in orders if o.get("status") and o.get("status") not in self._TERMINAL_STATUSES]
        return parse_many(Order, working)

    def get_orders_raw(self) -> Any:
        """Raw, unfiltered /iserver/account/orders response, for diagnostics.

        Same documented two-call warmup as get_live_orders, but returns the response
        exactly as IBKR sent it — no status filtering, no shape normalization. Used
        by ClaudeToolkit's diagnose_orders to show what the server actually returned.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/live-orders
        Endpoint: GET /iserver/account/orders
        """
        self._ensure_accounts_initialized()
        data = self._get("/iserver/account/orders")
        orders = data.get("orders", data) if isinstance(data, dict) else data
        if isinstance(orders, list) and not orders:
            self._prime_orders_subscription()
            data = self._get("/iserver/account/orders")
        return data

    def get_order_status(self, order_id: str) -> dict[str, Any]:
        """Full order details for a specific order ID.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/order-status
        Endpoint: GET /iserver/account/order/status/{orderId}
        """
        _validate_order_id(order_id)
        self._ensure_accounts_initialized()
        return self._get(f"/iserver/account/order/status/{order_id}")

    def get_trades(self) -> list[Trade | dict[str, Any]]:
        """Trade executions for the current day + up to 6 previous days (7-day window).

        **This is the package's direct access point for TODAY's and recent fills** —
        the only REST source that can contain same-day executions (Flex is T+1 and
        never contains today). Exposed to the LLM as `get_trades(source='live')`.

        ## ?days parameter — corrected 2026-08-06 against the official page
        IBKR's reference says: "Returns a list of trades for the currently selected
        account for current day and six previous days", and its own example passes
        `days=3`. It documents **no maximum**
        (https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/trades).

        Two claims previously stated here were wrong and are corrected rather than
        quietly deleted, because both were repeated downstream:

        * "up to a maximum of 7 days" — **not documented.** A `days=30` request was
          accepted and returned rows on 2026-08-06, though every fill it returned fell
          inside seven days anyway, so that observation does not establish whether a
          wider window is honoured. 7 is what we ask for, not a known ceiling.
        * "If unspecified, only the current day is returned" — **contradicted**, by the
          sentence quoted above and by measurement: a no-parameter call returned the same
          23 rows as `days=30` on 2026-08-06.

        Oddity worth knowing: `days=1` and `days=2` returned **zero** rows on a day that
        had fills, while wider requests returned them. A narrow request is not a reliable
        way to ask "did anything trade today".

        ⚠ **The docs advise calling this endpoint once per session**, and the CP rate
        limit table allows 1 request per 5 seconds. Callers on a timer must not poll it
        unconditionally — refetch on evidence of a fill in data already held (claudia_ui keys
        on the ledger's realised figure, the positions' quantities and the local date; an
        opening fill moves no realised figure, which is why the quantity is in the key),
        never on the clock alone.

        ## Origin coverage — verified live 2026-07-06
        The official reference documents only "trades for the currently selected
        account"; origin scope is not stated. Verified live: once the subscription
        is primed (warmup above), mobile-placed fills DO appear — origin coverage
        is complete. The 2026-07-02 "mobile fills missing" observation was the
        unprimed first call, not an origin filter (audit Appendix B finding 2).

        ## When this is NOT the right tool
        - Full history beyond 7 days → FlexQueryClient.fetch_trades (T+1, all origins)
        - Real-time execution push → use the WebSocket `str` (trades) topic instead:
          IBKRWebSocket.subscribe_executions(realtime_updates_only, days) in streaming.py;
          _parse_stream_execution there turns a push into the ten-key live-fill record
          SQLiteStore.upsert_flex_trades_from_live takes

        ## Two-call warmup (verified live 2026-07-06)
        A fresh brokerage session returns an EMPTY list on the first call and the
        actual fills on a follow-up call — the same subscription-instantiation
        behavior as /iserver/account/orders. An empty first response is therefore
        retried once after a 1 s pause; two empty responses mean genuinely no
        trades. (This warmup was the real cause of the 2026-07-02 'mobile fills
        missing' observation — origin coverage is complete once primed.)

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/trades
        Endpoint: GET /iserver/account/trades
        """
        # days=7 requests maximum lookback; without it IBKR returns today's session only
        data = self._get("/iserver/account/trades?days=7")
        if isinstance(data, list) and data:
            return parse_many(Trade, data)
        time.sleep(1)  # empty first response may be the unprimed subscription
        data = self._get("/iserver/account/trades?days=7")
        return parse_many(Trade, data)

    # ------------------------------------------------------------------
    # Portfolio Analyst
    # ------------------------------------------------------------------

    def get_pa_periods(self, account_ids: list[str]) -> list[str]:
        """Available period strings for Portfolio Analyst queries.

        Verified live 2026-06-30: returns ["1D", "7D", "MTD", "1M", "YTD", "1Y"].
        The response is a dict keyed by account ID, each value containing period data
        plus a top-level "periods" key with the list of valid period strings.

        Response shape (live-verified):
          {
            "pm": "TWR", "nd": 366, ...,
            "<accountId>": {
              "1D": {"nav": [...], "cps": [...], ...},
              ...
              "periods": ["1D", "7D", "MTD", "1M", "YTD", "1Y"],
              "baseCurrency": "USD", ...
            }
          }

        The "periods" list is nested inside each account sub-dict, NOT at the top level.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio-analyst/all-periods
        Endpoint: POST /pa/allperiods
        """
        data = self._post("/pa/allperiods", {"acctIds": account_ids})
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            # "periods" is nested inside each account sub-dict (live-verified 2026-06-30)
            for v in data.values():
                if isinstance(v, dict):
                    periods = v.get("periods")
                    if isinstance(periods, list):
                        return periods
            # Fallback: check top-level keys (alternative response shape)
            for key in ("periods", "Period", "allPeriods", "period"):
                val = data.get(key)
                if isinstance(val, list):
                    return val
        return []

    def get_pa_periods_raw(self, account_ids: list[str]) -> Any:
        """Raw /pa/allperiods response, for diagnosing unrecognized shapes.

        get_pa_periods() extracts the period list from the documented nesting; when
        that extraction returns [], this method exposes the untouched response so the
        caller can identify the shape (used by ClaudeToolkit's get_pa_periods fallback).

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio-analyst/all-periods
        Endpoint: POST /pa/allperiods
        """
        return self._post("/pa/allperiods", {"acctIds": account_ids})

    def get_pa_performance(self, account_ids: list[str], period: str) -> dict[str, Any]:
        """NAV cumulative performance series for the given period.

        Valid period strings (live-verified 2026-06-30 against /pa/performance):
        "1D", "7D", "MTD", "1M", "YTD", "1Y". All return HTTP 200.
        "last7days" / "last30days" / "ytd" etc. return HTTP 400 — those strings
        are not valid for this endpoint. Use get_pa_periods() to retrieve the
        authoritative list for the account.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio-analyst/account-performance
        Endpoint: POST /pa/performance
        """
        return self._post("/pa/performance", {"acctIds": account_ids, "period": period})

    def get_pa_transactions(
        self,
        account_ids: list[str],
        conids: list[int],
        currency: str = "USD",
        days: int | None = None,
    ) -> list[dict[str, Any]]:
        """Transaction history from IBKR Portfolio Analyst — dividends, buys, sells, transfers.

        Covers all trade origins (CP API, mobile, TWS, web portal) — not session-scoped.
        Only one conid per call is supported (IBKR limitation per official docs).

        The response is an OBJECT — ``{"transactions": [...], "rpnl": {...}, "currency",
        "from", "to", "id", "nd"}`` — and the endpoint documents no bare-array form at all.
        Corrected 2026-09-16: this method read ``data if isinstance(data, list) else []``,
        which therefore could not match ANY response, and had returned ``[]`` for every
        account since it was written. Measured live against an account holding the queried
        contract: IBKR returned 11 transactions, this method returned 0.

        Bug fixed 2026-06-30: previous signature took `period: str` and sent it as the
        request body field "period" — both wrong. Required fields are `conids` (array of
        ints) and `currency` (string). `days` is optional (int). Old calls returned HTTP
        400 because `conids` and `currency` were missing from the request body.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio-analyst/transaction-history
        Endpoint: POST /pa/transactions
        """
        body: dict[str, Any] = {
            "acctIds": account_ids,
            "conids": conids,
            "currency": currency,
        }
        if days is not None:
            body["days"] = days
        data = self._post("/pa/transactions", body)
        if isinstance(data, dict):
            rows = data.get("transactions")
            return rows if isinstance(rows, list) else []
        return data if isinstance(data, list) else []

    # ------------------------------------------------------------------
    # Scanner
    # ------------------------------------------------------------------

    def get_scanner_params(self) -> dict[str, Any]:
        """Available scanner types and filter parameters.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/scanner/iserver-scanner-parameters
        Endpoint: GET /iserver/scanner/params
        """
        return self._get("/iserver/scanner/params")

    def run_iserver_scanner(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Run a scanner with full parameter control. Returns [] if no contracts matched.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/scanner/iserver-market-scanner
        Endpoint: POST /iserver/scanner/run
        """
        data = self._post("/iserver/scanner/run", params)
        contracts = data.get("contracts", data) if isinstance(data, dict) else data
        return contracts if isinstance(contracts, list) else []

    # ------------------------------------------------------------------
    # FYI / Notifications
    # ------------------------------------------------------------------

    def get_notifications(self, max_results: int = 10) -> list[Notification | dict[str, Any]]:
        """Account notifications — order fills, margin calls, system messages.

        IBKR enforces a hard cap of 10 notifications per request.
        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/fy-is-and-notifications/get-a-list-of-notifications
        Endpoint: GET /fyi/notifications
        """
        max_results = min(max(1, max_results), 10)
        data = self._get("/fyi/notifications", {"max": max_results})
        return parse_many(Notification, data)

    def get_unread_count(self) -> int:
        """Number of unread FYI notifications.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/fy-is-and-notifications/unread-bulletins
        Endpoint: GET /fyi/unreadnumber
        """
        data = self._get("/fyi/unreadnumber")
        return data.get("unreadNumber", 0) if isinstance(data, dict) else 0

    def get_delivery_options(self) -> dict[str, Any]:
        """Notification delivery channel configuration.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/fy-is-and-notifications/get-delivery-options
        Endpoint: GET /fyi/deliveryoptions
        """
        return self._get("/fyi/deliveryoptions")

    def get_mta_alert(self) -> MTAAlert | dict[str, Any]:
        """Mobile Trading Alerts — account-level watchdog alerts.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/alerts/get-mta-alert
        Endpoint: GET /iserver/account/mta
        """
        return parse_one(MTAAlert, self._get("/iserver/account/mta"))

    def get_alerts(self, account_id: str) -> list[Alert | dict[str, Any]]:
        """All price alerts configured on the account. The orderId field is the alert ID.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/alerts/get-a-list-of-available-alerts
        Endpoint: GET /iserver/account/{accountId}/alerts
        """
        _validate_account_id(account_id)
        return parse_many(Alert, self._get(f"/iserver/account/{account_id}/alerts"))

    # ------------------------------------------------------------------
    # Watchlists (read-only)
    # ------------------------------------------------------------------

    def get_watchlists(self) -> list[Watchlist | dict[str, Any]]:
        """All watchlists for the account, user-created first, then IB-created.

        Returns watchlist *metadata* — `id`, `name`, `read_only`, `type`. The
        constituent symbols are not in this response; fetch them per watchlist with
        `get_watchlist(id)`.

        IBKR wraps the lists in a dict — `{"data": {"user_lists": [...],
        "system_lists": [...]}, "action": ..., "MID": ...}` — and never returns a bare
        array. This method previously read `data if isinstance(data, list) else []`,
        which therefore discarded every watchlist and reported none for an account that
        had eight (found 2026-07-23 against a live gateway, fixed 2026-08-11; see
        `docs/plans/2026-07-23-get-watchlists-empty-bug.md`). The bare-list branch is
        kept only as tolerance for a shape IBKR has never actually sent.

        `system_lists` are included because the caller asked for *all* watchlists;
        IBKR's own `read_only: true` marks them, so no synthetic tagging is added.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/watchlists/get-all-watchlists
        Endpoint: GET /iserver/watchlists
        """
        data = self._get("/iserver/watchlists", {"SC": "USER_WATCHLIST"})
        if isinstance(data, list):
            return parse_many(Watchlist, [w for w in data if isinstance(w, dict)])
        if not isinstance(data, dict):
            return []
        payload = data.get("data")
        if not isinstance(payload, dict):
            return []
        watchlists: list[dict[str, Any]] = []
        for key in ("user_lists", "system_lists"):
            entries = payload.get(key)
            if isinstance(entries, list):
                watchlists.extend(w for w in entries if isinstance(w, dict))
        return parse_many(Watchlist, watchlists)

    def get_watchlist(self, watchlist_id: str) -> WatchlistDetail | dict[str, Any]:
        """Contents of a specific watchlist. Uses the watchlist ID as a query param.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/watchlists/get-watchlist-information
        Endpoint: GET /iserver/watchlist
        """
        return parse_one(WatchlistDetail, self._get("/iserver/watchlist", {"id": watchlist_id}))

    # ------------------------------------------------------------------
    # Event Contracts (read-only)
    #
    # IBKR markets these as "Event Contracts" (ForecastEx and CME event/forecast
    # contracts, modelled on options) and serves them under `/forecast/*`. This package
    # called `/events/contracts` and `/events/show` until 2026-09-17 — paths that appear
    # **zero times** in IBKR's complete documentation index and have never worked for
    # anyone. Those two methods were removed, not repaired (audit finding API-R4); the
    # precedent is `get_regulatory_snapshot`, deleted in `6a50f06` when its endpoint went.
    #
    # **These five are documentation-verified and NOT wire-verified.** Every path, query
    # parameter and requiredness below was read from IBKR's own API-reference page for the
    # endpoint (each cited per method, retrieved 2026-09-17 with a fabricated control URL
    # in the same batch to prove the check could fail). None has been executed against a
    # live gateway, because event contracts need a subscription this account does not hold.
    # The owner's position (2026-09-17): a subscription may be opened later for development
    # purposes, it is **not a priority**, and until then these are **expressly not validated**
    # — a decision on record, not a gap. `tests/test_client_event_contracts.py` holds that
    # state and fails the day a captured response appears, which is the day to type them.
    # That is why **none of them returns a model**: this package's rule is that a model is
    # validated against a captured response, never against a reading of the documentation
    # (`models.py`, and the six models that were wrong for the package's life). They return
    # the decoded response and say so. `tests/test_client_event_contracts.py` pins the
    # request each one builds — which is knowable — and asserts nothing about the response.
    # ------------------------------------------------------------------

    def get_forecast_categories(self) -> Any:
        """Event Contract category tree: category ids, parent ids and markets.

        Takes no parameters. Use the ids it returns for the more granular discovery calls.

        Documented errors: 401, 500, 503 — **no 404**, which is worth knowing because an
        unentitled account is reported some other way (API-R4).

        Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-event-contracts/get-forecast-categories
        Endpoint: GET /forecast/category/tree
        """
        return self._get("/forecast/category/tree")

    def get_forecast_contract(self, conid: int | str) -> Any:
        """Instrument details for one event contract, including its Yes and No sides.

        IBKR documents `conid` as a **string** query parameter; it is accepted here as
        either and validated as numeric, matching every other conid in this file.

        Args:
            conid: The event contract's identifier.

        Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-event-contracts/get-forecast-contract
        Endpoint: GET /forecast/contract/details
        """
        _validate_conid(conid)
        return self._get("/forecast/contract/details", {"conid": conid})

    def get_forecast_market(self, underlying_conid: int | str, exchange: str | None = None) -> Any:
        """Every contract affiliated with one underlying market conid.

        Args:
            underlying_conid: The market's underlying contract identifier (IBKR's
                `underlyingConid`, documented required).
            exchange: Optional exchange; IBKR determines one internally when omitted.

        Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-event-contracts/get-forecast-markets
        Endpoint: GET /forecast/contract/market
        """
        _validate_conid(underlying_conid)
        params: dict[str, Any] = {"underlyingConid": underlying_conid}
        if exchange:
            params["exchange"] = exchange
        return self._get("/forecast/contract/market", params)

    def get_forecast_rules(self, conid: int | str) -> Any:
        """Trading rules for one event contract: payout, price increment, source agency.

        Args:
            conid: The event contract's identifier.

        Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-event-contracts/get-forecast-rules
        Endpoint: GET /forecast/contract/rules
        """
        _validate_conid(conid)
        return self._get("/forecast/contract/rules", {"conid": conid})

    def get_forecast_schedules(self, conid: int | str) -> Any:
        """Liquid and extended trading hours for one event contract, by date.

        Args:
            conid: The event contract's identifier.

        Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-event-contracts/get-forecast-schedule
        Endpoint: GET /forecast/contract/schedules
        """
        _validate_conid(conid)
        return self._get("/forecast/contract/schedules", {"conid": conid})

    # ------------------------------------------------------------------
    # Order Management (write — human auth required)
    # ------------------------------------------------------------------

    @_audited_write("place_order")
    def place_order(
        self,
        account_id: str,
        order: dict[str, Any],
        *,
        authorization: OrderWriteAuthorization | None = None,
    ) -> list[dict[str, Any]]:
        """Place a new order. Requires Touch ID (Gate 1) + tkinter confirmation dialog (Gate 2).

        `authorization` (2026-09-11): the value `place_order_and_confirm` earned for this exact
        account and body. When it covers both, Gate 1 is not repeated; Gate 2 always runs. Called
        directly with none — the documented single-shot use — it prompts as it always has.

        Both security gates fire before the order is sent. HumanAuthError is raised if
        either gate fails or times out. The one request that may precede them is the
        session's first `GET /iserver/accounts` (see this module's docstring); no write does. ClaudIA constraint: ClaudeToolkit exposes no tool calling
        this method — order execution is UI-layer only, triggered by physical button click.

        ## GTC orders are not indefinite (verified live 2026-07-06, IBKR convention)
        A GTC order auto-cancels at the end of the calendar quarter *following* the
        current one — not simply "year-end." Placed in Q3 -> cancels end of Q4;
        placed in Q1 -> cancels end of Q2. Confirmed live: an order placed 2026-07-06
        (Q3) returned a final reply message "will be automatically canceled at
        20261231 16:00:00 EST" (end of Q4), matching the rule exactly. This is a
        normal IBKR lifecycle behavior, not a bug — the reply chain (see below)
        surfaces the exact cancellation timestamp for each GTC order placed.
        Source: https://www.interactivebrokers.com/campus/trading-lessons/mosaic-good-till-cancelled-gtc-order-type/

        ## Order confirmation may require multiple chained replies (verified live 2026-07-06)
        place_order's response can include an {"id", "message", "messageIds", ...} entry
        requiring reply_order(id). CRITICALLY, reply_order's own response can ALSO
        return another such entry — confirmed live: a single AAPL limit order required
        THREE sequential replies (price-band %, no-market-data, mandatory-cap-price)
        before returning a terminal {"order_status": "Submitted", ...}. Callers must
        loop reply_order() until a response with no "id"/"message" is returned.
        Official docs warn the reply must be answered immediately — other requests in
        between risk invalidating it (503 on the next reply attempt). See CLAUDE.md's
        Order Management section and the audit report for the live-verified pattern.

        US Futures and Futures Options (FUT/FOP): caller must include manualIndicator=True
        in the order dict, for CME Group Rule 536-B compliance (required since May 1, 2025).
        order_flow.py adds it automatically when sec_type is "FUT" or "FOP".

        Do NOT send extOperator. The docs list it beside manualIndicator, but IBKR rejects
        any non-empty value on this account class as undocumented field 8089 (whatif
        isolation 2026-07-23; re-confirmed live 2026-09-20 on ES Dec-26, where two whatifs
        differing only in this field returned a full margin impact without it and
        HTTP 500 {"error":"Can not contain field # 8089"} with it). manualIndicator alone
        is accepted — this docstring previously claimed HTTP 400 without both, which the
        measurement contradicts.
        Source: https://www.interactivebrokers.com/campus/ibkr-api-page/web-api-changelog/
                https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order

        Returns whatever IBKR sent, always as a list. The endpoint publishes THREE shapes:
        the normal array, the Alternate (reply-required) array, and a bare object
        ``{"error": "We cannot accept an order at the limit price you selected..."}``. Until
        2026-09-16 the body was read as a list, so that rejection became ``[]`` — an order
        IBKR refused for a stated reason, reported to the caller as an empty response with
        IBKR's own words discarded. ``_as_reply_list`` wraps the object into a one-element
        list; it already existed, but was applied only by ``place_order_and_confirm``, one
        layer too far out to save the dict.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order
                https://www.interactivebrokers.com/campus/trading-lessons/request-modify-orders/
        Endpoint: POST /iserver/account/{accountId}/orders
        """
        _validate_account_id(account_id)
        self._ensure_accounts_initialized()
        # The body the dialog shows is the body that is sent: a private copy, so a caller
        # mutating its dict between the dialog and the POST changes nothing here (audit
        # 2026-09-13, B9; noted and dropped as unreachable 2026-07-11).
        order = dict(order)
        # Gate 1. A chain started by place_order_and_confirm already earned an
        # authorization for exactly this account and body; anything else — a direct call, an expired
        # window, a body that no longer matches — prompts. Fails closed. (2026-09-11)
        scope = _order_write_scope("place", account_id, order)
        if authorization is None or not authorization.covers(scope):
            require_touch_id(f"place an IBKR order — {_order_label(order)}")
        else:
            log.info("Gate 1: place covered by authorization %s", scope)
        confirm_order_dialog(order, account_id)
        # Strip display-only fields (underscore-prefixed, e.g. _companyName).
        # These carry Gate-2 dialog metadata and are not valid IBKR request fields.
        # Note: ticker IS a valid IBKR field (optional) and is NOT stripped.
        # manualIndicator is FUT/FOP only (CME Rule 536-B) — caller adds it for futures;
        # omit here to avoid type-rejection on equity orders. extOperator is NOT sent at
        # all: IBKR rejects any non-empty value as field 8089 (see place_order's docstring).
        # Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order
        api_order = {k: v for k, v in order.items() if not k.startswith("_")}
        data = self._post(f"/iserver/account/{account_id}/orders", {"orders": [api_order]}, max_retries=0)
        # IBKR's documented rejection is a bare OBJECT — `{"error": "We cannot accept an
        # order at the limit price you selected..."}` (place-order.md, under Alternate
        # Response Object, alongside the two array shapes). Reading the body as a list
        # discarded it and handed the caller `[]`, which is what "nothing happened" looks
        # like too. `_as_reply_list` is the existing one-element-list wrapper; it was only
        # ever applied by `place_order_and_confirm`, one layer too late to save the dict.
        return _as_reply_list(data)

    @_audited_write("modify_order")
    def modify_order(
        self,
        account_id: str,
        order_id: str,
        order: dict[str, Any],
        *,
        authorization: OrderWriteAuthorization | None = None,
    ) -> list[dict[str, Any]] | dict[str, Any]:
        """Modify an existing order. Requires Touch ID (Gate 1) + tkinter dialog (Gate 2).

        **H1 IS enforced here, as of 2026-09-22.** `_bracket_tickets` refuses a bracket child
        larger than its parent at *submission*, and until this release nothing stopped a later
        modify from raising one — IBKR permits it. Measured with the parent filled at 1: the
        released child was raised to SELL 2 and IBKR accepted it. Had it filled, 2 sold against
        1 long is SHORT 1, the exact harm H1 exists to prevent, reached through modify instead
        of placement. `_refuse_child_larger_than_parent_fill` closes it; see that method for
        why the comparison is against `cum_fill` and never `size`.

        This paragraph said the opposite until 2026-09-22, and the reasoning it gave is worth
        keeping because it was answered rather than overruled. It declined the check on two
        grounds: it would cost a rate-limited read before every modify, and a control that
        skips silently on a failed read is not a control. Both were already answered by shipped
        code in this same file. `cancel_order` pays exactly that cost, between Gate 1 and
        Gate 2, where it was deliberately placed to satisfy SEC-02. `confirm_cancel_dialog`
        does not skip in silence — it prints that the detail could not be read. This follows
        both precedents: the read is sited identically, and a read that fails names the gap on
        Gate 2 rather than blocking an urgent modify.

        The cost is real and is bounded: one status read per modify that changes a QUANTITY
        (a price-only modify pays nothing), and a second only when the first shows the order is
        a bracket child.

        A `_parent_quantity` display key was considered as a cheaper version and rejected: a
        key the caller may omit is skipped in silence whenever it is omitted, and it cannot be
        made mandatory — knowing that an order *is* a bracket child requires the very status
        read it was meant to avoid. It is weaker than the option now shipped, not a middle
        ground.

        **No caller is relied upon for this.** claudia_ui happens to hold the parent link
        already, refusing `propose_modify` unless `get_order_status` ran in the same turn —
        that is one consumer's design and never made this package safe; the check belongs
        here, which is now where it lives.

        **Modifying a held bracket child does NOT detach it** — measured live 2026-09-21: a
        price-only modify whose body deliberately omitted `parentId` left `parent_order_id`
        unchanged, and the response echoed it. A TIF or quantity modify of a held child has not
        been tested.

        `authorization` (2026-09-11): the value `modify_order_and_confirm` earned for this
        exact replacement body and order id. When it covers them, Gate 1 is not repeated;
        Gate 2 always runs. Called directly with none, it prompts as it always has.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/modify-order
                https://www.interactivebrokers.com/campus/trading-lessons/request-modify-orders/
        Endpoint: POST /iserver/account/{accountId}/order/{orderId}
        """
        _validate_account_id(account_id)
        _validate_order_id(order_id)
        self._ensure_accounts_initialized()
        order = dict(order)  # the body shown is the body sent — see place_order
        # Gate 1 — the same rule as place_order: covered by the chain's authorization for
        # exactly this account, body and order id, or prompt. Fails closed. (2026-09-11)
        scope = _order_write_scope("modify", account_id, order, order_id=order_id)
        if authorization is None or not authorization.covers(scope):
            require_touch_id(f"modify IBKR order {order_id}")
        else:
            log.info("Gate 1: modify covered by authorization %s", scope)
        # H1 after submission. Sited exactly where `cancel_order`'s display read is, and for
        # the same reason: SEC-02 requires a gate before any network call on a gated write,
        # so this cannot precede Gate 1 (an earlier placement of the cancel read broke that
        # invariant, was caught by tests/security/test_order_write_boundary.py, and was
        # reordered rather than exempted). The refusal therefore lands AFTER Touch ID. That
        # is acceptable and is not a defect: nothing has been written at this point.
        gap = self._refuse_child_larger_than_parent_fill(order_id, order)
        if gap:
            order["_h1_check"] = gap
        confirm_modify_dialog(order_id, order, account_id)
        # Display-only `_`-prefixed keys (the futures label, multiplier, currency,
        # `_changes`, `_current_description`) never reach IBKR — the same convention as
        # place_order, applied here since 2026-09-10.
        api_order = {k: v for k, v in order.items() if not k.startswith("_")}
        return self._post(f"/iserver/account/{account_id}/order/{order_id}", api_order, max_retries=0)

    @_audited_write("cancel_order")
    def cancel_order(
        self,
        account_id: str,
        order_id: str,
        order_details: dict[str, Any] | None = None,
        *,
        manual_indicator: bool | None = None,
    ) -> dict[str, Any]:
        """Cancel an order. Requires Touch ID (Gate 1) + tkinter confirmation dialog (Gate 2).

        `order_details` is optional display-only info (symbol/side/qty/price/TIF/etc.) shown
        in the Gate 2 dialog so the human can verify the right order before cancelling —
        mirrors modify_order()'s dialog, which already receives the full order dict. Found
        missing live 2026-07-10 — user-flagged hard requirement.

        **`manual_indicator` is the CME Rule 536-B tag on the cancel** (2.2.0, claudia_ui gap
        #7). IBKR lists `manualIndicator` as a query parameter "required when trading Futures
        and Futures Options contracts to remain in compliance with CME Group Rule 536-B", and
        adds: "Regardless of original submission, the cancellation must also include the
        manualIndicator tag". `True` — cancelled by a person through an interface — sends
        `?manualIndicator=true`; `False` — by an automated system — `?manualIndicator=false`;
        `None`, the default, sends the bare `DELETE` this method always sent. **The caller
        states it, as it does on place and modify** (`place_order`): only the caller knows the
        contract class and who made the decision, so nothing here derives it from the display
        dict or guesses it. For a FUT or FOP cancel a caller should pass it; on other classes
        leave it out — the tag is rejected on an equity *place*, and an equity cancel carrying
        it has not been probed.

        What was measured, and what was not:

        - A bare cancel is **accepted**: seventeen futures orders (ES on CME, CL on NYMEX),
          2026-07-28 to 2026-09-24, each read back `Cancelled`, none rejected — counted from
          claudia_ui's decision log. Acceptance is not compliance — that is why the parameter
          exists.
        - A cancel carrying `?manualIndicator=true` is **accepted**: 2026-10-01, a resting ES
          limit order, through both gates. The gateway's own request log recorded the
          `DELETE` with the query string and `200`; the order read back `Cancelled`. The body
          is the bare cancel's own — `{"msg": "Request was submitted", "order_id": …,
          "conid": -1, "account": null}` — so **the response cannot tell a caller whether the
          tag was sent**; the log line this method writes can.
        - `extOperator` is **not sent**, on cancel as on place and modify: IBKR documents it
          beside `manualIndicator` and rejects it on a place as field 8089 (`place_order`).
          On a cancel it has not been probed.
        - What IBKR does with the tag after accepting it is not observable from here.

        Args:
            account_id: The account holding the order.
            order_id: IBKR's order id.
            order_details: Display-only detail for Gate 2; fetched after Gate 1 when omitted.
            manual_indicator: Keyword-only. The Rule 536-B tag, or None to send none.

        Raises:
            OrderValidationError: `manual_indicator` is neither a bool nor None — refused
                before any gate, since the string "false" is truthy and a compliance tag is
                never coerced.
            HumanAuthError: A gate declined or timed out. Nothing was sent.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/cancel-order.md
                (read 2026-10-01, byte-identical to the 2026-09-08 capture)
                https://www.interactivebrokers.com/campus/trading-lessons/request-modify-orders/
        Endpoint: DELETE /iserver/account/{accountId}/order/{orderId}[?manualIndicator=true|false]
        """
        _validate_account_id(account_id)
        _validate_order_id(order_id)
        # A compliance tag is stated, never coerced: the string "false" is truthy. Refused
        # here, before the gates, so nothing is asked of the human for a request that will
        # not be sent.
        if manual_indicator is not None and not isinstance(manual_indicator, bool):
            raise OrderValidationError(
                f"manual_indicator must be True, False or None, not {manual_indicator!r} — "
                "it is sent to IBKR as the CME Rule 536-B tag and is never guessed from another value"
            )
        self._ensure_accounts_initialized()
        require_touch_id(f"cancel IBKR order {order_id}")
        # Cancel is a single write with no reply chain, so no authorization value — but
        # the log must still witness the fingerprint (2026-09-11: 8 of 12 prompts logged).
        log.info("Gate 1: granted for cancel:%s", order_id)
        # A caller that supplied no detail gets it fetched, so Gate 2 cannot fall back to an
        # opaque order id. Deliberately placed AFTER Gate 1 and before Gate 2: the security
        # invariant is that NO network call precedes the gates (SEC-02,
        # tests/security/test_order_write_boundary.py), and an earlier placement broke it —
        # caught by that test, and reordered rather than exempted. Gate 1 proves the human is
        # present; Gate 2 is the dialog that needs the facts. Read-only either way.
        if order_details is None:
            order_details = self._cancel_dialog_details(order_id)
        confirm_cancel_dialog(order_id, account_id, order_details)
        path = f"/iserver/account/{account_id}/order/{order_id}"
        url = f"{self._base}{path}"
        # IBKR's own spelling (`?manualIndicator=true`), never Python's `True`. `extOperator`
        # is not sent, on cancel as on place and modify (see `place_order`).
        params = None if manual_indicator is None else {"manualIndicator": "true" if manual_indicator else "false"}
        log.info(
            "cancel:%s %s",
            order_id,
            "manualIndicator not sent" if params is None else f"manualIndicator={params['manualIndicator']}",
        )
        # Sent once, like every gated write's own request (see `_post`).
        resp = with_retry(lambda: self._session.delete(url, params=params, timeout=30), path=path, max_retries=0)
        return _decode(resp, path)

    def _refuse_child_larger_than_parent_fill(self, order_id: str, order: dict[str, Any]) -> str | None:
        """H1 on the modify path: a bracket child may never be larger than the position its
        parent actually created.

        `_bracket_tickets` refuses an oversized child at SUBMISSION. Nothing stopped a later
        modify from raising one — and IBKR permits it. Measured 2026-09-22 with the parent
        filled at 1: the released child was raised to SELL 2 and IBKR accepted it. Had it
        filled, 2 sold against 1 long is SHORT 1 — exactly the harm H1 exists to prevent,
        reached through modify instead of through placement.

        **The comparison is against `cum_fill`, not `total_size`.** Filled, not ordered: a
        child may only ever be as large as the position the parent has actually created. A
        parent working for 5 with 1 filled supports a child of 1.

        **`size` is never read.** IBKR documents it as the REMAINING unfilled quantity
        ("will reflect 0.0 if order is filled in full"), so using it here would invert the
        comparison exactly when the parent is fully filled. `_cancel_dialog_details` falls
        back `total_size or size` for a DISPLAY row, which is harmless there and would be a
        silent inversion here. Every one of these fields arrives as a STRING (measured
        2026-09-22: `total_size`, `cum_fill` and `size` are all `str`).

        **A released child's status is indistinguishable from a held one's.** Both report
        `PreSubmitted` — a stop reads that until it triggers, whether or not its parent has
        filled — so held-vs-released is decided by the PARENT's fill state and never by the
        child's status string.

        Failure is not refusal. `/iserver/account/order/status` can answer HTTP 503 (measured
        2026-09-21 after a dense run and read then as a rate limit; IBKR documents a 503 there
        as its answer for an order it holds no cached information about, so which it was is not
        established — register F36), and a read that fails must not block an urgent modify;
        the gap is named on Gate 2 instead, the same pattern `confirm_cancel_dialog` uses
        when it cannot read an order at all. A control with a SILENT skip is not a control —
        this one says so on the screen.

        This method replaces a docstring paragraph that declined to do any of it, on the
        grounds that it would cost a rate-limited read and that a control with a silent skip
        is not a control. Both objections were already answered by shipped code in this file:
        `cancel_order` pays exactly this cost between the gates, and `confirm_cancel_dialog`
        names its gap rather than skipping quietly.

        Args:
            order_id: The order being modified.
            order: The replacement body, read for its requested `quantity`.

        Returns:
            A sentence for Gate 2 when the check could not be completed, else None.

        Raises:
            OrderValidationError: The order is a bracket child and the requested quantity
                exceeds the parent's filled quantity. Nothing has been written.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/order-status.md
        """
        requested = order.get("quantity")
        if requested is None:
            return None  # not a quantity change; nothing for H1 to compare
        try:
            status = self.get_order_status(order_id)
        except Exception:
            log.warning("H1 check: could not read order %s", order_id)
            return "NOT CHECKED — this order could not be read, so it was not verified against a bracket parent"
        if not isinstance(status, Mapping) or not status:
            return "NOT CHECKED — this order could not be read, so it was not verified against a bracket parent"
        parent_id = status.get("parent_order_id")
        if not parent_id:
            return None  # not a bracket child — H1 does not apply
        try:
            parent = self.get_order_status(str(parent_id))
        except Exception:
            log.warning("H1 check: could not read parent of order %s", order_id)
            return "NOT CHECKED — this order is a bracket child, but its parent could not be read"
        if not isinstance(parent, Mapping) or not parent:
            return "NOT CHECKED — this order is a bracket child, but its parent could not be read"
        try:
            filled = float(parent.get("cum_fill") or 0)
            wanted = float(requested)
        except (TypeError, ValueError):
            return "NOT CHECKED — a quantity could not be read as a number"
        if not (math.isfinite(filled) and math.isfinite(wanted)):
            return "NOT CHECKED — a quantity was not a finite number"
        if filled <= 0:
            # The parent has filled nothing, so the child is still held and IBKR ignores a
            # quantity change on it anyway (measured 2026-09-22, both directions, stable at
            # +4/+8/+15s). Refusing here would be noise about a change that does not happen.
            return None
        if wanted > filled:
            raise OrderValidationError(
                f"A bracket child may never be larger than the position its parent created: "
                f"requested {wanted:g} against a parent filled {filled:g}. "
                f"Nothing was sent to IBKR."
            )
        return None

    def _cancel_dialog_details(self, order_id: str) -> dict[str, Any] | None:
        """Best-effort display detail for the Gate 2 cancel dialog, in IBKR body shape.

        Exists so `cancel_order`'s dialog cannot fall back to an order id and an account
        number — which is what a caller passing no `order_details` used to get, silently.
        An order id is not something a human can verify against the order they mean.

        Read-only and failure-tolerant on purpose: a cancel must not become impossible
        because a *display* read failed, and `/iserver/account/order/status` can answer HTTP
        503 (measured 2026-09-21 after a dense run of calls; whether that was pacing or IBKR's
        documented "no cached information" answer is not established — register F36).
        Returning None lets the dialog state the gap instead of pretending it does not exist.

        `_multiplier_unknown` is set for FUT/FOP/OPT because an order-status read never carries
        the contract multiplier, and price x quantity on a future or an option is not an
        estimate — it is the notional divided by the multiplier. `"FUT"` is the spelling
        measured live on this endpoint; `"OPT"` is IBKR's on the contract endpoints and is
        assumed here, no option order having been placed live through this package
        (2026-11-12).

        **`limit_price` and `stop_price` are read although IBKR documents neither.** They are
        absent from both the field list and the example response object on the order-status
        page, which for prices carries only `average_price`. They are nonetheless real —
        measured live 2026-09-04 on three resting orders — so the read stays and the fact is
        written down rather than left for a contributor to "correct" against the docs. A stop
        reports `limit_price` as the empty string, which is why `or` is the right operator
        here and a `None` check would not be. Full evidence:
        `docs/ibkr-api-behaviors-reference.md` § Order status carries prices IBKR does not
        document.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/order-status.md
        """
        try:
            status = self.get_order_status(order_id)
        except Exception:  # display only: never block a cancel because a READ failed
            log.warning("cancel dialog: could not read order %s for display detail", order_id)
            return None
        # `Mapping`, not `dict`: `get_order_status` returns a raw dict today, and the day it
        # is typed like the 29 already are, a `dict` check would make this return None and
        # every cancel dialog would degrade to "Order detail: NOT AVAILABLE" — silently, with
        # the unit suite green, because its mocks are dicts. CLAUDE.md's rule, applied before
        # the typing rather than after it.
        if not isinstance(status, Mapping) or not status:
            return None
        details: dict[str, Any] = {
            "ticker": status.get("symbol") or status.get("contract_description_1"),
            "side": {"S": "SELL", "B": "BUY"}.get(str(status.get("side") or "").upper()),
            "quantity": status.get("total_size") or status.get("size"),
            "orderType": status.get("order_type"),
            "tif": status.get("tif"),
            "_companyName": status.get("company_name"),
            "_currency": status.get("currency"),
            # IBKR's own sentence, plus the state it is in. Measured 2026-09-21: an
            # `Inactive` order shows in the live book, presents as cancellable through both
            # gates, and then answers `HTTP 400 {"error":"OrderID ... doesn't exist"}` — so the
            # human authorised something that was never possible. Showing the status does not
            # prevent that, but it stops it being a surprise.
            "_current_description": _described_with_status(status),
        }
        price = status.get("limit_price") or status.get("stop_price")
        if price not in (None, ""):
            details["price"] = price
        if str(status.get("sec_type") or "").strip().upper() in MULTIPLIER_ASSET_CLASSES:
            details["_multiplier_unknown"] = True
        # A6 — cancelling one leg of an OCA group cancels the whole group. The endpoint
        # returns the membership and this method dropped it, which is the same shape as the
        # `all_or_none` case below: core knew and did not say. Measured 2026-09-22 on two
        # resting brackets: a CHILD reports `oca_group_id` equal to its `parent_order_id`
        # and to the parent's own `order_id`, with `oca_group_type` "ReduceOnFillNonBlock".
        #
        # Only a child carries it. A PARENT reports no `oca_group_id` at all, so no
        # parent-side warning is synthesised from an absent field — but the same read shows
        # a parent DOES carry `children_order_ids`, which says the same thing from the other
        # end and is surfaced on its own row rather than inferred.
        #
        # `oca_group_id`, `oca_group_type` and `children_order_ids` are documented on ZERO
        # IBKR pages — the same real-but-undocumented class as `limit_price`/`stop_price`
        # above. Written down so a contributor does not "correct" it against the docs.
        if status.get("oca_group_id"):
            details["_oca_group_type"] = status.get("oca_group_type") or "unknown"
        if status.get("children_order_ids"):
            details["_has_attached_children"] = True
        # A1 site (b) — execution attributes IBKR sends BACK, which this method read past.
        # The stronger form of the same defect as the placement dialog's: not "the caller did
        # not tell us" but "we knew and did not say".
        #
        # Measured live 2026-09-22 on a resting AAPL order: the status carries `all_or_none`
        # and `outside_rth` as real booleans (both `False` on an order placed without them).
        # A FUTURE carries neither — IBKR refuses All-or-None on futures outright (`HTTP 500
        # {"error":"invalid order attribute : All or None"}`, with the paired control
        # `allOrNone: false` accepted) — so a futures-only sample says nothing here, and an
        # earlier pass that looked only at futures wrongly concluded the field did not exist.
        #
        # Shown only when TRUE, and that is the whole design. The fields are effectively
        # ALWAYS present on a stock, so copying them unconditionally would stamp
        # "All-or-None: No" and "Outside RTH: No" on every cancel dialog — precisely the
        # noise claudia_ui gap #40 cleaned off this screen. An attribute that is set changes
        # what cancelling means; one that is not set is the default and says nothing.
        if status.get("all_or_none"):
            details["allOrNone"] = True
        if status.get("outside_rth"):
            details["outsideRTH"] = True
        return {k: v for k, v in details.items() if v not in (None, "")}

    @_audited_write("reply_order")
    def reply_order(self, reply_id: str, ibkr_confirmed: bool = True) -> list[dict[str, Any]]:
        """Confirm an order requiring an explicit IBKR reply (e.g. after a warning).

        Requires Touch ID (Gate 1) + tkinter dialog (Gate 2).

        ## May need to be called in a loop (verified live 2026-07-06)
        This reply's own response can contain ANOTHER {"id", "message", ...} entry
        requiring a further reply_order() call — confirmed live, a single order
        needed 3 sequential replies before a terminal response. Callers must loop
        until the response has no "id"/"message" pair. Official docs: "Orders must
        be replied to immediately after receiving the reply message. Submitting
        other orders or other requests will cancel the order and attempts to
        acknowledge the reply will result in a 503 error" — so this loop must run
        back-to-back with no unrelated requests interleaved. `message` is the exact
        text IBKR wants the human to read before confirming; the caller (Gate 2
        dialog) must display it, not just the reply_id.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order-reply-confirmation
                https://www.interactivebrokers.com/campus/trading-lessons/request-modify-orders/
        Endpoint: POST /iserver/reply/{replyId}
        """
        _validate_reply_id(reply_id)
        self._ensure_accounts_initialized()
        require_touch_id(f"confirm an IBKR order reply {reply_id}")
        confirm_reply_dialog(reply_id)
        data = self._post(f"/iserver/reply/{reply_id}", {"confirmed": ibkr_confirmed}, max_retries=0)
        # `_as_reply_list`, like the other two callers of this endpoint. This read
        # `data if isinstance(data, list) else []` until 2026-09-21, which threw away
        # whatever IBKR said in any non-list body — the same discard `place_order` was
        # fixed for, where a documented `{"error": ...}` rejection reached the caller as
        # `[]`. IBKR publishes only the array shape here, so this may never fire; the
        # point is that one endpoint is not read three ways.
        return _as_reply_list(data)

    @_audited_write("_resolve_one_reply")
    def _resolve_one_reply(
        self,
        entry: dict[str, Any],
        reply_log: list[dict[str, Any]] | None = None,
        *,
        authorization: OrderWriteAuthorization | None = None,
        scope: str | None = None,
    ) -> Any:
        """Run Gate 2 — and Gate 1 unless the chain's authorization covers it — for one
        reply-chain entry, then tell IBKR the outcome.

        `entry` is a single {"id", "message", "messageOptions"?, ...} dict — the first
        (and only) element of a /iserver/reply/{replyId}-shaped response, or the bare
        dict modify_order() returns. Extracts reply_id/message/options itself so
        place_order_and_confirm() and modify_order_and_confirm() don't duplicate that
        extraction — the two gates and the confirm/decline POST are identical
        regardless of which endpoint started the chain. Returns the raw parsed JSON
        from the confirmation POST (caller normalizes list vs. dict per its own
        return-type contract via _as_reply_list()/_as_reply_dict()).

        When the reply is not confirmed (any HumanAuthError from confirm_reply_dialog: declined,
        not answered in time, or the dialog failed; or, since feedback A3 of 2026-12-07, from the
        reply's own Touch ID, asked when the chain's authorization does not cover it), POSTs
        {"confirmed": False} to IBKR *before* raising `ReplyNotConfirmedError`, whose message
        says which and quotes IBKR's question (register F34; it was "User declined IBKR order
        reply" for the first three; Touch ID's own bare error for the fourth) — unlike the standalone
        reply_order(), which raises without ever contacting IBKR and leaves the
        order ambiguous on IBKR's side. This is a deliberate behavior change, not
        a bug: see docs/plans/archive/security-orders/2026-07-06-order-reply-confirmation-design.md.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order-reply-confirmation
        Endpoint: POST /iserver/reply/{replyId}

        `authorization` / `scope` (2026-09-11): the chain's authorization and the scope it was
        granted for. A reply covered by them validates through its dialog alone — the user's
        rule, matching IBKR Mobile and TWS; the dialog's title then names the order. Without
        them the reply prompts, exactly as `reply_order()` always has.

        `reply_log`, when given, receives one record per reply: `reply_id`, the raw
        `message`, `message_text` (tags stripped, entities unescaped), `message_options`,
        `confirmed` and a UTC `at` stamp. The record is appended BEFORE the gates with
        `confirmed: False` and flipped to True only once the human has confirmed, so a
        Touch ID failure or a decline leaves an honest record. claudia_ui gap #38
        (2026-09-10): two human-confirmed IBKR precautions had left no trace anywhere.
        """
        reply_id = entry["id"]
        # Invariant 9: this URL is built here as well as in `reply_order`, and only that
        # one validated (audit finding SEC-03). The same strict regex is used in both, now
        # that it rests on measurement rather than on IBKR's example — see `_REPLY_ID_RE`.
        _validate_reply_id(reply_id)
        message = " ".join(entry.get("message", []))
        options = entry.get("messageOptions")
        record: dict[str, Any] = {
            "reply_id": reply_id,
            "message": message,
            "message_text": reply_message_text(message),
            "message_options": options,
            "confirmed": False,
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        if reply_log is not None:
            reply_log.append(record)
        at_touch_id = False
        try:
            # Gate 1 for a reply: the same check the write ran, with the scope the chain
            # computed from the body it sent. No authorization, no scope, expired, or for
            # another write — prompt. Never a silent pass on presence alone. (2026-09-11)
            # Inside the `try` since feedback A3 (2026-12-07): the write was posted when IBKR
            # asked, so a Touch ID not passed here answers IBKR no, as a declined dialog does;
            # `at_touch_id` tells the sentence which gate it was.
            if authorization is None or scope is None or not authorization.covers(scope):
                at_touch_id = True
                require_touch_id(f"confirm an IBKR order reply {reply_id}")
                at_touch_id = False
            else:
                log.info("Gate 1: reply %s covered by authorization %s", reply_id, scope)
            if authorization is None:
                # The unauthorised path keeps its call exactly as before — no label to show,
                # and no write to name.
                confirm_reply_dialog(reply_id, message, options)
            else:
                confirm_reply_dialog(
                    reply_id,
                    message,
                    options,
                    order_label=authorization.label,
                    modifies=authorization.kind == "modify",
                )
        except HumanAuthError as refusal:
            # The one order-write request that keeps its retries: a "no" can place, change or
            # cancel nothing, and sent once, a declined question that meets an empty 503 would
            # stay unanswered at IBKR, with nobody left to answer it (see `_post`).
            self._post(f"/iserver/reply/{reply_id}", {"confirmed": False})
            raise ReplyNotConfirmedError(
                _reply_not_confirmed_message(message, refusal, at_touch_id=at_touch_id)
            ) from refusal
        record["confirmed"] = True
        return self._post(f"/iserver/reply/{reply_id}", {"confirmed": True}, max_retries=0)

    def _resolve_reply_chain(
        self,
        response: list[dict[str, Any]],
        reply_log: list[dict[str, Any]] | None,
        authorization: OrderWriteAuthorization,
        scope: str,
    ) -> list[dict[str, Any]]:
        """Walk every index of a multi-ticket reply chain until no entry carries an `id`.

        Extracted from `place_bracket_and_confirm` on 2026-10-17 so the attach write shares
        it; the bracket tests pin its behaviour — a reply on the SECOND ticket, a terminal
        leg kept while another still replies, a re-sent reply id refused, replies answered
        in index order back-to-back. The rationale is that method's docstring: IBKR's reply
        array is index-aligned with the submitted tickets, so every entry carrying an `id` is
        resolved, and the terminal entries are accumulated rather than replaced because the
        composition of a reply's response is not yet measured (M6).

        Returns the terminal entries — everything IBKR said that was not a question — in
        the order first seen, de-duplicated on exact equality (and only that; see
        `place_bracket_and_confirm`).

        Raises:
            IBKRAPIError: IBKR re-sent a reply id that was already answered — a loop, not a
                chain, and every round of it would prompt a human again.
        """
        terminal: list[dict[str, Any]] = []
        answered: set[str] = set()
        while True:
            # `dict` and not `Mapping` here, deliberately: `response` is `_as_reply_list` over
            # a `_post` body, so these rows are JSON the caller decoded a moment ago and can
            # never be a typed model. The two checks that read data a CALLER may supply —
            # `pair_bracket_response` and `_cancel_dialog_details` — take `Mapping`.
            pending = [entry for entry in response if isinstance(entry, dict) and "id" in entry]
            for entry in response:
                if isinstance(entry, dict) and "id" not in entry and entry not in terminal:
                    terminal.append(entry)
            if not pending:
                return terminal
            latest: list[dict[str, Any]] = []
            for entry in pending:
                reply_id = str(entry["id"])
                if reply_id in answered:
                    # Answering the same precaution twice is not a chain. Each round costs a
                    # human dialog, so an unguarded loop would prompt forever.
                    raise IBKRAPIError(f"IBKR re-sent reply {reply_id}, which was already answered")
                answered.add(reply_id)
                latest.extend(
                    _as_reply_list(self._resolve_one_reply(entry, reply_log, authorization=authorization, scope=scope))
                )
            response = latest

    def place_order_and_confirm(
        self,
        account_id: str,
        order: dict[str, Any],
        *,
        reply_log: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Place an order and resolve its full reply chain, looping until a terminal response.

        One Touch ID for the whole chain (2026-09-11): Gate 1 runs here, once, bound to this
        body and to 300 s; the write and every precaution reply verify that same
        authorization and keep their dialogs. IBKR Mobile and TWS ask once per placement;
        so does this.

        Calls the existing place_order() for the initial submission — Gate 1 + Gate 2
        already run correctly there and are unchanged. If IBKR's response requires a
        reply (an {"id", "message", ...} entry — verified live 2026-07-06, a single
        AAPL limit order needed THREE sequential replies: price-band %, no-market-data,
        mandatory-cap-price, before a terminal {"order_status": "Submitted", ...}), this
        method automatically loops Gate 1 + Gate 2 + the confirm POST for each reply in
        the chain, showing the human the *actual* IBKR warning text at every step
        (see confirm_reply_dialog()'s `message` parameter) rather than just a reply_id.

        Runs the loop body back-to-back with no unrelated requests interleaved — IBKR's
        docs warn that a reply left pending while other requests are made will 503 on
        the next reply attempt. If any reply in the chain is not confirmed — declined, not
        answered, or (since 2026-12-07) its own Touch ID not passed once the authorization's
        300 s have run out — IBKR is answered no and ReplyNotConfirmedError (a HumanAuthError) is
        raised, saying which (see _resolve_one_reply() for the decline-then-POST semantics,
        a deliberate change from reply_order()'s behavior).

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order
                https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order-reply-confirmation
        Endpoint: POST /iserver/account/{accountId}/orders, then POST /iserver/reply/{replyId}*

        `reply_log` collects one record per resolved reply (see _resolve_one_reply); the
        return value stays the terminal response.
        """
        with _audited_before_the_gated_write("place_order", account_id, order):
            scope = _order_write_scope("place", account_id, order)
            label = _order_label(order)
            authorization = _authorize_order_write(f"place an IBKR order — {label}", scope, label)
        log.info("Gate 1: granted for %s (%s)", scope, label)
        response = _as_reply_list(self.place_order(account_id, order, authorization=authorization))
        while response and "id" in response[0]:
            response = _as_reply_list(
                self._resolve_one_reply(response[0], reply_log, authorization=authorization, scope=scope)
            )
        return response

    @_audited_write("place_bracket_and_confirm")
    def place_bracket_and_confirm(
        self,
        account_id: str,
        parent: dict[str, Any],
        children: list[dict[str, Any]],
        *,
        reply_log: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Place a bracket — a parent plus its held children — in ONE request, behind one
        Gate 1 and one Gate 2, then resolve **every** ticket's reply chain.

        `place_order` / `place_order_and_confirm` are deliberately NOT reused and NOT
        modified. They are the live-proven single-order path; a bracket is a different
        transaction shape (an array, an index-aligned reply chain, a child that is held
        rather than working), and the way to keep a proven path proven is to not branch it.

        **One request.** The pair is atomic at IBKR: there is no window in which the child is
        live alone. Two independent orders are never a substitute — a standalone opposite-side
        limit is live immediately and can OPEN the wrong position rather than close one.

        **One Gate 1, bound to the whole array.** The scope hashes the full ticket list, not
        the parent, so a child altered between Touch ID and the POST is outside the
        authorization and prompts again — the defect audit finding SEC-07 closed for the
        account id, pointed at the child.

        **One Gate 2**, showing every leg (`confirm_bracket_dialog`). Two dialogs would let the
        parent be sent with the child declined, which is the one state a bracket exists to
        prevent.

        **Every ticket's reply is answered, not just the first.** IBKR's reply array is
        index-aligned with the submitted ticket array, so the single-order idiom
        ``while response and "id" in response[0]`` inspects the parent only: a precaution
        raised against the CHILD would never be shown, never answered, and that leg silently
        dropped — leaving a resting position with no exit. Every entry carrying an ``id`` is
        resolved, in index order, back-to-back with no unrelated request interleaved (IBKR
        503s a reply left pending while other requests are made).

        **What it returns, and why that shape.** The terminal entries — everything IBKR said
        that was not a question — in the order first seen, de-duplicated. The composition of a
        *reply's* response for a bracket is M6 and is **not yet measured**: Phase 0 could not
        settle it, because the whatif previews only the first ticket and discards the rest
        (measured live 2026-09-20). Both plausible shapes are handled without loss — a reply
        response that repeats the whole array does not duplicate a leg, and one that covers
        only its own ticket does not drop the other's terminal entry, which the read-back needs
        the order id from.

        The de-duplication is on **exact equality**, deliberately and narrowly: a leg IBKR
        restates with *different* content — say `PreSubmitted` and then `Submitted` for one
        order id — is kept as a second entry rather than collapsed, because choosing which of
        two statements from IBKR to discard is not a choice this layer can make correctly
        while M6 is unmeasured. The caller reads each leg back from IBKR anyway. Do not
        "improve" this into keying on `order_id` without that measurement.

        Accumulating rather than replacing is what makes the method
        shape-independent; do not "simplify" it back to replacing the response until a live
        send has settled M6.

        Args:
            account_id: The account the bracket is sent to.
            parent: The parent ticket, carrying `cOID`, plus display-only `_` keys.
            children: One or more child tickets, each `parentId` == the parent's `cOID`.
            reply_log: When given, receives one record per resolved reply (see
                `_resolve_one_reply`); the bracket needs it doubly, its chain being per ticket.

        Returns:
            The terminal entries IBKR returned, de-duplicated, in the order first seen.

        Raises:
            ValueError: The pair is not a linked bracket (from `_bracket_tickets`) — raised
                before any gate, since there is nothing legitimate to authorise.
            HumanAuthError: Touch ID failed, or the human declined the dialog or any reply.
            IBKRAPIError: IBKR re-sent a reply id that was already answered — a loop, not a
                chain, and every round of it would prompt a human again.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/bracket-orders-oca-groups
                https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order-reply-confirmation
        Endpoint: POST /iserver/account/{accountId}/orders, then POST /iserver/reply/{replyId}*
        """
        _validate_account_id(account_id)
        self._ensure_accounts_initialized()
        # Private copies: a caller mutating its dicts between the dialog and the POST changes
        # nothing here, as `place_order` has done since audit 2026-09-13 B9.
        parent = dict(parent)
        children = [dict(kid) for kid in children]
        # Validates the cOID↔parentId link and strips display-only keys. Before any gate: an
        # unlinked pair is not a bracket, so there is nothing legitimate to authorise.
        tickets = self._bracket_tickets(parent, children)
        # Gate 1, once, over the WHOLE array — see the docstring.
        scope = _order_write_scope("place_bracket", account_id, {"orders": tickets})
        label = _order_label(parent)
        authorization = _authorize_order_write(
            f"place an IBKR bracket — {label} + {len(children)} attached", scope, label
        )
        log.info("Gate 1: granted for %s (%s)", scope, label)
        # Gate 2, once, both legs.
        confirm_bracket_dialog(parent, children, account_id)
        response = _as_reply_list(
            self._post(f"/iserver/account/{account_id}/orders", {"orders": tickets}, max_retries=0)
        )
        terminal = self._resolve_reply_chain(response, reply_log, authorization, scope)
        # Verify before returning, so a caller that never calls pair_bracket_response still
        # leaves a record. NOT raised: the orders are already placed by now, and swallowing
        # IBKR's response to throw would destroy the only account of what happened. The
        # caller decides what to tell a human; this decides that nobody can fail to be told.
        pairing = pair_bracket_response(tickets, terminal)
        for problem in pairing.problems:
            log.error("Bracket response did not pair cleanly: %s", problem)
        return terminal

    @_audited_write("attach_order_and_confirm")
    def attach_order_and_confirm(
        self,
        account_id: str,
        parent_order_id: str,
        child: dict[str, Any],
        *,
        reply_log: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Attach ONE child to an order already working at IBKR — IBKR's sequential bracket form.

        In IBKR's model an attached order is a bracket child whose parent already exists, and
        this is exactly that: the parent is read from IBKR (`get_order_status`) and refused
        unless working; the child is completed from that record (`_complete_child`: the
        parent's contract and size, the opposite side, the parent's TIF unless the child
        states one); the bracket rules run unchanged (`_bracket_tickets`: link, opposite side,
        same contract, child ≤ parent, child TIF ≤ the parent's); one Touch ID with scope kind `attach`, bound to the
        ticket AND the parent's id; the bracket dialog with the parent's "At IBKR" row; the
        parent read a second time; one ticket posted, carrying `parentId` = IBKR's own order id.

        **The parent is read again after the dialog, and the child is sent only if that read
        gives the parent the dialog showed** (review of 2026-12-17, segment S1, finding 4; the
        operator's decision of 2026-12-18). Touch ID and the dialog can take about two minutes
        between them. Until this read existed, a parent cancelled, filled in full or cut from 5
        to 1 in that time still had its child sent, after a dialog that had said "Submitted".
        The second read goes through `_parent_from_status` as the first did, and the two results
        must be equal (`_parent_changes`): the contract, side, size and time in force the child
        is derived from, and everything else the dialog's Parent section states, among them the
        type, the prices, the state and the count of attached children. A parent no longer
        working, a parent that differs in any of them, or a read that gives no order record
        (IBKR refuses it, nothing answers, or the answer is not one) raises
        `OrderValidationError`, whose message names what changed and ends "The attached order
        was not sent." A move between two working states (`PreSubmitted` to `Submitted`) is
        refused too: the dialog stated the state (kept by the operator, 2026-12-18).

        Three limits, stated and not closed:

        - Between the second read and the request there is still a moment, as short as the code
          can make it (a bodyless 503 or a 429 on that read is retried like any read, which can
          add seconds). What IBKR does with a child whose parent ended in it is IBKR's answer.
        - A fill of part of the parent between the two reads is not a difference: neither read
          looks at the filled quantity, and a parent partly filled at the first read is taken.
        - The check is made once. After the request is sent IBKR may still ask its questions,
          and IBKR's page says an order is submitted only once they are answered; the parent is
          not read again while they are, nor later. IBKR warns that other requests made while a
          reply is pending can cancel the order, and whether a status read counts is not
          measured. A parent that changes once its child is placed is the trader's to manage
          (the operator, 2026-12-18).

        On a FUTURES parent the dialog also names the contract (2026-12-06, claudia_ui's
        feedback A2): a `Currently at IBKR` row with IBKR's own sentence for the order, which
        carries the month; and, when the child states `_multiplier` and names no other
        contract, the parent's size and notional with it, as the child's size has it. Both are
        display rows (`_parent_from_status`).

        **One child per write.** IBKR documents the sequential form one order at a time, and
        one Touch ID covers one write (the standing rule, 2026-09-11): two children on a
        working order are two calls. No cap on how many children a parent may carry — IBKR
        decides, and the dialog shows what the parent already has.

        `place_order_and_confirm` is not reused and not modified (D5): the ticket goes
        through the same array endpoint the bracket write uses, as a one-element array, and
        its reply chain through the same walker.

        Returns IBKR's terminal entries. The one post-send check is `attached_entry`: a
        response that does not report the link — no entry whose `parent_order_id` is the
        parent — is logged at ERROR and returned intact, never treated as success and never
        raised over, because the order is placed by then. The caller words it
        (claudia_ui gap #36, design 2026-10-17 § 1).

        Args:
            account_id: The account the parent works in and the child is sent to.
            parent_order_id: IBKR's order id of the working parent.
            child: The child ticket as the caller wants it — order type, prices, a TIF if
                not the parent's, `outsideRTH` if stated, display-only `_` keys (on a futures
                parent its `_multiplier`, a number, is shown for the parent too). Its conid,
                side and quantity are derived from the parent and never taken from here.
            reply_log: When given, receives one record per resolved reply.

        Raises:
            ValueError: The parent is not working, cannot yield a child (no side, size or
                conid in IBKR's record), or the pair fails a bracket rule — all before any gate.
            HumanAuthError: Touch ID failed, or the human declined the dialog or any reply.
            OrderValidationError: After both gates, the parent read again is not working, no
                longer reads as the dialog showed, or could not be read (that read's own
                error, an `IBKRCoreError` or a `requests` one, kept as `__cause__`). Nothing
                was sent. It is a `ValueError` too, so one `except ValueError` covers the
                refusals on both sides of the gates. So after both gates an
                `IBKRRateLimitError` or a `requests` error out of this method is the write's
                own request or a reply's; before them it can be the first read's.
            IBKRAPIError: IBKR re-sent a reply id that was already answered.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/bracket-orders-oca-groups
                https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/order-status
                https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order-reply-confirmation
        Endpoint: GET /iserver/account/order/status/{orderId}, then the same GET again after
                  the gates, then POST /iserver/account/{accountId}/orders, then
                  POST /iserver/reply/{replyId}*
        """
        _validate_account_id(account_id)
        _validate_order_id(parent_order_id)
        self._ensure_accounts_initialized()
        # A2: the ticket sent is the parent's contract, so a multiplier the caller states for a
        # child that names no other contract is shown for the parent too, instead of "unknown"
        # beside the child's own "×5".
        status = self.get_order_status(parent_order_id)
        parent = _parent_from_status(parent_order_id, status, multiplier=_stated_multiplier(child, status.get("conid")))
        kid = _complete_child(parent, child)
        # The bracket rules, unchanged, before any gate; [0] is the parent, never sent.
        ticket = self._bracket_tickets(parent, [kid])[1]
        ticket["acctId"] = account_id
        # Gate 1, bound to this ticket AND this parent: an authorization earned for one
        # parent never covers a child of another.
        scope = _order_write_scope("attach", account_id, ticket, order_id=parent_order_id)
        # Named by the CHILD being sent, never by the parent: the Touch ID prompt and every reply
        # dialog of this write say "SELL 1 F (attached to order …)". Live 2026-10-18 the reply
        # dialog for a SELL stop was titled with the parent's "BUY 1 F" — the last screen before
        # a send must name the order it sends. The child carries no ticker on the wire (the
        # contract is the conid), so the parent's is lent to the label only.
        child_label = _order_label({**kid, "ticker": parent["ticker"]})
        label = f"{child_label} (attached to order {parent_order_id})"
        authorization = _authorize_order_write(
            f"attach {child_label} to IBKR order {parent_order_id} ({_order_label(parent)})", scope, label
        )
        log.info("Gate 1: granted for %s (%s)", scope, label)
        # Gate 2: the bracket dialog, the parent shown as IBKR's.
        confirm_bracket_dialog(parent, [kid], account_id)
        # The parent AGAIN, after both gates (review of 2026-12-17, S1, finding 4). Touch ID and
        # the dialog can take about two minutes between them, and until this read the parent
        # was the one of the first read: an order cancelled, filled in full or cut meanwhile
        # still had its child sent. The child goes out only when IBKR reports the parent the
        # dialog showed; any other answer, or none, sends nothing.
        try:
            again = self.get_order_status(parent_order_id)
            now = _parent_from_status(parent_order_id, again, multiplier=_stated_multiplier(child, again.get("conid")))
        except (IBKRCoreError, requests.RequestException, TypeError, AttributeError) as exc:
            # IBKR's refusal of the read, no answer at all (a `requests` error: left as itself
            # it reads to a host as a write that may have reached IBKR), or an answer that is
            # not an order record.
            raise OrderValidationError(
                f"Order {parent_order_id} could not be read again after the confirmation "
                f"({type(exc).__name__}: {exc}). {_ATTACH_NOT_SENT}"
            ) from exc
        except ValueError as exc:
            raise OrderValidationError(
                f"Order {parent_order_id} was read again after the confirmation: {exc}. {_ATTACH_NOT_SENT}"
            ) from exc
        changes = _parent_changes(parent, now)
        if changes:
            raise OrderValidationError(
                f"Order {parent_order_id} was read again after the confirmation and no longer reads as "
                f"the dialog showed ({'; '.join(changes)}). {_ATTACH_NOT_SENT}"
            )
        response = _as_reply_list(
            self._post(f"/iserver/account/{account_id}/orders", {"orders": [ticket]}, max_retries=0)
        )
        terminal = self._resolve_reply_chain(response, reply_log, authorization, scope)
        if attached_entry(parent_order_id, terminal) is None:
            log.error("IBKR's response does not report the order attached to %s: %s", parent_order_id, terminal)
        return terminal

    def modify_order_and_confirm(
        self,
        account_id: str,
        order_id: str,
        order: dict[str, Any],
        *,
        reply_log: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Modify an order and resolve its full reply chain, looping until a terminal response.

        One Touch ID for the whole chain (2026-09-11): modify is its own transaction and
        keeps its own Gate 1 — run here, once, bound to this account, replacement body and order id
        and to 300 s — and its precaution replies verify that same authorization behind
        their dialogs. IBKR Mobile and TWS ask once per modification; so does this.

        Same loop/display/decline semantics as place_order_and_confirm() — see that
        method's docstring — applied to modify_order() instead of place_order(). IBKR's
        reply-chain shape for modify is documented as the same {"id", "message", ...}
        pattern as place_order's chain (per the CP API reply docs cited on
        reply_order()).

        **The first response is normalised, and that is the whole point (fixed 2026-09-21).**
        This read `response = self.modify_order(...)` and then `while "id" in response`. On a
        dict that is a key test; on a **list it is a membership test**, and IBKR documents this
        endpoint as returning an array — both for the terminal response
        (`[{"order_id": ..., "order_status": "Submitted", "encrypt_message": "1"}]`, measured
        live 2026-09-21 to the field) and for a precaution
        (`[{"id": ..., "message": [...], "messageOptions": [...]}]`). So a modify that raised a
        precaution returned that precaution **as though it were the result**: the human was
        never shown it, never answered it, and the modification was never applied. Reproduced
        offline against IBKR's own documented reply array before the fix. `modify_order`'s
        annotation said `dict[str, Any]` while `_post` returns `Any`, so mypy could not see the
        narrowing was false — the annotation is now the union IBKR actually sends.

        `_as_reply_dict` already existed for exactly this ("modify_order's shape") and was
        applied to every response in the loop **except the first one**. A modify is one ticket,
        so one entry; `_as_reply_dict` collapsing the array is right here for the same reason
        `_as_reply_list` is right for `place_order`'s array.

        Live 2026-09-21: a parent-price modify was accepted with **no reply chain at all** —
        the place of the same order raised the account's value-limit precaution, and the modify
        to a slightly lower price, still over that same limit, raised none.

        **Live 2026-11-12: the modify reply chain ran for the first time.** A modify of an ES
        order placed on IBKR Mobile (BUY 1 LMT 7000 → 6990, GTC) drew the account's Total Value
        Limit precaution ("value estimate of 349,500 USD exceeds the Total Value Limit of 100,000
        USD"); it was shown in its own dialog, confirmed, and the chain resolved under the one
        Touch ID with IBKR answering `PreSubmitted` — the order read back at 6990 (register F47).
        So IBKR does raise that precaution on a modify, and did not on 2026-09-21 — the first
        order had been placed through this API, its precaution answered at placement; the second
        on IBKR Mobile. That is the difference observed, not a rule established.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/modify-order

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/modify-order
                https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order-reply-confirmation
        Endpoint: POST /iserver/account/{accountId}/order/{orderId}, then POST /iserver/reply/{replyId}*

        `reply_log` collects one record per resolved reply (see _resolve_one_reply); the
        return value stays the terminal response.
        """
        with _audited_before_the_gated_write("modify_order", account_id, order_id, order):
            scope = _order_write_scope("modify", account_id, order, order_id=order_id)
            label = f"{_order_label(order)} (order {order_id})"
            authorization = _authorize_order_write(f"modify IBKR order {order_id}", scope, label)
        log.info("Gate 1: granted for %s (%s)", scope, label)
        response = _as_reply_dict(self.modify_order(account_id, order_id, order, authorization=authorization))
        while "id" in response:
            response = _as_reply_dict(
                self._resolve_one_reply(response, reply_log, authorization=authorization, scope=scope)
            )
        return response

    def _whatif(self, account_id: str, orders: list[dict[str, Any]]) -> dict[str, Any]:
        """The ONE place that builds the whatif path. Read-only, no security gates.

        Both preview entry points come through here — a single ticket and a bracket array —
        so the `/orders/whatif` literal is written once. The risk this guards is not a method
        previewing too much, it is a second method spelling the path for itself and one day
        dropping `/whatif`: that copy-paste was lint-clean and fully typed on 2026-09-13
        (docs/audits/security-architecture-audit-2026-09-13.md, B2). Pinned by
        `tests/security/test_preview_is_not_execution.py`, which asserts this is the only
        function in `client.py` building it.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/preview-order-what-if-order
        Endpoint: POST /iserver/account/{accountId}/orders/whatif
        """
        _validate_account_id(account_id)
        self._ensure_accounts_initialized()
        return self._post(f"/iserver/account/{account_id}/orders/whatif", {"orders": orders})

    def get_order_preview(self, account_id: str, order: dict[str, Any]) -> dict[str, Any]:
        """Whatif order preview — cost, commission, margin impact. Read-only, no security gates.

        One ticket. A bracket cannot come through here — it is one request carrying an array,
        so it has its own entry point (`get_bracket_preview`); both post through `_whatif`.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/preview-order-what-if-order
        Endpoint: POST /iserver/account/{accountId}/orders/whatif
        """
        # Strip display-only fields (underscore-prefixed) — same convention as place_order.
        # Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order
        api_order = {k: v for k, v in dict(order).items() if not k.startswith("_")}
        return self._whatif(account_id, [api_order])

    def _bracket_tickets(self, parent: dict[str, Any], children: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Validate the parent→child link and strip display fields.

        `cOID` on the parent, `parentId == cOID` on every child, no `cOID` on a child — IBKR's
        stated rules for a bracket ticket array. Refusing an unlinked pair is the point: two
        tickets that are not linked are two INDEPENDENT live orders, and a standalone
        opposite-side order can open the wrong position rather than close one.

        **A child is never larger than the parent** (user hard rule, 2026-09-21). A child of 2
        against a parent of 1 would, once released, close 1 and OPEN 1 the other way — the same
        harm the link rule prevents, reached through quantity instead. The child's quantity is
        *derived* from the parent's in claudia_ui, but this is public API, and a rule that holds
        only because every caller remembers is not enforced. IBKR does not document what it does
        with an oversized child, so this refuses rather than relies on the broker.

        **H1 is enforced PER CHILD, and must never become `sum(children) <= parent`.** The loop
        below compares each child with the parent and never sums them, so a parent of 1 with two
        children of 1 passes — aggregate 2 against a parent of 1. That reads like a hole and is
        not one: **do not add an aggregate check.** Two independent reasons, of different
        standing, and the difference is the point:

        - **DOCUMENTED.** IBKR's own published bracket sizes BOTH children at the full parent
          quantity — 50 / 50 / 50, with no `isSingleGroup` — because that IS the shape: a
          full-size profit taker AND a full-size stop on one position. An aggregate rule refuses
          IBKR's standard bracket. It would be a new bug wearing the clothes of a hardening.
        - **MEASURED live 2026-09-22**, read-only probe of resting orders on the operator's
          gateway, two independent brackets. IBKR auto-OCAs the children onto the parent itself:
          on a CHILD, `oca_group_id` and `parent_order_id` came back holding the SAME value, and
          that value was the parent's own `order_id`, with `oca_group_type`
          `"ReduceOnFillNonBlock"`. The PARENT carried neither field — only `children_order_ids`.
          The legs are therefore mutually exclusive at the exchange, which is WHY per child is
          the right granularity: the aggregate can never be working at once.

        The standing of that measurement, written down so a contributor does not "correct" it
        against the documentation: `oca_group_id`, `oca_group_type` and `parent_order_id` appear
        on NO IBKR page — the same real-but-undocumented class this package already records for
        `limit_price` and `stop_price`. Two things the probe did NOT establish, so neither may be
        cited as measured here: that a FULL fill cancels the sibling (the account holder reports
        it from their own trading; it was not reproduced), and what IBKR does to a sibling on a
        PARTIAL fill (untested — reading the words "ReduceOnFill" in a type name is not measuring
        the behaviour). The full record, with its sources, is
        `docs/ibkr-api-behaviors-reference.md` § A bracket's children are auto-OCA'd onto the
        parent's own order id.

        Only a STATED violation is refused, as with `conid`: a child carrying no quantity is
        normal. A quantity that cannot be compared is refused rather than assumed compliant.

        **Every child is the opposite side of the parent, and both sides are required.** A
        same-side child does not close the position — released, it doubles it, which is the
        most direct form of the harm H1 and the link rule exist to prevent. This lived only
        in `confirm_bracket_dialog` until 2026-09-21, which meant the preview priced a
        same-side pair happily and the place path took Touch ID before refusing — exactly
        what moving the contract rule and H1 here was done to stop, left behind for the
        third and fourth members of the same class.

        Requiring the side is not a departure from the "only a STATED violation" convention
        but a consequence of it: `conid` and `quantity` are legitimately DERIVED from the
        parent, so an absence is normal, whereas IBKR documents `side` as **required** with
        exactly two allowed values. A child's side is the parent's inverse — nothing derives
        it — and a parent's side is derivable from nothing. An absent side is a malformed
        ticket, not an inherited one. The comparison is case-insensitive because IBKR's own
        two pages disagree: the field table says `BUY`/`SELL`, the bracket example writes
        `"Buy"`/`"Sell"`. The caller's own casing is passed through untouched.

        **A child's TIF is equal to or shorter than the parent's** (claudia_ui gap #36, operator
        rule 2026-10-18). IBKR's TWS guide: "You must set the TIF for a child order equal to or
        shorter than that of the parent. Otherwise, the TIF of the parent order will override
        that of the child order" — so a GTC exit on a DAY parent would reach IBKR as DAY after
        the human approved GTC. `order_confirm.child_tif_defect` holds the ranking and the
        quote; only a stated pair is compared.

        Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-orders/submit-new-order
                https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/bracket-orders-oca-groups
                https://www.ibkrguides.com/traderworkstation/using-the-orders-panel.htm
        """
        ref = parent.get("cOID")
        # Blank-after-strip, not merely falsy: `cOID="   "` passed a bare truthiness test,
        # and `confirm_bracket_dialog` refuses it — so the builder accepted a pair the
        # dialog would reject, and `get_bracket_preview`, which has no dialog, priced it
        # (parity harness, 2026-09-21). IBKR matches `parentId` to this value literally;
        # whitespace is not an identifier.
        if ref is None or not str(ref).strip() or not children:
            raise ValueError("A bracket needs a parent cOID and at least one child")
        # The banner is the dialog's concern; here the parent's side is what makes the
        # opposite-side rule below evaluable at all. Without it the pair is unverifiable,
        # which is not the same as valid.
        parent_side = str(parent.get("side") or "").strip().upper()
        if not parent_side:
            raise ValueError("A bracket parent must carry a side")
        for kid in children:
            if kid.get("parentId") != ref or kid.get("cOID"):
                raise ValueError("Each bracket child must carry parentId == the parent's cOID and no cOID")
            # Opposite side, or it is not a bracket — see the docstring. `side` is a
            # required two-value enum, so "different" and "opposite" are the same test.
            # Repeated in `confirm_bracket_dialog`, which is public API callable without
            # this method; checked here so the place path refuses BEFORE Touch ID and
            # `get_bracket_preview` inherits it.
            child_side = str(kid.get("side") or "").strip().upper()
            if not child_side or child_side == parent_side:
                raise ValueError("Each bracket child must be the opposite side of the parent")
            # Same contract, or the pair is not a bracket. Nothing downstream can see this:
            # the whatif was measured on 2026-09-20 to return a byte-identical response for a
            # child on a DIFFERENT instrument, because it previews the first ticket and
            # discards the rest. Checked here, with the other structural rules, so a place is
            # refused BEFORE Touch ID rather than after it, and so a preview of a mismatched
            # pair is refused rather than quietly priced as the parent alone. Only a STATED
            # mismatch is refused: a child carrying no conid is normal, being derived from the
            # parent. `confirm_bracket_dialog` repeats the check as defence in depth — it is
            # public API and callable without this method.
            if (
                parent.get("conid") is not None
                and kid.get("conid") is not None
                and str(kid["conid"]) != str(parent["conid"])
            ):
                raise ValueError("Each bracket child must name the same contract as the parent")
            # H1 — see the docstring, which records why this is per child and never a sum.
            # A ceiling, not an equality: scaling out with a smaller child is legitimate, and an
            # EQUAL child is the normal case rather than a tolerated edge — IBKR's own published
            # bracket sizes BOTH children at the full parent quantity (50 / 50 / 50). This
            # comment credited that to a quoted IBKR definition of a profit taker, "the same
            # order quantity as the parent"; searched 2026-09-22, that sentence is on no IBKR
            # page. De-quoted in favour of the 50/50/50 example, which is citable and proves the
            # same thing.
            if kid.get("quantity") is not None:
                kid_qty = _as_bracket_quantity(kid["quantity"], "child")
                parent_qty = _as_bracket_quantity(parent.get("quantity"), "parent")
                if kid_qty > parent_qty:
                    raise ValueError(
                        f"A bracket child may never be larger than the parent: "
                        f"child {kid_qty:g} > parent {parent_qty:g}"
                    )
            # The child's TIF is equal to or shorter than the parent's — IBKR's rule, quoted on
            # `order_confirm.child_tif_defect` with its ranking. Checked here so a place is
            # refused BEFORE Touch ID and the preview inherits it; the dialog repeats it, as it
            # does the rules above. Only a stated pair is compared: a child with no TIF takes
            # the parent's downstream.
            if (tif_defect := child_tif_defect(parent, kid)) is not None:
                raise ValueError(f"A bracket child's TIF is refused: {tif_defect}")
        return [{k: v for k, v in t.items() if not k.startswith("_")} for t in (parent, *children)]

    def get_bracket_preview(
        self, account_id: str, parent: dict[str, Any], children: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Whatif for a bracket — the endpoint previews "an order ticket or bracket of orders".

        Read-only, no gates, like `get_order_preview`. Both legs are sent so the ticket ARRAY
        is validated as one unit: `_bracket_tickets` runs the same structural rules here as on
        the write path — the parent→child link, one contract, opposite sides, H1, the child's TIF
        no longer than the parent's — so a pair
        that could not be placed is not priced either.

        **They are not sent for the price.** This said "because a preview of the parent alone
        prices something the user is not about to submit" until 2026-09-22, and that rationale
        is refuted: measured live that day, a whatif of the parent ALONE returned a response
        byte-identical (sha256) to a whatif of the full bracket. Sending both legs changes the
        priced figures not at all.

        **So a clean preview is no evidence about the child.** IBKR previews the FIRST ticket
        and discards the rest — measured live 2026-09-20 with a child on a different
        instrument (byte-identical to a valid pair), and again 2026-09-22 with the child
        omitted entirely. A mismatched bracket previews clean, which is why the contract, side
        and size refusals live in `_bracket_tickets` and `confirm_bracket_dialog` and can
        never be replaced by a reading of this response.

        Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-orders/preview-margin-impact
        Endpoint: POST /iserver/account/{accountId}/orders/whatif
        """
        return self._whatif(account_id, self._bracket_tickets(parent, children))

    # ------------------------------------------------------------------
    # Alerts (write)
    # ------------------------------------------------------------------

    def get_alert(self, alert_id: str) -> dict[str, Any]:
        """Full details for a specific alert by ID. Not account-scoped in the URL
        (same pattern as get_order_status) — IBKR resolves the alert from the
        session's logged-in account.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/alerts/get-details-of-a-specific-alert
        Endpoint: GET /iserver/account/alert/{order_id}?type=Q
        """
        _validate_order_id(alert_id)
        return self._get(f"/iserver/account/alert/{alert_id}", params={"type": "Q"})

    def create_alert(self, account_id: str, alert: dict[str, Any]) -> dict[str, Any]:
        """Create a price alert. The alert dict must match the IBKR alert payload schema.

        Use ClaudeToolkit.execute("create_price_alert", ...) instead — it resolves
        conid and exchange automatically.

        `orderId` distinguishes create from modify: omitted or 0 creates, an existing alert
        id modifies that alert ("optional; used in case of modification and represent Alert
        Id"). `conditions[].operator` is an enum of `>=`, `<=`, `>`, `<`, `==` — but see
        `docs/ibkr-api-behaviors-reference.md`: a body containing `>=` or `<=` is rejected
        before it reaches IBKR with an opaque HTML `403 Access Denied`, and **none of the five can
        create an alert through the gateway**: `>=` and `<=` never arrive, while `>`, `<` and
        `==` arrive and are refused by IBKR's own engine,
        `{"error":"Condition #1:can't recognize fix [>]"}` (measured 2026-09-16).

        This said "only `>`, `<` and `==` are usable through the gateway" until 2026-09-16.
        They are not usable; they are merely *not blocked by the 403 filter*, which is a
        different claim and sends a reader down a dead end.

        The citation below is NOT the `v1/endpoints/alerts/` page the rest of this section
        uses — that page (`create-or-modify-alert.md`) returns "# Page Not Found", and no
        page under `v1/endpoints/` declares this endpoint. The real one lives under
        `api-reference/trading/trading-alerts/` and is **absent from `llms.txt`**, which is
        why the index could not find it; `firecrawl_search` did, exactly as CLAUDE.md says
        it should when the index is silent.

        Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-alerts/create-alert.md
                (verified 2026-09-16, 28,219 B, with a fabricated control URL in the same batch)
        Endpoint: POST /iserver/account/{accountId}/alert
        """
        _validate_account_id(account_id)
        return self._post(f"/iserver/account/{account_id}/alert", alert)

    def delete_alert(self, account_id: str, alert_id: str) -> dict[str, Any]:
        """Delete an alert permanently.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/alerts/delete-an-alert
        Endpoint: DELETE /iserver/account/{accountId}/alert/{alertId}
        """
        _validate_account_id(account_id)
        _validate_order_id(alert_id)
        path = f"/iserver/account/{account_id}/alert/{alert_id}"
        url = f"{self._base}{path}"
        resp = with_retry(lambda: self._session.delete(url, timeout=30), path=path)
        return _decode(resp, path)

    def activate_alert(self, account_id: str, alert_id: str, activate: bool = True) -> dict[str, Any]:
        """Toggle alert on (activate=True) or off (activate=False) without deleting it.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/alerts/activate-or-deactivate-an-alert
        Endpoint: POST /iserver/account/{accountId}/alert/activate
        """
        _validate_account_id(account_id)
        _validate_order_id(alert_id)
        return self._post(
            f"/iserver/account/{account_id}/alert/activate", {"alertId": alert_id, "alertActive": int(activate)}
        )

    # ------------------------------------------------------------------
    # Watchlists (write)
    # ------------------------------------------------------------------

    def create_watchlist(self, name: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
        """Create a new watchlist. rows is a list of {"C": conid} objects.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/watchlists/create-a-watchlist
        Endpoint: POST /iserver/watchlist
        """
        return self._post("/iserver/watchlist", {"id": name, "name": name, "rows": rows})

    def delete_watchlist(self, watchlist_id: str) -> dict[str, Any]:
        """Delete a watchlist permanently. watchlist_id is passed as query param `id`.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/watchlists/delete-a-watchlist
        Endpoint: DELETE /iserver/watchlist
        """
        url = f"{self._base}/iserver/watchlist"
        resp = with_retry(
            lambda: self._session.delete(url, params={"id": watchlist_id}, timeout=30),
            path="/iserver/watchlist",
        )
        return _decode(resp, "/iserver/watchlist")

    # ------------------------------------------------------------------
    # FYI (write)
    # ------------------------------------------------------------------

    def mark_notification_read(self, notification_id: str) -> dict[str, Any]:
        """Mark a FYI notification as read.

        **Corrected 2026-09-16 (audit finding API-20).** This sent
        `POST /fyi/notifications/{id}/read` — a verb and a path IBKR publishes nowhere.
        Both of IBKR's documentation families independently document
        `PUT /fyi/notifications/{notificationId}` with an empty JSON body, including the
        page this docstring already cited.

        The live test meant to cover it accepted a successful result, HTTP 400, HTTP 404
        **and** HTTP 423 — every outcome the call can produce — so it passed whether or not
        the endpoint existed.

        `notification_id` is numeric: the endpoint's own 400 reads "Missing, empty,
        **non-numeric**, or out-of-range parameter".

        Returns {"V": 1, "T": <ms>} — V acknowledges the edit, T is how long it took.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/fy-is-and-notifications/mark-notification-read
                https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-fy-is-and-notifications/read-fyi-notification.md
        Endpoint: PUT /fyi/notifications/{notificationId}
        """
        _validate_notification_id(notification_id)
        return self._put(f"/fyi/notifications/{notification_id}")

    def update_delivery_option(
        self,
        device_id: str | None,
        option: str,
        enabled: bool,
        device_name: str = "",
        ui_name: str = "",
    ) -> dict[str, Any]:
        """Enable or disable a notification delivery channel.

        **Corrected 2026-09-16 (audit finding API-21).** This built
        `POST /fyi/deliveryoptions/{option}` with `{"deviceId", "enabled"}` for any
        `option`. IBKR publishes two delivery endpoints, and they agree on neither the
        verb nor how parameters are passed, so one parameterised path could not serve
        both:

        | option | Method | Path | Parameters |
        |---|---|---|---|
        | `device` | POST | /fyi/deliveryoptions/device | JSON body: deviceName, deviceId, uiName, enabled |
        | `email` | PUT | /fyi/deliveryoptions/email | query: enabled=true / false |

        So the `device` call sent 2 of the 4 documented fields — the same defect shape as
        the alert-modify body — and the `email` call was wrong in both verb and parameter
        style and could not have worked. `option` is now checked against the two
        documented values rather than interpolated as given (audit finding SEC-03).

        The two documentation families disagree on whether the `device` body fields are
        required: `v1/endpoints` marks all four Required, `api-reference` marks them
        optional. All four are sent, which satisfies either reading. `device_name` and
        `ui_name` default to `device_id` when not given, matching IBKR's own example,
        where all three carry the same APN token.

        Args:
            device_id: The device's ID code. Ignored for `option="email"`.
            option: "device" or "email".
            enabled: Whether the channel should receive notifications.
            device_name: Human-readable device name; defaults to `device_id`.
            ui_name: Interface title; defaults to `device_id`.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/fy-is-and-notifications/enable-disable-device-option
                https://www.interactivebrokers.com/docs/web-api/v1/endpoints/fy-is-and-notifications/enable-disable-email-option
        Endpoint: POST /fyi/deliveryoptions/device | PUT /fyi/deliveryoptions/email
        """
        _validate_delivery_option(option)
        if option == "email":
            # The flag is a query parameter here, and lowercase text — not a JSON bool.
            return self._put("/fyi/deliveryoptions/email", {"enabled": "true" if enabled else "false"})
        if not device_id:
            raise ConfigError("update_delivery_option(option='device') requires a device_id.")
        return self._post(
            "/fyi/deliveryoptions/device",
            {
                "deviceName": device_name or device_id,
                "deviceId": device_id,
                "uiName": ui_name or device_id,
                "enabled": enabled,
            },
        )

    # ------------------------------------------------------------------
    # Account / Admin
    # ------------------------------------------------------------------

    def get_brokerage_accounts(self) -> BrokerageSession | dict[str, Any]:
        """List of accounts the user has trading access to, their aliases, the currently
        selected account, and per-account capability flags (supportsCashQty,
        supportsFractions, allowCustomerTime, etc).

        Per official docs, this endpoint must be called before modifying an order or
        querying open orders. _ensure_accounts_initialized() calls this once per
        IBKRClient instance and caches the result; every order read/write method calls
        it first, so callers never need to call this directly under normal use.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/accounts/receive-brokerage-accounts
        Endpoint: GET /iserver/accounts
        """
        return parse_one(BrokerageSession, self._get("/iserver/accounts"))

    def _ensure_accounts_initialized(self) -> None:
        """Calls get_brokerage_accounts() once per session, satisfying the documented
        prerequisite before order writes/reads. Cached on self._accounts_initialized —
        cheap to call at the top of every order-related method.
        """
        if not self._accounts_initialized:
            self.get_brokerage_accounts()
            self._accounts_initialized = True

    def switch_account(self, account_id: str) -> dict[str, Any]:
        """Switch the active account. For advisors and family accounts.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/accounts/switch-account
        Endpoint: POST /iserver/account
        """
        _validate_account_id(account_id)
        return self._post("/iserver/account", {"acctId": account_id})

    def get_pnl(self) -> dict[str, Any]:
        """Real-time partitioned P&L — daily, unrealized, realized — across all positions.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/accounts/account-profit-and-loss
        Endpoint: GET /iserver/account/pnl/partitioned
        """
        return self._get("/iserver/account/pnl/partitioned")

    def logout(self) -> dict[str, Any]:
        """End the current IBKR session.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/session/logout-of-the-current-session
        Endpoint: POST /logout

        **Deprecated (register F45, step 2; removed in 3.0).** The gateway session has one owner,
        `ibkr_core_mcp.gateway.session`: `release_session(url)` is the one logout in the package,
        reached by `python -m ibkr_core_mcp.gateway preflight --release` and never run
        automatically — its scope is undocumented and may end an IBKR Mobile session too. A
        `DeprecationWarning` is emitted; the request is still sent.
        """
        warnings.warn(
            "IBKRClient.logout() is deprecated and will be removed in 3.0: the gateway session's one owner "
            "is ibkr_core_mcp.gateway.session (release_session; `python -m ibkr_core_mcp.gateway preflight --release`).",
            DeprecationWarning,
            stacklevel=2,
        )
        return self._post("/logout")
