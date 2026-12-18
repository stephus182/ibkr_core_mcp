"""Tests for the complete-capture Flex import path.

The fixture is **synthetic**. Every account id, symbol, price and identifier is
fabricated. Real statements contain live account data and this package is published, so
no archived statement is committed here — the fixture instead reproduces, by hand, each
edge case the 2026-08-04 archive audit actually found:

* a `dateTime` with no time component (one `BookTrade` in six years of statements)
* `openCloseIndicator="C;O"` — a position flip, which must not read as a plain close
* an empty `openCloseIndicator` on a forex row
* a blank `ibExecID` (exactly one trade in the archive has none)
* multi-valued semicolon-delimited `notes`
* byte-identical sibling rows inside one statement (`Lot`, `WashSale`)
* IBKR's negative commission convention
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

import pytest

from ibkr_core_mcp.flex_import import (
    STATEMENT_CODES,
    FlexImportError,
    FlexNotAStatementError,
    execution_key_for,
    live_trade_rows,
    normalise_datetime,
    parse_notes,
    parse_statement,
)
from ibkr_core_mcp.flex_schema import ELEMENTS
from ibkr_core_mcp.flex_store import create_flex_tables, table_columns, upsert_flex_rows
from tests.flex_fixtures import element, statement, trade

# The builders live in tests/flex_fixtures.py so the script suites under tests/scripts/
# construct statements the same way this file does — one definition of "a synthetic
# statement", derived from ELEMENTS rather than hardcoded.
_trade = trade
_element = element
_statement = statement


# ── the invariant that makes this whole design checkable ────────────────────────


def test_every_attribute_in_the_xml_has_a_column():
    """No attribute IBKR emits may be silently dropped — the original defect."""
    xml = _statement(_trade())
    parsed = parse_statement(xml, "synthetic.xml")
    row = parsed.rows["Trade"][0]
    columns = set(table_columns("Trade"))
    for attr, (column, _type) in ELEMENTS["Trade"]["columns"].items():
        assert column in columns, f"{attr} has no column"
        assert column in row, f"{attr} produced no value"
    assert len(json.loads(row["raw_attrs"])) == len(ELEMENTS["Trade"]["columns"])


def test_unknown_attribute_is_a_hard_error_not_a_silent_drop():
    """If IBKR adds a field, the import must fail loudly rather than discard it."""
    xml = _statement(_trade().replace("<Trade ", '<Trade brandNewIBKRField="42" '))
    with pytest.raises(FlexImportError, match="brandNewIBKRField"):
        parse_statement(xml, "synthetic.xml")


def test_reserved_column_collision_is_rejected(monkeypatch):
    """An attribute snake_casing onto a meta column must raise, not overwrite it."""
    spec = dict(ELEMENTS["Trade"])
    spec["columns"] = {**spec["columns"], "srcFile": ("src_file", "TEXT")}
    monkeypatch.setitem(ELEMENTS, "Trade", spec)
    with pytest.raises(ValueError, match="reserved column"):
        table_columns("Trade")


# ── edge cases the real archive contained ───────────────────────────────────────


def test_date_only_datetime_parses_to_midnight():
    """One BookTrade in six years has a date with no time; it used to be skipped."""
    assert normalise_datetime("20260601") == "2026-06-01T00:00:00"
    assert normalise_datetime("20260601;093001") == "2026-06-01T09:30:01"
    assert normalise_datetime("") is None


def test_unparseable_datetime_raises_rather_than_skipping():
    with pytest.raises(FlexImportError, match="Unrecognised Flex dateTime"):
        normalise_datetime("June 1st")


def test_position_flip_and_forex_open_close_are_preserved_verbatim():
    xml = _statement(
        _trade(tradeID="1", ibExecID="e1", openCloseIndicator="C;O")
        + _trade(tradeID="2", ibExecID="e2", openCloseIndicator="", assetCategory="CASH")
    )
    rows = parse_statement(xml, "s.xml").rows["Trade"]
    assert rows[0]["open_close_indicator"] == "C;O"
    assert rows[1]["open_close_indicator"] is None


def test_blank_ib_exec_id_falls_back_to_trade_id():
    assert execution_key_for({"ibExecID": "abc", "tradeID": "999"}) == "abc"
    assert execution_key_for({"ibExecID": "", "tradeID": "999"}) == "flex:999"
    with pytest.raises(FlexImportError):
        execution_key_for({"ibExecID": "", "tradeID": ""})


def test_notes_are_split_and_every_code_is_documented():
    assert parse_notes("IA;P") == ["IA", "P"]
    assert parse_notes("") == []
    for code in ("P", "IA", "L", "R", "O", "C"):
        assert code in STATEMENT_CODES
    assert STATEMENT_CODES["L"] == "Ordered by IB (Margin Violation)"


def test_commission_sign_is_preserved_not_absolute():
    """IBKR reports a charge as negative; abs() would erase charge-vs-rebate."""
    row = parse_statement(_statement(_trade()), "s.xml").rows["Trade"][0]
    assert row["ib_commission"] == -1.25


def test_error_response_is_rejected_with_its_ibkr_message():
    xml = (
        "<FlexStatementResponse><Status>Warn</Status><ErrorCode>1019</ErrorCode>"
        "<ErrorMessage>Statement generation in progress.</ErrorMessage></FlexStatementResponse>"
    )
    with pytest.raises(FlexImportError, match="1019"):
        parse_statement(xml, "err.xml")


def test_a_payload_that_is_not_a_statement_raises_its_own_error_and_a_new_field_does_not():
    """The two have different fixes: download the statement again, or regenerate the schema
    (review finding 6, 2026-12-11). A subclass, so every `FlexImportError` caller still catches it."""
    from tests.flex_fixtures import TRUNCATED_XML, WARN_1019_XML

    for xml in (WARN_1019_XML, TRUNCATED_XML):
        with pytest.raises(FlexNotAStatementError):
            parse_statement(xml, "x.xml")
    with pytest.raises(FlexImportError, match="brandNewIBKRField") as drift:
        parse_statement(_statement(_trade().replace("<Trade ", '<Trade brandNewIBKRField="42" ')), "s.xml")
    assert not isinstance(drift.value, FlexNotAStatementError)
    assert issubclass(FlexNotAStatementError, FlexImportError)


# ── de-duplication semantics ────────────────────────────────────────────────────


def test_identical_sibling_rows_in_one_statement_are_both_kept():
    """Lot and WashSale genuinely contain byte-identical siblings; a plain content
    hash would silently drop them."""
    lot = _element("Lot", symbol="TEST", quantity="5", fifoPnlRealized="-10")
    parsed = parse_statement(_statement(lot + lot), "s.xml")
    uids = [r["row_uid"] for r in parsed.rows["Lot"]]
    assert len(uids) == 2 and uids[0] != uids[1]


def test_the_same_statement_imported_twice_does_not_duplicate():
    xml = _statement(_trade() + _element("Lot", symbol="TEST", quantity="5"))
    conn = sqlite3.connect(":memory:")
    create_flex_tables(conn)
    for _ in range(2):
        parsed = parse_statement(xml, "s.xml")
        for tag, rows in parsed.rows.items():
            upsert_flex_rows(conn, tag, rows)
    assert conn.execute("SELECT COUNT(*) FROM flex_trade").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM flex_lot").fetchone()[0] == 1
    conn.close()


# ── the live/Flex merge — the defect that produced 75 duplicate rows ─────────────


def _live(exec_id: str = "0000aaaa.60000001.01.01", side: str = "SELL") -> list[dict[str, Any]]:
    return [
        {
            "execution_id": exec_id,
            "symbol": "TEST",
            "side": side,
            "size": 10,
            "price": 100.5,
            "trade_time": "20260601;093001",
            "account": "U0000000",
            "commission": 1.25,
        }
    ]


def test_live_quantity_is_signed_from_side():
    assert live_trade_rows(_live(side="SELL"))[0]["quantity"] == -10
    assert live_trade_rows(_live(side="BUY"))[0]["quantity"] == 10


def test_live_and_flex_derive_the_same_execution_key():
    flex = parse_statement(_statement(_trade()), "s.xml").rows["Trade"][0]
    live = live_trade_rows(_live())[0]
    assert live["execution_key"] == flex["execution_key"]


@pytest.mark.parametrize("live_first", [True, False])
def test_live_and_flex_converge_on_one_row_in_either_order(live_first):
    """Live-then-Flex must enrich; Flex-then-live must not clobber."""
    flex = parse_statement(_statement(_trade(fifoPnlRealized="-154.43")), "s.xml").rows["Trade"][0]
    live = live_trade_rows(_live())[0]
    conn = sqlite3.connect(":memory:")
    create_flex_tables(conn)
    order = [live, flex] if live_first else [flex, live]
    for row in order:
        upsert_flex_rows(conn, "Trade", [row])
    count, source, pnl = conn.execute("SELECT COUNT(*), source, fifo_pnl_realized FROM flex_trade").fetchone()
    assert count == 1, "the same fill was stored twice"
    assert source == "flex", "Flex data must win regardless of arrival order"
    assert pnl == -154.43
    conn.close()


def test_client_portal_timestamp_format_parses():
    """The CP API uses YYYYMMDD-HH:MM:SS; Flex uses YYYYMMDD;HHMMSS. Both must parse.

    The colon form failed silently at first, storing every live fill with a NULL
    timestamp.
    """
    assert normalise_datetime("20260804-19:57:03") == "2026-08-04T19:57:03"
    assert normalise_datetime("20260804;195703") == "2026-08-04T19:57:03"


def test_live_rows_do_not_guess_a_trading_day():
    """The CP timestamp is UTC; a 21:00 ET fill is already tomorrow in UTC, so deriving
    trade_date from it would file the fill under the wrong session. IBKR supplies the
    authoritative tradeDate T+1 onto the same row."""
    row = live_trade_rows(_live())[0]
    assert row["date_time_iso"] == "2026-06-01T09:30:01"
    assert row["trade_date"] is None
    assert row["trade_date_iso"] is None


# ── realised P&L semantics — settled 2026-08-04 against IBKR's own totals ────────


def test_realised_pnl_must_not_be_filtered_on_open_close_indicator():
    """Some OPENING trades legitimately carry realised P&L.

    A buy that closes a short and opens a long is flagged `O` and still realises. One
    2025 statement differs from IBKR's own SymbolSummary by exactly the 1,071.75 held on
    two such rows, which is how the wrong filter was caught. Realised P&L is the sum over
    ALL trades.
    """
    xml = _statement(
        _trade(tradeID="1", ibExecID="e1", openCloseIndicator="C", fifoPnlRealized="-100")
        + _trade(tradeID="2", ibExecID="e2", openCloseIndicator="O", fifoPnlRealized="857.40")
    )
    rows = parse_statement(xml, "s.xml").rows["Trade"]
    all_trades = sum(r["fifo_pnl_realized"] for r in rows)
    closes_only = sum(r["fifo_pnl_realized"] for r in rows if "C" in (r["open_close_indicator"] or ""))
    assert all_trades == pytest.approx(757.40), "realised P&L is the sum over ALL trades"
    assert closes_only == pytest.approx(-100.0)
    assert all_trades != closes_only, "the open/close filter changes the answer — do not use it"


def test_trade_lot_washsale_relationship_survives_the_pipeline():
    """Trade.fifoPnlRealized == Lot.fifoPnlRealized + WashSale.fifoPnlRealized.

    IBKR: "For wash sales, the Realized P/L column will contain the net realized amount,
    including loss disallowed." Holds in all 20 archived statements and on the
    deduplicated database. `flex_lot` is therefore tax-lot detail *before* the wash-sale
    adjustment — summing it as realised P&L overstates losses, which is the opposite of
    what this project believed before measuring it.
    """
    xml = _statement(
        _trade(tradeID="1", ibExecID="e1", openCloseIndicator="C", fifoPnlRealized="0")
        + _element("Lot", symbol="TEST", quantity="-25", fifoPnlRealized="-8112.89", notes="ST")
        + _element("WashSale", symbol="TEST", quantity="-25", fifoPnlRealized="8112.89")
    )
    parsed = parse_statement(xml, "s.xml")
    S = lambda tag: sum(  # noqa: E731
        r["fifo_pnl_realized"] for r in parsed.rows.get(tag, []) if r["fifo_pnl_realized"] is not None
    )
    assert S("Trade") == pytest.approx(S("Lot") + S("WashSale"))
    # An equity close reporting exactly 0.00 is a fully-disallowed wash sale, not a bug.
    assert S("Trade") == pytest.approx(0.0)
