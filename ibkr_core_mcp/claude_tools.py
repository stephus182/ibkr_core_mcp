"""ClaudeToolkit — the Anthropic tool layer over the rest of the package (44 tools).

`TOOL_DEFINITIONS` holds the JSON schemas Claude sees; `ClaudeToolkit` holds the
matching handlers and `execute()` dispatches between them. The pair is deliberately
portable: `mcp_server.py` reuses both to expose the same capabilities over MCP
(adding two alert tools, for 45), so a tool added here is available to both hosts.

`execute()` returns `tuple[str, None]`. The second slot once carried a figure and
was tightened when `plotly` was removed — this package returns data, never figures;
rendering belongs to the consuming UI. See `docs/python-package-landscape.md`.

This is also the only layer that talks to the Anthropic API from a host app, so that a
host's token accounting sees every call — with **no exceptions** as of 2026-07-30. There
was one (`judge_completeness_llm`, arbitrating between two scraper engines); deleting the
second engine deleted the need for it. Adding another requires that no other design works,
not merely that the call is cheap.

Adding a tool: see the checklist in `CLAUDE.md`. Use `_first_account_id()` /
`_all_account_ids()` rather than inlining `get_accounts()` — they centralise the
`"accountId"` / `"id"` key fallback.
"""

from __future__ import annotations

import copy
import json
import logging
import math
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, NamedTuple
from zoneinfo import ZoneInfo

import pandas as pd
from jsonschema.exceptions import best_match
from jsonschema.validators import validator_for

from ibkr_core_mcp import analytics as _analytics
from ibkr_core_mcp import audit
from ibkr_core_mcp import indicators as _indicators
from ibkr_core_mcp import pinescript as _pinescript
from ibkr_core_mcp.backtest import _MAX_CODE_LEN, BacktestResult
from ibkr_core_mcp.backtest import run_backtest as _run_backtest
from ibkr_core_mcp.cache import GDriveCache
from ibkr_core_mcp.client import (
    _ACCOUNT_ID_RE,
    IBKRClient,
    _bar_problem,
    _bar_seconds,
    _period_problem,
    _whole_or_fraction,
)
from ibkr_core_mcp.config import Config
from ibkr_core_mcp.exceptions import BacktestError, ConfigError, IBKRAPIError, IBKRCoreError, StoreError
from ibkr_core_mcp.flex_dataset import FlexDataset
from ibkr_core_mcp.flex_sync import statement_through, validate_dataset
from ibkr_core_mcp.models import Account, IBKRResponse, Trade, json_default
from ibkr_core_mcp.models import bars_to_dataframe as _bars_to_dataframe
from ibkr_core_mcp.order_confirm import reply_message_text
from ibkr_core_mcp.rate_limiter import TOOL_CALL_LIMIT, TOOL_CALL_WINDOW_S, ToolCallLimit
from ibkr_core_mcp.redaction import collapse_home, redact_error, redact_text
from ibkr_core_mcp.store import SQLiteStore
from ibkr_core_mcp.streaming import SNAPSHOT_FIELD_NAMES

log = logging.getLogger(__name__)

_ET = ZoneInfo("America/New_York")


class _Resolved(NamedTuple):
    """The outcome of resolving one symbol to one tradeable listing.

    A NamedTuple rather than the previous `(conid, error)` pair specifically so that
    `currency` cannot be dropped on the way to the user. Every caller now has it in hand
    at the moment it has the conid, which is what makes "always state the currency" a
    property of the code instead of a rule each handler has to remember.

    `currency` is None only when `/iserver/secdef/info` could not be read; that means
    *unknown*, and callers must say so rather than omit the unit. It is also None
    whenever `error` is set, since nothing was resolved.
    """

    conid: int
    currency: str | None
    error: str | None
    # True only when `error` is a QUESTION about which listing was meant, as opposed to
    # a plain failure. The two must not be conflated: a question is the answer and has
    # to reach the user verbatim, while a failure is a diagnostic that can be summarised
    # alongside other symbols'.
    ambiguous: bool = False
    # IBKR's name for the issuer and the exchange code of the listing, when the resolver
    # had them in hand (`/trsrv/stocks` returns both beside the conid). None is "not read",
    # never a default: a result that names its listing is how a wrong one becomes visible
    # (market-data step 1, 2026-10-02).
    name: str | None = None
    exchange: str | None = None
    # A future only: the root the contract was asked by (`ES`) and IB's own symbol for the
    # contract (`ESZ6`), which is the market-data cache key — one contract, one key.
    root: str | None = None
    local_symbol: str | None = None

    def listing(self) -> dict[str, Any]:
        """The resolved listing as the market-data cache records it beside the bars."""
        listing = {"conid": self.conid, "name": self.name, "exchange": self.exchange, "currency": self.currency}
        if self.root:
            listing["root"] = self.root
        return listing

    def describe(self) -> str:
        """`<name>, <exchange>, <currency>, conid <n>` — an unread field says so, never blank."""
        return _describe_listing(self.listing())


# The security types fetch_market_data serves, in IB's codes — grown per type, each with its key
# rule and a live read (operator, 2026-10-03). IND/CASH resolve already but have no key rule.
_FETCH_SEC_TYPES = ("STK", "FUT")


def _hours(inputs: Mapping[str, Any], *, default: bool, why: str) -> tuple[bool, str, str]:
    """`outside_rth` as asked or defaulted, with the words every result uses for it.

    Returns (outside_rth, "all trading hours (as given)" / "regular trading hours (<why>)",
    "all hours" / "regular hours"). A default is stated, never silent (operator 2026-10-02):
    the fetch defaults by security type, the cache readers to regular hours.
    """
    given = inputs.get("outside_rth")
    outside = default if given is None else bool(given)
    long = ("all" if outside else "regular") + " trading hours" + (f" ({why})" if given is None else " (as given)")
    return outside, long, "all hours" if outside else "regular hours"


def _is_all_hours_future(row: Mapping[str, Any] | None) -> bool:
    """A manifest row for an all-hours futures series: its stamps are session opens."""
    if not row:
        return False
    return bool(row.get("outside_rth")) and bool((row.get("listing") or {}).get("root"))


def _last_bar_text(df: pd.DataFrame, row: Mapping[str, Any] | None) -> str:
    """`last bar: 2026-10-02` — or, for an all-hours futures series, the stamp as the session
    open it is, in ET, so Friday's session is not read as a Thursday bar."""
    if not _is_all_hours_future(row):
        return f"last bar: {df.index[-1].date()}"
    stamp = df.index[-1]
    stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp
    return f"last bar stamped {stamp.tz_convert(_ET):%Y-%m-%d %H:%M} ET (its session open)"


def _bar_unit(bar: str) -> str:
    """`1d` → `d`, `5min` → `min`, `1m` → `m` (a month, in IBKR's bar grammar)."""
    return bar.lower().lstrip("0123456789")


def _span_text(df: pd.DataFrame, bar: str, futures_all_hours: bool) -> str:
    """How a series' extent is printed: dates, or — for an all-hours futures series — IBKR's
    stamps as session opens in ET with the reading rule, so the bar opening Thursday 18:00 is
    never read as a Thursday bar. The stamps are not modified (operator, 2026-10-03)."""
    if not futures_all_hours:
        return f"{len(df)} bars from {df.index[0].date()} to {df.index[-1].date()}"
    opens = df.index.tz_localize("UTC").tz_convert(_ET) if df.index.tz is None else df.index.tz_convert(_ET)
    text = f"{len(df)} bars stamped at their open (ET) {opens[0]:%Y-%m-%d %H:%M} → {opens[-1]:%Y-%m-%d %H:%M}"
    if _bar_unit(bar) in ("d", "w", "m"):
        text += " (a bar is stamped at its session open: the one opening Thursday 18:00 is Friday's session)"
    return text


# What add_indicators computes with when a setting is not given — each printed on the result
# as "(by default)", never silent. Type, length, StdDev and offset are TradingView's own
# defaults ("20 days is the default", "2 is the default", "0 is the default", basis SMA:
# https://www.tradingview.com/support/solutions/43000501840-bollinger-bands-bb/). The source
# of the averages and bands is the operator's (2026-10-05): hl2, where TradingView's is close.
# RSI and MACD read close, the price both are defined on (`indicators.rsi`, `indicators.macd`).
# The functions in `indicators` keep `close` as their own default; this tool always passes one.
_INDICATOR_DEFAULTS: dict[str, Any] = {
    "source": "hl2",
    "oscillator_source": "close",
    "ma_type": "SMA",
    "ma_periods": [],
    "band_period": 20,
    "band_stds": [2],
    "offset": 0,
}

# Pine's wording for the four combined sources, printed beside the name where it is stated.
_SOURCE_FORMULAS = {
    "hl2": "(high + low)/2",
    "hlc3": "(high + low + close)/3",
    "ohlc4": "(open + high + low + close)/4",
    "hlcc4": "(high + low + close + close)/4",
}


class _IndicatorSettings(NamedTuple):
    """What one add_indicators call computes with, and the lines that say so on the result."""

    source: str
    oscillator_source: str
    ma_type: str
    ma_periods: list[int]
    band_period: int
    band_stds: list[float]
    offset: int
    stated: list[str]


def _is_whole(value: Any) -> bool:
    """A whole number as JSON sends one — `True` is an int in Python and is not a length."""
    return isinstance(value, int) and not isinstance(value, bool)


def _indicator_settings(inputs: Mapping[str, Any]) -> _IndicatorSettings | str:
    """The settings add_indicators will compute with, or the sentence that refuses them.

    A source or a type outside TradingView's lists is refused with the list. Since 2.2.0
    `execute()` refuses such a value against the schema's `enum` before this runs; the check
    stays here behind it, because computing on `close` under the name that was asked for is the
    silent substitution this tool exists to remove.
    """

    def setting(key: str) -> tuple[Any, str]:
        given = inputs.get(key)
        return (_INDICATOR_DEFAULTS[key], "by default") if given is None else (given, "as given")

    source, source_why = setting("source")
    oscillator_source, oscillator_why = setting("oscillator_source")
    ma_type, type_why = setting("ma_type")
    ma_periods, _ = setting("ma_periods")
    band_period, length_why = setting("band_period")
    band_stds, stds_why = setting("band_stds")
    offset, offset_why = setting("offset")

    refused = "add_indicators: {} Nothing computed."
    for name, value in (("source", source), ("oscillator_source", oscillator_source)):
        if value not in _indicators.SOURCES:
            sources = ", ".join(_indicators.SOURCES)
            return refused.format(f"{name} {value!r} is not one of TradingView's price sources ({sources}).")
    if not isinstance(ma_type, str) or ma_type not in _indicators.MA_TYPES:
        types = ", ".join(_indicators.MA_TYPES)
        return refused.format(f"ma_type {ma_type!r} is not one of TradingView's moving-average types ({types}).")
    if not isinstance(ma_periods, list) or not all(_is_whole(n) and n >= 1 for n in ma_periods):
        return refused.format("ma_periods must be a list of whole numbers of bars, each 1 or more.")
    if not _is_whole(band_period) or band_period < 1:
        return refused.format("band_period must be a whole number of bars, 1 or more.")
    if not isinstance(band_stds, list) or not band_stds:
        return refused.format("band_stds must be a list of one or more numbers above 0.")
    if not all(isinstance(x, int | float) and not isinstance(x, bool) and x > 0 for x in band_stds):
        return refused.format("band_stds must be a list of one or more numbers above 0.")
    if not _is_whole(offset):
        return refused.format("offset must be a whole number of bars.")

    def shown(name: str) -> str:
        return f"{name} = {_SOURCE_FORMULAS[name]}" if name in _SOURCE_FORMULAS else name

    stds = ", ".join(f"{x:g}" for x in band_stds)
    stated = [
        f"  Averages and bands — source: {shown(source)} ({source_why}); type: {ma_type} ({type_why}); "
        f"offset: {offset} ({offset_why})",
        f"  Bands — length: {band_period} ({length_why}); StdDev: {stds} ({stds_why})",
        f"  RSI and MACD — source: {shown(oscillator_source)} ({oscillator_why})",
    ]
    return _IndicatorSettings(source, oscillator_source, ma_type, ma_periods, band_period, band_stds, offset, stated)


def _or_na(rendered: str, values: Sequence[Any], bars: int = 0, needed: int = 0) -> str:
    """`rendered`, unless a number in it does not exist — then the reason, never `nan`.

    Too few bars names both counts and the remedy: a 200-bar average on a 126-bar window
    cannot be computed, and the only cure is a longer fetch. `needed` is applied to EMA and
    MACD as well, which Pine defines from the first bar: a 200-bar EMA on 126 bars is a
    number, and not one to act on. Enough bars and still no value is a division the
    indicator's own definition leaves undefined — a flat window under RSI or the Stochastic.
    """
    if bars < needed:
        return f"n/a — {bars} bars in the window, {needed} needed; fetch a longer period"
    if any(pd.isna(v) for v in values):
        return "n/a — undefined on the last bar"
    return rendered


def _drawn_on_last_bar(series: pd.Series, offset: int) -> Any:
    """The value TradingView draws on the last bar when a line is moved by `offset` bars.

    "Changing this number will move the [line] either Forwards or Backwards relative to the
    current market" (https://www.tradingview.com/support/solutions/43000696841-simple-moving-average/);
    Pine's `plot`: "Shifts the plot to the left or to the right on the given number of bars".
    The values are not changed. Moved right by 3, the last bar carries the value computed 3
    bars earlier; moved left, the line stops short of the last bar and nothing sits on it.
    """
    return series.iloc[-1 - offset] if 0 <= offset < len(series) else float("nan")


_INDICATOR_REPORT_NOTE = (
    "  Quote each line as printed, '(over N bars)' included — the bar count is part of the value; "
    "no line carries a slope, trend or direction."
)

# Every line here is computed on one contract's own bars; a chart a user compares it with may be a
# continuous series. Measured 2026-11-12 (register F4): TradingView's EMA 200 hl2 on ESZ2026 1h equalled
# this tool's to the cent, and so did ES1!'s about two months after its 2026-09-15 contract switch;
# on 2026-10-06, about three weeks after it, ES1! read 0.03 away. TradingView's back-adjustment is off by
# default (its support article 43000685266). Wording approved by the operator, 2026-11-12, verbatim.
_CONTINUOUS_CONTRACT_NOTE = (
    "  A future contract is computed on its own contract's prices. A continuous chart (TradingView's ES1!, "
    "for example) joins contracts, so its bars before a contract switch are the earlier contract's, "
    "back-adjusted only if that chart setting is on. A line that reaches back across a switch can therefore "
    "read differently: window lines (SMA, WMA, VWMA, the bands' width, Stoch, %R) only while their window "
    "spans the switch, and recursive lines (EMA, SMMA, RSI, MACD, ATR) by an amount that shrinks with every "
    "bar after it. To compare, use the chart of the contract itself."
)


def _indicator_report(df: pd.DataFrame, s: _IndicatorSettings, header: str, timeframe: str, outside_rth: bool) -> str:
    """add_indicators' result: two notes, the settings, then one line per value in TradingView's labels.

    The notes: how to report the lines (`_INDICATOR_REPORT_NOTE`), and how a continuous chart
    differs from the one contract computed here (`_CONTINUOUS_CONTRACT_NOTE`).

    The averages and bands are labelled as TradingView's chart legend labels them — `SMA 200
    hl2`, `BB 200 SMA hl2 2.5` (type, length, source, StdDev) — so a line here can be held
    against the line there. One sentence TradingView has no need of, since it draws the
    picture: where the last bar's close sits against the bands' basis, in the bands' own
    standard deviations. It is the close of the bar, and the source's average and deviation.
    """
    bars = len(df)
    shift = f" offset {s.offset}" if s.offset else ""
    left = f"nothing is drawn on the last bar — the line ends {-s.offset} bar(s) earlier"
    reach = max(s.offset, 0)  # the bars a line moved right needs beyond its own length
    # An EMA or SMMA is recursive: its value depends on how much history it was computed over
    # (witnessed 2026-10-06: EMA 200 hl2 7,759.90 over 479 bars, 7,759.77 over 1,500, TradingView's
    # ES1! 7,759.80 over years; on ESZ2026's own chart, equal to the cent, 2026-11-12), so its line
    # says so. A simple average depends on its last N bars only.
    over = f" (over {bars} bars)" if s.ma_type in ("EMA", "SMMA (RMA)") else ""
    # Live 2026-10-08 (register F40): the model dropped the clause and called an EMA "rising".
    # The result says what its lines are and are not, in the result itself, so the rule reaches
    # the model on every call and travels with the tool to any host.
    lines = [header, _INDICATOR_REPORT_NOTE, _CONTINUOUS_CONTRACT_NOTE, *s.stated]

    if not s.ma_periods:
        lines.append("  Averages: none requested — give ma_periods, e.g. [25, 50, 100, 200]")
    for length in s.ma_periods:
        value = _drawn_on_last_bar(_indicators.moving_average(df, length, s.ma_type, s.source), s.offset)
        text = left if s.offset < 0 else _or_na(f"{value:.2f}{over}", [value], bars, length + reach)
        lines.append(f"  {s.ma_type} {length} {s.source}{shift}: {text}")

    columns = ("bb_mid", "bb_upper", "bb_lower")
    for std in s.band_stds:
        bands = _indicators.bollinger_bands(df, s.band_period, std, s.source, s.ma_type)
        basis, upper, lower = (_drawn_on_last_bar(bands[c], s.offset) for c in columns)
        levels = f"{basis:.2f} / {upper:.2f} / {lower:.2f} (basis / upper / lower){over}"
        text = left if s.offset < 0 else _or_na(levels, [basis, upper, lower], bars, s.band_period + reach)
        lines.append(f"  BB {s.band_period} {s.ma_type} {s.source} {std:g}{shift}: {text}")

    one_sigma = _indicators.bollinger_bands(df, s.band_period, 1.0, s.source, s.ma_type)
    basis = _drawn_on_last_bar(one_sigma["bb_mid"], s.offset)
    sigma = _drawn_on_last_bar(one_sigma["bb_upper"], s.offset) - basis
    close = float(df["close"].iloc[-1])
    distance = (close - basis) / sigma if sigma else float("nan")
    basis_label = f"{s.ma_type} {s.band_period} {s.source}{shift}"
    if s.offset < 0 or bars < s.band_period + reach or pd.isna(distance):
        why = left if s.offset < 0 else _or_na("", [distance], bars, s.band_period + reach)
        lines.append(f"  last close {close:.2f} vs {basis_label}: {why}")
    else:
        lines.append(
            f"  last close {close:.2f} = {basis_label} {'+' if distance >= 0 else '-'} {abs(distance):.2f} StdDev "
            f"(1 StdDev = {sigma:.2f}: population standard deviation of {s.source} over {s.band_period} bars)"
        )

    osc = s.oscillator_source
    rsi = _indicators.rsi(df, 14, osc).iloc[-1]
    macd = _indicators.macd(df, source=osc).iloc[-1]
    macd_line, macd_signal = macd["macd"], macd["macd_signal"]
    # `add_all` supplies the lines that take no source. Its own RSI, MACD and bands are on
    # `close` at fixed settings and are not read here: the ones above carry their settings.
    last = _indicators.add_all(df).iloc[-1]
    atr, k, d = last["atr"], last["stoch_k"], last["stoch_d"]
    williams, volume_ratio = last["williams_r"], last["volume_ratio"]
    lines += [
        f"  RSI(14) {osc}: {_or_na(f'{rsi:.1f}', [rsi], bars, 15)}",
        f"  MACD(12,26,9) {osc}: "
        + _or_na(f"{macd_line:.4f}  Signal: {macd_signal:.4f}", [macd_line, macd_signal], bars, 34),
        f"  ATR(14): {_or_na(f'{atr:.4f}', [atr], bars, 14)}",
        f"  VWAP: {_format_vwap(last, timeframe, outside_rth)}",
        f"  Stoch %K/%D (14,3): {_or_na(f'{k:.1f} / {d:.1f}', [k, d], bars, 16)}",
        f"  Williams %R (14): {_or_na(f'{williams:.1f}', [williams], bars, 14)}",
        f"  Volume Ratio (20): {_or_na(f'{volume_ratio:.2f}x avg', [volume_ratio], bars, 20)}",
    ]
    return "\n".join(lines)


def _describe_listing(listing: Mapping[str, Any]) -> str:
    """One line naming a listing: name, exchange, currency, conid; "unknown" where unread."""
    name = listing.get("name") or "name unknown"
    exchange = listing.get("exchange") or "exchange unknown"
    currency = listing.get("currency") or "currency unknown"
    return f"{name}, {exchange}, {currency}, conid {listing.get('conid')}"


# Maps first character of IBKR field 6509 (Market Data Availability) to human-readable status.
# Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/market-data-availability
def _named_quote_fields(item: dict[str, Any]) -> dict[str, Any]:
    """The price fields of one raw snapshot item, by name, and nothing else.

    IBKR returns numeric field codes (`"31"`, `"84"`, …) plus server bookkeeping
    (`server_id`, `6119`, `conidEx`, `_updated`, `6509`). The model gets the codes' names
    (`streaming.SNAPSHOT_FIELD_NAMES`) and `conid`; the bookkeeping is consumed by the
    caller (`_data_status`, `_quote_time`) or dropped. Live 2026-09-11, the raw codes were
    misread as each other's pairs. `55` (symbol) is dropped too — `_symbol` carries it.
    """
    named: dict[str, Any] = {}
    for code, name in SNAPSHOT_FIELD_NAMES.items():
        if code in item and name != "symbol":
            named[name] = item[code]
    if "conid" in item:
        named["conid"] = item["conid"]
    return named


_MD_AVAILABILITY: dict[str, str] = {
    "R": "Live (Real-Time)",
    "D": "Delayed (15–20 min)",
    "Z": "Frozen (last close, real-time)",
    "Y": "Frozen Delayed (last close, delayed)",
    # N = no data at all — neither real-time nor delayed. Per IBKR docs:
    # "User does not have the required market data subscription(s) to relay back
    #  either real time or delayed data."
    # Possible causes: exchange-specific subscription missing (NYSE and NYSE Arca
    # are separate from NASDAQ even within a US equities bundle), wrong conid resolved,
    # or the conid's primary exchange differs from the subscribed venue.
    "N": "Not Subscribed (no data — neither live nor delayed)",
    # O = Market Data API Agreement not completed (annual IBKR requirement).
    # Would affect all symbols, not just specific ones.
    "O": "Not Available (Market Data API Agreement not completed — see Account Management)",
}


def _TODAY() -> str:
    return str(date.today())


def _NOW() -> datetime:
    """The moment of a read, as naive UTC — the frame `bars_to_dataframe` builds is indexed in it."""
    return datetime.now(UTC).replace(tzinfo=None)


def _et_stamp(moment: Any) -> str:
    """A datetime or Timestamp (naive = UTC), printed in ET: `2026-10-05 16:00 ET`."""
    stamp = pd.Timestamp(moment)
    stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp
    return str(stamp.tz_convert(_ET).strftime("%Y-%m-%d %H:%M ET"))


# No half candle (operator, 2026-10-05). An un-anchored history request's newest bar is the one
# IBKR is still writing, and a bar is served without its last trades for one to four seconds
# after its period ends (eight bars watched; `docs/ibkr-api-behaviors-reference.md`). So a bar
# is kept only once its period has ended this long before the read: a hard-coded delay, stated
# on every result, fifteen times the longest lag seen. This tool is for analysis and
# backtesting, not live charting — the live price is `get_market_snapshot`'s.
_SETTLE_SECONDS = 60


def _complete_bars(df: pd.DataFrame, bar: str, read_at: datetime) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Split a freshly read frame into the bars kept and the bars still open at `read_at`."""
    cutoff = read_at - timedelta(seconds=_bar_seconds(bar) + _SETTLE_SECONDS)
    index = df.index.tz_convert(None) if df.index.tz is not None else df.index
    kept = index <= cutoff
    return df[kept], df[~kept]


_SETTLE_RULE = "a bar counts once its period has ended for a minute before the read"


def _not_kept_text(still_open: pd.DataFrame) -> str:
    newest = _et_stamp(still_open.index[-1])
    which = (
        f"the bar stamped {newest}" if len(still_open) == 1 else f"{len(still_open)} bars, the newest stamped {newest}"
    )
    return f"Not kept: {which} — {_SETTLE_RULE}."


def _dupe_note(raw_count: int, unique_count: int, verbose: bool = False) -> str:
    """Format the within-file duplicate-tradeID warning shared by _verify_flex_import's
    status lines (missing / pre-validated / hash-verified / cross-checked).

    Returns "" when raw_count == unique_count (no duplicates). `verbose` appends
    "(within-file duplicate tradeIDs)" for a manual archive, matching its original
    wording; an auto-synced file gets the terser form.
    """
    if raw_count == unique_count:
        return ""
    suffix = " (within-file duplicate tradeIDs)" if verbose else ""
    return f" ⚠ raw={raw_count} unique={unique_count}{suffix}"


#: What `sync_flex_trades` says about the `store.db` Drive backup, by `FlexBackupResult.status`.
#: `not-configured` says nothing: a user who never set up Drive is not told, every pull,
#: about a backup they did not ask for.
_BACKUP_LINES = {
    "uploaded": "store.db backed up to Drive account_data/.",
    "unchanged": "store.db unchanged by this pull — Drive backup left as is.",
    "failed": "⚠ store.db Drive backup failed:",
}


def _format_coverage(cov: dict[str, Any]) -> list[str]:
    """Format trade date coverage into human-readable lines with staleness and gap notes.

    The staleness note carries the verdict's own evidence — the newest statement held
    (IBKR's `toDate`) against the weekday before today (ET), the rule
    `SQLiteStore.get_trade_date_coverage` applies — in the words claudia_ui's startup line
    uses. `newest`/`days_since_newest` count live placeholders too (a fill's own date, before its
    statement) and never appear in it: mixing the two once produced the self-contradictory
    "⚠ DATA STALE (0d old)" — a warning whose own evidence said nothing was wrong, prescribing the
    command that had just failed.
    """
    stale_note = ""
    if cov.get("flex_dataset_empty"):
        stale_note = (
            " ⚠ FLEX DATASET EMPTY — no settled trade is held; these counts are live fills not yet on a statement"
        )
    elif cov.get("stale"):
        held = cov.get("statement_through")
        detail = f"statement through {held}" if held else "no statement held"
        if expected := cov.get("newest_statement_day"):
            detail = f"{detail}; the newest that can exist is through {expected}"
        stale_note = f" ⚠ DATA STALE ({detail}) — run sync_flex_trades to refresh"
    lines = [
        f"\nTrade history: {cov['oldest']} → {cov['newest']}  ({cov['total_trades']} trades total){stale_note}",
    ]
    gaps = cov.get("gaps", [])
    if not gaps:
        lines.append("Coverage: no periods longer than 45 days without a recorded trade.")
    else:
        lines.append(
            f"Coverage: {len(gaps)} period(s) of 45+ days with no recorded trades "
            f"(may be inactivity or missing data — only you can tell):"
        )
        for g in gaps:
            lines.append(f"  {g['gap_start']} → {g['gap_end']} ({g['calendar_days']} calendar days with no trades)")
    return lines


#: The capability vocabulary every tool definition declares from (2026-09-13, audit B3).
#: The question "which tools can mutate state?" had no machine answer — SECURITY.md said
#: "42 read-only tools" while the registry held 46, eight of them writing outside the
#: machine. Each entry of `TOOL_DEFINITIONS` (and the two server-local definitions in
#: `mcp_server.py`) now carries a `capabilities` frozenset, and
#: `tests/security/test_tool_capabilities.py` checks three things: the declaration exists,
#: no tool declares ORDER_EXECUTION, and every sink a handler's source touches is declared.
#:
#: READ_ONLY         reads IBKR, Drive or SQLite; changes nothing anywhere
#: COMPUTE           in-process computation on already-fetched data
#: NETWORK           talks to a remote service other than the local gateway (Flex, Firecrawl)
#: WEB_FETCH         drives the local browser or the sitemap seeder at a model-supplied host
#: LOCAL_IO          reads local files, browser cookies or saved browser profiles
#: GOOGLE_DRIVE      writes or deletes on Drive
#: DATABASE          writes the SQLite store
#: ACCOUNT_STATE     mutates IBKR server-side state that is not an order (alerts, watchlists)
#: ORDER_PREVIEW     the whatif endpoint — simulates, never executes
#: SANDBOX_EXECUTION runs model-written code in the RestrictedPython child process
#:
#: ORDER_EXECUTION is deliberately NOT a member. Order writes exist only as `IBKRClient`
#: methods behind two human gates; a tool must never be able to declare them, so the
#: forbidden capability has no legal spelling — a definition that tries fails the
#: "unknown capability" check by construction (review 2026-09-13), and
#: `tests/security/test_order_write_boundary.py` holds that no handler reaches the methods.
CAPABILITIES: frozenset[str] = frozenset(
    {
        "READ_ONLY",
        "COMPUTE",
        "NETWORK",
        "WEB_FETCH",
        "LOCAL_IO",
        "GOOGLE_DRIVE",
        "DATABASE",
        "ACCOUNT_STATE",
        "ORDER_PREVIEW",
        "SANDBOX_EXECUTION",
    }
)

#: Capabilities that change nothing outside the process (LOCAL_IO reads only).
READ_LIKE_CAPABILITIES: frozenset[str] = frozenset({"READ_ONLY", "COMPUTE", "LOCAL_IO"})

# ── The kinds of string a tool parameter takes (2.2.0) ─────────────────────────────────────────
#
# OWASP, *MCP Security Cheat Sheet*, practice 2: "use `pattern` (or similar) on string fields so
# only declared parameters and valid formats are accepted." Every string parameter below is built
# from a kind (`**_STRING_KINDS["…"]`), carries an `enum`, or is free text or code with a
# `maxLength` only; `tests/security/test_tool_schema_strictness.py` refuses one that is none of
# these. Which field takes which kind, and how to add one: `SECURITY.md` § Tool inputs and outputs.
#
# A kind is the FORMAT, never the policy. It accepts every value the handler-side check accepts,
# case variants included, and the handler keeps its own refusal in its own words: `ytd` still
# reaches the period grammar, `1S` the second-bar sentence, `TRAIL` "Invalid order_type",
# `localhost` and a path outside the root `Blocked:`. A kind is narrower than its handler only
# where the operator decided it (2026-12-02): no whitespace around a value, ASCII only (`url` and
# `file_path` excepted), dates as `YYYY-MM-DD`, and an id of at most 19 digits.
#
# Every pattern is anchored `^…(?![\s\S])`, never `^…$`: jsonschema applies `pattern` with
# `re.search`, where `$` matches before a trailing newline, so `"AAPL\n"` would pass. `[0-9]`, never
# `\d`, which takes any Unicode digit. No nested quantifiers: jsonschema evaluates `pattern` even
# when `maxLength` has already failed. The patterns are ECMA-262, as JSON Schema requires, so an MCP
# client reads them as this package does. Anthropic's strict tool use supports neither lookahead
# nor `maxLength`, so these tools are sent to the Messages API non-strict.
_STRING_KINDS: dict[str, dict[str, Any]] = {
    # A ticker or contract symbol that IBKR, or the trade store, looks up; nothing in the package
    # checks it. The space: share classes, and the Flex statement's symbols of options; inside
    # only, never first or last. Blank: `get_trades` reads it as no filter; every other handler
    # receives it as before 2.2.0.
    "symbol": {
        "type": "string",
        "pattern": r"^(?:[A-Za-z0-9.\-](?:[A-Za-z0-9. \-]{0,30}[A-Za-z0-9.\-])?)?(?![\s\S])",
        "maxLength": 32,
    },
    # A symbol that becomes a cache key: `cache._SAFE_SYMBOL_RE`'s characters and length, either case.
    "cache_symbol": {"type": "string", "pattern": r"^[A-Za-z0-9.\-]{1,20}(?![\s\S])", "maxLength": 20},
    # A bar size, a period or a cache key: one envelope over four grammars that stay in their
    # handlers — IBKR's period (`_period_problem`), the step table (`_bar_problem`), the cache key
    # (`cache._SAFE_PERIOD_RE`) and Portfolio Analyst's periods (1D, 7D, MTD, 1M, YTD, 1Y). Blank:
    # `generate_pinescript` reads it as absent; every other handler refuses it in its own words.
    "short_code": {"type": "string", "pattern": r"^[A-Za-z0-9]{0,10}(?![\s\S])", "maxLength": 10},
    # `YYYY-MM-DD`, or blank where the handler reads blank as absent (`fetch_market_data`'s end is
    # then today). `cache._SAFE_DATE_RE`'s shape, written with `[0-9]`.
    "date": {"type": "string", "pattern": r"^(?:[0-9]{4}-[0-9]{2}-[0-9]{2})?(?![\s\S])", "maxLength": 10},
    # An IB security type or asset class code: STK, FUT, CASH, FX, IOPT.
    "sec_type": {"type": "string", "pattern": r"^[A-Za-z]{2,8}(?![\s\S])", "maxLength": 8},
    # An IBKR exchange code, or blank for no filter. The live capture's codes use letters, digits,
    # `_`; IBKR's own pages also name dotted ones (`ENEXT.BE`, on its European fee page).
    "exchange": {"type": "string", "pattern": r"^[A-Za-z0-9_.]{0,20}(?![\s\S])", "maxLength": 20},
    # A currency code as IBKR writes one: USD, or BASE in a ledger.
    "currency": {"type": "string", "pattern": r"^[A-Za-z]{3,8}(?![\s\S])", "maxLength": 8},
    # An order or alert id: `client._NUMERIC_PATH_SEGMENT_RE`'s characters, at most 19 digits (a
    # signed 64-bit integer; IBKR documents `alertId` as "int").
    "numeric_id": {"type": "string", "pattern": r"^[0-9]{1,19}(?![\s\S])", "maxLength": 19},
    # An account id as `_ACCOUNT_ID_RE` takes one (upper case only, as the handler does), or blank
    # for the account resolved from the session.
    "account_id": {"type": "string", "pattern": r"^(?:[A-Z0-9]{4,12})?(?![\s\S])", "maxLength": 12},
    # An option expiry month as IBKR lists one (JAN26), or blank for the nearest.
    "option_month": {"type": "string", "pattern": r"^(?:[A-Za-z]{3}[0-9]{2})?(?![\s\S])", "maxLength": 5},
    # An alert's expiry in IBKR's "YYYYMMDD-HH:mm:ss" (its Create Alert page), or blank.
    "alert_time": {
        "type": "string",
        "pattern": r"^(?:[0-9]{8}-[0-9]{2}:[0-9]{2}:[0-9]{2})?(?![\s\S])",
        "maxLength": 17,
    },
    # A code the handler or IBKR defines: a source, an indicator, an action, an order type, a
    # scanner's code, instrument or location (STK.US.MAJOR, ETF.EQ.US).
    "ib_code": {"type": "string", "pattern": r"^[A-Za-z0-9_.]{1,64}(?![\s\S])", "maxLength": 64},
    # A web address: no whitespace, no control character. The scheme and the host are the
    # handler's (`_validate_public_url`, `Blocked:`). The sitemap protocol has a page's address be
    # "less than 2,048 characters" (sitemaps.org/protocol.html).
    "url": {"type": "string", "pattern": r"^[^\x00-\x20\x7f]{1,2048}(?![\s\S])", "maxLength": 2048},
    # A bare host name, or an IPv4 or IPv6 literal, so that one reaches `Blocked:`. 253 is a DNS
    # name in text form; an IDN host is written in its `xn--` form.
    "host": {"type": "string", "pattern": r"^[A-Za-z0-9.:\[\]\-]{1,253}(?![\s\S])", "maxLength": 253},
    # A file path: no control character. Where it may point is the handler's (`Blocked:`).
    "file_path": {"type": "string", "pattern": r"^[^\x00-\x1f\x7f]{1,4096}(?![\s\S])", "maxLength": 4096},
}

#: The `maxLength` of the free-text fields, which have no format. The fields, each with its reason,
#: are listed in `tests/security/test_tool_schema_strictness.py` (`_MAX_LENGTH_ONLY`); `code` is
#: capped at `backtest._MAX_CODE_LEN`, where the sandbox caps it.
_QUERY_MAX_LENGTH = 1000
_NAME_MAX_LENGTH = 256

TOOL_DEFINITIONS = [
    {
        "name": "fetch_market_data",
        "capabilities": frozenset({"GOOGLE_DRIVE"}),
        "review": "not_required",
        "description": (
            "Fetch OHLCV historical bars from IBKR for one listing or one futures contract. "
            "sec_type is IB's own code: STK (stocks and ETFs; the default — a bare 'ES' is the "
            "stock with that ticker) or FUT (a futures root such as ES or CL resolves to the "
            "front-month contract, the earliest still tradeable; pass conid to pin one contract, "
            "an expired one included — IBKR serves its history for about a year after expiry). "
            "A future's bars are that contract's own: before it became the front month they are "
            "its prints as a back month, thinner; there is no continuous series. "
            "outside_rth: regular hours only (false) or all hours IBKR has for the contract (true); "
            "default by type — STK false, FUT true (the whole electronic session). An all-hours "
            "futures bar is stamped at its session OPEN: the daily bar opening Thursday 18:00 ET "
            "is Friday's session. Checks the Google Drive cache first; calls IBKR on a miss. "
            "The result names the listing or contract (name, exchange, currency, conid), the end "
            "date and the hours used, and the exact symbol and outside_rth to pass to "
            "add_indicators, run_backtest and get_analytics (a future is cached under its own "
            "symbol, e.g. ESZ6). Volume is IBKR's FILTERED historical volume — block trades, "
            "combos and derivative-priced trades excluded — so it is lower than an exchange's "
            "reported total where those are large (crude futures), and that gap is not an error. "
            "Data is delayed by rule, never a half candle: a bar is kept only once its period has "
            "ended for a minute before the read (IBKR's newest bar is the one it is still writing, "
            "and it publishes a bar's last trades a few seconds after the bar ends), so a daily bar "
            "is kept from the next morning. The result says when IBKR was read and which bar, if "
            "any, was not kept; a cache hit says when its bars were read. The live price is "
            "get_market_snapshot's."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {**_STRING_KINDS["cache_symbol"], "description": "Ticker (AAPL) or futures root (ES)"},
                "sec_type": {
                    "type": "string",
                    "enum": ["STK", "FUT"],
                    "description": "IB security type: STK (default, stocks and ETFs) or FUT (futures)",
                },
                "conid": {
                    "type": "integer",
                    "description": "FUT only: the exact contract to fetch (from get_futures, a position or a trade); skips the front-month rule",
                },
                "period": {
                    **_STRING_KINDS["short_code"],
                    "description": (
                        "History period in IBKR's grammar: a whole number and a unit — min, h, d, w, "
                        "m (months), y — e.g. '30d', '6m', '1y'. Anything else ('ytd', '6 months') is "
                        "refused; give a span like year-to-date in days"
                    ),
                },
                "bar": {
                    **_STRING_KINDS["short_code"],
                    "description": "Bar size, one of IBKR's step table: 1min, 2min, 3min, 5min, 10min, 15min, 30min, 1h, 2h, 3h, 4h, 8h, 1d, 1w, 1m. This tool refuses second bars (1S): IBKR does return them, but stamps them 60 seconds apart, and no stamp is changed here",
                    "default": "1d",
                },
                "end": {
                    **_STRING_KINDS["date"],
                    "description": "End date YYYY-MM-DD; defaults to today, and the result states which was used",
                },
                "outside_rth": {
                    "type": "boolean",
                    "description": "true = all hours IBKR has for the contract; false = regular trading hours only. Default by sec_type: STK false, FUT true; the result states which was used",
                },
            },
            "required": ["symbol", "period"],
            "additionalProperties": False,
        },
    },
    {
        "name": "check_cache",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Check whether data for a symbol/timeframe/period/end combination is "
            "already cached in Google Drive. Diagnostic only — fetch_market_data "
            "checks the cache automatically, so you don't need to call this first."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {
                    **_STRING_KINDS["cache_symbol"],
                    "description": "The symbol fetch_market_data reported — a ticker (AAPL) or, for a future, the contract's own symbol (ESZ6), never the root",
                },
                "timeframe": {**_STRING_KINDS["short_code"], "description": "e.g. '1D'"},
                "period": {**_STRING_KINDS["short_code"], "description": "e.g. '1Y'"},
                "end": {**_STRING_KINDS["date"], "description": "End date YYYY-MM-DD"},
                "outside_rth": {
                    "type": "boolean",
                    "description": "The hours the cached series covers, as fetch_market_data reported: false = regular trading hours (default), true = all hours",
                },
            },
            "required": ["symbol", "timeframe", "period", "end"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_cache",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": "List all datasets currently cached in Google Drive.",
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "get_account_summary",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Retrieve account net liquidation value, cash balance, gross position "
            "value, and buying power from IBKR — a single aggregate snapshot for "
            "the account. This endpoint does not carry P&L fields — for realized/"
            "unrealized P&L use get_ledger (per-currency) or get_pnl (per account "
            "partition, no realized figure); for per-position detail use get_positions."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "get_positions",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Get all open positions for the IBKR account — symbol, quantity, "
            "market value, and unrealized P&L per position. For account-wide "
            "daily/unrealized P&L (not per-position) use get_pnl; for account "
            "totals (net liq, cash, buying power) use get_account_summary."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "get_trades",
        "capabilities": frozenset({"DATABASE"}),
        "review": "not_required",
        "description": (
            "Get trade history. source='live' queries IBKR directly (last 7 days max — current day "
            "plus 6 previous). source='store' reads the Flex statements in the local store — unlimited "
            "history, one line per execution with IBKR's trade date and realised P&L, and their total; "
            "statements are T+1, so today's fills are never in it. Use source='store' for any analysis "
            "beyond 7 days and for any realised P&L figure."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {
                    **_STRING_KINDS["symbol"],
                    "description": (
                        "Filter by symbol (optional). For source='store' this is the statement's symbol, matched "
                        "exactly: a future is listed under its contract symbol (ESU6), not its root (ES)"
                    ),
                },
                "source": {
                    **_STRING_KINDS["ib_code"],
                    "description": "'live' (IBKR API, last 7 days max) or 'store' (Flex statements, unlimited history, T+1)",
                    "default": "store",
                },
                "start": {
                    **_STRING_KINDS["date"],
                    "description": "First trade date YYYY-MM-DD, inclusive (store source only, optional)",
                },
                "end": {
                    **_STRING_KINDS["date"],
                    "description": "Last trade date YYYY-MM-DD, inclusive (store source only, optional)",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "sync_flex_archive",
        "capabilities": frozenset({"DATABASE"}),
        "review": "not_required",
        "description": (
            "Download all Flex XML files from the 'account_data/' Google Drive subfolder "
            "and import them into the local SQLite trade store. Use for historical backfill: "
            "upload year-by-year XML files to Drive first, then run this once. "
            "Duplicates are handled automatically. Runs check_flex_coverage at the end."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "import_flex_file",
        "capabilities": frozenset({"LOCAL_IO", "DATABASE"}),
        "review": "not_required",
        "description": (
            "Import a locally downloaded IBKR Flex XML file into the SQLite trade store. "
            "Use for historical backfill: download year-by-year XMLs from the IBKR website "
            "(Performance & Reports → Flex Queries → Run with custom date range), save each "
            "file to ~/.ibkr_core/flex_archive/, then call this tool for each file. "
            "Duplicates are handled automatically (idempotent)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {**_STRING_KINDS["file_path"], "description": "Absolute path to the Flex XML file"},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "check_flex_coverage",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Report the trade activity date range from the local SQLite store: "
            "oldest trade, newest trade, total record count, and periods of 45+ calendar days "
            "with no recorded executions (which may reflect genuine inactivity or missing imports — "
            "use verify_flex_import to distinguish). Does not verify completeness against source."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "verify_flex_import",
        "capabilities": frozenset({"DATABASE"}),
        "review": "not_required",
        "description": (
            "Verify Flex import completeness by comparing source XML archives in Google Drive "
            "account_data/ against the Flex dataset in the local store — the statements every other "
            "tool reads. For each XML file, extracts all tradeIDs and checks whether the dataset "
            "holds them. Reports per-file counts (XML records vs dataset matches) and an aggregate "
            "summary. A missing tradeID means that execution was not imported. "
            "Does not touch the trade data. It does write to the import manifest (flex_import_log): a first-encounter entry, and verified_at on each successful check."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "sync_flex_trades",
        "capabilities": frozenset({"NETWORK", "GOOGLE_DRIVE", "DATABASE"}),
        "review": "not_required",
        "description": (
            "Fetch the full historical trade history from IBKR Flex Web Service and store it in "
            "the local SQLite database and Google Drive cache. Requires IBKR_FLEX_TOKEN and "
            "IBKR_FLEX_QUERY_ID to be configured. Run this once or daily to keep historical "
            "trade data current beyond the 6-day API limit. After the pull it re-checks the "
            "dataset, and backs store.db up to Google Drive when the pull changed it and Drive is "
            "configured; the result says both."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "account_id": {
                    **_STRING_KINDS["account_id"],
                    "description": "IBKR account ID (optional — resolved automatically if omitted)",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_live_orders",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Get ALL non-terminal orders for the account regardless of origin — "
            "includes orders placed via IBKR mobile, TWS, web portal, or ClaudIA staging. "
            "Uses the account-scoped endpoint which returns every working order on the account. "
            "An order's origin says where it was placed, not whether it can be changed: orders "
            "placed on IBKR Mobile were modified and cancelled through this API (measured "
            "2026-11-12). Whether a given order can be cancelled or modified is IBKR's own answer, "
            "per order: get_order_status's cannot_cancel_order and order_not_editable flags — read "
            "them before telling the user an order cannot be changed, and never infer it from the "
            "origin. Never skip or silently omit externally-placed orders. Always flag their origin "
            "when it differs from ClaudIA staging. "
            "A bracket child carries no reference of its own: its origin is its parent's, read "
            "through parentId, and its line says 'attached child of order N'; a child whose parent "
            "is not in the list reads 'origin not determinable' — then get_order_status's "
            "cannot_cancel_order flag is the authority, not this label. "
            "Each line quotes IBKR's own description of the order, which states its time in force "
            "in words (', Day', ', GTC'); for the typed value use get_order_status."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "diagnose_orders",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Return the raw unfiltered IBKR orders API response for debugging. "
            "Use when get_live_orders returns empty but the user believes they have open orders. "
            "Shows ALL orders regardless of status, plus the raw response shape, "
            "so you can identify whether orders are present but filtered, or genuinely absent."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "get_ledger",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Get cash balance and ledger information broken out per currency for "
            "the IBKR account — differs from get_account_summary's single "
            "aggregate figure."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "get_allocation",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Get portfolio allocation breakdown by asset class, industry, and "
            "category (aggregated percentages, not per-position detail — for "
            "individual holdings use get_positions)."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "get_pa_periods",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": "Get the list of valid period strings for get_pa_performance queries. Call this first if unsure which period to use.",
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "get_pa_performance",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Get portfolio NAV performance from IBKR Portfolio Analyst. Use "
            "get_pa_periods first to discover valid period strings. Returns your "
            "actual account's NAV performance — not a price-return backtest; for "
            "those use get_analytics or run_backtest."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "period": {
                    **_STRING_KINDS["short_code"],
                    "description": "Valid period string from get_pa_periods, e.g. '1D', '7D', 'MTD', '1M', 'YTD', '1Y'",
                },
            },
            "required": ["period"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_pa_transactions",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Get transaction history from IBKR Portfolio Analyst for one symbol "
            "(all origins: mobile, TWS, API — not session-scoped). IBKR only "
            "supports one instrument per call."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {**_STRING_KINDS["symbol"], "description": "Ticker symbol to fetch transactions for"},
                "sec_type": {
                    **_STRING_KINDS["sec_type"],
                    "description": "Security type for conid resolution: 'STK' (default), 'IND', 'BOND', 'FUT', or 'CASH'",
                },
                "currency": {
                    **_STRING_KINDS["currency"],
                    "description": "Currency code for the request (default 'USD')",
                },
                "days": {
                    "type": "integer",
                    "description": "Optional lookback window in days; omit for IBKR's default range",
                },
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_contract_info",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Get full contract details for a symbol (conid, exchange, currency, "
            "trading hours, etc.) — resolves the conid internally, so you don't "
            "need search_contract first. Supports STK, IND, BOND, and FUT "
            "(front-month); does not support CASH (FX) or OPT."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {**_STRING_KINDS["symbol"], "description": "Ticker symbol"},
                "sec_type": {
                    **_STRING_KINDS["sec_type"],
                    "description": "Security type: STK, IND, BOND, or FUT (default STK)",
                    "default": "STK",
                },
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_option_chain",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Get the option chain for an underlying symbol: all available expiry months "
            "plus call and put strike prices for one month (default: nearest expiry). "
            "Uses IBKR's documented secdef/search → secdef/strikes flow. Returns strikes "
            "only — not per-contract conids or greeks."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {**_STRING_KINDS["symbol"], "description": "Underlying ticker, e.g. AAPL"},
                "month": {
                    **_STRING_KINDS["option_month"],
                    "description": "Expiry month as 3-letter month + 2-digit year, e.g. 'JAN26' (default: nearest expiry; the response's 'months' field lists all)",
                },
                "exchange": {**_STRING_KINDS["exchange"], "default": "SMART"},
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
    },
    {
        "name": "run_scanner",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Run an IBKR market scanner to find instruments matching criteria "
            "(stocks by default; set instrument + location_code together for "
            "other types, e.g. FUT). "
            "Common scan_code values: 'TOP_PERC_GAIN', 'TOP_PERC_LOSE', 'MOST_ACTIVE', "
            "'HIGH_VS_13W_HL', 'LOW_VS_13W_HL', 'NEAR_52W_HL'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "scan_code": {**_STRING_KINDS["ib_code"], "description": "Scanner type, e.g. 'TOP_PERC_GAIN'"},
                "instrument": {**_STRING_KINDS["ib_code"], "description": "e.g. 'STK', 'FUT'", "default": "STK"},
                "location_code": {
                    **_STRING_KINDS["ib_code"],
                    "description": (
                        "Defaults to 'STK.US.MAJOR' — override this when instrument "
                        "isn't STK, or it silently scans US equities regardless of "
                        "the instrument setting (e.g. use 'FUT.US' for US futures)."
                    ),
                    "default": "STK.US.MAJOR",
                },
                "max_results": {"type": "integer", "default": 25},
            },
            "required": ["scan_code"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_notifications",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Retrieve IBKR system notifications (FYI messages — e.g. dividend, "
            "margin, or account notices) and their unread count. Not the same as "
            "price alerts — use get_alerts for those."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "max_results": {"type": "integer", "default": 10},
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "add_indicators",
        "capabilities": frozenset({"COMPUTE"}),
        "review": "not_required",
        "description": (
            "Load cached market data and compute technical indicators on its last bar, with "
            "TradingView's settings. Moving averages (ma_periods, ma_type, source, offset) and "
            "Bollinger bands (band_period, band_stds, ma_type as the 'Basis MA Type', source, "
            "offset) are labelled as TradingView's chart legend labels them — 'SMA 200 hl2', "
            "'BB 200 SMA hl2 2' — followed by where the last bar's close sits against the bands' "
            "basis, in the bands' standard deviations. Then RSI(14) and MACD(12,26,9) on "
            "oscillator_source, ATR(14), VWAP (intraday bars only), the Fast Stochastic (14,3), "
            "Williams %R (14) and Volume Ratio (20). "
            "Every line names the settings it was computed with, and a setting you leave out is "
            "printed as '(by default)': the averages and bands read hl2 = (high + low)/2 by "
            "default, RSI and MACD read close. Say which source a figure is on when you quote it. "
            "Fetch a period longer than your longest length: an average needs its full length in "
            "bars (a 200-bar average on 126 bars prints 'n/a' with both counts), and EMA, SMMA, RSI, "
            "MACD and ATR are less exact near the start of the data — nothing is fetched behind the "
            "scenes. Not offered: MACD's two MA types, RSI's smoothing and divergence, and a "
            "timeframe other than the cached bars'. Report each line as printed, '(over N bars)' "
            "included: the bar count is part of the value of an EMA or SMMA, which depends on how "
            "much history it was computed over. The result states the last bar's values and nothing "
            "else — no line carries a slope, trend or direction, so do not add one."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {
                    **_STRING_KINDS["cache_symbol"],
                    "description": "The symbol fetch_market_data reported — a ticker (AAPL) or, for a future, the contract's own symbol (ESZ6), never the root",
                },
                "timeframe": {**_STRING_KINDS["short_code"], "description": "e.g. '1D'"},
                "period": {**_STRING_KINDS["short_code"], "description": "e.g. '1Y'"},
                "end": {**_STRING_KINDS["date"], "description": "End date YYYY-MM-DD"},
                "outside_rth": {
                    "type": "boolean",
                    "description": "The hours the cached series covers, as fetch_market_data reported: false = regular trading hours (default), true = all hours",
                },
                "source": {
                    "type": "string",
                    "enum": list(_indicators.SOURCES),
                    "description": (
                        "Price source of the moving averages and the Bollinger bands — TradingView's "
                        "'Source': hl2 = (high + low)/2, hlc3 = (high + low + close)/3, ohlc4 = "
                        "(open + high + low + close)/4, hlcc4 = (high + low + close + close)/4. "
                        "Default hl2, stated on the result (TradingView's own default is close)"
                    ),
                },
                "oscillator_source": {
                    "type": "string",
                    "enum": list(_indicators.SOURCES),
                    "description": (
                        "Price source of RSI and MACD, same eight names. Default close — the price "
                        "both are defined on, and TradingView's default"
                    ),
                },
                "ma_type": {
                    "type": "string",
                    "enum": list(_indicators.MA_TYPES),
                    "description": (
                        "Type of the moving averages and of the bands' basis — TradingView's 'Basis "
                        "MA Type'. On the bands it moves the basis line only; the deviation stays "
                        "the population standard deviation of the source. VWMA weighs by IBKR's "
                        "filtered volume. Default SMA"
                    ),
                },
                "ma_periods": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "Lengths of the moving averages to report, in bars, e.g. [25, 50, 100, 200]. None by default",
                },
                "band_period": {
                    "type": "integer",
                    "description": "Bollinger bands 'Length', in bars. Default 20",
                },
                "band_stds": {
                    "type": "array",
                    "items": {"type": "number"},
                    "description": "Bollinger bands 'StdDev' — one band pair per value, e.g. [1, 2, 2.5]. Default [2]",
                },
                "offset": {
                    "type": "integer",
                    "description": (
                        "TradingView's 'Offset' for the averages and bands, in bars. The values are "
                        "unchanged; a positive offset draws the line that many bars to the right, so "
                        "the last bar shows the value computed that many bars earlier, and a negative "
                        "one draws it to the left, so nothing sits on the last bar. Default 0"
                    ),
                },
            },
            "required": ["symbol", "timeframe", "period", "end"],
            "additionalProperties": False,
        },
    },
    {
        "name": "run_backtest",
        "capabilities": frozenset({"SANDBOX_EXECUTION", "DATABASE"}),
        "review": "not_required",
        "description": (
            "Execute a Python strategy in a sandboxed environment against cached market data. "
            "Strategy code receives a pandas DataFrame `df` with OHLCV columns and must set "
            "df['signal'] = 1 (long), 0 (flat), or -1 (short). "
            "Returns Sharpe ratio, total return, max drawdown, trade count, and win rate."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "maxLength": _MAX_CODE_LEN, "description": "Python strategy code string"},
                "symbol": {
                    **_STRING_KINDS["cache_symbol"],
                    "description": "The symbol fetch_market_data reported — a ticker (AAPL) or, for a future, the contract's own symbol (ESZ6), never the root",
                },
                "timeframe": {**_STRING_KINDS["short_code"], "description": "e.g. '1D'"},
                "period": {**_STRING_KINDS["short_code"], "description": "e.g. '1Y'"},
                "end": {**_STRING_KINDS["date"], "description": "End date YYYY-MM-DD"},
                "outside_rth": {
                    "type": "boolean",
                    "description": "The hours the cached series covers, as fetch_market_data reported: false = regular trading hours (default), true = all hours",
                },
                "strategy_name": {
                    "type": "string",
                    "maxLength": _NAME_MAX_LENGTH,
                    "description": "Human-readable name",
                    "default": "",
                },
            },
            "required": ["code", "symbol", "timeframe", "period", "end"],
            "additionalProperties": False,
        },
    },
    {
        "name": "generate_pinescript",
        "capabilities": frozenset({"COMPUTE"}),
        "review": "not_required",
        "description": (
            "Generate a PineScript v5 script for TradingView. source='indicators' (default) "
            "emits an indicator study from a list of indicators; source='backtest' emits a "
            "strategy() script from the most recent stored run_backtest result for the symbol "
            "(real metrics in the header — always use this after run_backtest instead of "
            "writing PineScript by hand). Output pastes directly into the Pine Editor. "
            "In an indicator study every length and every price source is a TradingView input: "
            "the script opens on its defaults (source close) and the user changes them in the "
            "script's settings — e.g. Source to (H + L)/2 — so say that rather than rewriting "
            "the script."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {**_STRING_KINDS["symbol"], "description": "Ticker symbol"},
                "source": {
                    **_STRING_KINDS["ib_code"],
                    "description": "'indicators' (indicator study) or 'backtest' (strategy script from the latest stored run_backtest result)",
                    "default": "indicators",
                },
                "indicators": {
                    "type": "array",
                    "items": {**_STRING_KINDS["ib_code"]},
                    "description": "For source='indicators': list of indicators: 'rsi', 'macd', 'bollinger_bands', 'ema', 'sma', 'atr'",
                },
                "strategy_name": {
                    "type": "string",
                    "maxLength": _NAME_MAX_LENGTH,
                    "description": "Script name; for source='backtest' also filters which stored run to use (default: most recent for the symbol)",
                    "default": "",
                },
                "timeframe": {
                    **_STRING_KINDS["short_code"],
                    "description": "For source='backtest': cache timeframe of the backtested bars (for chart-timeframe inference; optional)",
                },
                "period": {
                    **_STRING_KINDS["short_code"],
                    "description": "For source='backtest': cache period key (optional)",
                },
                "end": {**_STRING_KINDS["date"], "description": "For source='backtest': cache end-date key (optional)"},
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_analytics",
        "capabilities": frozenset({"COMPUTE"}),
        "review": "not_required",
        "description": (
            "Compute full portfolio/strategy analytics on cached OHLCV data: "
            "Sharpe ratio, Sortino ratio, Calmar ratio, CAGR, max drawdown, and drawdown duration. "
            "Annualized metrics scale automatically with the bar timeframe (IBKR bar notation, "
            "e.g. '5min'/'1h'/'1d'; intraday assumes the US equity 6.5h session). "
            "NOTE: computed from cached price history (close-to-close returns) for one "
            "symbol — not your actual account trades or P&L. For real account "
            "performance use get_pa_performance; for a rule-based trading strategy's "
            "backtested metrics use run_backtest."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {
                    **_STRING_KINDS["cache_symbol"],
                    "description": "The symbol fetch_market_data reported — a ticker (AAPL) or, for a future, the contract's own symbol (ESZ6), never the root",
                },
                "timeframe": {**_STRING_KINDS["short_code"], "description": "e.g. '1D'"},
                "period": {**_STRING_KINDS["short_code"], "description": "e.g. '1Y'"},
                "end": {**_STRING_KINDS["date"], "description": "End date YYYY-MM-DD"},
                "outside_rth": {
                    "type": "boolean",
                    "description": "The hours the cached series covers, as fetch_market_data reported: false = regular trading hours (default), true = all hours",
                },
            },
            "required": ["symbol", "timeframe", "period", "end"],
            "additionalProperties": False,
        },
    },
    {
        "name": "preview_order",
        "capabilities": frozenset({"ORDER_PREVIEW"}),
        "review": "not_required",
        "description": (
            "Preview an order using IBKR's whatif endpoint — returns estimated cost, "
            "commission, margin impact, and buying power effect WITHOUT placing the order. "
            "Use this before proposing a trade to verify feasibility and cost. Pass the time in "
            "force of the order you will propose (tif): the preview is for that order and states "
            "it; with none it is for a DAY order and says so. The result names the contract it "
            "priced — for a futures root, the front month it resolved to — with its conid."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {**_STRING_KINDS["symbol"], "description": "Ticker symbol, e.g. AAPL"},
                "action": {**_STRING_KINDS["ib_code"], "description": "'BUY' or 'SELL'"},
                "quantity": {
                    "type": "number",
                    "description": (
                        "Number of shares or contracts. A fraction (e.g. 1000.5) is previewed as given, exactly as "
                        "it will be proposed; IBKR accepts or refuses it itself — the contract's rules "
                        "(fraqTypes / fraqInt) and the account's fractional permission both apply."
                    ),
                },
                "order_type": {
                    **_STRING_KINDS["ib_code"],
                    "description": "'MKT', 'LMT', 'STP' (stop-market), 'STOP_LIMIT', or 'MIDPRICE'. Trailing types (TRAIL/TRAILLMT) are not supported by this tool.",
                    "default": "MKT",
                },
                "limit_price": {
                    "type": "number",
                    "description": "Limit price (required for order_type='LMT' and 'STOP_LIMIT'; optional price cap for 'MIDPRICE')",
                },
                "stop_price": {
                    "type": "number",
                    "description": "Stop trigger price (required for order_type='STP' and 'STOP_LIMIT')",
                },
                "sec_type": {
                    **_STRING_KINDS["sec_type"],
                    "description": "Security type of the symbol: STK (default), IND, BOND, FUT (resolves front month), or CASH (FX pair like 'EUR.USD')",
                    "default": "STK",
                },
                "tif": {
                    "type": "string",
                    "enum": ["DAY", "GTC", "IOC", "OPG"],
                    "description": (
                        "Time in force of the order being previewed — the one you will propose. Omitted: "
                        "the preview is for a DAY order and says so. These four are the ones this tool "
                        "previews; GTD and the overnight values (OVT, OND) exist per contract and cannot "
                        "be previewed here"
                    ),
                },
            },
            "required": ["symbol", "action", "quantity"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_pnl",
        # READ_ONLY is accurate despite the WebSocket in `_prime_pnl_subscription`,
        # and this note exists so the point is not re-raised (audit TOOL-09, 2026-09-16).
        # That touch is conditional (only when a cold gateway returns an empty upnl),
        # net-zero (connect -> subscribe_pnl -> unsubscribe_pnl -> disconnect leaves the
        # gateway exactly as it was), and best-effort (failure is logged, never raised).
        # NETWORK is reserved here for THIRD-PARTY services — only sync_flex_trades and
        # firecrawl_search hold it; all 24 READ_ONLY tools already talk to the local
        # gateway over HTTP. Removing the touch would restore a live-verified bug:
        # empty P&L on a fresh session (2026-07-17).
        "capabilities": frozenset({"READ_ONLY", "LOCAL_IO"}),
        "review": "not_required",
        "description": (
            "Get real-time daily and unrealized P&L for the IBKR account, one summary "
            "row per account/model partition — NOT broken down by position or symbol "
            "(IBKR's endpoint doesn't offer that). For per-position P&L use "
            "get_positions; for account totals (net liq, cash, buying power) use "
            "get_account_summary."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "search_contract",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Resolve a ticker to exactly ONE contract, with its currency. For STK it "
            "returns a single {conid, currency, exchange} — never a list to choose from. "
            "A bare ticker means the US listing: the SAME ticker trades on several "
            "exchanges in different currencies and can belong to different companies "
            "(IGV is a US ETF on BATS in USD, a Mexican listing on MEXI in MXN, and "
            "I GRANDI VIAGGI SPA on BVME). If the ticker is ambiguous or has no US "
            "listing, this returns a QUESTION naming every candidate and no conid — ask "
            "the user which market they mean, then call again with 'exchange'. Never "
            "guess, and never report a price before they answer. IND and BOND are not "
            "resolved this way: they return raw unranked matches from "
            "/iserver/secdef/search. For futures use get_futures; for FX use "
            "get_market_snapshot; for option strikes use get_option_chain."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {**_STRING_KINDS["symbol"], "description": "Ticker symbol, e.g. CL, AAPL, SPY"},
                "sec_type": {
                    **_STRING_KINDS["sec_type"],
                    "description": "Security type: STK, IND, or BOND (default: STK) — the only values /iserver/secdef/search supports. For futures use get_futures; for FX use get_market_snapshot; for option strikes use get_option_chain.",
                },
                "exchange": {
                    **_STRING_KINDS["exchange"],
                    "description": "STK only. Exchange code that pins the listing (e.g. 'BATS', 'MEXI', 'LSE'). Omit for the US listing. Use this to answer the tool's own ambiguity question — never to override a resolved US listing the user did not ask to change.",
                },
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_futures",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Look up futures contracts for one or more symbols. "
            "Returns available expiry months, conids, and exchange info, sorted by expiry per "
            "root symbol; the earliest row carries front_month: true, and that row also "
            "carries _contract — the resolved contract in IBKR's own terms (local_symbol "
            "such as ESU6, month, expires, name, multiplier). Quote _contract; never derive "
            "a symbol from the month code. "
            "Useful for CL, ES, NQ, GC, and other futures."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbols": {
                    "type": "array",
                    "items": {**_STRING_KINDS["symbol"]},
                    "description": "List of root symbols, e.g. ['CL', 'ES']",
                },
            },
            "required": ["symbols"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_market_snapshot",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Get market data snapshot for one or more symbols. Each quote carries the "
            "price fields by name — last, bid, ask, high, low, change, change_pct, volume "
            "— plus _data_status "
            "('Live (Real-Time)' when subscribed, 'Delayed (15–20 min)' when not), "
            "_quote_time (timestamp in ET), and _currency (the ISO code this listing "
            "trades in, or 'UNKNOWN'). Always report all three to the user.\n\n"
            "Name the currency by its ISO code — 'USD 91.42' or '$91.42 USD' — never a "
            "bare '$91.42'. '$' is not a currency: USD, MXN, CAD, AUD, HKD and SGD all "
            "write prices with it, so a bare symbol is ambiguous rather than merely terse. "
            "This applies to USD exactly as much as to any other currency, and most of all "
            "there: the same ticker trades in different currencies on different venues "
            "(IGV is USD on BATS but MXN on MEXI), and a peso price reads as a perfectly "
            "plausible dollar one.\n\n"
            "Resolution by sec_type:\n"
            "- STK (default): equities and ETFs. For international listings, pass exchange "
            "  to select the right venue (e.g. exchange='AMS' for ASML on Euronext Amsterdam, "
            "  exchange='ETR' for SAP on Xetra, exchange='TSE' for Toyota on Tokyo SE, "
            "  exchange='HKEX' for HSBC on HK). Without exchange the US listing is selected. "
            "  When there is no US listing, or the requested exchange has none, the tool "
            "  returns the candidate listings with their company names and asks which is "
            "  meant. Put that question to the user; do NOT answer it yourself by re-calling "
            "  with an exchange of your own choosing. Listings under one ticker can be "
            "  different companies (IGV is the iShares ETF on BATS and I Grandi Viaggi SpA "
            "  on BVME), so choosing for the user can price the wrong issuer.\n"
            "- IND: indices (SPX, NDX, DAX, FTSE, N225). Use exchange for non-US indices.\n"
            "- FUT: futures by root symbol. Front-month contract is selected automatically "
            "  from /trsrv/futures (e.g. ES, NQ, CL, GC, ZC, ZN, 6E). Do NOT pass expiry "
            "  in the symbol — use root symbol only.\n"
            "- CASH: FX spot pairs. Pass the pair as 'EUR.USD', 'USD.JPY', 'GBP.USD', etc. "
            "  (base.quote format). IBKR routes FX via IDEALPRO.\n"
            "- BOND: bonds via IBKR bond search. Specify CUSIP or issuer symbol.\n"
            "- OPT: options require a prior search_contract + secdef/info flow to resolve "
            "  the option conid. Call search_contract first, then get_market_snapshot with "
            "  the resolved conid directly (not ticker)."
            "\n\nFor sec_type FUT each quote also carries _contract — the resolved contract "
            "in IBKR's own terms: local_symbol (e.g. ESU6), month (e.g. SEP26), expires, "
            "name, multiplier. A bare root symbol always means the front month; name the "
            "contract by its local_symbol when you report it, and never rank months by "
            "anything you have not quoted."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbols": {
                    "type": "array",
                    "items": {**_STRING_KINDS["symbol"]},
                    "description": (
                        "Ticker symbols. For FX: 'EUR.USD' format. "
                        "For FUT: root symbol only ('ES', not 'ESH25'). "
                        "For international STK: ticker as listed on the exchange."
                    ),
                },
                "sec_type": {
                    **_STRING_KINDS["sec_type"],
                    "description": "Security type: STK (default), IND, FUT, CASH, BOND",
                },
                "exchange": {
                    **_STRING_KINDS["exchange"],
                    "description": (
                        "Optional. Filter to a specific exchange listing for STK/IND. "
                        "IBKR exchange codes: AMS (Euronext Amsterdam), ETR (Xetra), "
                        "LSE (London), TSE (Tokyo), HKEX (Hong Kong), ASX (Sydney), "
                        "TSX (Toronto), BVSP (Brazil), NSE (India). "
                        "Omit for US equities (SMART routing used)."
                    ),
                },
            },
            "required": ["symbols"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_trading_schedule",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": (
            "Get the trading schedule for a symbol: per-venue sessions and trading times "
            "for roughly the next month, with the exchange timezone. Useful for futures "
            "(e.g. CL on NYMEX) and equities. Leave exchange unset to get every venue — "
            "do NOT pass SMART, which is an order router with no published hours and "
            "returns nothing."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {**_STRING_KINDS["symbol"], "description": "Ticker symbol, e.g. CL, AAPL"},
                "asset_class": {
                    **_STRING_KINDS["sec_type"],
                    "description": "Asset class: STK, FUT, OPT, FX (default: STK)",
                },
                "exchange": {
                    **_STRING_KINDS["exchange"],
                    "description": (
                        "Optional venue, e.g. NYMEX, ISLAND. Omit for all venues "
                        "(the fullest answer). SMART returns nothing."
                    ),
                },
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_alerts",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": "List all IBKR price alerts configured on the account.",
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "create_price_alert",
        "capabilities": frozenset({"ACCOUNT_STATE"}),
        "review": "not_required",
        "description": (
            "Create a native IBKR price alert for a symbol. "
            "The alert fires server-side (even when the app is closed) when the price "
            "crosses the threshold. Use '>=' for above and '<=' for below. "
            "CURRENTLY BLOCKED UPSTREAM: creating an alert is not possible through the Client "
            "Portal Gateway as published — it refuses any request body carrying '>=' or '<=' "
            "before IBKR sees it, and IBKR's own engine refuses every other operator (measured "
            "2026-09-16). The call returns that explanation instead of an alert: tell the user, "
            "and do not retry with another operator. Listing, deleting and toggling existing "
            "alerts work."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {
                    **_STRING_KINDS["symbol"],
                    "description": "Ticker symbol, e.g. AAPL, CL, or 'EUR.USD' for CASH",
                },
                "sec_type": {
                    **_STRING_KINDS["sec_type"],
                    "description": (
                        "Security type: STK, IND, or BOND (default: STK) — resolved via "
                        "contract search; FUT — resolved to the front-month contract; "
                        "CASH — FX pair, symbol must be 'BASE.QUOTE' e.g. 'EUR.USD'. "
                        "OPT is not supported (options need a strike/expiry, not just a symbol)."
                    ),
                },
                "operator": {
                    "type": "string",
                    "enum": [">=", "<="],
                    "description": "'>=' triggers when price reaches or exceeds threshold; '<=' when it falls to or below",
                },
                "price": {"type": "number", "description": "Price threshold"},
                "tif": {
                    "type": "string",
                    "enum": ["GTC", "GTD"],
                    "description": (
                        "Time in force: 'GTC' (good till cancelled, default) or 'GTD' (good till date, "
                        "which requires expire_time). These are the only two values IBKR documents; the "
                        "schema offered 'DAY' until 2026-09-16, which appears in no IBKR alert page."
                    ),
                },
                "expire_time": {
                    **_STRING_KINDS["alert_time"],
                    "description": (
                        "Required when tif is 'GTD': when the alert terminates if never triggered. "
                        "Format 'YYYYMMDD-HH:mm:ss', e.g. '20270101-12:00:00'. Ignored for GTC."
                    ),
                },
                "outside_rth": {
                    "type": "boolean",
                    "description": "If true, alert also monitors extended hours (pre-market and after-hours). Default false (regular hours only). Useful for earnings.",
                },
                "name": {
                    "type": "string",
                    "maxLength": _NAME_MAX_LENGTH,
                    "description": "Human-readable alert name (default: auto-generated from symbol and price)",
                },
                "repeat": {
                    "type": "boolean",
                    "description": "Whether to repeat the alert after it fires (default: false)",
                },
            },
            "required": ["symbol", "operator", "price"],
            "additionalProperties": False,
        },
    },
    {
        "name": "delete_alert",
        "capabilities": frozenset({"ACCOUNT_STATE"}),
        "review": "not_required",
        "description": "Delete an IBKR price alert by its alert ID. Use get_alerts first to find the ID.",
        "input_schema": {
            "type": "object",
            "properties": {
                "alert_id": {**_STRING_KINDS["numeric_id"], "description": "Alert ID from get_alerts"},
            },
            "required": ["alert_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "activate_alert",
        "capabilities": frozenset({"ACCOUNT_STATE"}),
        "review": "not_required",
        "description": "Activate or deactivate an existing IBKR price alert without deleting it.",
        "input_schema": {
            "type": "object",
            "properties": {
                "alert_id": {**_STRING_KINDS["numeric_id"], "description": "Alert ID from get_alerts"},
                "activate": {
                    "type": "boolean",
                    "description": "true to activate, false to deactivate (default: true)",
                },
            },
            "required": ["alert_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "modify_price_alert",
        "capabilities": frozenset({"ACCOUNT_STATE"}),
        "review": "not_required",
        "description": (
            "Modify an existing IBKR price alert. Fetches the current alert by ID and "
            "applies only the fields you provide, leaving others unchanged. "
            "Use get_alerts first to find the alert ID. "
            "CURRENTLY BLOCKED UPSTREAM: modifying an alert is not possible through the Client "
            "Portal Gateway as published, for the same reason as create_price_alert; the call "
            "returns that explanation instead of a confirmation — tell the user, do not retry."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "alert_id": {**_STRING_KINDS["numeric_id"], "description": "Alert ID from get_alerts"},
                "price": {"type": "number", "description": "New price threshold"},
                "operator": {
                    "type": "string",
                    "enum": [">=", "<="],
                    "description": "New operator: '>=' (above) or '<=' (below)",
                },
                "tif": {
                    "type": "string",
                    "enum": ["GTC", "GTD"],
                    "description": (
                        "New time in force: 'GTC' or 'GTD' (good till date, which requires expire_time "
                        "unless the alert already carries one). IBKR documents no 'DAY' — this tool "
                        "offered it until 2026-09-17 while create_price_alert had been corrected on "
                        "2026-09-16 (TOOL-R3)."
                    ),
                },
                "expire_time": {
                    **_STRING_KINDS["alert_time"],
                    "description": (
                        "Required when tif becomes 'GTD' and the alert has no expiry yet: when the alert "
                        "terminates if never triggered. Format 'YYYYMMDD-HH:mm:ss'."
                    ),
                },
                "outside_rth": {
                    "type": "boolean",
                    "description": "New session scope: true = extended hours, false = regular hours only",
                },
                "name": {"type": "string", "maxLength": _NAME_MAX_LENGTH, "description": "New alert name"},
            },
            "required": ["alert_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_watchlists",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": "List all IBKR watchlists and their contents.",
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "get_order_status",
        "capabilities": frozenset({"READ_ONLY"}),
        "review": "not_required",
        "description": "Get the status and details of a specific order by its order ID.",
        "input_schema": {
            "type": "object",
            "properties": {
                "order_id": {**_STRING_KINDS["numeric_id"], "description": "IBKR order ID"},
            },
            "required": ["order_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "delete_cache",
        "capabilities": frozenset({"GOOGLE_DRIVE"}),
        "review": "required",
        "description": (
            "Delete a specific dataset from the Google Drive cache. "
            "Use when cached data is stale and needs to be re-fetched."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {
                    **_STRING_KINDS["cache_symbol"],
                    "description": "The cached symbol — a ticker (AAPL) or a futures contract's own symbol (ESZ6)",
                },
                "timeframe": {**_STRING_KINDS["short_code"], "description": "Bar size, e.g. 1D, 1H"},
                "period": {**_STRING_KINDS["short_code"], "description": "Lookback period, e.g. 1Y, 6M"},
                "end": {**_STRING_KINDS["date"], "description": "End date YYYY-MM-DD"},
                "outside_rth": {
                    "type": "boolean",
                    "description": "The hours of the entry to delete: false = regular trading hours (default), true = all hours",
                },
            },
            "required": ["symbol", "timeframe", "period", "end"],
            "additionalProperties": False,
        },
    },
    {
        "name": "firecrawl_search",
        "capabilities": frozenset({"NETWORK", "GOOGLE_DRIVE"}),
        "review": "not_required",
        "description": (
            "Search the web using Firecrawl and return where to look: each result's URL, title and a ~400-character snippet — NOT full page text. Call fetch_page on a result to read it. "
            "Use for research, news, or fetching technical documentation. "
            "Optionally saves a Drive snapshot under web_docs/searches/ for later reference. "
            "Requires FIRECRAWL_API_KEY to be set."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "maxLength": _QUERY_MAX_LENGTH,
                    "description": "Search query",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max results to return (1-10, default 5)",
                    "default": 5,
                },
                "save_to_drive": {
                    "type": "boolean",
                    "description": "If true, save a markdown snapshot to Drive (default false)",
                    "default": False,
                },
                "wait_for_ms": {
                    "type": "integer",
                    "description": (
                        "Advanced: milliseconds to wait for JavaScript rendering before "
                        "extracting. Try 3000 on a site whose content arrives via JavaScript "
                        "and came back empty. Omitted from the request when unset."
                    ),
                },
                "proxy": {
                    "type": "string",
                    "enum": ["basic", "enhanced", "auto"],
                    "description": (
                        "Advanced: Firecrawl proxy mode. 'basic' costs 1 credit, 'enhanced' "
                        "up to 5, 'auto' retries with enhanced only if basic fails. Try 'auto' "
                        "on a site that blocks automated clients. Omitted when unset."
                    ),
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "crawl_site",
        "capabilities": frozenset({"WEB_FETCH", "LOCAL_IO", "GOOGLE_DRIVE"}),
        "review": "not_required",
        "description": (
            "Archive a website to Drive: crawl from a root URL with a real browser and "
            "save every page under web_docs/{url-slug}/. Free — the local browser, no "
            "credits. Use for capturing reference documentation you want to keep. "
            "Works on sites behind a login when a profile has been saved for that domain. "
            "Reuses a Drive copy less than 48h old unless force_refresh is true. "
            "To read ONE page use fetch_page; to find which page you want use search_site."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {
                    **_STRING_KINDS["url"],
                    "description": "Root URL to crawl from (public http/https only)",
                },
                "max_pages": {
                    "type": "integer",
                    "description": "Maximum pages to fetch (1-100, default 25). Roughly 1.2s per page.",
                    "default": 25,
                },
                "max_depth": {
                    "type": "integer",
                    "description": "Link-hops from the root (0-5, default 2). 0 fetches only the root page.",
                    "default": 2,
                },
                "force_refresh": {
                    "type": "boolean",
                    "description": "Re-crawl even if a Drive copy under 48h old exists (default false)",
                    "default": False,
                },
            },
            "required": ["url"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_site",
        "capabilities": frozenset({"WEB_FETCH"}),
        "review": "not_required",
        "description": (
            "Search WITHIN one website: give a domain and a query, get back that site's "
            "most relevant page URLs, ranked. Free — it reads the site's sitemap and the "
            "public Common Crawl index, and uses no API key and no credits. "
            "Use it when you know WHICH site holds the answer but not which page: "
            "'find the deep-crawling page on docs.crawl4ai.com'. "
            "It returns URLs and titles, not page text — follow it with fetch_page on the "
            "result you want to read. "
            "For a query with no site in mind, use firecrawl_search instead; this tool "
            "cannot see beyond the one domain you name."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "domain": {
                    **_STRING_KINDS["host"],
                    "description": "Bare hostname to search, e.g. 'docs.crawl4ai.com' (no scheme, no path)",
                },
                "query": {
                    "type": "string",
                    "maxLength": _QUERY_MAX_LENGTH,
                    "description": "What to look for on that site. Must be non-empty.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max matches to return (1-50, default 10)",
                    "default": 10,
                },
                "source": {
                    "type": "string",
                    "enum": ["sitemap", "cc", "sitemap+cc"],
                    "description": (
                        "Where to discover URLs. 'sitemap' is fastest and official, 'cc' is the "
                        "Common Crawl index, 'sitemap+cc' (default) is the most complete."
                    ),
                },
            },
            "required": ["domain", "query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "fetch_page",
        "capabilities": frozenset({"WEB_FETCH", "LOCAL_IO"}),
        "review": "not_required",
        "description": (
            "Fetch ONE web page with a real browser and return it as markdown. "
            "Use for JavaScript-heavy sites that come back empty or truncated, and for "
            "paywalled sites where a login profile has been saved for that domain — those "
            "return the full article instead of the subscription stub. "
            "Some publishers (wsj.com confirmed) block automated browsers outright and "
            "return about 1 byte no matter what; a saved login does not change that, so "
            "report the block rather than retrying or claiming the page was read. "
            "A page that comes back as a 'Security Verification' or captcha challenge is "
            "that same kind of block — report it, do not retry. "
            "To archive a whole site use crawl_site; to find pages when you have no URL yet "
            "use search_site (one domain) or firecrawl_search (the whole web). "
            "Needs the local browser (the [scraper] extra); reports that if it is missing."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {
                    **_STRING_KINDS["url"],
                    "description": "Page URL to fetch (public http/https only)",
                },
            },
            "required": ["url"],
            "additionalProperties": False,
        },
    },
]


#: The keys of a definition that are this package's metadata, not the API's: what a tool may
#: touch, and whether it waits for the host's approver. Neither is shown to the model.
_PACKAGE_KEYS: frozenset[str] = frozenset({"capabilities", "review"})


def public_tool_schema(tool: dict[str, Any]) -> dict[str, Any]:
    """The schema as the model sees it: `capabilities` and `review` are this package's metadata,
    not the API's — the Anthropic tool schema rejects unknown keys, and the model is shown the
    minimal fields (OWASP MCP guide matrix § 2)."""
    return {k: v for k, v in tool.items() if k not in _PACKAGE_KEYS}


#: `review` on a definition: this exact value lets a tool run without the host's approver. Any
#: other value, and a definition without the key, requires review: the declaration fails closed
#: (OWASP AI Agent Security Cheat Sheet, "Only explicitly low-risk tools skip review").
_REVIEW_NOT_REQUIRED = "not_required"


def _requires_review(tool: Mapping[str, Any]) -> bool:
    """Whether a call of `tool` waits for the host's approver; True unless it says exactly not."""
    return tool.get("review") != _REVIEW_NOT_REQUIRED


#: Tool name → its definition, the same dict object, so `execute()` reads a tool's declaration at
#: call time.
_DEFINITIONS_BY_NAME: dict[str, dict[str, Any]] = {str(t["name"]): t for t in TOOL_DEFINITIONS}

#: Every toolkit tool's name: what `ClaudeToolkit(tools=None)` offers, and what `tools=` may name.
_TOOL_NAMES: frozenset[str] = frozenset(_DEFINITIONS_BY_NAME)
#: The audit decision for a known tool the toolkit does not offer, and the text it returns.
_NOT_OFFERED = "not_offered"
_NOT_OFFERED_TEXT = "Tool '{name}' is not offered here: refused. Nothing ran."

#: The audit decision for a call over the tool-call limit (`rate_limiter.ToolCallLimit`), and the
#: text it returns. The MCP server's local branch returns the same.
_RATE_LIMITED = "rate_limited"
_RATE_LIMITED_TEXT = (
    f"Refused: the limit is {TOOL_CALL_LIMIT} tool calls in {TOOL_CALL_WINDOW_S:g} seconds, and it is reached."
    " Wait a little, then try again. Nothing ran."
)

#: The two callers `execute()` accepts. The label is the caller's own and the package does not
#: verify it: an approver must not treat `host` as authority (SECURITY.md § Audit Record).
_ACTORS: frozenset[str] = frozenset({"model", "host"})
_INVALID_ACTOR_TEXT = "Refused: a tool call's actor must be 'model' or 'host'. Nothing ran."

#: The review step's audit decisions, and the text each refusal returns.
_REVIEW_NO_APPROVER = "review_no_approver"
_REVIEW_DENIED = "review_denied"
_REVIEW_ERROR = "review_error"
_REVIEW_REFUSALS: dict[str, str] = {
    _REVIEW_NO_APPROVER: "Tool '{name}' requires review, and this host set no approver: refused. Nothing ran.",
    _REVIEW_DENIED: "Tool '{name}' was not approved: refused. Nothing ran.",
    _REVIEW_ERROR: (
        "Tool '{name}' got no approval (the approver raised, or answered something other than True):"
        " refused. Nothing ran."
    ),
}
#: The extra field an approved call's audit record carries, and the none a call without review does.
_APPROVED: dict[str, str] = {"review": "approved"}
_NOT_REVIEWED: dict[str, str] = {}


#: `TOOL_DEFINITIONS` as handed to the Anthropic API, computed once — `ClaudeToolkit.tools`
#: is read on every request by the host app (review 2026-09-13).
PUBLIC_TOOL_DEFINITIONS: list[dict[str, Any]] = [public_tool_schema(t) for t in TOOL_DEFINITIONS]

#: Tool name → declared capabilities for the toolkit's own tools. The MCP server's two
#: server-local tools are declared beside their definitions in `mcp_server.py`.
TOOL_CAPABILITIES: dict[str, frozenset[str]] = {str(t["name"]): frozenset(t["capabilities"]) for t in TOOL_DEFINITIONS}


def tool_capabilities() -> dict[str, frozenset[str]]:
    """Tool name → declared capabilities for every toolkit tool (see `TOOL_CAPABILITIES`)."""
    return dict(TOOL_CAPABILITIES)


#: Tool name → a JSON Schema validator over its `input_schema`, built once at import the way the
#: MCP SDK builds one (`validator_for(schema)(schema)`, no format checker), so a call through
#: `ClaudeToolkit.execute` is held to the schema the model was shown exactly as a call over MCP is
#: (invariant 11; MCP specification, "Servers MUST: Validate all tool inputs").
_INPUT_VALIDATORS: dict[str, Any] = {
    str(t["name"]): validator_for(t["input_schema"])(t["input_schema"]) for t in TOOL_DEFINITIONS
}


def _input_refusal(name: str, args: Any) -> str | None:
    """The refusal for arguments that fail `name`'s schema, or None when they pass.

    The text is the MCP SDK's own ("Input validation error: " and the best-matching error's
    message), so a call refused on either path reads the same. The message can quote the value
    the model sent, so it passes the package's one redaction (invariant 6). A `pattern` failure
    also quotes the schema's pattern, the package's own text, which is kept whole: `redact_text`
    reads the `?` of its end anchor as a query string and would cut the format the model needs.
    """
    error = best_match(_INPUT_VALIDATORS[name].iter_errors(args))
    if error is None:
        return None
    if error.validator == "pattern":
        # jsonschema's own wording for this keyword, with only the quoted value redacted.
        return f"Input validation error: {redact_text(repr(error.instance))} does not match {error.validator_value!r}"
    return "Input validation error: " + redact_text(error.message)


def _safe_error(tool: str, exc: Exception) -> str:
    """Return a controlled error string that doesn't leak internal details to the LLM."""
    from ibkr_core_mcp.exceptions import (
        BacktestError,
        BacktestRuntimeError,
        BacktestSyntaxError,
        CacheError,
        ConfigError,
        DriveSignInRequiredError,
        FlexQueryError,
        HumanAuthError,
        IBKRAPIError,
        IBKRAuthError,
        IBKRRateLimitError,
        StoreError,
    )
    from ibkr_core_mcp.gdrive_auth import SIGN_IN_COMMAND

    if isinstance(exc, IBKRAuthError):
        return f"Tool '{tool}' failed: IBKR session not authenticated. Re-open the gateway and log in."
    if isinstance(exc, IBKRRateLimitError):
        if exc.status_code == 429:
            return (
                f"Tool '{tool}' failed: IBKR rate limit hit (HTTP 429). This IP is in IBKR's fifteen-minute penalty"
                " box for every endpoint. Usual cause: another process on this machine talking to the gateway —"
                " pacing is per process, the limit per IP — or this process sending a call the pacer warned was"
                " over the limit. Wait before retrying."
            )
        if exc.status_code == 503 and exc.detail:
            return (
                f"Tool '{tool}' failed: IBKR answered HTTP 503 — not a pacing violation, not retried."
                f' IBKR\'s message: "{exc.detail}".'
            )
        if exc.status_code == 503:
            return (
                f"Tool '{tool}' failed: IBKR gateway answered HTTP 503 repeatedly — unavailable, not a pacing"
                " violation. Check the gateway container is up and authenticated, then retry."
            )
        return f"Tool '{tool}' failed: IBKR rate limit hit. Wait before retrying."
    if isinstance(exc, IBKRAPIError):
        return f"Tool '{tool}' failed: IBKR gateway returned an error (HTTP {exc.status_code})."
    if isinstance(exc, DriveSignInRequiredError):
        return (
            f"Tool '{tool}' failed: Google Drive is not signed in on this machine. The operator runs"
            f" `{SIGN_IN_COMMAND}` in a terminal with this application's GDRIVE_* settings"
            " (`--env-file <path>` reads them from a .env) and signs in; then retry."
        )
    if isinstance(exc, CacheError):
        return f"Tool '{tool}' failed: Google Drive cache error. Check Drive credentials."
    if isinstance(exc, BacktestSyntaxError):
        return f"Tool '{tool}' failed: strategy has a syntax error."
    if isinstance(exc, BacktestRuntimeError):
        return f"Tool '{tool}' failed: strategy raised a runtime error."
    if isinstance(exc, BacktestError):
        return f"Tool '{tool}' failed: backtest error."
    if isinstance(exc, FlexQueryError):
        return f"Tool '{tool}' failed: Flex Web Service error. Check IBKR_FLEX_TOKEN and IBKR_FLEX_QUERY_ID, or retry — transient generation failures resolve automatically."
    if isinstance(exc, ConfigError):
        return f"Tool '{tool}' failed: configuration error. Check .env settings."
    if isinstance(exc, StoreError):
        return f"Tool '{tool}' failed: local store error. Check SQLite path and permissions."
    if isinstance(exc, HumanAuthError):
        return f"Tool '{tool}' failed: human authentication required (Touch ID or dialog cancelled)."
    if isinstance(exc, KeyError):
        return f"Tool '{tool}' failed: missing required input field."
    return f"Tool '{tool}' encountered an unexpected error."


def _iso_day(value: Any) -> date | None:
    """A `YYYY-MM-DD` tool argument as a date; None when the argument is absent or blank.

    Raises:
        ValueError: If the text is not an ISO date — the caller answers with the expected form.
    """
    if value is None or str(value).strip() == "":
        return None
    return date.fromisoformat(str(value).strip())


def _validate_account_id(account_id: str) -> str:
    """Raise ValueError if account_id is not a valid IBKR account ID format."""
    if not _ACCOUNT_ID_RE.match(account_id):
        raise ValueError(f"Invalid account ID format: {account_id!r}")
    return account_id


#: Rendered in place of a figure IBKR did not report. Deliberately not "$0.00":
#: zero is a real, actionable balance and must stay distinguishable from unknown.
_UNKNOWN_MONEY = "—"

#: How many watchlists `get_watchlists` fetches contents for. `/iserver/watchlists`
#: returns metadata only, so each list's symbols cost one extra call; a real account
#: carries ~36 lists (8 user-created + 28 IB-created), which would otherwise mean 37
#: sequential calls for one question. Lists past this bound are still shown — only the
#: symbol lookup stops, and the handler says how many it skipped rather than presenting
#: a truncated answer as complete.
_WATCHLIST_CONTENTS_LIMIT = 25


def _format_vwap(last: Any, timeframe: str, outside_rth: bool) -> str:
    """Render the VWAP line, or say why there is no VWAP to render.

    VWAP accumulates across one trading session. On daily or coarser bars each
    session holds a single bar, so `indicators.vwap` correctly returns that bar's
    typical price — a number that looks like a support level and is not one:

        "VWAP is not defined for daily, weekly, or monthly periods due to the nature
         of the calculation."
        https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-overlays/volume-weighted-average-price-vwap

    Before 2026-09-16 the indicator accumulated over the whole frame and this line
    printed, for a 1-year daily request, a volume-weighted average of the entire
    year labelled "VWAP". Saying "n/a" is the honest output.

    The session is the UTC calendar day of the bars — `indicators.vwap`'s default, and
    the only clock `add_all` offers. That is right for a regular-hours series: a US or
    European regular session sits inside one UTC day. It is wrong for an all-hours one. A
    CME session opens at 18:00 New York and crosses midnight UTC (DATA-R6, 2026-09-17: on
    ES minute bars the figure restarted mid-session), and a US stock's post-market runs to
    20:00 New York, past midnight UTC for the months New York is on standard time. This
    said "`fetch_market_data` never asks for `outsideRth`" until 2.2.0 made an all-hours
    series fetchable (2026-10-03), which made that wrong figure printable; an all-hours
    series now gets the reason instead (2026-10-05). `indicators.vwap` takes `tz` and
    `session_open` for a caller who knows the session; this tool does not guess one.

    Args:
        last: Final row of the indicator frame.
        timeframe: IBKR bar-size string the bars were loaded at.
        outside_rth: Whether the cached series covers all hours.

    Returns:
        A formatted price for regular-hours intraday bars, else the reason there is none.
    """
    if not _analytics.is_intraday_timeframe(timeframe):
        return f"n/a ({timeframe} bars — VWAP is an intraday, single-session measure)"
    if outside_rth:
        return "n/a (an all-hours session crosses the UTC day this VWAP restarts on — none is computed for an all-hours series)"
    value = last.get("vwap", float("nan"))
    return _or_na(f"{value:.2f}", [value])


def _money(v: float | None) -> str:
    """'$' + comma-grouped magnitude, sign only shown when negative (e.g. -$8,107.13).

    None renders as an em dash, not $0.00 — see _UNKNOWN_MONEY.
    """
    if v is None:
        return _UNKNOWN_MONEY
    sign = "-" if v < 0 else ""
    return f"{sign}${abs(v):,.2f}"


def _money_signed(v: float | None) -> str:
    """Like _money but always shows an explicit +/- sign — for P&L figures,
    where the sign is the point (e.g. +$461.56, -$8,107.13).

    None renders as an em dash, not +$0.00 — an unreported P&L is not a flat one.
    """
    if v is None:
        return _UNKNOWN_MONEY
    sign = "+" if v >= 0 else "-"
    return f"{sign}${abs(v):,.2f}"


_SIDE_MAP = {"B": "BUY", "S": "SELL", "BUY": "BUY", "SELL": "SELL"}


def _parse_live_trades(raw: list[Trade | dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Validate and normalise raw IBKR live trade records into store schema.

    Applies the checks `FlexQueryClient._parse_trades` applied to a statement's trades until
    2.2.0 removed it (review finding 2):
    - Skips records missing execution_id, symbol, side, or time.
    - Never falls back to a loop index for execution_id (would cause cross-call collisions).
    - Normalises side: B→BUY, S→SELL.
    - Applies abs() to commission (IBKR reports negative values).

    Accepts `Trade` models or the plain dicts `IBKRClient.get_trades` returns for a
    record that would not validate — both answer `.get()`, and this reads nothing else.

    Returns (parsed_records, skipped_count).
    """
    parsed: list[dict[str, Any]] = []
    skipped = 0
    for t in raw:
        execution_id = (t.get("execution_id") or t.get("execId") or "").strip()
        symbol = (t.get("symbol") or t.get("ticker") or "").upper().strip()
        raw_side = (t.get("side") or "").strip()
        side = _SIDE_MAP.get(raw_side.upper())
        time_val = str(t.get("trade_time") or t.get("time") or "").strip()

        if not execution_id or not symbol or not side or not time_val:
            skipped += 1
            continue

        try:
            size = float(t.get("size") or t.get("filledQuantity") or 0)
            price = float(t.get("price") or t.get("avgPrice") or 0)
            commission = abs(float(t.get("commission") or 0))
        except (ValueError, TypeError):
            skipped += 1
            continue

        parsed.append(
            {
                "execution_id": execution_id,
                "symbol": symbol,
                "side": side,
                "size": size,
                "price": price,
                "time": time_val,
                "commission": commission,
                "account": str(t.get("account") or t.get("acctID") or ""),
                "asset_class": (t.get("assetClass") or t.get("secType") or "").strip().upper(),
                "realized_pnl": None,  # CP API trades endpoint does not include realized P&L
            }
        )
    return parsed, skipped


_MONTH_TOKENS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def _month_token(contract_month: Any) -> str | None:
    """`202609` → `SEP26`, IBKR's own month token (the `month` `/iserver/secdef/info` takes)."""
    text = str(contract_month or "")
    if len(text) != 6 or not text.isdigit():
        return None
    month = int(text[4:6])
    if not 1 <= month <= 12:
        return None
    return f"{_MONTH_TOKENS[month - 1]}{text[2:4]}"


def _iso_date(yyyymmdd: Any) -> str | None:
    """`20260918` → `2026-09-18`; None for anything else."""
    text = str(yyyymmdd or "")
    if len(text) != 8 or not text.isdigit():
        return None
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


# Where the order was placed, and nothing more. Until 2026-11-12 it ended "— read-only via API",
# which IBKR disproved that day: two orders placed on IBKR Mobile (ES, F) were each modified and
# cancelled through this package's gated writes (register F47). `get_order_status`'s
# `cannot_cancel_order` / `order_not_editable` are IBKR's answer for a given order.
_EXTERNAL_LIVE = "EXTERNAL (mobile/TWS/web portal)"


def _order_reference(o: Any) -> str:
    """IBKR's `order_ref` — the real Live Orders field, snake_case (verified 2026-07-10 against
    the CP API scrape) — with the spellings this package has seen as fallbacks only."""
    return str(o.get("order_ref") or o.get("orderRef") or o.get("cOID") or o.get("clientOrderId") or "")


def _own_origin(o: Any, external: str) -> str:
    """An order's origin from its own row: a `CLAUDIA-` reference is definitive; a non-zero
    clientId is another API client; anything else is external.

    In practice the reference decides, and a modify made elsewhere keeps it: a ClaudIA order whose
    limit was moved on IBKR Mobile read back with its `CLAUDIA-` reference and its id (2026-11-12).
    `clientId` is not a Live Orders field — IBKR's page and its
    OpenAPI spec list none; it is the TWS API's connection id — and on 2026-11-12 no row carried
    it: two orders placed on IBKR Mobile and one staged through this package (register F47).
    2026-07-10 had recorded `clientId=0` on both Client Portal API and mobile orders. The branch
    stays for a row that does carry one. The origin decides nothing about what can be changed:
    `get_order_status`'s `cannot_cancel_order` / `order_not_editable` do."""
    if _order_reference(o).startswith("CLAUDIA-"):
        return "ClaudIA-staged"
    client_id = o.get("clientId")
    if client_id not in (None, "", 0, "0", "absent"):
        return f"API (clientId={client_id})"
    return external


def _order_origin(o: Any, by_id: dict[str, Any], external: str) -> str:
    """The one origin rule of both order views (`get_live_orders`, `diagnose_orders`).

    A bracket child carries no reference of its own: IBKR puts `order_ref` on the PARENT only
    and `parentId` on the child (measured 2026-10-18 on Ford, a parent with three attached
    children; `docs/ibkr-api-behaviors-reference.md`). So a child's origin is its parent's,
    read through `parentId` from the same response — never its own row's absence of a
    reference. Until 2026-10-19 both views labelled such a child EXTERNAL "read-only via API",
    and a model told its user a ClaudIA-staged stop loss could not be cancelled (claudia_ui
    #36 live acceptance). A child whose parent is not in the list (filled, cancelled) is said
    to be not determinable from this row, never EXTERNAL: `get_order_status`'s
    `cannot_cancel_order` is the authority on whether it can be cancelled.
    """
    if _order_reference(o).startswith("CLAUDIA-") or o.get("clientId") not in (None, "", 0, "0", "absent"):
        return _own_origin(o, external)
    parent_id = o.get("parentId", o.get("parent_order_id"))
    if parent_id in (None, ""):
        return external
    parent = by_id.get(str(parent_id))
    if parent is None:
        return (
            f"attached child of order {parent_id}, which is not in this list — origin not "
            f"determinable from this row; get_order_status says whether it can be cancelled"
        )
    return f"{_own_origin(parent, external)} (attached child of order {parent_id}; IBKR puts the reference on the parent only)"


def _today_date() -> date:
    """Today in UTC. A date field carries no timezone, and `ltd`'s own is the exchange's, so
    exactness is not achievable from it; `>=` keeps a contract through its last trade date,
    which errs toward keeping rather than dropping."""
    return datetime.now(tz=UTC).date()


def _last_trade_key(row: Mapping[str, Any]) -> int:
    """The EARLIER of `ltd` and `expirationDate`, whichever are present; 0 for "unknown".

    IBKR defines `ltd` as "Last trade date of the future contract" and `expirationDate` as
    "Expiration date of the specific future contract" (/trsrv/futures reference, read
    2026-09-28), and **neither alone is the last trade date for every root** (claudia_ui
    gap #71, register F16):

    - ES Dec-26: `expirationDate` 20261218, `ltd` 20261217 — `ltd` is the earlier field
      (measured 2026-09-20; gap #58 chose `ltd` from ES alone).
    - CLV6 (NYMEX): `expirationDate` 20260922, `ltd` 20261001 — there `ltd` is the FIRST DAY
      OF THE CONTRACT MONTH, after trading stopped on the expiration date (CME CL: trading
      terminates three business days before the 25th calendar day of the month prior to the
      contract month = 2026-09-22). Measured live 2026-09-24, two days after: a bare `CL`
      resolved to the expired October contract, its quote a prior close with no bid or ask,
      and it stayed the front month for as long as IBKR still listed it — gone by day seven
      (2026-09-29) — where `ltd` alone would have allowed nine days. Every monthly roll.
      NG has the same shape; DX reports the two equal.

    The earlier date is right for every root this account trades and, by construction, can
    never keep a contract past either date. Until 2.2.0 this read `ltd` first; claudia_ui
    carries the same rule in `order_flow._last_trade_key` until its pin moves to the release
    that has this one, and says so in that docstring. Since 2026-12-06 the rule has a public
    name for that host to import in the copy's place, `front_month`.

    Sources: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/security-future-by-symbol
    (read 2026-09-28) and the CME CL contract specs,
    https://www.cmegroup.com/markets/energy/crude-oil/light-sweet-crude.contractSpecs.html
    (scraped 2026-09-24 for claudia_ui #71; the page is script-rendered and answered no plain
    fetch on 2026-09-28).
    """
    dates: list[int] = []
    for key in ("ltd", "expirationDate"):
        try:
            value = int(row.get(key) or 0)
        except (TypeError, ValueError):
            value = 0
        if value:
            dates.append(value)
    return min(dates, default=0)


def _still_tradeable(rows: Sequence[Any], today: int) -> list[Any]:
    """Rows whose last trade date has not passed.

    **Gap #58, measured live 2026-09-20**, two days after the September roll: `/trsrv/futures`
    still returned ESU6 (`ltd` 20260918) among 22 ES rows, and "earliest expiry" therefore made
    an expired contract the front month. IBKR rejects an order on it with
    `{"error":"Order is already expired."}` — but only after the proposal is built, Touch ID is
    taken and Gate 2 is approved — while `get_market_snapshot` quietly returned its stale price,
    81 points from the tradeable contract, with no error at all. The docstring claiming
    `/trsrv/futures` "returns all non-expired contracts" was measured false.

    A row with **no usable date is kept**: an unknown date is not a claim that the contract
    expired, and dropping it would hide a tradeable contract
    ([[feedback-unknown-is-not-a-negative-claim]]).
    """
    return [r for r in rows if _last_trade_key(r) == 0 or _last_trade_key(r) >= today]


@dataclass(frozen=True)
class FrontMonth:
    """`front_month`'s answer: the row, or why there is none.

    - `row`: the front-month row, the same object that was passed in; `None` when there is
      none.
    - `reason`: `None` with a row. Without one, why: `"nothing_listed"` (no row was given),
      `"all_expired"` (every row is past its last trade date) or `"no_dated_row"` (rows
      remain that are not known to be past, and none of them carries a date).
    - `last_trade_date`: a `YYYYMMDD` int. With a row, the day that contract stops trading:
      the earlier of its `ltd` and `expirationDate`, which is neither field alone for every
      root (`_last_trade_key`). With `"all_expired"`, the latest such day among the rows.
      Otherwise 0.
    """

    row: Mapping[str, Any] | None
    reason: Literal["nothing_listed", "no_dated_row", "all_expired"] | None
    last_trade_date: int


def front_month(rows: Sequence[Mapping[str, Any]], *, today: date | None = None) -> FrontMonth:
    """The front month among one root's `/trsrv/futures` rows: the earliest dated row still tradeable.

    The rule this package's own paths apply, under a name a host can import: the
    `get_futures` tool's `front_month` flag and the resolver of a bare root both ask this
    function. It was private until 2026-12-06, so a host that resolves a bare root itself
    carried a copy, and the copy drifted on a row without a date (claudia_ui's feedback of
    2026-11-25, A5).

    - A row past its last trade date never wins: IBKR goes on listing a contract after it
      stops trading (`_still_tradeable`). A contract is kept through its last trade date.
    - The rows are ordered by the earlier of `ltd` and `expirationDate` (`_last_trade_key`).
    - Only a row with a date competes. A row with none is not known to be past, and not
      known to be the nearest either: when no remaining row carries a date the answer is no
      row, `"no_dated_row"`, and not the first one listed. `/trsrv/futures` returns its
      rows in no date order (measured 2026-09-10).

    `rows` are the rows of ONE root, as `IBKRClient.get_futures([root])` returns them, typed
    or plain; rows of several roots are not told apart. Nothing is changed: no flag is
    written and no copy is made. `today` is the day to judge by; left out, it is today's
    date in UTC (`_today_date`), the one thing read here, so the function is pure when it
    is given.
    """
    listed = list(rows)
    if not listed:
        return FrontMonth(row=None, reason="nothing_listed", last_trade_date=0)
    day = today if today is not None else _today_date()
    tradeable = _still_tradeable(listed, int(day.strftime("%Y%m%d")))
    if not tradeable:
        return FrontMonth(row=None, reason="all_expired", last_trade_date=max(map(_last_trade_key, listed)))
    dated = [r for r in tradeable if _last_trade_key(r) > 0]
    if not dated:
        return FrontMonth(row=None, reason="no_dated_row", last_trade_date=0)
    front = min(dated, key=_last_trade_key)
    return FrontMonth(row=front, reason=None, last_trade_date=_last_trade_key(front))


def _sorted_with_front_month(rows: Sequence[IBKRResponse | dict[str, Any]]) -> list[dict[str, Any]]:
    """`/trsrv/futures` rows sorted by root symbol then expiry, the earliest dated row of
    each root flagged `front_month: true` — the rule `_resolve_snapshot_conid` applies,
    stated in the result. Rows without a parseable date sort first and are never flagged.

    **One rule decides.** Ordering and the flag use `_last_trade_key` — the earlier of `ltd`
    and `expirationDate` — the same function that decides tradeability. They used
    `_expiration_key`, which read `expirationDate` alone, so the two disagreed about what
    "has a date" means: a tradeable row reporting only `ltd` was never flagged, and where
    the two fields rank differently the front month was chosen by the field this docstring
    says does not decide. Latent rather than observed — IBKR sends both for ES — and fixed
    because one rule cannot have two definitions (review 2026-09-21).

    **A typed row is not a `dict`.** This filtered on `isinstance(r, dict)` alone, so when
    `get_futures` began returning `FutureContract` rows on 2026-09-17 all 21 were dropped
    and the tool answered with an empty list — with the unit suite green, because its
    mocks return dicts. `IBKRResponse` is a mapping, not a dict, and every filter that
    decides whether a client row is usable has to say so.
    """
    ordered = sorted(
        (dict(r) for r in rows if isinstance(r, dict | IBKRResponse)),
        key=lambda r: (str(r.get("symbol") or ""), _last_trade_key(r)),
    )
    # The flag must name a contract that can still be traded. IBKR keeps returning a
    # contract after its last trade date, so "earliest dated row" alone flagged an expired
    # one for days after each roll (gap #58, measured 2026-09-20). Expired rows are still
    # LISTED — the caller asked for the chain — they are merely never flagged as front.
    # Which row that is, per root, is `front_month`'s answer: the rule has one definition.
    today = _today_date()
    by_root: dict[str, list[dict[str, Any]]] = {}
    for row in ordered:
        by_root.setdefault(str(row.get("symbol") or ""), []).append(row)
    fronts = [front_month(group, today=today).row for group in by_root.values()]
    for row in ordered:
        row["front_month"] = any(row is front for front in fronts)
    return ordered


_PREVIEW_ABSENT = "— (not reported by IBKR)"


def _preview_movement(result: Mapping[str, Any], key: str, label: str) -> str:
    """One `current → after (change …)` line from a whatif block, or a stated absence.

    The whatif returns `equity`, `initial`, `maintenance` and `position` as
    `{current, change, after}` objects. Until 2026-09-21 this tool read
    `initMarginChange` / `maintMarginChange` / `equity.amount` — **three keys IBKR does
    not send** — so every margin figure rendered `N/A` while the numbers sat in the
    response. Measured live that day on ESZ6, where `initial.change` and `maintenance.change`
    were both present and both discarded. (The figures are account balances and this
    repository is public, so they are deliberately not reproduced.)

    A block IBKR did not send is named as absent, never rendered as a number.
    """
    block = result.get(key)
    if not isinstance(block, Mapping):
        return f"  {label + ':':<22}{_PREVIEW_ABSENT}"
    current, change, after = block.get("current"), block.get("change"), block.get("after")
    if current is None and after is None:
        return f"  {label + ':':<22}{_PREVIEW_ABSENT}"
    return f"  {label + ':':<22}{current} → {after}   (change {change})"


def _preview_warning_lines(result: Mapping[str, Any]) -> list[str]:
    """Every distinct warning the whatif carried, in `warn` and in `warns`.

    **IBKR documents `warn`, a single String, and does not document `warns` at all** — zero
    occurrences across the v1 endpoint page and the api-reference page, both checked
    2026-09-21 with a fabricated control URL in the same batch. Live responses carry both,
    with `warn` repeating `warns[0]`, which is why reading only the plural looked right.

    Fed IBKR's own documented response object verbatim, reading only `warns` dropped the
    warning entirely and the model saw a clean preview — the same defect the `error`/`warns`
    fix was written for, one field over, and on the field IBKR actually publishes. The
    `warns`-only reader could not be caught by `tests/test_readers_against_live_shapes.py`
    either: that control records keys a reader looks up and MISSES, so it sees a key read
    that does not exist and is blind to a key that exists and is never read.

    Both are read and de-duplicated on the normalised text, so the usual case where they
    repeat each other still shows one warning, and a `warn` carrying something of its own is
    never dropped.

    Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/preview-order-what-if-order.md
            https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-orders/preview-margin-impact.md

    Args:
        result: The decoded whatif response.

    Returns:
        The header line and one bullet per distinct warning, or `[]` when there are none.
    """
    raw: list[Any] = list(result.get("warns") or [])
    single = result.get("warn")
    if single:
        raw.append(single)
    seen: set[str] = set()
    texts: list[str] = []
    for item in raw:
        text = " ".join(reply_message_text(str(item)).split())
        if text and text not in seen:
            seen.add(text)
            texts.append(text)
    if not texts:
        return []
    return [
        f"  Warnings ({len(texts)}) — each becomes a confirmation prompt on placement:",
        *(f"    - {text}" for text in texts),
    ]


def _format_order_preview(result: Mapping[str, Any], headline: str, time_in_force: str = "", contract: str = "") -> str:
    """Render a whatif response for the model, refusal first.

    **The refusal is the point.** `error` and `warns` were not read at all until
    2026-09-21, so a preview IBKR REFUSED rendered identically to one it accepted —
    measured live on a `BUY 2 ES` the account could not support, which returned
    "The Available Funds in your Commodities segment are insufficient…" plus three
    warnings, none of which reached the model. A preview exists to answer "can this
    account support this order"; discarding the answer made it worse than silence,
    because the reply still looked like a result.

    HTML in a warning is stripped with `reply_message_text`, the same helper the reply
    dialogs use — IBKR sends `<h4>Confirm Mandatory Cap Price</h4>…` in that array. The
    stripped text keeps the tag's line break, so whitespace runs are collapsed to keep one
    warning on one line; a bullet list that wraps unindented is not a list.

    Warnings come from `warn` AND `warns` — see `_preview_warning_lines`.
    """
    lines = [headline]
    if contract:
        lines.append(f"  {'Contract:':<22}{contract}")
    if time_in_force:
        lines.append(f"  {'Time in force:':<22}{time_in_force}")
    error = result.get("error")
    if error:
        lines.append("  ⚠ IBKR REFUSED THIS ORDER — it would NOT be accepted as submitted:")
        lines.append(f"      {reply_message_text(str(error))}")
    amount = result.get("amount")
    amount = amount if isinstance(amount, Mapping) else {}
    lines.append(f"  {'Order value:':<22}{amount.get('amount', _PREVIEW_ABSENT)}")
    lines.append(f"  {'Commission est.:':<22}{amount.get('commission', _PREVIEW_ABSENT)}")
    lines.append(_preview_movement(result, "initial", "Initial margin"))
    lines.append(_preview_movement(result, "maintenance", "Maintenance margin"))
    lines.append(_preview_movement(result, "equity", "Equity with loan"))
    lines.append(_preview_movement(result, "position", "Position"))
    lines.extend(_preview_warning_lines(result))
    return "\n".join(lines)


_ALERT_WRITE_403 = (
    "Cannot create or modify a price alert: the IBKR Client Portal Gateway refuses this "
    "request before it reaches IBKR (opaque HTTP 403).\n"
    "  Cause: the gateway rejects any request body containing the operator '>=' or '<=', "
    "and those are the only two operators IBKR's alert engine accepts — '>', '<' and '==' "
    'reach IBKR and come back "can\'t recognize fix". Measured against a live gateway '
    "2026-09-16.\n"
    "  This is NOT an account permissions problem and not a missing brokerage session: "
    "deleting an alert is also a write and works.\n"
    "  No setting or code change here can resolve it — the published gateway build "
    "(2023-04-24, the current one upstream) is where the block lives.\n"
    "  Evidence and the full elimination table: docs/ibkr-api-behaviors-reference.md "
    "§ Price alerts."
)


def _alert_write_error(exc: Exception) -> str | None:
    """The honest message for an alert-write 403, or None if this is some other failure.

    `_safe_error`'s generic text ("IBKR gateway returned an error (HTTP 403)") sends a
    reader to check account permissions, which is not the cause and cost this project
    months of the failure being logged as an expected permissions skip.

    Only the status decides. Until 2026-09-17 this also matched the digits `403` anywhere
    in the exception's text, so a 500 carrying reference 84031 or a 400 for alert 1403
    told the model the write was permanently blocked upstream and not to retry (TOOL-R4).
    Every gateway status arrives as an `IBKRAPIError` whose `status_code` `with_retry`
    set, so the text has nothing to add.
    """
    if isinstance(exc, IBKRAPIError) and exc.status_code == 403:
        return _ALERT_WRITE_403
    return None


# GET /iserver/account/alert/{order_id} and POST /iserver/account/{accountId}/alert do not
# share a vocabulary. Measured against a live gateway 2026-09-16 (build 2023-04-24) using a
# real alert created on IBKR Mobile: the detail response carries 34 keys — 26 at the top
# level and 8 inside `conditions[]` — none camelCase; the create/modify request documents
# 19 fields — 12 and 7 — none snake_case; exactly three names appear in both, `conditions`
# and `tif` at the top level and `conidex` inside the condition. This paragraph and the
# `_modify_price_alert` docstring counted different levels and disagreed (26 and "two"
# against 34 and "three") until 2026-09-17 (TOOL-R6). The numbers are stated here only and
# held by `test_the_two_alert_vocabularies_share_exactly_the_names_the_maps_say`.
#
# Detail field -> request field. Read-only detail fields (order_status, alert_triggered,
# fg_color, bg_color, alert_mta_*, tool_id, condition_size, account, …) have no request
# counterpart and are deliberately absent: IBKR never asked for them.
_ALERT_DETAIL_TO_REQUEST: dict[str, str] = {
    "order_id": "orderId",  # omitted or 0 creates; an existing id MODIFIES. The whole point.
    "alert_name": "alertName",
    "alert_message": "alertMessage",
    "alert_repeatable": "alertRepeatable",
    "condition_outside_rth": "outsideRth",
    "tif": "tif",
    "expire_time": "expireTime",
    "alert_email": "email",
    "alert_send_message": "sendMessage",
    "alert_show_popup": "showPopup",
    "itws_orders_only": "iTWSOrdersOnly",
}

_ALERT_CONDITION_TO_REQUEST: dict[str, str] = {
    "conidex": "conidex",
    "condition_type": "type",
    "condition_operator": "operator",
    "condition_value": "value",
    "condition_logic_bind": "logicBind",
    "condition_trigger_method": "triggerMethod",
    "condition_time_zone": "timeZone",
}


def _alert_detail_to_request(detail: Mapping[str, Any]) -> dict[str, Any]:
    """Translate an alert-detail response into a create/modify request body.

    Without this, `modify_price_alert` posted the detail response straight back with three
    camelCase keys written on top, so seventeen of the nineteen documented request fields
    were absent by name — and `orderId` among them, which is what decides whether the call
    modifies the alert or creates a second one (audit finding TOOL-01, 2026-09-16).

    A null optional field is dropped rather than sent as an explicit null: present-but-null
    is not the same request as absent, and `expireTime` in particular is documented as
    meaningful only with `tif="GTD"`.

    Args:
        detail: The body returned by `IBKRClient.get_alert`, in IBKR's snake_case shape.

    Returns:
        A request body in the documented camelCase shape, carrying `orderId` so the call is
        a modify.

    Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-alerts/create-alert
    """
    body: dict[str, Any] = {}
    for source, target in _ALERT_DETAIL_TO_REQUEST.items():
        value = detail.get(source)
        if value is not None:
            body[target] = value

    conditions: list[dict[str, Any]] = []
    for condition in detail.get("conditions") or []:
        translated = {
            target: condition[source]
            for source, target in _ALERT_CONDITION_TO_REQUEST.items()
            if condition.get(source) is not None
        }
        conditions.append(translated)
    body["conditions"] = conditions
    return body


class ClaudeToolkit:
    """Ready-made Anthropic tool-use layer for IBKR research. Portable across any Claude-powered app.

    Exposes TOOL_DEFINITIONS (list of Anthropic tool dicts) and execute() to handle tool calls.
    Wire it into any Anthropic SDK messages call:
        response = client.messages.create(model=..., tools=toolkit.tools, ...)
        result, fig = toolkit.execute(tool_name, tool_input)

    Tool routing: IBKR tools → IBKRClient; local tools (search_past_conversations, fetch_web_page)
    → handled in claudia_ui/agent.py; TradingView tools → TradingViewBridge sidecar.

    Source (Anthropic tool use): https://platform.claude.com/docs/en/docs/build-with-claude/tool-use
    Source (Anthropic Messages API): https://platform.claude.com/docs/en/api/messages
    """

    def __init__(
        self,
        client: IBKRClient,
        cache: GDriveCache,
        store: SQLiteStore,
        config: Config,
        *,
        approver: Callable[[str, dict[str, Any], str], object] | None = None,
        tools: Iterable[str] | None = None,
    ) -> None:
        """Wire the toolkit to its four collaborators, the host's approver if it has one, and the
        tools it offers.

        Args:
            client: IBKR Client Portal client. Order writes stay gated inside it.
            cache: Drive parquet cache, consulted before any market-data fetch.
            store: SQLite store for trades, signals, and backtest results.
            config: Environment-derived configuration. Optional integrations
                (Firecrawl, Crawl4AI) report "not configured" at call time when
                their variables are absent, rather than failing construction.
            approver: Since 2.2.0. Called `approver(name, shown, actor)` before each call of a
                tool whose definition requires review (`delete_cache` today); the call runs
                only if it returns exactly `True`. `shown` is a copy of the arguments as sent,
                already schema-checked; the handler runs with its own copy, so nothing the
                approver does to `shown` reaches it, and the handler normalises after (it
                upper-cases the symbol). Called synchronously on the calling thread, with no
                timeout imposed; nothing is stored, so the next call asks again. `actor` is the
                caller's own label, not verified: do not treat `"host"` as authority. Without an
                approver such a tool is refused (`review_no_approver`).
            tools: Since 2.2.0. The names of the tools this toolkit offers; `None`, the default,
                offers all 44. `.tools` then lists only those, and `execute()` refuses any other
                (`not_offered`). An empty set offers none. A name that is not one of the 44 raises
                `ConfigError` here, the MCP server's two local tools included.

        Each toolkit also counts its own tool calls (`rate_limiter.ToolCallLimit`, since 2.2.0):
        `TOOL_CALL_LIMIT` per `TOOL_CALL_WINDOW_S`, refused at once above it (`rate_limited`).
        """
        self._client = client
        self._cache = cache
        self._store = store
        self._config = config
        self._approver = approver
        # Private, one per toolkit; `mcp_server._dispatch` counts the server's local tools
        # through it too, so a server has one budget.
        self._call_limit = ToolCallLimit()
        if tools is None:
            self._offered = _TOOL_NAMES
            self._tools = PUBLIC_TOOL_DEFINITIONS
        else:
            offered = frozenset(tools)
            unknown = offered - _TOOL_NAMES
            if unknown:
                raise ConfigError(f"tools= names no tool of this toolkit: {', '.join(sorted(map(str, unknown)))}")
            self._offered = offered
            self._tools = [t for t in PUBLIC_TOOL_DEFINITIONS if t["name"] in offered]
        self._firecrawl: Any = None
        self._web_docs: Any = None
        # Lazy singletons, unguarded by a lock — safe under mcp_server.py's
        # single-event-loop stdio/SSE dispatch (calls are processed one at a time),
        # but not safe if ClaudeToolkit is ever driven by a genuinely multi-threaded
        # host app. Add a lock if that becomes a real usage pattern.
        self._crawl4ai: Any = None
        # conid → the contract named in IBKR's own terms, for the `_contract` block on a
        # futures quote. A contract's identity never changes, so one read per conid.
        self._contract_identity: dict[int, dict[str, Any]] = {}

    @property
    def client(self) -> IBKRClient:
        """The underlying IBKR client, for callers needing an ungated read."""
        return self._client

    @property
    def store(self) -> SQLiteStore:
        """The SQLite store the toolkit was built with — trades, the Flex dataset, the session log.

        Public since 2.2.0 so a host does not read the private attribute (register F29). The
        Drive cache is deliberately not exposed: an accessor would hand a consumer the whole
        Drive client, uploads and deletes included.
        """
        return self._store

    @property
    def config(self) -> Config:
        """The configuration the toolkit was built with — paths, the gateway URL, feature keys.

        Public since 2.2.0, for the same reason as `store`. It holds secrets (the Flex token,
        API keys, hidden from its repr): read the field you need, never log the object.
        """
        return self._config

    @property
    def tools(self) -> list[dict[str, Any]]:
        """The offered tools' schemas to hand to Claude, in `TOOL_DEFINITIONS` order, without the
        package-internal `capabilities` and `review` fields. Computed once, at construction: all
        44 by default, or the `tools=` subset."""
        return self._tools

    def execute(self, name: str, inputs: dict[str, Any], *, actor: str = "model") -> tuple[str, None]:
        """Execute a tool call by name. Returns (text_result, None).

        In order: the arguments are copied once, and everything after reads the copy (they are
        JSON values, as the model and the MCP SDK send them; one that cannot be deep-copied, such
        as a lock, raises from the copy, before any check and with no audit record); an `actor`
        other than `"model"` or `"host"` is refused (`refused_invalid_actor`, recorded as actor
        `invalid`, never the value given); a call over the tool-call limit is refused at once and
        not counted (`rate_limited`, since 2.2.0), and every call admitted is counted, whatever
        happens to it next; an unknown name is refused (`unknown_tool`); a tool this
        toolkit does not offer is refused (`not_offered`, since 2.2.0: `tools=`); arguments
        that fail the tool's input schema are refused with the MCP SDK's own text
        (`invalid_input`, since 2.2.0 — the same check the MCP server makes before it reaches this
        method); a tool whose definition requires review runs only if the host's approver returns
        exactly `True` (`review_no_approver`, `review_denied`, `review_error`; since 2.2.0); then
        the handler runs. A refusal never runs the handler, and every call past the copy, refused
        or not, leaves one audit record, whose `actor` is this argument: the caller's own label, which the
        package does not verify.

        The second element is always None. It once carried a plotly figure; that
        dependency was removed as unused and the return type narrowed to match.
        This package returns data, and the consuming UI renders it — see
        `docs/python-package-landscape.md`.
        """
        args = copy.deepcopy(inputs)
        handlers = {
            "fetch_market_data": self._fetch_market_data,
            "check_cache": self._check_cache,
            "list_cache": self._list_cache,
            "get_account_summary": self._get_account_summary,
            "get_positions": self._get_positions,
            "get_trades": self._get_trades,
            "sync_flex_archive": self._sync_flex_archive,
            "import_flex_file": self._import_flex_file,
            "check_flex_coverage": self._check_flex_coverage,
            "verify_flex_import": self._verify_flex_import,
            "sync_flex_trades": self._sync_flex_trades,
            "get_live_orders": self._get_live_orders,
            "diagnose_orders": self._diagnose_orders,
            "get_ledger": self._get_ledger,
            "get_allocation": self._get_allocation,
            "get_pa_periods": self._get_pa_periods,
            "get_pa_performance": self._get_pa_performance,
            "get_pa_transactions": self._get_pa_transactions,
            "get_contract_info": self._get_contract_info,
            "get_option_chain": self._get_option_chain,
            "run_scanner": self._run_scanner,
            "get_notifications": self._get_notifications,
            "add_indicators": self._add_indicators,
            "run_backtest": self._run_backtest,
            "generate_pinescript": self._generate_pinescript,
            "get_analytics": self._get_analytics,
            "preview_order": self._preview_order,
            "get_pnl": self._get_pnl,
            "search_contract": self._search_contract,
            "get_futures": self._get_futures,
            "get_market_snapshot": self._get_market_snapshot,
            "get_trading_schedule": self._get_trading_schedule,
            "get_alerts": self._get_alerts,
            "create_price_alert": self._create_price_alert,
            "modify_price_alert": self._modify_price_alert,
            "delete_alert": self._delete_alert,
            "activate_alert": self._activate_alert,
            "get_watchlists": self._get_watchlists,
            "get_order_status": self._get_order_status,
            "delete_cache": self._delete_cache,
            "firecrawl_search": self._handle_firecrawl_search,
            "crawl_site": self._handle_crawl_site,
            "search_site": self._handle_search_site,
            "fetch_page": self._handle_fetch_page,
        }
        handler = handlers.get(name)
        # One audit record per call — the tool, the inputs redacted, the decision, the result's
        # size, never its text (`audit.py`; MCP security checklist 8.1). Inside `audit.call()`,
        # so anything the call leads to shares its id.
        started = time.monotonic()
        with audit.call():
            if not isinstance(actor, str) or actor not in _ACTORS:
                audit.record("tool_call", actor="invalid", tool=name, params=args, decision="refused_invalid_actor")
                return _INVALID_ACTOR_TEXT, None
            if not self._call_limit.try_acquire():
                audit.record("tool_call", actor=actor, tool=name, params=args, decision=_RATE_LIMITED)
                return _RATE_LIMITED_TEXT, None
            if not handler:
                audit.record("tool_call", actor=actor, tool=name, params=args, decision="unknown_tool")
                return f"Unknown tool: {name}", None
            if name not in self._offered:
                audit.record("tool_call", actor=actor, tool=name, params=args, decision=_NOT_OFFERED)
                return _NOT_OFFERED_TEXT.format(name=name), None
            refusal = _input_refusal(name, args)
            if refusal is not None:
                audit.record("tool_call", actor=actor, tool=name, params=args, decision="invalid_input")
                return refusal, None
            reviewed = _requires_review(_DEFINITIONS_BY_NAME[name])
            if reviewed:
                refused = self._review(name, args, actor)
                if refused is not None:
                    decision, outcome = refused
                    audit.record("tool_call", actor=actor, tool=name, params=args, decision=decision, outcome=outcome)
                    return _REVIEW_REFUSALS[decision].format(name=name), None
            review_field = _APPROVED if reviewed else _NOT_REVIEWED
            try:
                text, fig = handler(args)
            except Exception as e:
                audit.record(
                    "tool_call",
                    actor=actor,
                    tool=name,
                    params=args,
                    decision="error",
                    outcome=type(e).__name__,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    **review_field,
                )
                return _safe_error(name, e), None
            audit.record(
                "tool_call",
                actor=actor,
                tool=name,
                params=args,
                decision="executed",
                summary=audit.summary_of(str(text)),
                duration_ms=int((time.monotonic() - started) * 1000),
                **review_field,
            )
            return text, fig

    def _review(self, name: str, args: dict[str, Any], actor: str) -> tuple[str, str] | None:
        """Ask the host's approver about this one call; None when it answered exactly `True`.

        Otherwise the audit decision and outcome of the refusal. The approver is shown a copy of
        the arguments, so nothing it does to them reaches the handler, which runs with `args`.
        Nothing is kept: the next call asks again (the order gates' pattern, without Touch ID).
        """
        if self._approver is None:
            return _REVIEW_NO_APPROVER, "ok"
        shown = copy.deepcopy(args)
        try:
            verdict = self._approver(name, shown, actor)
        except Exception as e:
            return _REVIEW_ERROR, type(e).__name__
        if verdict is True:
            return None
        return (_REVIEW_DENIED if verdict is False else _REVIEW_ERROR), "ok"

    # ── Private helpers ───────────────────────────────────────────────────────

    def _get_accounts(self) -> tuple[list[Account | dict[str, Any]], str | None]:
        """Fetch all IBKR accounts. Returns (accounts, None) or ([], error_message).

        Single source of truth for the accounts call — callers should use
        _first_account_id / _all_account_ids rather than calling this directly,
        so the empty-accounts error string stays consistent everywhere.

        Rows are `Account` models since 2026-09-17 (API-11), or the plain dict IBKR sent
        when a row failed validation. Both answer `.get()` — `IBKRResponse` serves the
        mapping protocol over the untouched payload — so the `accountId`/`id` fallback in
        the two callers below reads the same values it always did.
        """
        accounts = self._client.get_accounts()
        if not accounts:
            return [], "No accounts found."
        return accounts, None

    def _first_account_id(self) -> tuple[str, str | None]:
        """Return (account_id, None) for the primary account, or ("", error) if none exist.

        Applies the "accountId" -> "id" key fallback IBKR varies between endpoints.
        Use this instead of inlining get_accounts() when a handler needs one account.
        """
        accounts, err = self._get_accounts()
        if err:
            return "", err
        return accounts[0].get("accountId", accounts[0].get("id", "")), None

    def _all_account_ids(self) -> tuple[list[str], str | None]:
        """Return (account_ids, None) for every account, or ([], error) if none exist.

        Applies the "accountId" -> "id" key fallback. Use for Portfolio Analyst
        endpoints (/pa/*) which take a list of account IDs.
        """
        accounts, err = self._get_accounts()
        if err:
            return [], err
        return [a.get("accountId", a.get("id", "")) for a in accounts], None

    def _fetch_market_data(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Fetch OHLCV bars for one listing or one futures contract, Drive-cache first, IBKR on miss.

        Market-data batch (2026-10-02/03, operator decisions in claudia_ui's status file):

        - `sec_type` is IB's code, STK (default, stated) or FUT; since 2.2.0 `execute()` refuses
          anything else against the schema's enum, and the handler's own refusal stays behind it.
        - FUT: a root resolves to the front month by the rule every tool uses (earliest contract
          still tradeable, gap #58/#71), or `conid` pins one contract, expired ones included —
          their history is what the handle is for. The bars are that contract's own (thin before
          it was the front month); there is no continuous series (IBKR: TWS API only).
        - One contract, one key: a future is cached under its local symbol (ESZ6), so ESU6 and
          ESZ6 never share an entry and a roll produces a new key by itself. The contract must be
          nameable (local symbol from /iserver/contract/{conid}/info) or nothing is fetched.
        - `outside_rth` defaults by type — STK false, FUT true — and is part of the key: IBKR's
          daily stock bar changed on 20 of 20 days with the flag (probe 2026-10-03).
        - Stamps are IBKR's and are kept. An all-hours futures bar is stamped at its session
          OPEN (18:00 ET the evening before for ES; Sunday's stamp is Monday's session; a CME
          holiday session is one bar), so such a series prints its stamps as opens, in ET, with
          the reading rule — never a bare date one day early. Nothing computes a session date.

        On a miss the history is read with up to 3 warmup retries (2s apart) because
        /iserver/marketdata/history may return 404/500/empty on the first request while IBKR
        initializes the subscription. Returns a human-readable summary, not the raw bars.
        """
        symbol = inputs["symbol"].upper()
        sec_type = str(inputs.get("sec_type") or "STK").upper()
        if sec_type not in _FETCH_SEC_TYPES:
            return (
                f"sec_type {sec_type!r} is not offered by fetch_market_data; offered (IB codes): "
                f"{', '.join(_FETCH_SEC_TYPES)}. Nothing was read.",
                None,
            )
        pinned = inputs.get("conid")
        if pinned is not None and sec_type != "FUT":
            return (
                "conid pins a futures contract (sec_type FUT); a stock resolves to its US listing from "
                "the ticker alone. Nothing was read.",
                None,
            )
        period = inputs["period"]
        if problem := _period_problem(period):
            # IBKR would answer `ytd` with a window of its own, and the result and the cache key
            # would both say `ytd`. Refused before anything is resolved, read or cached.
            return f"{problem} Nothing was read.", None
        bar = inputs.get("bar", "1d")
        if problem := _bar_problem(bar):
            # Second bars: IBKR has them, stamped 60 s apart, and no stamp is changed here.
            return f"{problem} Nothing was read.", None
        # The end date and the hours are key parts the indicator and backtest tools require, so
        # a default is stated, never silent.
        end = inputs.get("end") or _TODAY()
        end_note = f"ending {end} (as given)" if inputs.get("end") else f"ending {end} (today, by default)"
        outside, hours_note, hours_word = _hours(inputs, default=sec_type == "FUT", why=f"by default for {sec_type}")
        timeframe = bar.upper()

        resolved: _Resolved | None = None
        if sec_type == "FUT":
            resolved = self._futures_listing(symbol, pinned)
            if resolved.error:
                return resolved.error, None
            cache_symbol = str(resolved.local_symbol)
            label = f"{cache_symbol} FUT"
        else:
            cache_symbol = symbol
            label = f"{symbol} STK" + (" (by default)" if not inputs.get("sec_type") else "")
        futures_all_hours = sec_type == "FUT" and outside

        if self._cache.check(cache_symbol, timeframe, period, end, outside_rth=outside):
            df = self._cache.load(cache_symbol, timeframe, period, end, outside_rth=outside)
            # The key is the symbol, not the listing: say which listing the bars came from, or
            # that this entry was saved before that was recorded — never nothing.
            row = self._cache.entry(cache_symbol, timeframe, period, end, outside_rth=outside) or {}
            served = _describe_listing(row["listing"]) if row.get("listing") else "listing not recorded for this entry"
            # The same key answers all day, so a hit says when IBKR was actually read.
            cached_at = row.get("cached_at")
            read_note = (
                f"read from IBKR {_et_stamp(datetime.fromisoformat(cached_at))}"
                if cached_at
                else "read time not recorded for this entry"
            )
            return (
                f"Cache HIT — loaded {label} {timeframe} ({period}) {end_note}, {hours_note}, from Drive — {served}; "
                f"{read_note}. {_span_text(df, bar, futures_all_hours)}.",
                None,
            )

        if resolved is None:
            resolved = self._resolve_snapshot_conid(symbol, "STK", None)
            if resolved.error:
                return f"{resolved.error} Is IBKR connected?", None
        conid = resolved.conid

        # iserver/marketdata/history first-call behavior: IBKR may return 404 or 500
        # on the first request for a symbol while initializing the data subscription,
        # or return a null/empty body. Retry up to 3 times with 2s delays.
        import time

        from ibkr_core_mcp.exceptions import IBKRAPIError

        raw = None
        for attempt in range(3):
            try:
                raw = self._client.get_market_history_paginated(conid, period=period, bar=bar, outside_rth=outside)
                if raw and raw.get("data"):
                    break
            except IBKRAPIError:
                pass
            if attempt < 2:
                time.sleep(2)
        if not raw or not raw.get("data"):
            return (
                f"IBKR returned no data for {label} (period={period}, bar={bar}, {hours_note}) "
                f"after 3 attempts. Check that the IBKR gateway is authenticated and "
                f"that the period/bar combination is valid for this instrument."
            ), None

        read_at = _NOW()
        df, still_open = _complete_bars(_bars_to_dataframe(raw), bar, read_at)
        if df.empty:
            return (
                f"{len(still_open)} bar(s) of {label} {timeframe} ({period}, {hours_note}) read from IBKR "
                f"{_et_stamp(read_at)}, none kept — {_SETTLE_RULE}. Nothing saved.",
                None,
            )
        span = _span_text(df, bar, futures_all_hours)
        fetched = (
            f"Fetched {label} {timeframe} ({period}) {end_note}, {hours_note}, from IBKR — {resolved.describe()}: "
            f"{span}; read from IBKR {_et_stamp(read_at)}."
        )
        if len(still_open):
            fetched += f" {_not_kept_text(still_open)}"

        incomplete = raw.get("ibkr_core_warning")
        if incomplete:
            # Deliberately NOT cached. The Drive cache is shared across machines and its
            # key is (symbol, timeframe, period, end, hours), so a partial window stored under
            # the requested period answers every later request for that period, on every
            # machine, as though it were complete. This repo has already paid for that
            # once — the 2026-08-05 `startTime` incident needed a cache purge because "a
            # code fix is not sufficient: `_fetch_market_data` returns 'Cache HIT' and
            # serves the stored parquet without re-fetching". Returning the bars while
            # refusing to label them as the full period is the honest combination
            # (audit finding API-02, 2026-09-16).
            return (
                f"{incomplete}\n\n"
                f"{fetched} "
                f"NOT saved to the Drive cache — storing this under '{period}' would label a "
                f"partial window as a complete one for every later request. Re-run with a "
                f"shorter period or a larger bar size to get a cacheable, complete result.",
                None,
            )

        self._cache.save(df, cache_symbol, timeframe, period, end, outside_rth=outside, listing=resolved.listing())
        return (
            f"{fetched} Saved to Drive cache under {cache_symbol} ({hours_word}) — use symbol {cache_symbol} and "
            f"outside_rth={'true' if outside else 'false'} with add_indicators / run_backtest / get_analytics.",
            None,
        )

    def _futures_listing(self, root: str, pinned: Any) -> _Resolved:
        """One futures contract, named in IB's strings: the pinned conid, or the root's front month.

        Fails closed: a contract IBKR cannot describe (no local symbol from
        /iserver/contract/{conid}/info) has no key to be cached under and no name to be shown,
        so the error says nothing was fetched. "expires" becomes "expired" past the maturity
        date — an expired contract's history is exactly what `conid` is for (IBKR served ESU5
        12 months after expiry and refused ESM5 at 15; the boundary is not established).
        """
        if pinned is not None:
            try:
                conid = int(pinned)
            except (TypeError, ValueError):
                return _Resolved(0, None, f"conid {pinned!r} is not an integer. Nothing was read.")
        else:
            front = self._resolve_snapshot_conid(root, "FUT", None)
            if front.error:
                return front
            conid = front.conid
        identity = self._futures_identity(conid)
        if not identity:
            return _Resolved(
                0,
                None,
                f"IBKR could not describe contract {conid} (no local symbol from /iserver/contract/{conid}/info): "
                f"nothing fetched, nothing cached.",
            )
        expires = identity.get("expires")
        when = ""
        if expires:
            when = f" · {'expired' if date.fromisoformat(expires) < _today_date() else 'expires'} {expires}"
        name = " · ".join(
            part for part in (identity.get("name"), identity["local_symbol"], identity.get("month")) if part
        )
        return _Resolved(
            conid,
            self._listing_currency(conid),
            None,
            name=f"{name}{when}",
            exchange=identity.get("exchange"),
            root=root,
            local_symbol=identity["local_symbol"],
        )

    def _cache_miss_text(self, symbol: str, timeframe: str, period: str, end: str, outside_rth: bool) -> str:
        """What a tool that reads the cache says when the key is not there.

        "No cached data … fetch it first" sent the model back to repeat a fetch it had just
        made under another end date — the fetch defaults `end` to today, these tools require
        it. So the miss lists the symbol's cached windows to match, each with its hours (a key
        part since step 2), names the default when there are none, and — a futures root (`ES`)
        being no cache symbol — points a root at the contracts cached for it (step 1 and 2,
        2026-10-02/03).
        """
        asked = f"{symbol} {timeframe} {period} ending {end} ({'all hours' if outside_rth else 'regular hours'})"
        rows = self._cache.list_cached()

        def _window(e: Mapping[str, Any]) -> str:
            hours = "all hours" if e.get("outside_rth") else "regular hours"
            name = (e.get("listing") or {}).get("name")
            named = f"{hours} — {name}" if name else hours
            return f"{e.get('symbol')} {e.get('timeframe')} {e.get('period')} ending {e.get('end')} ({named})"

        have = [_window(e) for e in rows if str(e.get("symbol", "")).upper() == symbol.upper()]
        contracts = [
            _window(e) for e in rows if str((e.get("listing") or {}).get("root", "")).upper() == symbol.upper()
        ]
        if have:
            # Live 2026-10-03: `ES` the stock was cached beside ESZ6; the miss named neither.
            also = f" {symbol} is also the root of cached contracts: {'; '.join(contracts)}." if contracts else ""
            return f"No cached data for {asked}. Cached for {symbol}: {'; '.join(have)}.{also} Call again with one of those."
        if contracts:
            return (
                f"Nothing is cached under {symbol}: it is a futures root, and a future is cached under its own "
                f"contract symbol. Cached for root {symbol}: {'; '.join(contracts)}. Call again with that symbol."
            )
        return (
            f"Nothing is cached for {symbol}. Fetch it first with fetch_market_data, then call this "
            f"with the symbol, end date and outside_rth it reports (its end defaults to today when none is given)."
        )

    def _check_cache(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return HIT/MISS for a specific symbol/timeframe/period/end combination."""
        outside, _, hours_word = _hours(inputs, default=False, why="by default")
        hit = self._cache.check(
            inputs["symbol"], inputs["timeframe"], inputs["period"], inputs["end"], outside_rth=outside
        )
        label = "HIT" if hit else "MISS"
        return (
            f"Cache {label} for {inputs['symbol']} {inputs['timeframe']} {inputs['period']}–{inputs['end']} ({hours_word})",
            None,
        )

    def _list_cache(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """List every dataset in the Drive market-data cache with row count and cache date.

        Returns "Drive cache is empty." when nothing is cached. Each line is
        "<key>: <rows> bars, <hours>, cached <YYYY-MM-DD>", tolerating missing rows/cached_at,
        followed by the listing the bars came from when the entry records one (saved from 2.2.0
        on). A row without the hours field was written before 2.2.0 and no 2.2.0 key reaches it;
        it is named legacy rather than mistaken for current.
        """
        entries = self._cache.list_cached()
        if not entries:
            return "Drive cache is empty.", None

        def _hours_of(e: Mapping[str, Any]) -> str:
            if "outside_rth" not in e:
                return "legacy (pre-2.2.0 key, unreachable from 2.2.0)"
            return "all hours" if e["outside_rth"] else "regular hours"

        lines = [
            f"- {e['key']}: {e.get('rows', '?')} bars, {_hours_of(e)}, cached {e.get('cached_at', '?')[:10]}"
            + (f" — {_describe_listing(e['listing'])}" if e.get("listing") else "")
            for e in entries
        ]
        return f"Cached datasets ({len(entries)}):\n" + "\n".join(lines), None

    def _get_account_summary(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return high-level account balances: NLV, cash, gross position value, P&L, buying power."""
        account_id, err = self._first_account_id()
        if err:
            return err, None
        summary = self._client.get_account_summary(account_id)

        def _fmt(key: str) -> str:
            item = summary.get(key, {})
            amt = item.get("amount")
            cur = item.get("currency") or "USD"
            val = item.get("value")
            if amt is not None:
                return f"${amt:,.2f} {cur}"
            return str(val) if val else "—"

        lines = [
            f"Account:             {summary.get('accountcode', {}).get('value', account_id)}",
            f"Net Liquidation:     {_fmt('netliquidation')}",
            f"Cash:                {_fmt('totalcashvalue')}",
            f"Gross Position Val:  {_fmt('grosspositionvalue')}",
            f"Buying Power:        {_fmt('buyingpower')}",
        ]
        return "\n".join(lines), None

    def _get_positions(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return all open positions across all instrument types (equities, futures, options, etc.).

        IBKR includes flat entries (position=0) in the positions list. These are filtered
        out unconditionally — position=0 means flat regardless of instrument type.
        The quantity label is 'qty' (not 'shares') because the field is generic across
        all IBKR instrument classes.
        """
        account_id, err = self._first_account_id()
        if err:
            return err, None
        # Every page, not just the first. This read `get_positions(account_id)` — page 0 —
        # until 2026-09-16, so an account past one page was reported with its first page
        # and no sign there were more (API-17).
        positions = self._client.get_all_positions(account_id)
        # position=0 means flat — not an open position regardless of instrument type.
        positions = [p for p in positions if p.get("position", 0) != 0]
        if not positions:
            return "No open positions.", None
        rows = ["| Symbol | Qty | Mkt Val | Unrealized P&L |", "|---|---|---|---|"]
        for p in positions:
            symbol = p.get("contractDesc", p.get("ticker", p.get("symbol", "?")))
            pos = p.get("position", 0)
            # IBKR can send these keys present but null — float(x or 0) matches
            # the _get_pnl/_get_ledger convention for the same fields.
            mkt_val = float(p.get("mktValue") or 0)
            pnl = float(p.get("unrealizedPnl") or 0)
            rows.append(f"| {symbol} | {pos} | {_money(mkt_val)} | **{_money_signed(pnl)}** |")
        return f"Open positions ({len(positions)}):\n\n" + "\n".join(rows), None

    def _get_trades(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Query trade history from two complementary sources — choose based on recency and origin needs.

        ## source='store' — Flex (full history, all origins)
        Reads the Flex dataset through `flex_dataset.FlexDataset` — the statement executions
        (`flex_trade`, `source='flex'`), one line each, dated by IBKR's trade date, and their
        realised total (`fifoPnlRealized`, no open/close filter). Until 2.2.0 this branch read
        the legacy `trades` table, whose total left out every row imported before 2026-05-26
        (822 of them carry no figure) and which holds 133 executions twice (register F20);
        the dashboard in claudia_ui read `flex_trade`, so the model and the screen disagreed
        on lifetime realised P&L. `start`/`end` are trade dates, both inclusive — the legacy
        comparison was against a timestamp and silently dropped the end day. Flex Activity Statements are
        account-level reports, not per-platform logs, so they cover trades regardless of
        which client placed them (CP API, mobile app, TWS, web portal) — the specific
        enumeration of origins is empirically confirmed for live CP-API trades by
        get_trades()'s "Origin coverage — verified live 2026-07-06" note in client.py, not
        by a single official page enumerating all four origins for Flex specifically. No
        date limit on queries — full account history from the first Flex sync.
        Availability: T+1 (today's trades are never present; yesterday's trades become
        available after IBKR's overnight processing). A fill captured live before its
        statement (source='live', or `mcp_server.py --stream`) is not listed here: it has no
        trade date and no realised figure until the statement delivers both.
        Source: https://www.interactivebrokers.com/campus/glossary-terms/activity-statements/

        ## source='live' — CP API /iserver/account/trades (last 7 days max)
        Calls the CP API endpoint with ?days=7 for up to 7 days of recent history (official
        max per IBKR docs). Returns all trades on the account regardless of origin (CP API,
        mobile, TWS). "Currently selected account" in IBKR docs is a multi-account concept
        only — single-account users receive all trades.

        ## Choosing the right source
        - Today's fills (any origin) → source='live' (?days=7 covers current day)
        - Yesterday and earlier, full history → source='store' after sync_flex_trades
        - All origins same-day with P&L breakdown → get_pa_transactions
        """
        source = inputs.get("source", "store")
        symbol = inputs.get("symbol")
        if source == "store":
            try:
                start, end = _iso_day(inputs.get("start")), _iso_day(inputs.get("end"))
            except ValueError:
                return "start and end must be dates in YYYY-MM-DD form.", None
            try:
                with FlexDataset.open(self._config.sqlite_path) as flex:
                    executions = flex.executions(symbol=symbol, start=start, end=end)
            except StoreError:
                return (
                    "No Flex dataset in the local store yet. "
                    "Run sync_flex_trades to pull the statements from IBKR (T+1 — yesterday's trades available today)."
                ), None
            if not executions:
                return (
                    "No trades found in Flex store for the requested period. "
                    "Run sync_flex_trades to pull the latest data from IBKR (T+1 — yesterday's trades available today)."
                ), None
            # One read path for realised P&L (register F20): the sum of IBKR's own
            # fifoPnlRealized over the statement executions in the filter, no open/close
            # filter — the rule the dashboard windows apply (`FlexDataset.realised_window`).
            total = sum(e.realised for e in executions)
            by_class: dict[str, float] = {}
            for e in executions:
                by_class[e.asset_class or "?"] = by_class.get(e.asset_class or "?", 0.0) + e.realised
            currencies = sorted({e.currency for e in executions if e.currency})
            if len(currencies) == 1:
                unit = f" {currencies[0]}"
            elif currencies:
                unit = f" (mixed currencies: {', '.join(currencies)} — a sum across them, not one currency)"
            else:
                unit = ""
            lines = [
                f"- {e.trade_date or '?'} {e.symbol} [{e.asset_class or '?'}] "
                f"{'BUY' if e.quantity > 0 else 'SELL'} {abs(e.quantity)} @ {e.price} "
                f"comm={e.commission:.2f} pnl={e.realised:+.2f}"
                for e in executions[:50]
            ]
            suffix = f"  (showing first 50 of {len(executions)})" if len(executions) > 50 else ""
            split = (
                "\nBy asset class: "
                + ", ".join(f"{k} {v:+.2f}" for k, v in sorted(by_class.items(), key=lambda kv: -abs(kv[1])))
                if len(by_class) > 1
                else ""
            )
            # The statements' own `toDate` — what the store holds — not the newest trade date:
            # a weekday with no fills still has a statement (claudia_ui #79).
            held = statement_through(self._config.sqlite_path)
            return (
                f"Trade history — Flex statements through {held or 'an unreadable date'} "
                f"({len(executions)} executions, all origins incl. mobile/TWS){suffix}:\n"
                + "\n".join(lines)
                + f"\nTotal realized P&L: {total:+.2f}{unit}"
                + split
                + "\nFills since the last statement are not in this list or its total — use source='live'."
            ), None
        # source == 'live'
        # Note: CP API /iserver/account/trades is session-scoped — mobile/TWS-placed
        # trades from the same account may NOT appear. Use source='store' (Flex) for
        # authoritative multi-day P&L including all origins.
        live_trades = self._client.get_trades()
        if symbol:
            live_trades = [t for t in live_trades if t.get("symbol", "").upper() == symbol.upper()]

        parsed, skipped = _parse_live_trades(live_trades)
        upsert_note = ""
        if parsed:
            # Recorded in flex_trade, keyed on IBKR's exec id, so the T+1 Flex statement for the
            # same fill merges onto this row instead of creating a second one. Since 2.2.0 this is
            # the only write: the legacy `trades` table is not written.
            try:
                self._store.upsert_flex_trades_from_live(parsed)
            except Exception as exc:
                log.warning("_get_trades: flex_trade live upsert failed: %s", redact_error(exc))
                upsert_note = "\n⚠ Trade history could not be saved to local store."
        skip_note = f" ({skipped} record(s) skipped — missing required fields)" if skipped else ""

        if not live_trades:
            return (
                "No trades visible in CP API session (last 7 days). "
                "Mobile/TWS-placed trades are not included in the session scope. "
                "For today's mobile/TWS fills use get_pa_transactions (all origins, not session-scoped). "
                "For multi-day history use source='store' after syncing with sync_flex_trades (T+1)."
            ), None
        lines = [
            f"- {t['time'][:19]} {t['symbol']} {t['asset_class'] or '?'} {t['side']} {t['size']} @ {t['price']}"
            for t in parsed[:20]
        ]
        suffix = f"  (showing first 20 of {len(parsed)})" if len(parsed) > 20 else ""
        return (
            f"Recent trades — CP API session (last 7 days, {len(parsed)} total){skip_note}{suffix}:\n"
            + "\n".join(lines)
            + upsert_note
        ), None

    def _sync_flex_trades(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Pull the latest historical trades from IBKR Flex Web Service → upsert into local SQLite store.

        ## What Flex covers
        Flex Activity Statements are account-level reports, not per-platform logs, so they
        cover trades regardless of which client placed them (CP API, mobile app, TWS, web
        portal) — the specific enumeration of origins is empirically confirmed for live
        CP-API trades by get_trades()'s "Origin coverage — verified live 2026-07-06" note in
        client.py, not by a single official page enumerating all four origins for Flex
        specifically. This is the authoritative source for historical P&L and full trade
        history.
        Source: https://www.interactivebrokers.com/campus/glossary-terms/activity-statements/

        ## Availability timing (T+1)
        Flex data is generated by IBKR's overnight batch processing. Today's trades are NEVER
        present in Flex on the same calendar day they execute. The Flex file for a given
        trade date becomes available the following calendar day. IBKR publishes what a day's
        statement *includes* — "The statement cutoff time for commodities is generally 5:15 PM
        EST, and the statement cutoff time for securities is generally 8:20 PM EST" (Client
        Portal statements guide,
        https://www.ibkrguides.com/clientportal/performanceandstatements/statements.htm) — and
        no retrieval time; `store.newest_statement_day` is the rule. (This docstring said IBKR
        publishes no cutoff until 2.2.0: register F19 corrected `flex_query.py` and left this
        copy.)

        ## For today's trades
        Use get_pa_transactions (Portfolio Analyst back-office data — all origins, faster
        availability than Flex, not session-scoped).
        """
        from ibkr_core_mcp.flex_query import FlexQueryClient

        if not self._config.flex_token or not self._config.flex_query_id:
            return (
                "Flex Query not configured. Set IBKR_FLEX_TOKEN and IBKR_FLEX_QUERY_ID in .env. "
                "Token and Query ID must be created manually on the IBKR website under Reports → Flex Queries.",
                None,
            )
        account_id = inputs.get("account_id", "")
        if not account_id:
            account_id, _ = self._first_account_id()
        if not account_id:
            return "Could not resolve account ID. Pass account_id explicitly.", None
        _validate_account_id(account_id)
        flex = FlexQueryClient(self._config, self._store, self._cache)
        trades = flex.fetch_trades(account_id)
        cov = self._store.get_trade_date_coverage()
        archive = flex.last_archive_result
        backup = flex.last_backup_result
        # What IBKR sent. A statement the Flex import cannot parse returns no list, and its
        # `<Trade>` count is kept on the result instead (review finding 2, 2026-12-11).
        fetched = archive.trade_count if archive is not None and archive.trade_count is not None else len(trades)
        # A pull is the one thing that can change whether the dataset is sound, so it is
        # re-checked here, for every caller — the model, the MCP server, a host's startup.
        validity = validate_dataset(self._config.sqlite_path)
        self._store.log_entry(
            "flex_sync",
            account=account_id,
            trades_fetched=fetched,
            newest=cov.get("newest"),
            total=cov.get("total_trades"),
            archive_ok=archive.ok if archive else None,
            archive_reason=archive.reason if archive and not archive.ok else None,
            backup=backup.status if backup else None,
            valid=validity.ok,
        )

        lines = []
        # The statement is stored in one place, the flex_* tables. When that write refuses
        # (IBKR added a field), none of the statement's rows are stored, and this leads: the count
        # line below says what IBKR sent, not what the store holds.
        if archive and not archive.ok:
            lines.append(
                f"⚠ Flex statement NOT stored ({archive.kind}): {archive.reason}\n"
                f"  None of its rows were stored; the coverage below is the store as it was.\n"
                f"  Fix: {archive.remedy}"
            )
        lines.append(f"Flex sync complete: {fetched} trades fetched for account {account_id}.")
        lines.extend(_format_coverage(cov))
        if backup is not None and (line := _BACKUP_LINES.get(backup.status)):
            lines.append(line + (f" {backup.reason}" if backup.reason else ""))
        if not validity.ok:
            lines.append(
                f"⚠ Trade dataset failed validation after the sync — {validity.summary}. "
                "Realised P&L computed from these rows is unverified until this is resolved."
            )
        return "\n".join(lines), None

    def _sync_flex_archive(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Import all Flex XML files from Drive account_data/ into the local store."""
        from ibkr_core_mcp.flex_query import FlexQueryClient

        flex = FlexQueryClient(self._config, self._store, self._cache)
        try:
            result = flex.sync_archive_from_drive()
        except FileNotFoundError as e:
            return redact_error(e), None
        if result["files"] == 0:
            return "No XML files found in account_data/ on Drive.", None
        processed = result.get("processed", [])
        refused = sum(1 for p in processed if not p.get("stored", True))
        lines = [f"Imported {result['trades']} trades from {result['files'] - refused} file(s):"]
        for p in processed:
            if p.get("stored", True):
                lines.append(f"  {p['file']}: {p['trades']} trades ({p['range']})")
            else:
                lines.append(f"  ⚠ {p['file']}: NOT stored ({p.get('reason')}) — none of its rows were stored")
                if p.get("remedy"):  # as sync_flex_trades and import_flex_file give it (review finding 8)
                    lines.append(f"    Fix: {p['remedy']}")
        lines.extend(_format_coverage(self._store.get_trade_date_coverage()))
        return "\n".join(lines), None

    def _import_flex_file(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Import trades from a local Flex XML file into the SQLite store (idempotent).

        SECURITY: the path must resolve to a location under ~/.ibkr_core; anything
        else is blocked. This exists because the path arrives from the LLM and would
        otherwise allow prompt-injected reads of arbitrary local files. Returns a
        summary plus refreshed coverage, or a "Blocked:"/"File not found:" message.
        """
        from pathlib import Path

        from ibkr_core_mcp.flex_query import FlexQueryClient

        path = inputs["path"]
        # Path allowlist: only files under ~/.ibkr_core are permitted.
        # Prevents LLM prompt-injection from reading arbitrary local files.
        # is_relative_to (not a string-prefix check) so a sibling directory whose
        # name is a superstring of ".ibkr_core" (e.g. ".ibkr_core_evil") can't
        # pass — see docs/audits/security-audit-2026-07-11.md M-2.
        allowed_root = Path.home() / ".ibkr_core"
        resolved = Path(path).expanduser().resolve()
        if resolved != allowed_root and not resolved.is_relative_to(allowed_root):
            # `collapse_home`, not str(allowed_root): the root is documented to the model as
            # `~/.ibkr_core` (this tool's own description), and the username is the only thing
            # the expanded form adds — noted by the 2026-07-11 audit, fixed 2026-09-14.
            return f"Blocked: import path must be under {collapse_home(str(allowed_root))}.", None
        if not resolved.exists():
            return f"File not found: {path}", None
        flex = FlexQueryClient(self._config, self._store, self._cache)
        trades = flex.import_from_file(str(resolved))
        archive = flex.last_archive_result
        if archive is not None and not archive.ok:
            return (
                f"⚠ {Path(path).name} NOT stored ({archive.kind}): {archive.reason}\n"
                f"  None of its rows were stored. Fix: {archive.remedy}"
            ), None
        if not trades:
            return f"No trades found in {path}.", None
        dates = sorted(t["time"][:10] for t in trades)
        lines = [
            f"Imported {len(trades)} trades from {Path(path).name}: {dates[0]} → {dates[-1]}.",
        ]
        lines.extend(_format_coverage(self._store.get_trade_date_coverage()))
        return "\n".join(lines), None

    def _check_flex_coverage(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Report trade activity date range and total count from the local Flex store.

        Activity report only — does not verify completeness against source XMLs.
        Use verify_flex_import for a true source-vs-SQLite integrity check.
        """
        cov = self._store.get_trade_date_coverage()
        if not cov["oldest"]:
            return "No trade history in store. Run sync_flex_archive or sync_flex_trades first.", None
        return "\n".join(_format_coverage(cov)), None

    def _verify_flex_import(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Verify Flex import completeness against source XML archives on Drive.

        Every XML in account_data/ is checked against the Flex dataset: a file with a
        tradeID the dataset does not hold is listed as missing, whatever the manifest says
        of it. Until 2.2.0 two kinds of file skipped that check, and a statement the import
        had refused read "hash verified" above a count of its own trades as missing
        (found 2026-12-10). A file whose pull was refused (manifest `verified_at` NULL) is
        listed "refused at pull, re-import" whatever the tradeID check says, since its trades
        can all be held by other statements; storing the file itself ends that (review
        finding 1, 2026-12-11). When nothing is missing:
          - Manual archives (ClaudIA_Full_Activity_*.xml): registered in the manifest
            as pre-validated on first encounter; their hash is never re-checked (user
            confirmed integrity).
          - Auto-synced archives (flex_U*.xml): manifest entry written at sync time with
            SHA-256. If the hash matches, the file is the one that was synced ("hash
            verified"). If it differs or there is no entry, it is reported as
            cross-checked and the manifest entry is rewritten.

        Flags within-file duplicate tradeIDs (raw_count != unique_count) — should never
        occur from IBKR but is surfaced transparently if it does.

        Read-only. Never modifies trade data. IBKR XML is the authoritative source.
        Updates verified_at in the manifest after each successful check.
        """
        import hashlib
        from datetime import UTC, datetime

        from ibkr_core_mcp.flex_query import FlexQueryClient

        if self._cache is None:
            return (
                "verify_flex_import requires Google Drive (GOOGLE_DRIVE_FOLDER_ID not set). "
                "Source XML archives are stored in account_data/ on Drive.",
                None,
            )

        xml_files = self._cache.download_account_files(extension=".xml")
        if not xml_files:
            return (
                "No .xml files found in account_data/ on Drive. "
                "Flex XML archives are uploaded automatically after each sync.",
                None,
            )

        # The Flex dataset's tradeIDs — what every reader reports — not the legacy table's
        # (register F20). An unreadable dataset holds none, so every XML tradeID is missing.
        try:
            with FlexDataset.open(self._config.sqlite_path) as flex:
                db_ids: frozenset[str] = flex.trade_ids()
        except StoreError:
            db_ids = frozenset()
        now = datetime.now(UTC).isoformat()
        all_xml_ids: set[str] = set()
        file_lines: list[str] = []
        issues: list[str] = []

        for filename, content in xml_files:
            xml_text = content.decode("utf-8")
            sha256 = hashlib.sha256(content).hexdigest()

            # Determine source type from filename convention:
            #   ClaudIA_Full_Activity_*.xml → manual (user-validated historical archive)
            #   flex_U*.xml                 → auto (ClaudIA Flex Web Service sync)
            is_manual = filename.startswith("ClaudIA_Full_Activity_")
            source = "manual" if is_manual else "auto"

            try:
                unique_ids, raw_count = FlexQueryClient.extract_execution_ids(xml_text)
            except Exception as exc:
                file_lines.append(f"  ✗ PARSE ERROR  {filename}: {redact_error(exc)}")
                issues.append(filename)
                continue

            entry = self._store.get_flex_import_entry(filename)
            all_xml_ids |= unique_ids
            # NULL only where the pull's statement was refused; no other writer, in any version,
            # leaves it NULL. Storing the file itself sets it (`FlexQueryClient._import_text`).
            refused_at_pull = entry is not None and entry["verified_at"] is None

            # Every file, before anything is reported complete: does the dataset hold it?
            missing = unique_ids - db_ids
            if missing:
                if is_manual:
                    reason = "pre-validated archive"
                elif entry is None:
                    reason = "first check"
                elif refused_at_pull:
                    reason = "refused at pull"
                elif entry["sha256"] != sha256:
                    reason = "hash mismatch — file changed since sync"
                else:
                    reason = "hash unchanged since sync"
                dupe_note = _dupe_note(raw_count, len(unique_ids), verbose=is_manual)
                file_lines.append(
                    f"  ✗ {len(missing)} missing  {filename}  ({len(unique_ids)} in XML, {reason}){dupe_note}"
                )
                file_lines.append(f"    Missing tradeIDs (first 5): {sorted(missing)[:5]}")
                issues.append(filename)
                continue

            if refused_at_pull:
                # Its tradeIDs can all be held by other statements, or it can hold none: that
                # says nothing of this statement, which the pull did not store. So it is never
                # marked verified here (review finding 1, 2026-12-11).
                file_lines.append(f"  ✗ refused at pull, re-import  {filename}  ({len(unique_ids)} tradeIDs)")
                issues.append(filename)
                continue

            if is_manual:
                # Manual archives are pre-validated. Register in manifest on first encounter;
                # mark verified_at = imported_at (integrity confirmed by user, not re-checked).
                if entry is None:
                    self._store.log_flex_import(
                        filename=filename,
                        sha256=sha256,
                        trade_id_count=len(unique_ids),
                        raw_trade_count=raw_count,
                        source="manual",
                        imported_at=now,
                        verified_at=now,
                    )
                dupe_note = _dupe_note(raw_count, len(unique_ids), verbose=True)
                file_lines.append(f"  ✓ pre-validated  {filename}  ({len(unique_ids)} tradeIDs){dupe_note}")
                continue

            # Auto-synced file: check hash against manifest.
            if entry is not None and entry["sha256"] == sha256:
                # The file is the one recorded at sync time, and the dataset holds its trades.
                self._store.mark_flex_import_verified(filename, now)
                dupe_note = _dupe_note(raw_count, len(unique_ids))
                file_lines.append(f"  ✓ hash verified  {filename}  ({len(unique_ids)} tradeIDs){dupe_note}")
                continue

            # Hash mismatch or first encounter for an auto file, nothing missing.
            reason = "first check" if entry is None else "hash mismatch — file changed since sync"
            dupe_note = _dupe_note(raw_count, len(unique_ids))
            file_lines.append(f"  ✓ cross-checked  {filename}  ({len(unique_ids)} tradeIDs, {reason}){dupe_note}")
            self._store.log_flex_import(
                filename=filename,
                sha256=sha256,
                trade_id_count=len(unique_ids),
                raw_trade_count=raw_count,
                source=source,
                imported_at=entry["imported_at"] if entry else now,
                verified_at=now,
            )

        total_missing = all_xml_ids - db_ids
        lines = [
            "Flex Import Integrity Check",
            f"  {len(xml_files)} XML file(s) in Drive account_data/",
            f"  {len(db_ids)} tradeIDs in the Flex dataset",
            "",
            *file_lines,
            "",
            "Aggregate (union of all source files):",
            f"  Unique tradeIDs across all XMLs : {len(all_xml_ids)}",
            f"  Present in SQLite               : {len(all_xml_ids & db_ids)}",
            f"  Missing from SQLite             : {len(total_missing)}",
        ]
        if issues:
            lines.append(f"  Action: re-import {len(issues)} file(s) using import_flex_file or sync_flex_archive.")
        else:
            lines.append("  Result: all source tradeIDs confirmed present in SQLite.")

        return "\n".join(lines), None

    def _get_live_orders(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return working orders (all statuses except Filled/Cancelled/ApiCancelled/Expired) across all instrument types.

        Origin is determined from the order_ref prefix ('CLAUDIA-' = ClaudIA-staged) rather
        than clientId, which this endpoint does not document and did not send on any row on
        2026-11-12 (`_own_origin`). Origin is where an order was placed, not whether it can
        be changed — IBKR's per-order flags on `get_order_status` answer that (register F47).
        order_ref is IBKR's real Live Orders field (snake_case); orderRef/cOID/clientOrderId
        are kept as fallbacks only (see claudia_ui's docs/project-status.md Known Gaps in that repo, found 2026-07-10).
        """
        try:
            orders = self._client.get_live_orders()
        except IBKRAPIError as exc:
            # Surfaced here rather than through _safe_error, which would render this as
            # "IBKR gateway returned an error (HTTP 0)" and drop the one sentence that
            # matters: we did NOT establish that there are no orders. The message names
            # no internals, so returning it is safe — same reasoning as _run_backtest's
            # sandbox errors.
            return (
                f"Could not read live orders: {redact_error(exc)}\n"
                f"**This is not the same as having none.** Do not tell the user their "
                f"order list is empty. Run diagnose_orders to see the raw response.",
                None,
            )
        if not orders:
            return "No open orders.", None
        lines = []
        by_id = {str(o.get("orderId")): o for o in orders}
        for o in orders:
            ticker = o.get("ticker") or o.get("symbol") or "?"
            side = o.get("side", "?")
            qty = o.get("totalSize", "?")
            price = o.get("price", "MKT")
            status = o.get("status", "?")
            # The row's `timeInForce` is NOT shown as the order's TIF: it reads `CLOSE` for a
            # DAY order — in no IBKR enum — measured on a stock (2026-09-24) and on a future
            # (ES stop, 2026-10-02), and "TIF=CLOSE" reads as an at-the-close order. IBKR's
            # own sentence for the order (`orderDesc`, e.g. "Buy 1 F Limit 5.10, Day") says it
            # in words; the raw field is printed under its own name only without one (F8).
            description = " ".join(str(o.get("orderDesc") or "").split())
            raw_tif = o.get("timeInForce") or o.get("tif") or ""
            order_ref = _order_reference(o)
            # One rule for both views (`_order_origin`): the reference is definitive, clientId
            # unreliable, and a bracket child reads its parent's origin through `parentId`.
            origin = _order_origin(o, by_id, external=_EXTERNAL_LIVE)
            # outsideRTH decides when a stop on a US future can trigger. The row carries
            # it undocumented — measured 2026-09-04: False on a stock GTC limit, None on an
            # ES futures limit — so three states, and None must read as not reported.
            rth = o.get("outsideRTH")
            rth_str = "not-reported" if not isinstance(rth, bool) else ("yes" if rth else "no")
            said = f'IBKR: "{description}"' if description else f"timeInForce={raw_tif}"
            line = (
                f"- orderId={o.get('orderId', '?')} {ticker} {side} {qty} @ {price} "
                f"[{status}] {said} outsideRTH={rth_str} origin={origin}"
            )
            if order_ref and not order_ref.startswith("CLAUDIA-"):
                line += f" ref={order_ref}"
            lines.append(line)
        return f"Live orders ({len(orders)}):\n" + "\n".join(lines), None

    def _diagnose_orders(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return the raw unfiltered orders response to diagnose empty results."""
        raw = self._client.get_orders_raw()
        orders = raw.get("orders", raw) if isinstance(raw, dict) else raw
        if not isinstance(orders, list):
            return (
                f"Unexpected response shape — not a list.\n"
                f"Response type: {type(raw).__name__}\n"
                f"Raw response:\n{json.dumps(raw, indent=2, default=json_default)}"
            ), None
        if not orders:
            return (
                "Orders list is genuinely empty in the raw IBKR response.\n"
                "No orders exist at the server level — not a filtering issue.\n"
                f"Full raw response:\n{json.dumps(raw, indent=2, default=json_default)}"
            ), None
        # Show every order with all fields + note which would be filtered
        terminal = {"Filled", "Cancelled", "ApiCancelled", "Expired"}
        lines = []
        by_id = {str(o.get("orderId")): o for o in orders}
        for o in orders:
            status = o.get("status", "MISSING")
            filtered = " [FILTERED by get_live_orders]" if status in terminal or not status else ""
            order_ref = _order_reference(o)
            client_id = o.get("clientId", "absent")
            origin = _order_origin(o, by_id, external="EXTERNAL")
            lines.append(
                f"orderId={o.get('orderId')} ticker={o.get('ticker', o.get('symbol'))} "
                f"side={o.get('side')} qty={o.get('totalSize')} price={o.get('price')} "
                f"status={status} origin={origin} clientId={client_id} "
                f"ref={order_ref or 'none'}{filtered}"
            )
        return (
            f"Endpoint used: /iserver/account/orders\nRaw IBKR orders ({len(orders)} total):\n" + "\n".join(lines)
        ), None

    def _get_ledger(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return per-currency cash ledger: NLV, cash, market values, P&L, interest, dividends.

        IBKR returns the ledger keyed by currency code plus a synthetic 'BASE' aggregate.
        BASE is excluded — per-currency keys are the authoritative values.
        Futures and interest rows are suppressed when zero to keep output clean.
        """
        account_id, err = self._first_account_id()
        if err:
            return err, None
        ledger = self._client.get_account_ledger(account_id)
        if not ledger:
            return "No ledger data returned.", None

        # IBKR ledger is keyed by currency (e.g. {"USD": {...}, "BASE": {...}}).
        # BASE is a synthetic aggregate; prefer currency-specific keys first.
        currencies = [k for k in ledger if k != "BASE"] or list(ledger.keys())
        lines: list[str] = []
        for currency in currencies:
            data = ledger.get(currency, {})
            if not isinstance(data, dict):
                continue

            def _f(key: str, _data: dict[str, Any] = data) -> float | None:
                """Return the ledger value, or None when IBKR did not report a usable one.

                Returned 0.0 for anything float() choked on, so a missing or
                thousands-separated value rendered as a bolded "**$0.00**". Zero is a
                plausible, actionable number for a brokerage account — "unknown" is not
                zero, and nothing in the reply told them apart.
                """
                raw = _data.get(key)
                if raw is None or raw == "":
                    return None
                try:
                    return float(str(raw).replace(",", "").strip())
                except (ValueError, TypeError):
                    return None

            nlv = _f("netliquidationvalue")
            cash = _f("cashbalance")
            stock = _f("stockmarketvalue")
            fut_mv = _f("futuresonlymv")
            unrealized = _f("unrealizedpnl")
            realized = _f("realizedpnl")
            fut_pnl = _f("futuresonlypnl")
            interest = _f("accruals")
            dividends = _f("dividends")

            lines.append(f"Account Ledger ({currency}):")
            lines.append(f"  Net Liquidation Value : **{_money(nlv)}**")
            lines.append(f"  Cash Balance          : {_money(cash)}")
            lines.append(f"  Stock Market Value    : {_money(stock)}")
            if fut_mv:
                lines.append(f"  Futures Market Value  : {_money(fut_mv)}")
            lines.append(f"  Unrealized P&L        : **{_money_signed(unrealized)}**")
            lines.append(f"  Realized P&L          : **{_money_signed(realized)}**")
            if fut_pnl:
                lines.append(f"  Futures P&L           : **{_money_signed(fut_pnl)}**")
            if interest:
                lines.append(f"  Interest Accrued      : {_money_signed(interest)}")
            if dividends:
                lines.append(f"  Dividends             : {_money_signed(dividends)}")

        return "\n".join(lines) if lines else json.dumps(ledger, indent=2, default=json_default), None

    def _get_allocation(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return portfolio allocation breakdown by asset class, sector, and industry."""
        account_id, err = self._first_account_id()
        if err:
            return err, None
        allocation = self._client.get_account_allocation(account_id)
        return json.dumps(allocation, indent=2, default=json_default), None

    def _get_pa_periods(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return valid period strings for Portfolio Analyst queries from IBKR's /pa/allperiods endpoint.

        ## Purpose
        Call this before get_pa_performance when unsure which period values IBKR accepts.
        get_pa_transactions does not take a period — it takes a symbol (resolved to a conid).
        Documented period values (verified 2026-06-26): "1D", "7D", "MTD", "1M", "YTD", "1Y".
        Always fetch from this endpoint rather than hardcoding — IBKR may return a subset
        based on account age/type.

        ## Raw response fallback
        When the extraction logic cannot recognize IBKR's response shape, the raw IBKR
        response is returned so the caller can identify the correct key and update
        client.get_pa_periods() accordingly.
        """
        account_ids, err = self._all_account_ids()
        if err:
            return err, None
        periods = self._client.get_pa_periods(account_ids)
        if periods:
            return "Valid PA periods:\n" + "\n".join(f"  - {p}" for p in periods), None
        # Extraction failed — fetch raw response to help diagnose the unknown shape.
        raw = self._client.get_pa_periods_raw(account_ids)
        return (
            f"get_pa_periods returned no periods. "
            f"Raw IBKR response (use this to identify the correct response key):\n"
            f"{json.dumps(raw, indent=2, default=json_default)}"
        ), None

    def _get_pa_performance(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return Portfolio Analyst performance metrics for the requested period."""
        account_ids, err = self._all_account_ids()
        if err:
            return err, None
        perf = self._client.get_pa_performance(account_ids, inputs["period"])
        return json.dumps(perf, indent=2, default=json_default), None

    def _get_pa_transactions(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Transaction history from IBKR Portfolio Analyst — all origins, not session-scoped.

        ## When to use this tool
        This is the correct tool for finding today's trades from any origin (mobile app, TWS,
        CP API, web portal). Unlike get_trades source='live' (CP API session-scoped), PA
        uses IBKR's back-office data which is not tied to the current session.
        Use this when: a trade was placed via mobile or TWS and does not appear in get_trades.

        ## Availability timing
        PA uses IBKR back-office data. Timing relative to same-day execution is not
        stated in the official docs. Observed: same-day fills appear accessible, but this
        has not been confirmed across all trade origins and time zones.

        ## Instrument scope
        IBKR's /pa/transactions endpoint takes `conids`, not a period string — and only one
        conid per call is supported. `symbol` is resolved to a conid via
        `_resolve_snapshot_conid` (same dispatch used by get_market_snapshot/get_contract_info).
        `days` is an optional lookback window; omit it for IBKR's default range.

        ## vs Flex (sync_flex_trades)
        Both cover all origins. Flex is T+1 (yesterday at best) but provides multi-year
        authoritative history. PA is faster (likely same-day) but limited to recent periods.
        """
        symbol = inputs["symbol"].upper()
        sec_type = inputs.get("sec_type", "STK")
        currency = inputs.get("currency", "USD")
        days = inputs.get("days")
        resolved = self._resolve_snapshot_conid(symbol, sec_type, None)
        if resolved.error:
            return resolved.error, None
        conid = resolved.conid
        account_ids, err = self._all_account_ids()
        if err:
            return err, None
        txns = self._client.get_pa_transactions(account_ids, [conid], currency, days)
        if not txns:
            return f"No transactions found for {symbol}.", None

        lines = []
        total_amount = 0.0
        for t in txns:
            if not isinstance(t, dict):
                continue
            date = str(t.get("date") or t.get("settleDate") or "?")[:10]
            desc = t.get("desc") or t.get("description") or t.get("type") or "?"
            amount = t.get("amount") or t.get("netCash") or 0
            try:
                amount = float(amount)
            except (ValueError, TypeError):
                amount = 0.0
            total_amount += amount
            lines.append(f"- {date} {desc}: {amount:+.2f}")

        return (
            f"PA Transactions — {symbol} ({len(lines)} records, all origins):\n"
            + "\n".join(lines[:50])
            + (f"\n  (showing first 50 of {len(lines)})" if len(lines) > 50 else "")
            + f"\nNet total: {total_amount:+.2f}"
        ), None

    def _get_contract_info(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return full contract details and trading rules for any instrument type."""
        symbol = inputs["symbol"].upper()
        sec_type = inputs.get("sec_type", "STK")
        resolved = self._resolve_snapshot_conid(symbol, sec_type, None)
        if resolved.error:
            return resolved.error, None
        conid = resolved.conid
        info = self._client.get_contract_info_and_rules(conid)
        return json.dumps(info, indent=2, default=json_default), None

    def _get_option_chain(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return the option chain via the documented secdef/search → strikes flow.

        Reimplemented 2026-07-07 (audit register item 6). client.get_option_chain()
        now performs the two-step documented flow and returns all expiry months plus
        call/put strikes for the requested month (default: nearest expiry).
        """
        symbol = inputs["symbol"].upper()
        month = inputs.get("month")
        exchange = inputs.get("exchange", "SMART")
        chain = self._client.get_option_chain(symbol, month=month, exchange=exchange)
        return json.dumps(chain, indent=2, default=json_default), None

    def _run_scanner(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Run an IBKR market scanner for any instrument type (STK, FUT, ETF, etc.)."""
        instrument = inputs.get("instrument", "STK")
        params = {
            "instrument": instrument,
            "location": inputs.get("location_code", "STK.US.MAJOR"),
            "scanCode": inputs["scan_code"],
            "secType": instrument,  # pass through — not hardcoded to STK
            "filter": [],
        }
        results = self._client.run_iserver_scanner(params)
        if not results:
            return f"Scanner returned no results for {inputs['scan_code']}.", None
        max_r = inputs.get("max_results", 25)
        lines = [
            f"{i + 1}. {r.get('symbol', r.get('contractDescription', {}).get('symbol', '?'))} "
            f"({r.get('contractDescription', {}).get('exchange', '?')})"
            for i, r in enumerate(results[:max_r])
        ]
        return f"Scanner: {inputs['scan_code']} — {len(results)} results:\n" + "\n".join(lines), None

    def _get_notifications(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return FYI notifications and unread count from the IBKR notification centre."""
        max_r = inputs.get("max_results", 10)
        notifications = self._client.get_notifications(max_r)
        # The list is the answer and the count is decoration, so a failing count must not
        # discard a list that arrived. /fyi/unreadnumber returned HTTP 423 "waiting for
        # reply" on four consecutive attempts against a healthy authenticated gateway on
        # 2026-09-16 while /fyi/notifications answered normally throughout.
        try:
            unread: int | None = self._client.get_unread_count()
        except IBKRCoreError as exc:
            log.warning("_get_notifications: unread count unavailable: %s", redact_error(exc))
            unread = None
        count = f"{unread} unread" if unread is not None else "unread count unavailable"
        if not notifications:
            return f"No FYI notifications. {count[0].upper()}{count[1:]}.", None
        # IBKR names these fields with letter codes — `MS` title, `R` read flag, `D` epoch
        # date — and sends no `isRead`, `headline` or `title` at all. Reading those three
        # rendered every notification as "- [UNREAD] ?", which is what this tool returned
        # from the day it was written until 2026-09-16. Read through the payload keys
        # rather than the model's attributes so a record that failed validation, and so
        # arrived as a plain dict, still renders.
        #
        # On `R`'s polarity: IBKR documents it as "Return if the notification was read or
        # not. Value Format: 0: Disabled; 1: Enabled", so 1 is the flag set. This comment
        # said `R: 1` had **never been observed** and that the read branch rested on the
        # documentation alone — true until 2026-09-16, when the opt-in write was finally
        # run with the account holder's permission. `mark_notification_read` on one of
        # three notifications flipped that one from `R: 0` to `R: 1` and left the other
        # two at `0`. Both halves matter: the polarity is confirmed, and the write is
        # targeted rather than global (audit finding API-20).
        # Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/fy-is-and-notifications/get-a-list-of-notifications.md
        lines = [
            f"- [{('read' if n.get('R') else 'UNREAD')}] {n.get('MS') or n.get('headline') or '?'}"
            for n in notifications
        ]
        return f"FYI Notifications ({count}):\n" + "\n".join(lines), None

    def _add_indicators(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Indicators on the last cached bar, with TradingView's settings — see `_indicator_report`."""
        symbol = inputs["symbol"].upper()
        timeframe = inputs["timeframe"]
        period = inputs["period"]
        end = inputs["end"]
        settings = _indicator_settings(inputs)
        if isinstance(settings, str):
            return settings, None
        outside, hours_note, _ = _hours(inputs, default=False, why="by default")
        if not self._cache.check(symbol, timeframe, period, end, outside_rth=outside):
            return self._cache_miss_text(symbol, timeframe, period, end, outside), None
        df = self._cache.load(symbol, timeframe, period, end, outside_rth=outside)
        row = self._cache.entry(symbol, timeframe, period, end, outside_rth=outside)
        header = f"Indicators for {symbol} {timeframe}, {hours_note} ({_last_bar_text(df, row)}):"
        return _indicator_report(df, settings, header, timeframe, outside), None

    def _run_backtest(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Execute a vectorised backtest strategy on cached OHLCV bars and return performance metrics."""
        symbol = inputs["symbol"].upper()
        timeframe = inputs["timeframe"]
        period = inputs["period"]
        end = inputs["end"]
        code = inputs["code"]
        strategy_name = inputs.get("strategy_name", "")
        outside, hours_note, _ = _hours(inputs, default=False, why="by default")
        if not self._cache.check(symbol, timeframe, period, end, outside_rth=outside):
            return self._cache_miss_text(symbol, timeframe, period, end, outside), None
        df = self._cache.load(symbol, timeframe, period, end, outside_rth=outside)
        # Annualise with the bar size actually backtested, the same way _get_analytics
        # does. Hardcoding 252 here made run_backtest and get_analytics disagree by
        # sqrt(periods/252) on identical bars — 8.8x for 5-minute data — and the wrong
        # figure was then persisted and re-emitted in the PineScript header (2026-09-16).
        periods = _analytics.periods_for_timeframe(timeframe)
        caveat = None
        if periods is None:
            periods = 252
            caveat = (
                f"  NOTE: timeframe '{timeframe}' not recognized — annualised metrics "
                "computed with the daily default (252 periods/yr)."
            )
        try:
            result = _run_backtest(code, df, strategy_name=strategy_name, symbol=symbol, periods=periods)
        except BacktestError as exc:
            # Sandbox errors are errors in code the LLM itself wrote — the detail is
            # required for self-correction. The child redacts and caps a runtime error
            # at 300 characters; a compile error leaves the child uncapped, since none of
            # the strategy has run, so this limit is its only cap and keeps a
            # multi-violation RestrictedPython list whole up to 1,000 (review 2026-09-13;
            # the compile-error half corrected 2026-11-19).
            cols = ", ".join(str(c) for c in df.columns)
            return (
                f"Backtest failed: {redact_error(exc, limit=1000)}\n"
                f"  Available df columns: {cols}\n"
                "  Contract: strategy code receives df (raw OHLCV — indicators are "
                "NOT pre-computed; derive them in the code) and must set "
                "df['signal'] with 1=long, 0=flat, -1=short. Allowed: pd/np safe "
                "subsets, DataFrame methods; no imports or I/O."
            ), None
        try:
            self._store.save_backtest(result.to_dict())
        except Exception as exc:
            log.warning("_run_backtest: failed to persist result to store: %s", redact_error(exc))
        lines = [
            f"Backtest: {strategy_name or 'Unnamed'} on {symbol} {timeframe} ({period}, {hours_note})",
            f"  Total Return:  {result.total_return:.1%}",
            f"  Sharpe Ratio:  {result.sharpe:.2f}",
            f"  Sortino Ratio: {result.sortino:.2f}",
            f"  Max Drawdown:  {result.max_drawdown:.1%}",
            f"  Round Trips:   {result.num_trades}",
            f"  Win Rate:      {result.win_rate:.1%} (per trade)",
            f"  Expectancy:    {result.expectancy:+.2%} per trade",
            f"  Profit Factor: {'n/a — no losing trade' if result.profit_factor is None else f'{result.profit_factor:.2f}'}",
        ]
        if caveat:
            lines.append(caveat)
        return "\n".join(lines), None

    def _generate_pinescript(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Generate a PineScript v5 script — indicator study or backtest-derived strategy.

        source='indicators' (default) emits an indicator study; source='backtest'
        rebuilds the most recent stored run_backtest result (optionally filtered by
        strategy_name) and emits a strategy() script via pinescript.strategy_from_backtest,
        with the real stored metrics in the header. strategy_from_signals is not wired —
        the signal series is never persisted (Python-API-only, see pinescript.py).
        """
        symbol = inputs["symbol"].upper()
        source = inputs.get("source", "indicators")
        strategy_name = inputs.get("strategy_name", "")

        if source == "backtest":
            runs = self._store.get_backtests(symbol=symbol, strategy=strategy_name or None)
            if not runs:
                which = f" named {strategy_name!r}" if strategy_name else ""
                return (
                    f"No stored backtest{which} for {symbol}. "
                    "Run run_backtest first — its result is persisted and this tool "
                    "generates the strategy script from the most recent run."
                ), None
            row = runs[0]
            result = BacktestResult(
                symbol=row.get("symbol") or symbol,
                strategy_name=row.get("strategy_name") or f"{symbol} Strategy",
                total_return=row.get("total_return") or 0.0,
                sharpe=row.get("sharpe") or 0.0,
                sortino=row.get("sortino") or 0.0,
                max_drawdown=row.get("max_drawdown") or 0.0,
                num_trades=row.get("num_trades") or 0,
                win_rate=row.get("win_rate") or 0.0,
            )
            # df is only used for timeframe inference; fall back to an empty frame
            # (infers '1D') when the bars aren't in cache under the provided keys.
            df = pd.DataFrame()
            timeframe = inputs.get("timeframe")
            period = inputs.get("period")
            end = inputs.get("end")
            if timeframe and period and end and self._cache.check(symbol, timeframe, period, end):
                df = self._cache.load(symbol, timeframe, period, end)
            return _pinescript.strategy_from_backtest(result, df), None

        indicators_list = inputs.get("indicators", ["rsi", "macd"])
        script = _pinescript.indicator_script(strategy_name or f"{symbol} Indicators", indicators_list, {})
        return script, None

    def _preview_order(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return a whatif order preview (commission, margin impact) without submitting.

        sec_type routes contract resolution (_resolve_snapshot_conid): STK (default),
        IND, BOND, FUT (front month), or CASH ('BASE.QUOTE'). OPT is not supported.
        Price mapping per order type follows the CP API place-order spec.
        """
        # Order type names are IBKR's (OpenAPI `orderType` enum: MKT, LMT, STP, STOP_LIMIT,
        # MIDPRICE, TRAIL, TRAILLMT). Only the types this tool can fully parameterize are
        # offered: TRAIL/TRAILLMT need trailingAmt/trailingType, which it does not take.
        # MOC/LOC are NOT offered either, and not because they are undocumented — this comment
        # said "not in the documented type list" until 2026-10-05, which holds for that enum
        # only: IBKR's order-type pages document `"orderType": "MOC"` / `"LOC"` for the Web
        # API, and a stock's contract rules list them. Whether the gateway accepts them is
        # unmeasured, so they are not previewed here (docs/order-management-examples.md
        # § Time in force, part 5).
        # Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order
        _VALID_ACTIONS = frozenset({"BUY", "SELL"})
        _VALID_ORDER_TYPES = frozenset({"MKT", "LMT", "STP", "STOP_LIMIT", "MIDPRICE"})
        # Four of the five values in IBKR's `tif` enum — "Allowed values: DAY, IOC, GTC, OPG,
        # PAX" (https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-orders/submit-new-order;
        # the place-order page above carries no TIF list, which this comment used to cite).
        # PAX is defined nowhere in IBKR's documentation (searched 2026-10-05) and is in neither
        # F's nor ES's contract rules, so it is not offered; GTD, OVT and OND are in no
        # enum and are returned per contract by /iserver/contract/rules — not offered here.
        # A preview is for ONE time in force and says which (register F7): every preview used
        # to be sent as DAY, silently, so a GTC order was previewed as a different order than
        # the one proposed.
        _VALID_TIFS = ("DAY", "GTC", "IOC", "OPG")
        given_tif = inputs.get("tif")
        tif = str(given_tif).upper() if given_tif else "DAY"
        symbol = inputs["symbol"].upper()
        action = inputs["action"].upper()
        # A fraction is previewed AS GIVEN (register F37, claudia_ui #18): `int()` previewed 1000 for
        # a 1000.5 ticket, so the preview did not describe the order about to be proposed. IBKR's
        # whatif takes `quantity` as a float ("Used to designate the total number of shares traded",
        # archived reference) and accepts a fraction where the contract's rules permit it (measured
        # 2026-10-06: EUR.USD 1000.5 priced; CHF.USD 1000.5 → IBKR's own HTTP 500). A whole number
        # stays an int, as every preview until now was sent.
        quantity = _whole_or_fraction(inputs["quantity"])
        order_type = inputs.get("order_type", "MKT").upper()
        limit_price = inputs.get("limit_price")
        stop_price = inputs.get("stop_price")
        sec_type = inputs.get("sec_type", "STK").upper()

        if action not in _VALID_ACTIONS:
            return f"Invalid action {action!r}. Must be BUY or SELL.", None
        if order_type not in _VALID_ORDER_TYPES:
            return f"Invalid order_type {order_type!r}. Must be one of: {', '.join(sorted(_VALID_ORDER_TYPES))}.", None
        if not math.isfinite(quantity) or quantity <= 0:
            # `1e400` is valid JSON and parses to `inf`; `inf <= 0` is False, and the old `int()` raised
            # before any request — so not finite is refused here, never POSTed as `Infinity` (review).
            return f"Invalid quantity {quantity}. Must be a positive number.", None
        if tif not in _VALID_TIFS:
            return f"Invalid tif {tif!r}. Must be one of: {', '.join(_VALID_TIFS)}.", None
        if order_type == "LMT" and limit_price is None:
            return "order_type='LMT' requires limit_price.", None
        if order_type == "STP" and stop_price is None:
            return "order_type='STP' requires stop_price.", None
        if order_type == "STOP_LIMIT":
            if stop_price is None:
                return "order_type='STOP_LIMIT' requires stop_price (and limit_price).", None
            if limit_price is None:
                return "order_type='STOP_LIMIT' requires limit_price (and stop_price).", None

        resolved = self._resolve_snapshot_conid(symbol, sec_type, None)
        if resolved.error:
            return resolved.error, None
        conid = resolved.conid
        # The result names the contract it priced, with its conid (claudia_ui gap #96): the
        # model proposes with a conid only when a result has shown it one, and this result
        # used to print just the symbol it was asked for. A future is named in IB's strings
        # by the function the market-data tools use; one IBKR cannot describe keeps the
        # resolver's listing ("name unknown", never a guess) and the preview still runs.
        listing = resolved
        if sec_type == "FUT":
            named = self._futures_listing(symbol, conid)
            if not named.error:
                listing = named

        account_id, err = self._first_account_id()
        if err:
            return err, None

        order: dict[str, Any] = {
            "conid": conid,  # IBKR requires int
            "orderType": order_type,
            "side": action,
            "quantity": quantity,  # an int for a whole number, the fraction itself otherwise (F37)
            "tif": tif,
        }
        if sec_type in ("FUT", "FOP"):
            # Required for US Futures and Futures Options — CME Group Rule 536-B
            # Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order
            #
            # `extOperator` is documented beside `manualIndicator`, but IBKR rejects any
            # non-empty value on this account class as undocumented field 8089 — the
            # finding that made `place_order` stop sending it (2026-07-23). This path kept
            # sending it, so EVERY futures preview failed while the placement it previews
            # worked. Re-confirmed live 2026-09-20: two whatifs on ES Dec-26 identical but
            # for this field — without it accepted with full margin impact, with it
            # HTTP 500 {"error":"Can not contain field # 8089"}. Do not reinstate it
            # without a live probe saying IBKR changed its mind.
            order["manualIndicator"] = True
        # Price-field mapping per the CP API place-order spec: `price` is the limit
        # for LMT/STOP_LIMIT, the stop for STP, the option price cap for MIDPRICE;
        # `auxPrice` is the stop for STOP_LIMIT.
        if order_type in ("LMT", "MIDPRICE") and limit_price is not None:
            order["price"] = float(limit_price)  # IBKR requires float
        elif order_type == "STP" and stop_price is not None:
            order["price"] = float(stop_price)
        elif order_type == "STOP_LIMIT" and limit_price is not None and stop_price is not None:
            order["price"] = float(limit_price)
            order["auxPrice"] = float(stop_price)

        result = self._client.get_order_preview(account_id, order)
        headline = f"Order Preview: {action} {quantity} {symbol} ({order_type}, {tif})"
        stated = tif if given_tif else "DAY — none was given, so this preview is for a DAY order"
        return _format_order_preview(result, headline, time_in_force=stated, contract=listing.describe()), None

    def _get_pnl(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return real-time account/model-partition P&L (daily + unrealized), not per-position.

        GET /iserver/account/pnl/partitioned returns ONE summary row per account/model
        partition (e.g. "U1234567.Core") — rowType, dpl (daily), nl (net liquidity),
        upl (unrealized), el (excess liquidity), mv (margin value). There is no
        per-position/conid breakdown in this endpoint at all, despite an earlier
        version of this docstring claiming one; for per-position detail use
        get_positions instead. Verified against
        https://www.interactivebrokers.com/docs/web-api/v1/endpoints/accounts/account-profit-and-loss
        (scraped 2026-07-02, re-verified 2026-07-07).

        Cold-gateway quirk (live-verified 2026-07-17, see
        docs/plans/2026-07-17-account-pnl-display-fixes.md in the sibling claudia_ui
        repo): on a fresh gateway session this endpoint returns an empty {"upnl": {}}
        even when the account has open positions and real P&L, until something has
        subscribed to the spl WebSocket topic at least once. If the first call comes
        back empty, this method self-primes via _prime_pnl_subscription() (a
        best-effort WS subscribe/unsubscribe touch) and retries the REST call once
        before giving up — callers never need to know about the warm-up quirk.
        """
        pnl = self._client.get_pnl()
        partitions = pnl.get("upnl") if isinstance(pnl, dict) else None
        if not partitions or not isinstance(partitions, dict):
            self._prime_pnl_subscription()
            # /iserver/account/pnl/partitioned is rate-limited to 1 req/5secs
            # (rate_limiter.py); the WS priming round-trip above is usually well
            # under that on localhost, so pace the retry explicitly rather than
            # relying on with_retry's reactive 429 backoff to absorb it.
            import time

            time.sleep(1)
            pnl = self._client.get_pnl()
            partitions = pnl.get("upnl") if isinstance(pnl, dict) else None
        if not partitions or not isinstance(partitions, dict):
            return "No P&L data returned. Ensure IBKR gateway is connected.", None
        lines = ["Real-time P&L:"]
        upnl_total = 0.0
        dpnl_total = 0.0
        for account, row in partitions.items():
            if not isinstance(row, dict):
                continue
            try:
                upl = float(row.get("upl") or 0)
                dpl = float(row.get("dpl") or 0)
            except (ValueError, TypeError):
                log.warning("Non-numeric P&L for %s, skipping partition", account)
                continue
            upnl_total += upl
            dpnl_total += dpl
            nl = row.get("nl")
            el = row.get("el")
            extra = f"  net_liq={float(nl):.2f}" if isinstance(nl, (int, float)) else ""
            extra += f"  excess_liq={float(el):.2f}" if isinstance(el, (int, float)) else ""
            lines.append(f"  {account}: unrealized={upl:+.2f}  daily={dpl:+.2f}{extra}")
        lines.append(f"\nTotal unrealized P&L: {upnl_total:+.2f}")
        lines.append(f"Total daily P&L:      {dpnl_total:+.2f}")
        return "\n".join(lines), None

    def _prime_pnl_subscription(self) -> None:
        """Best-effort warm-up touch for IBKR's spl (account P&L) WS topic.

        Live-verified 2026-07-17 (docs/plans/2026-07-17-account-pnl-display-fixes.md
        in the sibling claudia_ui repo): GET /iserver/account/pnl/partitioned returns
        an empty {"upnl": {}} on a cold gateway session — even with open positions and
        real P&L — until something has subscribed to the spl WebSocket topic at least
        once. Merely sending the "spl+{}" subscribe message is enough; no tick needs
        to actually arrive (a live 45s wait received none, yet the very next REST call
        returned real data). Same class of undocumented warm-up dependency as
        /iserver/marketdata/snapshot (see _get_market_snapshot's two-call retry below).

        Only called by _get_pnl when the first REST call comes back empty. Must never
        raise: any failure here (auth, connect, WS hiccup) is swallowed and logged as
        a warning, so it degrades to _get_pnl's pre-existing "No P&L data" message
        instead of crashing the tool call.

        Caveat: BrowserCookieAuth.apply() is a synchronous, unbounded call (no
        internal timeout) — a stuck OS keychain-access prompt could block this
        whole method. Same pre-existing risk as IBKRClient's own construction and
        mcp_server.py's _stream_loop; not new here, and in practice the keychain
        item is normally already unlocked by the time get_pnl is first called.
        """
        try:
            import requests

            from ibkr_core_mcp.auth import BrowserCookieAuth
            from ibkr_core_mcp.local_browser import _run_async
            from ibkr_core_mcp.streaming import IBKRWebSocket

            async def _touch() -> None:
                session = requests.Session()
                # IBKR_AUTH_BROWSER is read inside BrowserCookieAuth since API-10
                # (2026-09-17). This site used to read it and the other two construction
                # sites did not, so the variable worked here and nowhere else.
                BrowserCookieAuth().apply(session)
                cookie = session.headers.get("Cookie", "")
                ws = IBKRWebSocket(self._config.gateway_url, cookie)
                try:
                    await ws.connect()
                    await ws.subscribe_pnl()
                    await ws.unsubscribe_pnl()
                finally:
                    await ws.disconnect()

            _run_async(_touch())
        except Exception as exc:
            log.warning("_get_pnl: failed to prime spl WS subscription: %s", redact_error(exc))

    def _get_analytics(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return return, CAGR, Sharpe, Sortino, Calmar, and drawdown stats from cached bars.

        Annualised metrics scale with the bar timeframe via
        analytics.periods_for_timeframe(); an unrecognized timeframe falls back to
        daily (252 periods/yr) with an explicit caveat appended to the output.
        """
        symbol = inputs["symbol"].upper()
        timeframe = inputs["timeframe"]
        period = inputs["period"]
        end = inputs["end"]
        outside, hours_note, _ = _hours(inputs, default=False, why="by default")
        if not self._cache.check(symbol, timeframe, period, end, outside_rth=outside):
            return self._cache_miss_text(symbol, timeframe, period, end, outside), None
        df = self._cache.load(symbol, timeframe, period, end, outside_rth=outside)
        returns = df["close"].pct_change().dropna()
        periods = _analytics.periods_for_timeframe(timeframe)
        caveat = None
        if periods is None:
            periods = 252
            caveat = (
                f"  NOTE: timeframe '{timeframe}' not recognized — annualised metrics "
                "computed with the daily default (252 periods/yr)."
            )
        report = _analytics.full_report(returns, periods=periods)
        lines = [
            f"Analytics for {symbol} {timeframe} ({period}–{end}, {hours_note}, {periods} periods/yr):",
            f"  Total Return:       {report['total_return']:.1%}",
            f"  CAGR:               {report['cagr']:.1%}",
            f"  Sharpe Ratio:       {report['sharpe']:.2f}",
            f"  Sortino Ratio:      {report['sortino']:.2f}",
            f"  Calmar Ratio:       {report['calmar']:.2f}",
            f"  Max Drawdown:       {report['max_drawdown']:.1%}",
            f"  Max DD Duration:    {report['max_drawdown_duration']} bars",
            f"  Bars analyzed:      {report['num_bars']}",
        ]
        if caveat:
            lines.append(caveat)
        return "\n".join(lines), None

    def _search_contract(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Resolve a symbol to exactly one listing, or ask which one was meant.

        **This returns one contract or a question — never a menu.** For STK it delegates
        to `_resolve_stock_conid`, the same resolver `get_market_snapshot` and
        `get_contract_info` use, so there is one definition of "which listing did they
        mean" in this package rather than two that can drift apart.

        It used to return every listing `/iserver/secdef/search` produced, in that
        endpoint's undocumented order, while its description told the model to use it to
        discover conids. Measured live 2026-08-05, `contracts[0]` for IGV was the
        **Mexican** listing. Ranking the rows US-first and tagging them was tried first
        and rejected: it still left the *pick* to the model, so a correct outcome depended
        on the model reading a flag rather than on the code, and a list of plausible
        conids is exactly the ambiguity that priced a US ETF in pesos.

        The three outcomes, none of which is a guess:

        1. Exactly one US listing (or one matching an explicit `exchange`) — returned with
           its **currency**, which `_Resolved` carries so it cannot be dropped on the way
           out. `/iserver/secdef/search` has no currency field at all, so the old shape
           could not have stated it.
        2. Several, or none — the resolver's question is returned verbatim, naming every
           candidate. There is no conid in that reply to lift, which is the point: asking
           beats assuming.
        3. Not a stock — IND/BOND still pass through `/iserver/secdef/search` unchanged,
           because `/trsrv/stocks` is stocks-only and pretending otherwise would be a
           guess. That path is unranked and the description says so.

        Listing *discovery* (which exchanges trade a name) is not lost, it moved to where
        it is answered rather than implied: an ambiguous ticker names its candidates here,
        and `get_contract_info` returns `valid_exchanges` for a resolved one.
        """
        symbol = inputs["symbol"].upper()
        sec_type = inputs.get("sec_type", "STK").upper()
        exchange = inputs.get("exchange")

        if sec_type == "STK":
            resolved = self._resolve_stock_conid(symbol, exchange)
            if resolved.error:
                return resolved.error, None
            return (
                json.dumps(
                    {
                        "symbol": symbol,
                        "sec_type": "STK",
                        "conid": resolved.conid,
                        # "UNKNOWN" rather than omitted: a missing unit reads as "the
                        # usual currency", which is the assumption this exists to remove.
                        "currency": resolved.currency or "UNKNOWN",
                        "exchange": exchange or "US listing (default)",
                    },
                    indent=2,
                    default=json_default,
                ),
                None,
            )

        contracts = self._client.search_contract(symbol, sec_type)
        if not contracts:
            return f"No contracts found for {symbol} ({sec_type}).", None
        # default=json_default: search_contract returns Contract models, which serialise
        # back to the exact rows IBKR sent — every key, not the six the model names.
        return json.dumps(contracts, indent=2, default=json_default), None

    def _get_futures(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return the futures contracts for the given root symbols, sorted by expiry.

        `/trsrv/futures` returns its rows in no date order (measured 2026-09-10: Dec 2026
        first for ES, 21 rows) and the model once read list position as a volume ranking
        (claudia_ui gap #37). Rows are sorted per root symbol and the earliest carries
        `front_month: true` — see `_sorted_with_front_month`.

        The front-month row also carries `_contract` — the same block a FUT quote has,
        from the per-conid cache (`_futures_identity`), so one contract-info call for the
        one row the model quotes, not one per expiry. Until 2026-09-11 nothing measured
        gave the model a local symbol here, and it derived `ESU6` from the month-code
        convention and wrote "front month confirmed" (claudia_ui gap #37 residual (a)).
        A failed read leaves the row without the block — never a guess.
        """
        symbols = [s.upper() for s in inputs["symbols"]]
        futures = self._client.get_futures(symbols)
        if not futures:
            return f"No futures found for {', '.join(symbols)}.", None
        rows = _sorted_with_front_month(futures)
        for row in rows:
            if row.get("front_month") and isinstance(row.get("conid"), int):
                identity = self._futures_identity(row["conid"])
                if identity is not None:
                    row["_contract"] = identity
        return json.dumps(rows, indent=2, default=json_default), None

    def _listing_currency(self, conid: int) -> str | None:
        """Return the currency a listing trades in, or None if it could not be read.

        Every price this toolkit reports is denominated in *some* currency, and which one
        is a property of the listing, not of the ticker: IGV is USD on BATS and MXN on
        MEXI. A number without its unit is not a smaller answer than a number with it —
        it is a different and possibly wrong one, and nothing about "IGV 18.60" looks
        wrong until you know it was pesos.

        Returns None rather than raising, and callers must then say *currency unknown*
        rather than omit it. Silence is the one outcome that is not allowed: it reads as
        "the usual currency", which is exactly the assumption this exists to remove.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-sec-def-information-by-conid
                (GET /iserver/secdef/info; returns a LIST, live-verified 2026-07-28 —
                the wrapper's return annotation says dict, so both shapes are handled)
        """
        try:
            info: Any = self._client.get_secdef_info(conid)
        except IBKRCoreError:
            return None
        row = info[0] if isinstance(info, list) and info else info
        # `dict | IBKRResponse`: a typed `SecDefInfo` is a mapping, not a dict, and testing
        # for `dict` alone answered None for every listing once this endpoint was typed —
        # which makes the toolkit report "currency unknown" for prices it could read.
        if isinstance(row, dict | IBKRResponse) and row.get("currency"):
            return str(row["currency"])
        return None

    def _futures_identity(self, conid: int) -> dict[str, Any] | None:
        """The resolved contract named in IBKR's own terms, for a quote's `_contract` block.

        From `/iserver/contract/{conid}/info` — measured 2026-09-10 on ES 649180671:
        `local_symbol "ESU6"`, `contract_month "202609"`, `maturity_date "20260918"`,
        `company_name "E-mini S&P 500"`, `multiplier "50"`. Cached per conid. None when the
        read fails or carries no local symbol: the block is then omitted, never guessed.
        Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-contracts/get-instrument-info
        """
        cached = self._contract_identity.get(conid)
        if cached is not None:
            return cached
        try:
            info: Any = self._client.get_contract_info(conid)
        except IBKRCoreError:
            return None
        # A typed `ContractDetails` is a mapping, not a dict — see `_sorted_with_front_month`.
        if not isinstance(info, dict | IBKRResponse):
            return None
        local_symbol = str(info.get("local_symbol") or "").strip()
        if not local_symbol:
            return None
        identity: dict[str, Any] = {
            "local_symbol": local_symbol,
            "month": _month_token(info.get("contract_month")),
            "expires": _iso_date(info.get("maturity_date")),
            "name": str(info.get("company_name") or "").strip() or None,
            "exchange": str(info.get("exchange") or "").strip() or None,
        }
        try:
            identity["multiplier"] = float(info["multiplier"])
        except (KeyError, TypeError, ValueError):
            identity["multiplier"] = None
        self._contract_identity[conid] = identity
        return identity

    def _resolve_snapshot_conid(self, sym: str, sec_type: str, exchange: str | None) -> _Resolved:
        """Resolve one symbol to a conid using the correct endpoint for its sec_type.

        The single conid-resolution implementation for the toolkit (register item 15,
        docs/audits/claude-tools-audit-2026-07.md) — every handler needing a conid
        (_fetch_market_data, _get_contract_info, _preview_order, _get_market_snapshot,
        _create_price_alert) calls this rather than a duplicated STK/IND/BOND-only path.

        /iserver/secdef/search (used by search_contract) only documents support for
        STK, IND, BOND — NOT FUT or CASH. Using it for those types silently returns
        wrong or empty results. This dispatches to the documented endpoint per type:

        - STK: /trsrv/stocks (see _resolve_stock_conid) — the endpoint IBKR designates
          for symbol→conid resolution, and the only one carrying `isUS`. Defaults to the
          US listing and returns a question when that is not unique. It does NOT take
          "the first match": for IGV that was the Mexican listing, priced in MXN.
        - IND/BOND: /iserver/secdef/search (search_contract). If exchange is given,
          filters on `description` (the exchange code — there is no `exchange` key on
          these results) and errors when nothing matches, rather than substituting.
        - FUT: /trsrv/futures (get_futures) — returns the contracts for the root symbol,
          INCLUDING ones already past their last trade date (measured 2026-09-20: ESU6,
          ltd 20260918, still returned two days later). So the front month is the earliest
          row that is still tradeable, not simply the lowest expirationDate (gap #58).
        - CASH: /iserver/currency/pairs (get_currency_pairs) — symbol must be 'BASE.QUOTE'
          (e.g. 'EUR.USD'). Queries pairs for the base currency, then matches the
          'BASE.QUOTE' symbol exactly. NOT resolved via /iserver/secdef/search — CASH
          is not in that endpoint's documented secType list.

        Returns a `_Resolved`: the conid and the currency it trades in, or an error.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-contract-by-symbol
                https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/security-future-by-symbol (trsrv/futures)
                https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/currency-pairs
        """
        if sec_type == "FUT":
            futures = self._client.get_futures([sym])
            if not futures:
                return _Resolved(0, None, f"No futures contracts found for root symbol {sym}.")
            # Front month = earliest contract STILL TRADEABLE. IBKR keeps returning a contract
            # after its last trade date, so "earliest expiry" alone resolves a bare root to a
            # dead contract for days after each roll (gap #58). The rule is `front_month`,
            # the one a host imports.
            answer = front_month(futures)
            if answer.reason == "all_expired":
                return _Resolved(
                    0,
                    None,
                    f"Every futures contract IBKR returned for {sym} has passed its last trade date "
                    f"(latest {answer.last_trade_date}). Refusing to resolve an expired contract.",
                )
            # Only rows with a known date compete for "earliest". `min` over
            # `_expiration_key` keyed an undated row to 0, so a row carrying NO date beat
            # every dated one and a bare root resolved to the contract we know least about.
            # If nothing still tradeable is dated there is no earliest and `front_month`
            # names no row; this path then takes the first row that carries no date, as
            # good an answer as exists — an unknown date is still not a claim of expiry.
            front = answer.row if answer.row is not None else next(f for f in futures if not _last_trade_key(f))
            conid = front.get("conid")
            try:
                conid_int = int(conid) if conid else 0
            except (ValueError, TypeError):
                conid_int = 0
            if conid_int <= 0:
                return _Resolved(0, None, f"Futures contract for {sym} found but conid missing.")
            return _Resolved(conid_int, self._listing_currency(conid_int), None)

        if sec_type == "CASH":
            if "." not in sym:
                return _Resolved(0, None, f"FX pair {sym} must be in 'BASE.QUOTE' format (e.g. 'EUR.USD').")
            base, _, _quote = sym.partition(".")
            pairs = self._client.get_currency_pairs(base)
            if not pairs:
                return _Resolved(0, None, f"No FX pairs found for base currency {base}.")
            match = next((p for p in pairs if str(p.get("symbol", "")).upper() == sym), None)
            if not match:
                return _Resolved(0, None, f"FX pair {sym} not found among {base} pairs.")
            conid = match.get("conid")
            try:
                conid_int = int(conid) if conid else 0
            except (ValueError, TypeError):
                conid_int = 0
            if conid_int <= 0:
                return _Resolved(0, None, f"FX pair {sym} found but conid missing.")
            return _Resolved(conid_int, self._listing_currency(conid_int), None)

        if sec_type == "STK":
            return self._resolve_stock_conid(sym, exchange)

        contracts = self._client.search_contract(sym, sec_type)
        if not contracts:
            return _Resolved(0, None, f"Could not resolve conid for {sym} (as {sec_type}).")

        if exchange:
            # `description` carries the exchange code on /iserver/secdef/search results;
            # there is NO `exchange` key (live-probed 2026-07-28: the returned keys are
            # companyHeader, companyName, conid, description, restricted, sections,
            # symbol). Filtering on "exchange" therefore matched nothing in production
            # and fell through to the unfiltered list — a silently wrong listing, masked
            # by a unit-test mock that invented the field.
            matches = [c for c in contracts if str(c.get("description") or "").upper() == exchange.upper()]
            if not matches:
                available = ", ".join(sorted({str(c.get("description") or "?") for c in contracts}))
                return _Resolved(
                    0,
                    None,
                    (
                        f"{sym} ({sec_type}) has no listing on {exchange}. Available: "
                        f"{available}. Ask the user which one they mean — do not substitute "
                        f"another exchange."
                    ),
                    ambiguous=True,
                )
            contracts = matches

        conid = contracts[0].get("conid") or contracts[0].get("con_id")
        try:
            conid_int = int(conid) if conid else 0
        except (ValueError, TypeError):
            conid_int = 0
        if conid_int <= 0:
            return _Resolved(0, None, f"Contract found for {sym} but conid missing.")
        return _Resolved(conid_int, self._listing_currency(conid_int), None)

    def _resolve_stock_conid(self, sym: str, exchange: str | None) -> _Resolved:
        """Resolve a STK symbol to one conid, or return a question instead of a guess.

        A ticker is not a unique key. IBKR documents this outright: *"For a single
        product trading in multiple markets, IB will assign distinct `conids` for each
        combination of product and currency. For instance, AAPL stock trading in USD in
        the United States has a different `conid` than the same AAPL stock trading in
        MXN."* Worse, the same ticker can belong to **different companies** — live-probed
        2026-07-28: IGV is both ISHARES EXPANDED TECH-SOFTWA and I GRANDI VIAGGI SPA;
        VOD is both VODAFONE GROUP PLC and VODACOM GROUP LTD.

        This uses `/trsrv/stocks`, which IBKR calls *"designed specifically for resolving
        stock symbols into `conids`"* and which is the only endpoint that answers the
        US-listing question itself, via a documented `isUS` boolean per contract.
        `/iserver/secdef/search` — what this resolver used before — returns neither
        `isUS` nor a currency, and its result *order* is not documented as meaningful.
        It was being trusted anyway: `contracts[0]` for IGV is the **Mexican** listing
        (conid 325209548, MXN), which is how a US ETF was reported at an MXN price, while
        `contracts[0]` for AAPL happens to be NASDAQ. Right by luck, wrong by luck.

        The rule, and it is deliberately not instrument-specific:

        1. An explicit `exchange` wins. No listing on it is an error naming what exists —
           never a substitution.
        2. Otherwise prefer the US listing, since a bare ticker is a US ticker by
           convention. Exactly one `isUS` contract resolves.
        3. Zero or several US listings is a question, not a default. Return the
           candidates so the caller asks the user. **Asking beats assuming**: a wrong
           listing is a plausible number for the wrong instrument, which is worse than
           no number because nothing about it looks wrong.

        Args:
            sym: Ticker, already upper-cased by the caller.
            exchange: Optional exchange code (e.g. "BATS", "MEXI") that pins the listing.

        Returns:
            (conid, None) when exactly one listing is determined, else (0, question)
            where `question` names every candidate and tells the caller to ask.

        Source: https://www.interactivebrokers.com/campus/ibkr-api-page/web-api-staging/
                (Contracts → Equities; `GET /trsrv/stocks`, scraped 2026-07-28)
        """
        records = self._client.get_stocks([sym])
        if not records:
            return _Resolved(0, None, f"Could not resolve conid for {sym} (as STK).")

        # One row per (issuer, listing). `name` is carried down so an ambiguous ticker
        # can show WHICH company each candidate belongs to — the difference between
        # "same ETF, other currency" and "entirely different company".
        listings = [
            {
                "conid": c.get("conid"),
                "exchange": str(c.get("exchange") or "?"),
                "is_us": bool(c.get("isUS")),
                "name": str(r.get("name") or "?"),
            }
            for r in records
            for c in (r.get("contracts") or [])
        ]
        if not listings:
            return _Resolved(0, None, f"Could not resolve conid for {sym} (as STK).")

        def _pick(rows: list[dict[str, Any]]) -> _Resolved:
            try:
                conid_int = int(rows[0]["conid"] or 0)
            except (ValueError, TypeError):
                conid_int = 0
            if conid_int <= 0:
                return _Resolved(0, None, f"Contract found for {sym} but conid missing.")
            return _Resolved(
                conid_int,
                self._listing_currency(conid_int),
                None,
                name=rows[0]["name"] if rows[0]["name"] != "?" else None,
                exchange=rows[0]["exchange"] if rows[0]["exchange"] != "?" else None,
            )

        def _describe(rows: list[dict[str, Any]]) -> str:
            return "; ".join(
                f"{r['exchange']}{' (US)' if r['is_us'] else ''} — {r['name']} — conid {r['conid']}" for r in rows
            )

        if exchange:
            matches = [r for r in listings if r["exchange"].upper() == exchange.upper()]
            if not matches:
                return _Resolved(
                    0,
                    None,
                    (
                        f"{sym} has no listing on {exchange}. Available: "
                        f"{_describe(listings)}. Ask the user which one they mean — do not "
                        f"substitute another exchange."
                    ),
                    ambiguous=True,
                )
            return _pick(matches)

        us = [r for r in listings if r["is_us"]]
        if len(us) == 1:
            return _pick(us)

        if not us:
            return _Resolved(
                0,
                None,
                (
                    f"{sym} has no US listing. Candidates: {_describe(listings)}. Ask the "
                    f"user which listing they mean and re-call with that exchange — do not "
                    f"pick one, and do not report a price until they answer."
                ),
                ambiguous=True,
            )
        return _Resolved(
            0,
            None,
            (
                f"{sym} is ambiguous: {len(us)} US listings. Candidates: {_describe(us)}. "
                f"Ask the user which one they mean and re-call with that exchange — do not "
                f"pick one, and do not report a price until they answer."
            ),
            ambiguous=True,
        )

    def _get_market_snapshot(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return live market data snapshot for one or more symbols.

        Each quote is enriched with:
          _symbol       — ticker resolved from conid
          _data_status  — 'Live (Real-Time)' when subscribed; 'Delayed (15–20 min)' or
                          'Not Subscribed (no data — neither live nor delayed)' otherwise.
                          Derived from field 6509 (Market Data Availability, first char).
          _quote_time   — timestamp of the quote in ET (from field _updated, ms epoch).
                          Always report this to the user alongside price data.

        Price fields are named — last, bid, ask, high, low, change, change_pct, volume,
        volume_raw — from `streaming.SNAPSHOT_FIELD_NAMES` (`_named_quote_fields`); IBKR's
        numeric codes and its server bookkeeping never reach the model (2026-09-11).

          _currency     — the currency this listing trades in, or 'UNKNOWN'. Always
                          report it with the price, as an ISO code and never as a bare
                          '$': the same ticker is a different currency on a different
                          venue (IGV is USD on BATS, MXN on MEXI), and USD, MXN, CAD,
                          AUD, HKD and SGD all write prices with '$', so a bare symbol
                          is ambiguous, not merely terse.

                          The instruction that reaches the model is the one in this
                          tool's TOOL_DEFINITIONS "description" — this docstring does
                          not (`tools` returns TOOL_DEFINITIONS verbatim; nothing
                          appends __doc__). Live 2026-07-28: the description named
                          _data_status and _quote_time and said "always report both",
                          and ClaudIA reported both every time while rendering price as
                          a bare '$91.42'. Keep the two in step — a rule that lives only
                          here is a rule the model never sees.

        Contract resolution is dispatched per sec_type by _resolve_snapshot_conid() —
        STK via /trsrv/stocks (US listing by default, ambiguity returned as a question),
        IND/BOND via /iserver/secdef/search, FUT via /trsrv/futures (front month),
        CASH via /iserver/currency/pairs with 'BASE.QUOTE' symbol format.

        A symbol whose listing could not be determined is NOT silently dropped: its
        question is returned to the caller so the user can be asked which listing they
        meant. Reporting the other symbols while staying quiet about that one would be
        the same defect as picking a listing at random.

        Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/live-market-data-snapshot
                https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/market-data-availability
        """
        symbols = [s.upper() for s in inputs["symbols"]]
        sec_type = inputs.get("sec_type", "STK")
        exchange = inputs.get("exchange")
        conids: list[int] = []
        conid_to_sym: dict[int, str] = {}
        conid_to_ccy: dict[int, str | None] = {}
        conid_to_contract: dict[int, dict[str, Any]] = {}
        ambiguous: list[str] = []
        failed: list[str] = []
        for sym in symbols:
            resolved = self._resolve_snapshot_conid(sym, sec_type, exchange)
            if resolved.error:
                failed.append(sym)
                if resolved.ambiguous:
                    ambiguous.append(resolved.error)
            else:
                conids.append(resolved.conid)
                conid_to_sym[resolved.conid] = sym
                conid_to_ccy[resolved.conid] = resolved.currency
                if sec_type == "FUT":
                    contract = self._futures_identity(resolved.conid)
                    if contract:
                        conid_to_contract[resolved.conid] = contract
        if not conids:
            # The ambiguity questions ARE the answer when nothing resolved. Collapsing
            # them into "could not resolve" would throw away the one thing the user can
            # act on — which listing they meant.
            head = "\n".join(ambiguous) + "\n\n" if ambiguous else ""
            return f"{head}Could not resolve conids for: {', '.join(symbols)}.", None

        import time

        snapshot = self._client.get_market_snapshot(conids)

        # First call initializes the iServer subscription but returns no price fields.
        # Retry once after 1s — same two-call warmup pattern as /iserver/account/orders.
        # Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/live-market-data-snapshot
        def _has_prices(s: list[dict[str, Any]]) -> bool:
            return any(item.get("31") or item.get("84") or item.get("86") for item in s)

        if snapshot and not _has_prices(snapshot):
            time.sleep(1)
            snapshot = self._client.get_market_snapshot(conids)

        if not snapshot:
            return "No market snapshot data returned.", None

        # Enrich each item with _symbol, _data_status, and _quote_time.
        # Always surface all three to the user — live vs delayed and timestamp are mandatory.
        no_data: list[str] = []
        enriched: list[dict[str, Any]] = []
        for item in snapshot:
            cid = item.get("conid")
            sym = conid_to_sym.get(cid, str(cid)) if isinstance(cid, int) else str(cid)
            avail = str(item.get("6509", ""))
            first_char = avail[0] if avail else ""
            data_status = _MD_AVAILABILITY.get(first_char, f"Unknown ({avail})")

            updated_ms = item.get("_updated")
            if updated_ms:
                try:
                    dt = datetime.fromtimestamp(int(updated_ms) / 1000, tz=_ET)
                    quote_time = dt.strftime("%H:%M:%S ET")
                except Exception:
                    quote_time = str(updated_ms)
            else:
                quote_time = "unavailable"

            # N = no data (neither live nor delayed). Track for diagnostic note.
            if first_char == "N" or (not avail and not (item.get("31") or item.get("84") or item.get("86"))):
                no_data.append(f"{sym} (conid={cid})")

            # 'UNKNOWN' rather than an omitted key: a missing currency reads as "the
            # usual one", which is the assumption that let an MXN price be reported as
            # though it were USD. Absent is indistinguishable from USD; UNKNOWN is not.
            ccy = conid_to_ccy.get(cid) if isinstance(cid, int) else None
            enriched.append(
                {
                    "_symbol": sym,
                    "_currency": ccy or "UNKNOWN",
                    "_data_status": data_status,
                    "_quote_time": quote_time,
                    **(
                        {"_contract": conid_to_contract[cid]}
                        if isinstance(cid, int) and cid in conid_to_contract
                        else {}
                    ),
                    **_named_quote_fields(item),
                }
            )

        result = json.dumps(enriched, indent=2, default=json_default)
        notes = []
        # Ambiguity first: it is a question for the user, not a diagnostic, and it must
        # not be buried under the symbols that did resolve.
        notes.extend(ambiguous)
        if failed:
            notes.append(f"Could not resolve conid for: {', '.join(failed)} (as {sec_type}).")
        if no_data:
            notes.append(
                f"IBKR returned 'Not Subscribed' (6509=N) for: {', '.join(no_data)}. "
                "No data — neither real-time nor delayed. "
                "NYSE and NYSE Arca require separate market data subscriptions from NASDAQ "
                "even within a US equities bundle. "
                "Check: Account Management → Settings → Market Data Subscriptions. "
                "If the ticker is incorrect, please provide the right one. "
                "Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/market-data-availability"
            )
        if notes:
            result = "\n".join(notes) + "\n\n" + result
        return result, None

    def _get_trading_schedule(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return the trading schedule (hours, holidays) for a symbol on its exchange."""
        symbol = inputs["symbol"].upper()
        asset_class = inputs.get("asset_class", "STK")
        # Omitted, not "SMART" — and the old default was a reasonable mistake, not a
        # careless one. SMART is IBKR's smart-routing destination and is the correct
        # default nearly everywhere in this package (get_option_chain, secdef strikes and
        # the alert condition all pass it, all verified live 2026-09-16). This endpoint is
        # the exception: its `exchange` means *a venue with published trading hours*, not a
        # route, and SMART has none — so it returns an empty list rather than an error.
        # Measured on AAPL: SMART 0 rows, omitted 141, ISLAND 125. `symbol` is this tool's
        # only required input, so the minimal call answered `[]` for every equity (TOOL-R1).
        exchange = inputs.get("exchange", "")
        schedule = self._client.get_trading_schedule(asset_class, symbol, exchange)
        return json.dumps(schedule, indent=2, default=json_default), None

    def _get_alerts(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """List all price alerts configured on the IBKR server for this account."""
        account_id, err = self._first_account_id()
        if err:
            return err, None
        alerts = self._client.get_alerts(account_id)
        if not alerts:
            return "No price alerts configured.", None
        return json.dumps(alerts, indent=2, default=json_default), None

    def _create_price_alert(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Create an IBKR server-side price alert that fires via the mobile app
        regardless of session state.

        Conid resolution goes through _resolve_snapshot_conid (STK/IND/BOND via
        search_contract; FUT via get_futures front-month; CASH via
        get_currency_pairs) — NOT a raw search_contract call, which per client.py's
        documented endpoint scope only supports STK/IND/BOND and would silently
        mis-resolve or fail for FUT/CASH. See docs/audits/claude-tools-audit-2026-07.md.
        The alert condition's exchange is always "SMART" (IBKR's standard routing
        default, used throughout this codebase) since _resolve_snapshot_conid does
        not return a resolved listing exchange.
        """
        account_id, err = self._first_account_id()
        if err:
            return err, None
        symbol = inputs["symbol"].upper()
        sec_type = inputs.get("sec_type", "STK")
        operator = inputs["operator"]
        price = inputs["price"]
        tif = inputs.get("tif", "GTC")
        expire_time = inputs.get("expire_time", "")
        if tif == "GTD" and not expire_time:
            return (
                "tif='GTD' needs an expire_time — IBKR documents expireTime as "
                '"Used with a tif of GTD only", and a GTD alert with no expiry is not a '
                "request IBKR can act on. Pass expire_time as 'YYYYMMDD-HH:mm:ss', or use "
                "tif='GTC'."
            ), None
        outside_rth = inputs.get("outside_rth", False)
        repeat = inputs.get("repeat", False)
        resolved = self._resolve_snapshot_conid(symbol, sec_type, None)
        if resolved.error:
            return resolved.error, None
        conid_int = resolved.conid
        exchange = "SMART"
        name = inputs.get("name") or f"{symbol} {operator} {price}"
        alert = {
            "orderId": 0,
            "alertName": name,
            "alertMessage": "",
            # IBKR documents alertRepeatable and outsideRth as enums of 0 and 1. A Python
            # bool serialises to true/false, which is not what the enum says; alertRepeatable
            # was already cast and outsideRth was not (audit finding TOOL-02). The account
            # holder's own alert returns `condition_outside_rth: 0` — an int.
            "alertRepeatable": int(repeat),
            "expireTime": expire_time,
            "tif": tif,
            "outsideRth": int(outside_rth),
            # `isSizeCondition` was sent here until 2026-09-16 and appears in neither the
            # live create-alert page nor the archived capture — the same class of invention
            # as the `conditionType` removed from the condition below.
            "conditions": [
                {
                    # IBKR documents six Required condition fields: conidex, logicBind,
                    # operator, triggerMethod, type, value (timeZone for MTA only). Until
                    # 2026-09-16 this sent `conid` and `exchange` as two keys, omitted
                    # logicBind and triggerMethod, and added `conditionType: "Price"`,
                    # which IBKR documents nowhere — `type: 1` already means Price
                    # (audit finding TOOL-02). The account holder's own alert corroborates
                    # it: its GET detail returns conidex, condition_logic_bind and
                    # condition_trigger_method.
                    #
                    # Source: https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-alerts/create-alert.md
                    # (28,399 B, fetched 2026-09-16 with a fabricated control that returned
                    # "# Page Not Found"), corroborated by the archived body in
                    # docs/audits/audit-evidence/scrapes/cpapi-v1.md. That page is absent
                    # from llms.txt, which is why the index cannot find it; the
                    # v1/endpoints/alerts/create-or-modify-alert.md that five files cited
                    # is gone (TOOL-08, API-07).
                    "type": 1,  # 1 = Price
                    "conidex": f"{conid_int}@{exchange}",
                    "logicBind": "n",  # END — nothing follows a single condition
                    "operator": operator,
                    "triggerMethod": "0",  # IBKR: "the string representation of zero"
                    "value": str(price),
                }
            ],
        }
        try:
            result = self._client.create_alert(account_id, alert)
        except Exception as exc:
            honest = _alert_write_error(exc)
            if honest:
                return honest, None
            raise
        return json.dumps(result, indent=2, default=json_default), None

    def _modify_price_alert(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Update price, operator, name, or TIF on an existing alert (patch — unset fields unchanged).

        **FIXED 2026-09-16 (audit finding TOOL-01), verified against a live gateway.** This
        used to post the GET-detail response back to the create/modify endpoint with three
        camelCase keys set on top of it. The two endpoints do not share a vocabulary —
        measured against a real alert, not just documented:

        - `GET /iserver/account/alert/{order_id}` returns snake_case (`order_id`,
          `alert_name`, `alert_message`, `condition_outside_rth`,
          `conditions[].condition_operator`, …); the create/modify body is camelCase
          (`orderId`, `alertName`, `alertMessage`, `outsideRth`, `conditions[].operator`, …).
        - The counts — 34 detail keys, 19 request fields, three names in both — are stated
          once, above `_ALERT_DETAIL_TO_REQUEST`, and held by a test (TOOL-R6).

        `orderId` is not one of them, and it is the field that decides what the call means:
        "omitted or 0 creates, an existing alert id modifies that alert" (see
        `IBKRClient.create_alert`). The detail response supplies `order_id`. So this most
        likely performs a CREATE, leaving the original alert untouched and adding a second.

        `_alert_detail_to_request` performs the translation and the caller's patch is applied
        to the translated body, so an unset field is carried across unchanged rather than
        left behind under its old name.

        **The write still fails, for a different reason.** Posting the corrected body against
        a real alert returned `HTTP 403 - Access Denied` — the `>=`/`<=` operator block
        (`docs/ibkr-api-behaviors-reference.md` § Alerts). That test was worth running: it
        eliminates body shape as the cause of the block, which until then was an equally
        plausible explanation for every 403 this package had seen on an alert write.

        Do NOT try the obvious control of resending with a non-blocked operator against an
        alert you want to keep: the body carries `orderId`, so it modifies in place, and
        restoring the original requires `<=`, which 403s.
        """
        account_id, err = self._first_account_id()
        if err:
            return err, None
        alert_id = inputs["alert_id"]
        existing = self._client.get_alert(alert_id)
        if not existing:
            return f"Alert {alert_id} not found.", None
        # Translate FIRST, then patch. The detail response and the request body do not share
        # a vocabulary, so setting `alertName` on the raw response added a key beside the
        # stale `alert_name` instead of replacing it, and `orderId` — which is what makes
        # this a modify rather than a create — was never present at all (TOOL-01).
        body = _alert_detail_to_request(existing)
        if "name" in inputs:
            body["alertName"] = inputs["name"]
        if "tif" in inputs:
            body["tif"] = inputs["tif"]
        if "expire_time" in inputs:
            body["expireTime"] = inputs["expire_time"]
        if "outside_rth" in inputs:
            # IBKR's enum is 0/1. Create casts (TOOL-02); this wrote the caller's bool over
            # the translated body's int until 2026-09-17 (TOOL-R5).
            body["outsideRth"] = int(inputs["outside_rth"])
        if "price" in inputs or "operator" in inputs:
            conditions = body.get("conditions", [])
            if conditions:
                if "price" in inputs:
                    conditions[0]["value"] = str(inputs["price"])
                if "operator" in inputs:
                    conditions[0]["operator"] = inputs["operator"]
        if body.get("tif") == "GTD" and not body.get("expireTime"):
            # The same rule create_price_alert applies: IBKR documents expireTime as "used with
            # a tif of GTD only", and a GTD alert with no expiry is not a request it can act on.
            # The translated body carries the alert's own expire_time when it has one, so only
            # a GTD with no expiry from either side is refused (TOOL-R3).
            return (
                "tif='GTD' needs an expire_time — IBKR documents expireTime as \"Used with a tif "
                'of GTD only", and this alert carries no expiry. Pass expire_time as '
                "'YYYYMMDD-HH:mm:ss', or use tif='GTC'."
            ), None
        try:
            result = self._client.create_alert(account_id, body)
        except Exception as exc:
            honest = _alert_write_error(exc)
            if honest:
                return honest, None
            raise
        return json.dumps(result, indent=2, default=json_default), None

    def _delete_alert(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Permanently delete an IBKR price alert by ID for the primary account.

        Resolves the account via _first_account_id first; returns that error if no
        account is found. The deletion itself is not gated (alerts are not orders).
        """
        account_id, err = self._first_account_id()
        if err:
            return err, None
        result = self._client.delete_alert(account_id, inputs["alert_id"])
        return json.dumps(result, indent=2, default=json_default), None

    def _activate_alert(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Enable or disable an existing IBKR price alert without deleting it.

        The `activate` input defaults to True when omitted. Resolves the primary
        account via _first_account_id. Returns the raw IBKR response as JSON.
        """
        account_id, err = self._first_account_id()
        if err:
            return err, None
        activate = inputs.get("activate", True)
        result = self._client.activate_alert(account_id, inputs["alert_id"], activate)
        return json.dumps(result, indent=2, default=json_default), None

    def _get_watchlists(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return all watchlists and their constituent symbols from the IBKR account.

        IMPORTANT: Watchlists in TradingView are NOT the same as IBKR watchlists.
        This endpoint returns only watchlists created inside IBKR (TWS, mobile app,
        or Client Portal). TradingView has its own separate watchlist storage.
        """
        watchlists = self._client.get_watchlists()
        if not watchlists:
            return "No watchlists found in IBKR account.", None

        # /iserver/watchlists returns metadata only — no symbols. The contents live
        # behind a second call per watchlist, and no other tool exposes them, so this
        # handler makes those calls itself; otherwise the tool's "and their contents"
        # promise would be unfulfillable rather than merely unfulfilled.
        detailed: list[dict[str, Any]] = []
        lines = [f"IBKR watchlists ({len(watchlists)} found):\n"]
        skipped = 0
        for index, wl in enumerate(watchlists):
            wl_id = wl.get("id") or wl.get("watchlistId") or "?"
            wl_name = wl.get("name") or wl.get("watchlistName") or "?"
            flag = " (read-only, IB-created)" if wl.get("read_only") or wl.get("readOnly") else ""
            # Contents cost one call each and a real account carries ~36 lists (8 user +
            # 28 IB-created), so the fan-out is bounded. Every watchlist is still listed;
            # only the symbol lookup stops, and the count skipped is reported below.
            if index >= _WATCHLIST_CONTENTS_LIMIT:
                skipped += 1
                lines.append(f"  [{wl_id}] {wl_name}{flag}: (contents not fetched)")
                detailed.append(dict(wl))
                continue
            try:
                contents = self._client.get_watchlist(str(wl_id)) if wl_id != "?" else {}
            except Exception as exc:
                # One unreadable list must not blank out the others: name it and move on.
                lines.append(f"  [{wl_id}] {wl_name}{flag}: could not be read — {redact_error(exc)}")
                detailed.append({**wl, "_contents_error": redact_error(exc)})
                continue
            rows = contents.get("instruments") or contents.get("rows") or contents.get("symbols") or []
            symbols = [
                # fullName is the local symbol per IBKR's doc; the rest are tolerated variants.
                r.get("fullName") or r.get("ST") or r.get("symbol") or r.get("conid")
                for r in rows
                if isinstance(r, dict)
            ]
            rendered = ", ".join(str(s) for s in symbols if s is not None)
            lines.append(f"  [{wl_id}] {wl_name}{flag}: {rendered or '(empty)'}")
            detailed.append({**wl, "instruments": rows})

        if skipped:
            lines.append(
                f"\nContents were fetched for the first {_WATCHLIST_CONTENTS_LIMIT} watchlists; "
                f"{skipped} more are listed above without symbols, to bound the number of API "
                f"calls. Ask for a specific watchlist by name to see its contents."
            )
        # Raw response last so the structure stays transparent and ambiguous field
        # names can be checked against it rather than guessed from the summary.
        lines.append("\nRaw IBKR response:")
        # `json_default`, not `str`: this block is labelled "Raw IBKR response", and
        # `default=str` would render anything it did not understand as a Python repr
        # inside it — a fabricated raw response is worse than an error.
        lines.append(json.dumps(detailed, indent=2, default=json_default))
        return "\n".join(lines), None

    def _get_order_status(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Return current status and fill details for a specific order ID."""
        order_id = inputs["order_id"]
        status = self._client.get_order_status(order_id)
        return json.dumps(status, indent=2, default=json_default), None

    def _delete_cache(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Delete one dataset from the Drive market-data cache, keyed by symbol/timeframe/period/end.

        Checks existence first and returns a "No cached entry" message if absent,
        so a miss is reported rather than silently succeeding.
        """
        symbol = inputs["symbol"].upper()
        timeframe = inputs["timeframe"]
        period = inputs["period"]
        end = inputs["end"]
        outside, _, hours_word = _hours(inputs, default=False, why="by default")
        if not self._cache.check(symbol, timeframe, period, end, outside_rth=outside):
            return f"No cached entry for {symbol} {timeframe} ({period}, end={end}, {hours_word}).", None
        self._cache.delete(symbol, timeframe, period, end, outside_rth=outside)
        return f"Deleted cache entry for {symbol} {timeframe} ({period}, end={end}).", None

    def _validate_public_url(self, url: str) -> str | None:
        """SSRF guard: return None if `url` is safe to fetch directly (http/https,
        resolves to a public address), or a "Blocked: ..." message if not.

        Shared by every code path that can trigger a *local* fetch of an
        externally-sourced URL that reaches the local browser: `crawl_site`'s root,
        `fetch_page`'s URL, and `search_site`'s domain. All three can be model-supplied
        rather than
        typed by the user, and a deep crawl additionally follows links discovered on
        the page — which is why the browser-level guard exists on top of this one.

        Handles standard hostnames, IPv4/IPv6 literals, and decimal/hex-encoded IPs
        (e.g. http://2130706433/ = 127.0.0.1) by resolving before checking.

        This is one of two independent SSRF layers — see is_private_host's
        docstring in local_browser.py for why a Python-level pre-check alone
        (this method) cannot fully close a DNS-rebinding or redirect-based
        bypass, and how the second layer (a Playwright-level per-request guard
        installed by Crawl4AIScraper.scrape and crawl_site) closes it.

        Args:
            url: Candidate URL to validate before any local fetch.

        Returns:
            None if safe to fetch. Otherwise a human-readable "Blocked: ..." or
            "Invalid URL: ..." string suitable for returning directly to the LLM.
        """
        import urllib.parse

        from ibkr_core_mcp.local_browser import is_private_host

        try:
            parsed = urllib.parse.urlparse(url)
            if parsed.scheme not in ("http", "https"):
                return f"Blocked: only http/https URLs are supported (got {parsed.scheme!r})."
            host = (parsed.hostname or "").lower()
            if not host:
                return "Blocked: URL has no hostname."
            if is_private_host(host):
                return "Blocked: cannot fetch from localhost, link-local, or private/reserved addresses."
        except Exception as exc:
            return f"Invalid URL: {redact_error(exc)}"
        return None

    def _handle_firecrawl_search(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Handle the firecrawl_search tool — the one job only Firecrawl can do.

        Whole-web search: a query with no site in mind. `search_site` covers the
        domain-scoped case for free, and `AsyncUrlSeeder` cannot see past one host, so
        this is the sole remaining reason the Firecrawl dependency exists.

        Returns where to look, not what is there. `fetch_page` reads a chosen result —
        with a real browser, which measures better than Firecrawl's extraction anyway.
        """
        from ibkr_core_mcp.web_scraper import FirecrawlClient, FirecrawlError, WebDocsStore

        if not self._config.firecrawl_api_key:
            return (
                "firecrawl_search is not available: FIRECRAWL_API_KEY is not configured. "
                "Set it in .env to enable web search.",
                None,
            )
        if self._firecrawl is None:
            self._firecrawl = FirecrawlClient(self._config.firecrawl_api_key.get_secret_value())

        query = inputs.get("query", "").strip()
        limit = int(inputs.get("limit", 5))
        save_to_drive = bool(inputs.get("save_to_drive", False))
        wait_for_raw = inputs.get("wait_for_ms")
        wait_for_ms = int(wait_for_raw) if wait_for_raw is not None else None
        proxy = inputs.get("proxy") or None

        if not query:
            return "query must be non-empty.", None

        try:
            results = self._firecrawl.search(query, limit=limit, wait_for_ms=wait_for_ms, proxy=proxy)
        except FirecrawlError as exc:
            return f"Firecrawl search failed (HTTP {exc.status_code}): {redact_error(exc)}", None

        if not results:
            return f"No results found for: {query}", None

        # It finds; it does not read. Until 2026-07-30 this fanned out up to five
        # concurrent Crawl4AI browsers to re-fetch every result, because Firecrawl's
        # own extraction was the only thing standing between the model and the page.
        # fetch_page is now that route, and a far better one, so search returns what a
        # search should return: where to look. One responsibility per tool is what let
        # the whole two-engine ladder be deleted.
        #
        # This is the ONLY tool with a real HTTP status to judge by: Firecrawl returns
        # metadata.statusCode (int) and metadata.error (nullable str) per result, per its
        # documented response schema. crawl_site and fetch_page both pass metadata=None
        # because the local browser carries no status, so until 2026-08-07
        # assess_quality's status branch was unreachable in production — and this tool,
        # the one that could have used it, applied no quality signal at all. A 403 stub
        # rendered exactly like a real result.
        from ibkr_core_mcp.local_browser import assess_quality

        lines = [f"## Search results for: {query}\n"]
        readable = 0
        # url -> why it is unusable. Built here, beside the model-facing wording, and
        # handed to the Drive snapshot so the archive and the model cannot disagree
        # (WEB-04: the snapshot used to record a 403 stub verbatim with no marker).
        unusable: dict[str, str] = {}
        for i, r in enumerate(results, 1):
            markdown = r.get("markdown") or ""
            metadata = r.get("metadata") or {}
            verdict = assess_quality(markdown, metadata, r.get("url", ""))
            lines.append(f"### {i}. {r.get('title', '(no title)')}")
            lines.append(f"**URL:** {r.get('url', '')}\n")
            if verdict == "fallback":
                status = metadata.get("statusCode")
                why = f"HTTP {status}" if isinstance(status, int) and status >= 400 else None
                if not why:
                    why = f"error: {metadata['error']}" if metadata.get("error") else "almost no text extracted"
                unusable[r.get("url", "")] = f"Not usable content ({why})"
                # Annotated, never dropped: a host that refuses automated access is
                # itself useful, and dropping it would make the result count lie.
                lines.append(
                    f"⚠ **Not usable content** ({why}). Do not treat this as the source. "
                    f"If you need this page, fetch_page with a saved login profile may reach it."
                )
            else:
                readable += 1
                snippet = " ".join(markdown.split())[:400]
                if snippet:
                    lines.append(f"{snippet}…")
            lines.append("")
        lines.append(
            f"{readable} of {len(results)} result(s) returned usable text. "
            f"Use fetch_page on whichever of those URLs you want to read in full."
        )

        drive_note = ""
        if save_to_drive and readable == 0:
            # Same refusal, and the same reason, as crawl_site: filing an error page into
            # the archive would poison later research. Only an all-unusable set refuses —
            # a mixed set is still archived, with the unusable members marked.
            drive_note = (
                "\n\n**Nothing was saved to Drive** — no result returned usable text, and "
                "filing error pages into the archive would poison later research."
            )
        elif save_to_drive:
            if self._web_docs is None:
                self._web_docs = WebDocsStore(self._config)
            try:
                file_id = self._web_docs.save_search(query, results, notes=unusable)
                drive_note = f"\n\n*Snapshot saved to Drive (file ID: {file_id})*"
            except Exception as exc:
                log.warning("firecrawl_search: Drive save failed: %s", redact_error(exc))
                drive_note = "\n\n*Note: Drive snapshot failed — results shown above.*"

        return "\n".join(lines) + drive_note, None

    def _get_crawl4ai(self) -> Any:
        """Return the lazily-built Crawl4AIScraper, constructing it on first use.

        Five call sites shared this two-line idiom verbatim (both fallback paths, the
        search-result path, the crawl root rescue, and fetch_page). Constructing it
        lazily matters: `Crawl4AIScraper.__init__` is cheap, but importing it is not
        free and the `[scraper]` extra is optional, so a host that never scrapes never
        pays for it. See the `_crawl4ai` note in `__init__` for the threading caveat.
        """
        from ibkr_core_mcp.local_browser import Crawl4AIScraper

        if self._crawl4ai is None:
            self._crawl4ai = Crawl4AIScraper(self._config.crawl4ai_profiles_dir)
        return self._crawl4ai

    def _profile_hint(self, url: str) -> str:
        """Return one line on whether a saved login profile applies to `url`.

        Names the `create-profile` command for that exact domain when none does.
        Shared by every fetch_page outcome that has to explain a thin or missing
        result, because "no profile" is the single most likely cause on exactly the
        sites that tool exists for.
        """
        import urllib.parse

        from ibkr_core_mcp.local_browser import _resolve_profile_dir

        if _resolve_profile_dir(self._config.crawl4ai_profiles_dir, url) is not None:
            return "Used a saved login profile for this domain."
        domain = urllib.parse.urlparse(url).hostname or url
        return (
            f"No saved login profile for {domain}. If this is a paywalled site you "
            f"subscribe to, run `python -m ibkr_core_mcp.local_browser "
            f"create-profile {domain}` once — you log in by hand, and only the "
            f"resulting browser session is stored, locally."
        )

    def _handle_crawl_site(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Handle the crawl_site tool — archive a site to Drive with the local browser.

        The free replacement for `firecrawl_crawl`. Same Drive layout, same 48h manifest
        cache, same `WebDocsStore` — that store never knew which engine produced its
        pages, which is what makes the substitution a drop-in rather than a migration.

        Needs no Firecrawl key. It can also archive a site behind a login, which the paid
        rung could not do at all.

        Args:
            inputs: {"url", optional "max_pages", "max_depth", "force_refresh"}.

        Returns:
            (text, None) — a save summary, a cache-hit notice, or an honest failure.
        """
        from ibkr_core_mcp.local_browser import Crawl4AIUnavailableError, crawl_site
        from ibkr_core_mcp.web_scraper import WebDocsStore, content_bytes

        url = str(inputs.get("url", "")).strip()
        if not url:
            return "url must be non-empty.", None

        blocked = self._validate_public_url(url)
        if blocked:
            return blocked, None

        max_pages = int(inputs.get("max_pages", 25))
        max_depth = int(inputs.get("max_depth", 2))
        force_refresh = bool(inputs.get("force_refresh", False))

        # Drive is this tool's destination, not an optimisation, so a failure reaching it is
        # reported with its cause instead of falling through to `execute`'s catch-all, which
        # says only "encountered an unexpected error". The write below has always done this;
        # the read did not, so one OAuth failure was diagnosable in one direction and opaque
        # in the other (WEB-09).
        #
        # Construction is inside the try on purpose. `WebDocsStore.__init__` performs no
        # OAuth today and documents that, but it is another module's property and nothing
        # here enforces it: a guard that relies on it reopens the day construction acquires
        # a network call, and reopens *silently*, since the symptom is generic text rather
        # than a failing test.
        try:
            if self._web_docs is None:
                self._web_docs = WebDocsStore(self._config)
            cached = None if force_refresh else self._web_docs.get_cached_crawl(url)
        except Exception as exc:
            log.warning("crawl_site could not reach Drive for %s: %s", url, redact_error(exc))
            return (
                f"Crawl of {url} did not start: the Drive archive is unreachable "
                f"({redact_error(exc)}).\n"
                f"crawl_site exists to archive to Drive, so there is nothing useful it can do "
                f"without it. Re-authenticate and retry.",
                None,
            )

        if cached is not None:
            saved = len(cached["pages"])
            # "Saved N page(s)" read as a fresh measurement; it is a count from
            # index.json, and the .md files it names are not re-checked against
            # Drive. Verifying would cost N round-trips on every cache hit and
            # defeat the 48h cache, so the honest fix is to say what is known.
            return (
                f"Using cached crawl of {url} from Drive — nothing was re-fetched.\n"
                f"Crawled at: {cached['crawled_at']}\n"
                f"The cached manifest lists {saved} page(s); their contents were not "
                f"re-verified against Drive. Pass force_refresh=true to re-crawl.\n"
                f"Pages: " + ", ".join(p["url"] for p in cached["pages"][:10]) + ("..." if saved > 10 else ""),
                None,
            )

        try:
            pages = crawl_site(url, self._config.crawl4ai_profiles_dir, max_pages=max_pages, max_depth=max_depth)
        except Crawl4AIUnavailableError as exc:
            return (
                f"Cannot crawl {url}: {redact_error(exc)}\n"
                f'Install the local browser with `pip install "ibkr_core_mcp[scraper]"` '
                f"followed by `crawl4ai-setup`.",
                None,
            )
        except Exception as exc:
            log.warning("crawl_site failed for %s: %s", url, redact_error(exc))
            return f"Crawl of {url} failed: {redact_error(exc)}", None

        if not pages:
            return (
                f"Crawl of {url} produced no content.\n"
                f"{self._profile_hint(url)}\n"
                f"Likely causes: the site blocks automated browsers (a 1 B result at HTTP 401 "
                f"is anti-bot, and no login profile changes that), its content is rendered by "
                f"JavaScript that did not finish, or the root URL has no followable links.",
                None,
            )

        # A page count is not evidence of content, and an error page is still a page.
        # Live 2026-07-30: crawling `docs.crawl4ai.com/core/` returned exactly one 44-byte
        # page — nginx's "403 Forbidden" — and this handler reported "Crawl complete: saved
        # 1 page(s)" while filing that error page into the research archive. Same trap as
        # the old "saved 0 page(s)" success and fetch_page's "(1 B)" reply, third instance.
        #
        # assess_quality is the signal the rest of this codebase already branches on, so
        # this reuses it rather than inventing a threshold that could drift from it. Only
        # an all-"fallback" verdict refuses: "ambiguous" covers genuinely short pages, and
        # discarding those would be its own kind of wrong.
        from ibkr_core_mcp.local_browser import assess_quality

        if all(assess_quality(p["markdown"], None, p["url"]) == "fallback" for p in pages):
            biggest = max(pages, key=lambda p: len(p["markdown"].encode("utf-8")))
            snippet = " ".join(biggest["markdown"].split())[:120]
            return (
                f"Crawl of {url} fetched {len(pages)} page(s) but none of them is content "
                f"({content_bytes(pages)} B in total). **Nothing was saved to Drive** — "
                f"filing an error page into the archive would poison later research.\n"
                f'Largest page begins: "{snippet}"\n'
                f"{self._profile_hint(url)}\n"
                f"Usually this is an HTTP error page (a 403 on a directory path is common — "
                f"try a real page URL, not a path prefix), a login wall, anti-bot protection, "
                f"or JavaScript that never finished.",
                None,
            )

        try:
            manifest = self._web_docs.save_crawl(url, pages)
        except Exception as exc:
            return f"Crawl completed ({len(pages)} pages) but Drive save failed: {redact_error(exc)}", None

        saved = len(manifest["pages"])
        return (
            f"Crawl complete: saved {saved} page(s) ({content_bytes(pages)} B) from {url} to Drive.\n"
            f"Source: Crawl4AI (local browser, no credits spent)\n"
            f"{self._profile_hint(url)}\n"
            f"Crawled at: {manifest['crawled_at']}\n"
            f"Pages: " + ", ".join(p["url"] for p in manifest["pages"][:10]) + ("..." if saved > 10 else ""),
            None,
        )

    def _handle_search_site(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Handle the search_site tool — BM25-ranked page discovery within one domain.

        Finds; does not read. The reply is a ranked URL list, and `fetch_page` is what
        turns a chosen result into text. Keeping those separate is the whole reason the
        two-engine ladder could be removed: one tool per responsibility, nothing to
        arbitrate.

        Costs nothing — sitemaps and the Common Crawl index are public, so no key is
        checked and no credit is spent.

        Args:
            inputs: {"domain", "query", optional "limit", optional "source"}.

        Returns:
            (text, None) — a ranked list, or an honest message naming why there is none.
            Never raises: a missing browser package, an unreachable sitemap and a query
            that simply matched nothing are three different messages.
        """
        from ibkr_core_mcp.local_browser import Crawl4AIUnavailableError, search_site_detailed

        domain = str(inputs.get("domain", "")).strip()
        query = str(inputs.get("query", "")).strip()
        if not domain:
            return "domain must be non-empty.", None
        if not query:
            return "query must be non-empty.", None

        # Same SSRF guard as every other externally-sourced host in this class. The
        # seeder fetches this domain's sitemap over the network, so a model-supplied
        # "localhost" must be rejected here, before any request is made.
        blocked = self._validate_public_url(f"https://{domain}/")
        if blocked:
            return blocked, None

        limit = int(inputs.get("limit", 10))
        source = inputs.get("source") or "sitemap+cc"

        try:
            matches, stats = search_site_detailed(domain, query, limit=limit, source=source)
        except Crawl4AIUnavailableError as exc:
            return (
                f"Cannot search {domain}: {redact_error(exc)}\n"
                f"search_site needs the local browser package. Install it with "
                f'`pip install "ibkr_core_mcp[scraper]"` followed by `crawl4ai-setup`.',
                None,
            )
        except Exception as exc:
            # Broad by intent, matching _handle_fetch_page: an unreachable sitemap or a
            # Common Crawl outage must reach the model as something it can act on.
            log.warning("search_site failed for %s (%r): %s", domain, query, redact_error(exc))
            return f"Search of {domain} failed: {redact_error(exc)}", None

        if not matches:
            # Three different situations used to print the message below. Only the last
            # one earns it — and it is the only one where "do not retry" is safe advice.
            if not stats["discovered"]:
                return (
                    f"Could not search {domain}: no pages were discovered.\n"
                    f"The sitemap was empty, unreachable, or the seeder was blocked, so "
                    f"nothing was ever ranked against {query!r}. **This is a failure, not "
                    f"an answer** — it does not mean the site has no page on the subject. "
                    f"Try source='cc' (Common Crawl instead of the sitemap), crawl_site to "
                    f"walk the site directly, or firecrawl_search to look beyond it.",
                    None,
                )
            if not stats["scored"]:
                return (
                    f"Could not rank {domain}: {stats['discovered']} page(s) were discovered "
                    f"but none could be scored.\n"
                    f"Head extraction returned nothing to match {query!r} against, so there "
                    f"is no ranking. **This is a failure, not an answer.** Retry, or use "
                    f"crawl_site to read the pages directly.",
                    None,
                )
            return (
                f"No pages on {domain} matched {query!r}.\n"
                f"{stats['scored']} page(s) were read and scored — none of them is about "
                f"that. This is a real answer, not a failure: do not retry the same "
                f"query, and do not treat any page on this site as the source. "
                f"Try different wording, source='sitemap+cc' for wider coverage, or "
                f"firecrawl_search to look beyond this one domain.",
                None,
            )

        lines = [f"## {len(matches)} match(es) on {domain} for: {query}\n"]
        for i, m in enumerate(matches, 1):
            lines.append(f"{i}. **{m['title'] or '(no title)'}** — score {m['score']:.3f}")
            lines.append(f"   {m['url']}")
        lines.append("\nUse fetch_page on whichever URL you want to read.")
        return "\n".join(lines), None

    def _handle_fetch_page(self, inputs: dict[str, Any]) -> tuple[str, Any]:
        """Handle the fetch_page tool — one URL, straight to the local browser.

        The one tool for "read me this page". Goes straight to the local browser: no
        Firecrawl attempt, so no credit is spent being handed a subscription stub by a
        service that cannot log in, and a saved profile actually applies.

        Deliberately does not persist to Drive. `crawl_site` is the archiving tool;
        this one's result *is* the message.

        Args:
            inputs: {"url": <public http/https page URL>}.

        Returns:
            (text, None) — the page markdown plus a profile note, or an honest
            failure naming the cause. Never raises: an absent browser, a crashed
            browser and an empty page are three different messages, not tracebacks.
        """
        from ibkr_core_mcp.local_browser import Crawl4AIUnavailableError, assess_quality

        url = str(inputs.get("url", "")).strip()
        if not url:
            return "url must be non-empty.", None

        # Before the browser is constructed, not after: this tool hands a
        # model-supplied URL to a real browser, so a late check has already made
        # the request it was meant to prevent.
        blocked = self._validate_public_url(url)
        if blocked:
            return blocked, None

        try:
            page = self._get_crawl4ai().scrape(url)
        except Crawl4AIUnavailableError as exc:
            return (
                f"Cannot fetch {url}: {redact_error(exc)}\n"
                f"fetch_page needs the local browser. Install it with "
                f'`pip install "ibkr_core_mcp[scraper]"` followed by `crawl4ai-setup`.',
                None,
            )
        except Exception as exc:
            # Broad by intent: a crashed browser, a navigation timeout or a dead network
            # must reach the model as a message it can act on, not a traceback.
            log.warning("fetch_page failed for %s: %s", url, redact_error(exc))
            return f"Fetch of {url} failed: {redact_error(exc)}", None

        markdown = page.get("markdown", "")
        if not markdown:
            return (
                f"Fetch of {url} returned no content.\n"
                f"{self._profile_hint(url)}\n"
                f"Other likely causes: the page is rendered by JavaScript that did not "
                f"finish, or the site blocked an automated browser.",
                None,
            )

        # A byte count alone is not a warning. Live baseline 2026-07-28: wsj.com without a
        # login profile returns exactly 1 B, and "# Fetched: <url> (1 B)" followed by one
        # byte reads like a successful fetch of a short page. assess_quality is the same
        # signal crawl_site and firecrawl_search also branch on — word counts, paywall
        # so this reuses the repo's existing judgment rather than inventing a second
        # threshold that could drift away from it.
        #
        # metadata is None, not omitted by oversight: Crawl4AIScraper.scrape() returns
        # {"url", "markdown"} and nothing else, so there is no HTTP status here for
        # assess_quality's status_code >= 400 branch to read. Only its word-count and
        # paywall-marker checks apply on this path.
        caution = ""
        if assess_quality(markdown, None, url) != "ok":
            caution = (
                "\n\nNOTE: this content may be incomplete — a paywall stub, a blocked "
                "request, JavaScript that never finished, or simply a genuinely short "
                "page. Check it against what was asked for before treating it as the "
                "whole article."
            )

        return (
            f"# Fetched: {url}\n({len(markdown.encode('utf-8'))} B)\n{self._profile_hint(url)}{caution}\n\n{markdown}",
            None,
        )
