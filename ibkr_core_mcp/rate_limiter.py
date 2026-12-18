"""Proactive per-endpoint pacing and exponential backoff for IBKR Client Portal requests, and the
limit on tool calls.

Two halves for IBKR, and until 2026-09-16 only the second existed: `EndpointPacer` spaces
requests so a published limit is not broken, and `with_retry` survives the 429 when one is
anyway — on every request but a gated order write's own, which is sent once (`max_retries=0`).
Described as a "token bucket" in three documents for months; it is a sliding window, which
is what IBKR's limits are actually written as (N requests per fixed period).

A third piece since 2.2.0 limits the model, not IBKR: `ToolCallLimit` admits
`TOOL_CALL_LIMIT` tool calls per `TOOL_CALL_WINDOW_S` for one toolkit and refuses the rest at
once. It never waits, unlike the pacer: a wait inside a tool call holds the whole MCP server.
"""

from __future__ import annotations

import re
import threading
import time
import warnings
from collections import deque
from collections.abc import Callable

import requests

from ibkr_core_mcp.exceptions import IBKRAPIError, IBKRAuthError, IBKRRateLimitError

_DEFAULT_MAX_RETRIES = 3
_BASE_BACKOFF = 1.0  # seconds

# Requests per window, in seconds, per endpoint — IBKR's published pacing table, verbatim
# and executable. Re-read from the source page 2026-09-16 and diffed row by row against
# the copy that used to live in `with_retry`'s docstring: 25 of 26 rows agreed and
# `/iserver/marketdata/history` did not, because IBKR changed it. There is deliberately
# no second, prose copy of this table anywhere in the package — a stale duplicate is
# what API-03 was.
#
# `{placeholder}` segments are matched positionally, the way the source page writes them.
# A tuple of tuples because an endpoint may carry more than one limit at once, and
# history does: both bind.
#
# Source: https://www.interactivebrokers.com/docs/web-api/v1/pacing-limitations
_PER_SECOND = ((1, 1.0),)
_PER_FIVE_SECONDS = ((1, 5.0),)
_PER_FIFTEEN_MINUTES = ((1, 900.0),)

ENDPOINT_LIMITS: dict[tuple[str, str], tuple[tuple[int, float], ...]] = {
    ("/fyi/unreadnumber", "GET"): _PER_SECOND,
    ("/fyi/settings", "GET"): _PER_SECOND,
    ("/fyi/settings/{typecode}", "POST"): _PER_SECOND,
    ("/fyi/disclaimer/{typecode}", "GET"): _PER_SECOND,
    ("/fyi/disclaimer/{typecode}", "PUT"): _PER_SECOND,
    ("/fyi/deliveryoptions", "GET"): _PER_SECOND,
    ("/fyi/deliveryoptions/email", "PUT"): _PER_SECOND,
    ("/fyi/deliveryoptions/device", "POST"): _PER_SECOND,
    ("/fyi/deliveryoptions/{deviceId}", "DELETE"): _PER_SECOND,
    ("/fyi/notifications", "GET"): _PER_SECOND,
    ("/fyi/notifications/more", "GET"): _PER_SECOND,
    ("/fyi/notifications/{notificationId}", "PUT"): _PER_SECOND,
    ("/iserver/account/orders", "GET"): _PER_FIVE_SECONDS,
    ("/iserver/account/pnl/partitioned", "GET"): _PER_FIVE_SECONDS,
    ("/iserver/account/trades", "GET"): _PER_FIVE_SECONDS,
    ("/iserver/marketdata/history", "GET"): ((10, 1.0), (50, 60.0)),
    ("/iserver/marketdata/snapshot", "GET"): ((10, 1.0),),
    ("/iserver/scanner/params", "GET"): _PER_FIFTEEN_MINUTES,
    ("/iserver/scanner/run", "POST"): _PER_SECOND,
    ("/pa/performance", "POST"): _PER_FIFTEEN_MINUTES,
    ("/pa/summary", "POST"): _PER_FIFTEEN_MINUTES,
    ("/pa/transactions", "POST"): _PER_FIFTEEN_MINUTES,
    ("/portfolio/accounts", "GET"): _PER_FIVE_SECONDS,
    ("/portfolio/subaccounts", "GET"): _PER_FIVE_SECONDS,
    ("/sso/validate", "GET"): _PER_SECOND,
    ("/tickle", "GET"): _PER_SECOND,
}

# "Any endpoint not listed in the table below follows the global restriction of 10
# requests per second." — same page.
GLOBAL_LIMIT: tuple[tuple[int, float], ...] = ((10, 1.0),)

# Tool calls admitted per window for one toolkit: its own tools and, on MCP, the server's two
# local tools, one budget (the operator's decision of 2026-12-01, "60 per minute ... keep info
# in the security doc so it's explicit and easy to change"). This is the one place to change
# it. SECURITY.md § Rate Limiting and Retry Safety states the same figure in a sentence that
# `tests/security/test_documented_controls.py` reads: change both in one commit.
TOOL_CALL_LIMIT = 60
TOOL_CALL_WINDOW_S = 60.0

# Longest pace this will impose before giving up and letting the request through. The
# fifteen-minute endpoints are why it exists: blocking a tool call for 900 s would be a
# worse outcome than the 429 being avoided, and raising would fail a call that succeeds
# today. 65 s is chosen so history's 50-per-minute rule — the one a real workload
# actually hits — is always honoured in full.
_MAX_PACING_WAIT = 65.0


def _pattern_to_regex(pattern: str) -> re.Pattern[str]:
    """Compile a table key, whose `{placeholder}` segments match any single segment."""
    parts = [r"[^/]+" if seg.startswith("{") else re.escape(seg) for seg in pattern.split("/")]
    return re.compile("^" + "/".join(parts) + "$")


class EndpointPacer:
    """Proactively spaces requests so IBKR's published per-endpoint limits are not broken.

    `with_retry` reacts to a 429; nothing prevented one. Measured live on 2026-09-16,
    `get_market_history_paginated` issued chunks at **284 requests/minute** against a
    published ceiling of 50, and its 120-chunk runaway guard would have finished in ~25
    seconds — 2.4x the minute's allowance inside half a minute. IBKR answers that with a
    429 and a fifteen-minute penalty box on the IP, across every endpoint, against a
    reactive retry budget of seven seconds. Three documents already described this class
    as doing proactive token-bucket pacing (audit finding API-04); it did not, and now it
    does.

    The window is sliding, not fixed: a request that falls outside the window costs
    nothing, so ordinary spaced-out usage never pays for pacing at all.

    **KNOWN LIMITATION — the budget is per PROCESS, and IBKR's is per IP.** Nothing here
    is shared between interpreters, so N concurrent or rapidly-repeated processes can each
    stay inside the limit while together breaking it. This is not theoretical: on
    2026-09-16, a sequence of short-lived probe scripts against the live gateway — each
    starting with an empty budget — earned HTTP 429 and the documented fifteen-minute
    penalty box, while no single process had exceeded 50 requests in a minute.

    It matters because that is how this package is actually used: a pytest run, a script,
    and an MCP server are three processes sharing one IP. Closing it needs cross-process
    state (a lock file or a small broker), which is a larger change than the in-process
    pacer and has not been made. Until then: do not run live suites concurrently, and
    treat back-to-back script invocations as sharing one budget.

    Thread-safe. The lock is deliberately held across the sleep — two threads sharing a
    budget must queue, or the pacing is decorative.

    Args:
        clock: Monotonic time source. Injected so tests need not sleep.
        sleep: Blocking sleep. Injected for the same reason.
        max_wait: Longest pace to impose before warning and letting the request proceed.
    """

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        max_wait: float = _MAX_PACING_WAIT,
    ) -> None:
        """Build a pacer with empty history. See the class docstring for the arguments."""
        self._clock = clock
        self._sleep = sleep
        self._max_wait = max_wait
        self._lock = threading.Lock()
        self._calls: dict[tuple[str, int, float], deque[float]] = {}
        # One budget per PATH, deliberately. The table is keyed by (path, method) as IBKR's
        # is, and a path listed under two verbs pools every verb's limits into one bucket:
        # if IBKR counts the verbs separately this costs at most one needless wait, and if
        # it counts them together separate buckets would earn the fifteen-minute penalty
        # box. Until 2026-09-17 the pooling was silent and only the first verb's limits
        # survived (API-R11).
        pooled: dict[str, tuple[tuple[int, float], ...]] = {}
        for (pattern, _method), limits in ENDPOINT_LIMITS.items():
            merged = pooled.get(pattern, ())
            pooled[pattern] = merged + tuple(limit for limit in limits if limit not in merged)
        # Most specific first: a literal segment must win over a `{placeholder}` one, so
        # /fyi/notifications/more is never charged to /fyi/notifications/{notificationId}.
        self._matchers = sorted(
            ((_pattern_to_regex(pattern), pattern, limits) for pattern, limits in pooled.items()),
            key=lambda item: -sum(1 for seg in item[1].split("/") if not seg.startswith("{")),
        )

    @staticmethod
    def _endpoint(path: str) -> str:
        """Strip the query string — it is an argument, not a different endpoint.

        `get_live_orders` sends `/iserver/account/orders?force=true` and then
        `/iserver/account/orders`, IBKR's documented subscription warmup. Matching the
        raw string would put those in two different buckets and let the pair through at
        exactly the rate the 1-req/5-secs limit exists to prevent.
        """
        return path.split("?", 1)[0]

    def _match(self, path: str) -> tuple[str, tuple[tuple[int, float], ...]]:
        """The table pattern a path is charged to and the limits that apply — one scan.

        `limits_for` and a separate bucket lookup each walked the matchers on every
        request until 2026-09-17 (API-R11); every id under one pattern shares one budget.
        An unlisted path is charged to `"*"` at the global limit.
        """
        endpoint = self._endpoint(path)
        for regex, pattern, limits in self._matchers:
            if regex.match(endpoint):
                return pattern, limits
        return "*", GLOBAL_LIMIT

    def limits_for(self, path: str) -> tuple[tuple[int, float], ...]:
        """Published limits for a concrete request path, or the global 10/second default.

        Args:
            path: Request path as sent, with or without a query string, e.g.
                `/fyi/notifications/12345` or `/iserver/account/orders?force=true`.

        Returns:
            One `(requests, window_seconds)` pair per limit that applies — every verb's,
            when the table lists the path under more than one.
        """
        return self._match(path)[1]

    def acquire(self, path: str) -> float:
        """Block until this path may be requested, then record the request.

        Args:
            path: Request path as sent.

        Returns:
            Seconds actually waited — 0.0 when the request was free.

        Warns:
            UserWarning: When the required wait exceeds `max_wait`. The request is let
                through rather than blocked for a quarter of an hour, so the caller keeps
                the call and learns it is over the limit.
        """
        key, limits = self._match(path)
        with self._lock:
            now = self._clock()
            wait, blocking = self._required_wait(key, limits, now)
            if wait > 0.0 and blocking is not None:
                if wait > self._max_wait:
                    count, window = blocking
                    warnings.warn(
                        f"IBKR limits {path} to {count} request per {window:.0f} s and this "
                        f"call is {wait:.0f} s early; sending it anyway rather than blocking. "
                        "Expect HTTP 429 and a 15-minute penalty box on this IP.",
                        UserWarning,
                        stacklevel=2,
                    )
                    wait = 0.0
                else:
                    self._sleep(wait)
                    now = self._clock()
            for count, window in limits:
                self._expire(self._history(key, count, window), now, window)
                self._history(key, count, window).append(now)
            return wait

    def _history(self, key: str, count: int, window: float) -> deque[float]:
        return self._calls.setdefault((key, count, window), deque())

    @staticmethod
    def _expire(history: deque[float], now: float, window: float) -> None:
        while history and history[0] <= now - window:
            history.popleft()

    def _required_wait(
        self, key: str, limits: tuple[tuple[int, float], ...], now: float
    ) -> tuple[float, tuple[int, float] | None]:
        """Longest wait any applicable limit demands, and which limit demanded it."""
        wait = 0.0
        blocking: tuple[int, float] | None = None
        for count, window in limits:
            history = self._history(key, count, window)
            self._expire(history, now, window)
            if len(history) >= count:
                needed = history[0] + window - now
                if needed > wait:
                    wait, blocking = needed, (count, window)
        return wait, blocking


class ToolCallLimit:
    """A sliding-window count of tool calls that refuses over the limit, and never waits.

    The MCP specification (2026-07-28, Tools § Security Considerations): "Servers **MUST**: …
    Rate limit tool invocations". `ClaudeToolkit` holds one, privately, and asks it on every
    call right after the actor check; the MCP server's two local tools count through the same
    one, so a toolkit, and a server built over it, has one budget of `TOOL_CALL_LIMIT` per
    `TOOL_CALL_WINDOW_S`.

    It never sleeps, unlike `EndpointPacer`: measured on 2026-12-01, a wait inside a tool call
    holds the whole MCP server, every client's calls with it. A call over the limit is refused
    at once and the caller is told to wait. A refused call is not counted, so once the oldest
    admitted call leaves the window a call is admitted again, however many were refused.

    Thread-safe: a host such as ClaudIA runs tool calls on worker threads. Per process and per
    toolkit, like the pacer's budget: two toolkits, or two processes, have two budgets.

    Args:
        clock: Monotonic time source. Injected so tests need not wait.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        """Build a counter with no calls in its window. See the class docstring for the argument."""
        self._clock = clock
        self._lock = threading.Lock()
        self._admitted: deque[float] = deque()

    def try_acquire(self) -> bool:
        """Admit one call and count it, or refuse it without counting it. Never waits."""
        with self._lock:
            now = self._clock()
            while self._admitted and self._admitted[0] <= now - TOOL_CALL_WINDOW_S:
                self._admitted.popleft()
            if len(self._admitted) >= TOOL_CALL_LIMIT:
                return False
            self._admitted.append(now)
            return True


_pacer = EndpointPacer()


def pace(path: str) -> float:
    """Pace a request against the process-wide pacer. See `EndpointPacer.acquire`.

    Args:
        path: Request path as sent, e.g. `/iserver/marketdata/history`.

    Returns:
        Seconds waited.
    """
    return _pacer.acquire(path)


def _ibkr_error_text(resp: requests.Response) -> str:
    """IBKR's own `error` sentence from a response body, or "". Never raises.

    The gateway answers an application-level refusal with `{"error": "...", "statusCode": n}`.
    Anything else — no JSON, a list, an `error` that is not text — is no message at all, and
    none is made up from it.
    """
    try:
        body = resp.json()
    except Exception:
        return ""
    text = body.get("error") if isinstance(body, dict) else None
    return " ".join(text.split())[:300] if isinstance(text, str) else ""


def _rate_limit_message(status: int, max_retries: int, detail: str = "") -> str:
    """The text a user sees at the moment a limit bites — the one place it is certain to be read.

    A 429 is IBKR's pacing verdict, and both its consequence and its usual cause need saying:
    the IP is in the fifteen-minute penalty box for every endpoint, and `EndpointPacer`'s budget
    is per process while the limit is per IP, so another process on this machine is the first
    thing to look for. Until 2026-09-19 the message was "Rate limit exceeded after 3 retries
    (HTTP 429)" and nothing else, and the README did not mention rate limits at all.

    **A 503 says none of that, and is never called a rate limit** (register F36, 2026-10-02).
    Found live: the status read of an order IBKR listed as `Inactive` answered 503
    `{"error": "Order … is not found"}` and was reported as "Rate limit exceeded after 3
    retries (HTTP 503)". IBKR documents that answer: "If an order has been cancelled or filled
    prior to the active session and there is no cached information saved, querying the order
    status endpoint would be expected to result in a '503' error"
    (https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/order-status).
    So the message says what was observed and gives IBKR's own sentence when the body carried
    one; without one, the gateway may simply be unavailable and 503 was answered on every attempt.

    **A 503 with IBKR's sentence is not retried** (operator decision 2026-10-02). Measured live
    the same day: that status read took 28 s to fail — three paced retries of an answer that
    cannot change, blocking whoever asked. The sentence is IBKR's answer, so `with_retry` raises
    on the first attempt and the message names no attempt count. A bodyless 503 keeps its
    retries — it may be the gateway down for a moment — except on an order write's own request
    (below). What is established: one 503 body with a sentence has been read (the order-status
    one). The watchlist and alert 503s of 2026-09-21 were recorded by status only, their bodies
    unread.

    **A request sent once says so, and claims no outcome** (feedback A8 from the ClaudIA side;
    operator 2026-11-28). Every gated order write's own request but the reply chain's decline
    passes `max_retries=0` (`client.IBKRClient._post`), so a 429 or a bodyless 503 is raised on
    the first answer, where the counts would read "on all 1 attempts" and "after 0 retries". An
    order's outcome is what a reader takes from this text, and neither answer tells it. IBKR
    documents a 503 on the place, modify, cancel and reply endpoints as "service is unavailable.
    For example if request takes more than 10s due to some internal service unavailability,
    request aborted and this status returned", and says nowhere whether an order so answered was
    taken (https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-orders/submit-new-order,
    the same sentence on `modify-open-order`, `cancel-open-order` and `confirm-order-reply`). It
    documents a 429 on its pacing page, as the answer to a request over the limit, and not what
    such a request leaves (`ENDPOINT_LIMITS`' source); none of those four order pages names a 429
    (read 2026-11-28). So the message says the request was
    sent once and not sent again, says neither "placed" nor "not placed", and sends the reader
    to the live orders.
    """
    if status == 503 and detail:
        return f'IBKR answered HTTP 503 — not a pacing violation, not retried. IBKR\'s message: "{detail}".'
    if max_retries == 0:
        sent_once = (
            " The request was sent once and was not sent again. Its outcome is not known:"
            " read the live orders before sending anything again."
        )
        if status == 503:
            return "IBKR answered HTTP 503 with no message — not a pacing violation." + sent_once
        message = f"Rate limit exceeded (HTTP {status})." + sent_once
    elif status == 503:
        return (
            f"IBKR answered HTTP 503 on all {max_retries + 1} attempts — not a pacing violation."
            " No message came with it: the gateway may be unavailable."
        )
    else:
        message = f"Rate limit exceeded after {max_retries} retries (HTTP {status})."
    if status == 429:
        message += (
            " IBKR has put this IP in its fifteen-minute penalty box, for every endpoint. Two causes to"
            " check: this package paces requests per process while IBKR counts per IP, so another script,"
            " test run or MCP server on this machine shares the limit without sharing the budget; and the"
            " pacer never holds a call longer than 65 s — past that it warned and sent the request anyway."
        )
    return message


def with_retry(
    fn: Callable[[], requests.Response],
    max_retries: int = _DEFAULT_MAX_RETRIES,
    path: str | None = None,
) -> requests.Response:
    """Pace every attempt for its endpoint and call fn(), retrying on 429 and on a bodyless 503.

    Args:
        fn: Thunk performing the HTTP call.
        max_retries: Attempts after the first before raising. 0 sends the request once: every
            gated order write's own request passes it but the reply chain's decline
            (`client.IBKRClient._post`).
        path: Request path, e.g. `/iserver/marketdata/history`. When given, every attempt
            — the first and each retry — is paced against IBKR's published limit for that
            endpoint before it is sent. Optional only so that a caller with no path still
            works; every call site in `client.py` passes one.

    Retry strategy: base 1s, 2× factor, 3 retries (delays: 1s, 2s, 4s).
    No Retry-After header parsing — IBKR Client Portal API does not document
    a Retry-After header in its public reference. Fixed exponential backoff
    is used as a safe default.

    Rate limits and the pacing that enforces them now live in `ENDPOINT_LIMITS` and
    `EndpointPacer` below — one executable table instead of a prose copy. This docstring
    used to restate all 26 rows, and the copy went stale: IBKR changed
    `/iserver/marketdata/history` from "5 concurrent" to 10/sec-or-50/min at the 2026-08
    docs move, and the link-repointing pass updated the citation URL without re-reading
    the page it pointed at (audit finding API-03, 2026-09-16).

    `with_retry` remains the reactive half: it cannot prevent a 429, only survive one.
    Violators receive HTTP 429 and the IP is placed in a fifteen-minute penalty box that
    applies to every endpoint; the backoff below totals seven seconds, so prevention is
    the only thing that actually helps. That is `EndpointPacer`'s job.


    Historical data pacing rules (from TWS API docs, verified 2026-06-26):
    - No identical requests within 15 seconds
    - No 6+ requests for the same contract/exchange/tick type within 2 seconds
    - No more than 60 requests in any 10-minute rolling window
    - Max 50 concurrent open historical data requests
    - BID_ASK tick type counts as 2 requests against all of the above limits
    - Bars >=1 minute: historical data limitations have been lifted (per official docs;
      bars <1 minute remain subject to the limitations above, and bars <=30 seconds
      become unavailable once older than six months)
    Source: https://interactivebrokers.github.io/tws-api/historical_limitations.html
    Note: these are TWS API pacing rules — not confirmed to apply identically to
    CP API REST (/iserver/marketdata/history) endpoints. Applied here as a
    conservative default given the shared IBKR infrastructure.

    Flex Web Service rate limits (error 1018, verified against official error code table):
    max 1 request/second, 10 requests/minute per token. Enforced separately in flex_query.py.
    Source: https://www.ibkrguides.com/clientportal/performanceandstatements/flex3error.htm

    Raises:
        IBKRAuthError: on 401 (no retry — session must be re-established)
        IBKRRateLimitError: on 429 or a bodyless 503 after retries exhausted, or at once on a
            503 that carries IBKR's own `error` sentence; `.status_code` says which
        IBKRAPIError: on other 4xx/5xx
    """
    attempt = 0
    while True:
        # Every attempt, not only the first: a retry is a request too. Paced once before
        # the loop until 2026-09-17, a 503 retry on a 1-per-5-seconds endpoint went out
        # after the 1 s backoff unpaced, and the pacer's window never recorded it (API-R8).
        if path is not None:
            pace(path)
        resp = fn()
        status = resp.status_code

        if 200 <= status < 300:
            return resp
        if status == 401:
            raise IBKRAuthError("IBKR session not authenticated (401)")
        if status in (429, 503):
            # A 503 carrying IBKR's own sentence is IBKR's answer, not an outage: raised at
            # once (28 s of retries measured live on an order IBKR did not hold, 2026-10-02).
            detail = _ibkr_error_text(resp) if status == 503 else ""
            if detail or attempt >= max_retries:
                raise IBKRRateLimitError(
                    _rate_limit_message(status, max_retries, detail), status_code=status, detail=detail
                )
            backoff = _BASE_BACKOFF * (2**attempt)
            time.sleep(backoff)
            attempt += 1
            continue
        # Any other error status — include response body so callers can see IBKR's rejection reason
        try:
            body_preview = resp.text[:400]
        except Exception:
            body_preview = ""
        raise IBKRAPIError(f"IBKR gateway returned HTTP {status}: {body_preview}", status_code=status)
