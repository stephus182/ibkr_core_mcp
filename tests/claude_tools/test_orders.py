import re
from datetime import timedelta

import pytest

from ibkr_core_mcp.claude_tools import _today_date

from .conftest import assert_tool_failed

pytestmark = pytest.mark.orders

# The shape `POST /iserver/account/{acct}/orders/whatif` ACTUALLY returns, captured live on
# 2026-09-21 against ESZ6 (conid 515416632). It is here because the mock that stood in these
# tests until that date was invented to match the code rather than IBKR:
#
#     {"commission": "1.05", "equity": {"amount": ...}, "initMarginChange": "500",
#      "maintMarginChange": "300"}
#
# IBKR sends none of those four keys. `_preview_order` read all four, so every margin figure
# and the commission rendered "N/A" on every real call, and the tests stayed green because
# they asserted the REQUEST payload and that the text contained "Order Preview" — never a
# single rendered figure. A double easier than the real thing keeps a broken path green
# forever; this constant exists so that cannot recur.
#
# **The KEYS and nesting are IBKR's, captured live. The NUMBERS are synthetic.** Both
# repositories are public, and a whatif response is full of account balances — equity
# with loan value, net liquidation, margin requirements. What makes these fixtures
# catch the defect is the SHAPE the reader indexes into, so nothing is lost by
# replacing the figures. `tests/fixtures/ibkr_live_shapes.json` has a redactor and a
# security test for this; a hand-written capture in an ordinary test file has neither,
# which is how real balances reached a public commit on 2026-09-21 before being
# scrubbed at HEAD.
LIVE_PREVIEW_ACCEPTED = {
    "amount": {"amount": "250,000 USD", "commission": "2.50 USD", "total": "250,002.50 USD"},
    "equity": {"current": "60,000", "change": "-2", "after": "59,998"},
    "initial": {"current": "10,000", "change": "20,000", "after": "30,000"},
    "maintenance": {"current": "9,000", "change": "15,000", "after": "24,000"},
    "position": {"current": "-1", "change": "1", "after": "0"},
    "warn": "5/The estimated order value of 250,000 USD exceeds the value limit of 100,000 USD.",
    "error": None,
    "warns": [
        "5/The estimated order value of 250,000 USD exceeds the value limit of 100,000 USD.",
        "25/<h4>Confirm Mandatory Cap Price</h4>To avoid trading at a price that is not "
        "consistent with a fair and orderly market, IB may set a cap (for a buy order) or "
        "floor (for a sell order).",
    ],
    "accruedInterest": None,
}

# Same endpoint, same account, an order it cannot support — captured live 2026-09-21 on a
# BUY 2 ES. Note IBKR's own "—" for a commission it will not quote: that em-dash is IBKR's
# value, not this package's absence marker.
LIVE_PREVIEW_REFUSED = {
    "amount": {"amount": "500,000 USD", "commission": "—", "total": "—"},
    "equity": {"current": "60,000", "change": "-4", "after": "59,996"},
    "initial": {"current": "10,000", "change": "40,000", "after": "50,000"},
    "maintenance": {"current": "9,000", "change": "30,000", "after": "39,000"},
    "position": {"current": "-1", "change": "2", "after": "1"},
    "error": (
        "The Available Funds in your Commodities segment are insufficient to cover the "
        "change in the margin requirements in your Commodities segment should this order "
        "execute. In order to obtain the desired position, your Commodities Net "
        "Liquidation Value [99999.00 USD]  must exceed the new total initial Margin of "
        "[111111.00 USD]."
    ),
    "warns": [
        "5/The estimated order value of 500,000 USD exceeds the value limit of 100,000 USD.",
        "12/The closing order quantity is greater than your current position.",
    ],
}


def _preview(toolkit, response, **over):
    """Run preview_order against `response` and return the rendered text."""
    toolkit._client.get_accounts.return_value = [{"accountId": "U1234"}]
    toolkit._client.search_contract.return_value = [{"conid": 265598}]
    toolkit._client.get_order_preview.return_value = dict(response)
    inputs = {"symbol": "AAPL", "action": "BUY", "quantity": 1, "order_type": "MKT"}
    inputs.update(over)
    text, _ = toolkit.execute("preview_order", inputs)
    return text


def test_preview_renders_every_figure_ibkr_actually_sends(toolkit):
    """Each figure comes from the key IBKR uses, not the key the code used to guess.

    Fails against the pre-2026-09-21 reader, which produced "N/A" for four of five lines.
    """
    text = _preview(toolkit, LIVE_PREVIEW_ACCEPTED)
    assert "250,000 USD" in text, text  # amount.amount
    assert "2.50 USD" in text, text  # amount.commission, NOT result["commission"]
    assert "20,000" in text, text  # initial.change, NOT initMarginChange
    assert "15,000" in text, text  # maintenance.change, NOT maintMarginChange
    assert "60,000" in text, text  # equity.current, NOT equity.amount
    assert "N/A" not in text, text


def test_a_preview_ibkr_refused_says_so_before_any_figure(toolkit):
    """The refusal is the answer a preview exists to give.

    Until 2026-09-21 `error` was never read, so this response rendered identically to an
    accepted one and the model reported a clean preview for an order IBKR would not take.
    """
    text = _preview(toolkit, LIVE_PREVIEW_REFUSED, quantity=2)
    assert "REFUSED" in text, text
    assert "Available Funds" in text, text
    # Before the figures, so it cannot be skimmed past.
    assert text.index("REFUSED") < text.index("Order value"), text


def test_an_accepted_preview_does_not_claim_a_refusal(toolkit):
    """The discriminating half: `error: None` must not render as a refusal."""
    assert "REFUSED" not in _preview(toolkit, LIVE_PREVIEW_ACCEPTED)


# IBKR DOCUMENTS `warn` (singular String) and does not document `warns` at all — zero
# occurrences across both the v1 endpoint page and the api-reference page, checked
# 2026-09-21 with a fabricated control URL in the same batch. The live capture carries
# both, with `warn` duplicating `warns[0]`, which is why reading only the plural looked
# correct. Fed IBKR's OWN documented response object verbatim, the reader dropped the
# warning entirely and the model saw a clean preview: the same defect the `warns`/`error`
# fix was written for, one field over, and on the field IBKR actually publishes.
# Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/preview-order-what-if-order.md
#         https://www.interactivebrokers.com/docs/web-api/api-reference/trading/trading-orders/preview-margin-impact.md
IBKR_DOCUMENTED_PREVIEW = {
    "amount": {"amount": "1,977.60 USD (10 Shares)", "commission": "1 USD", "total": "1,978.60 USD"},
    "equity": {"current": "215,415,594", "change": "-1", "after": "215,415,593"},
    "initial": {"current": "116,965", "change": "652", "after": "117,617"},
    "maintenance": {"current": "106,332", "change": "592", "after": "106,924"},
    "position": {"current": "0", "change": "10", "after": "10"},
    "warn": (
        "21/You are trying to submit an order without having market data for this instrument. \n"
        "IB strongly recommends against this kind of blind trading which may result in \n"
        "erroneous or unexpected trades."
    ),
    "error": None,
}


def test_preview_surfaces_the_documented_singular_warn_field(toolkit):
    """IBKR's own documented response object, verbatim. Its only warning lives in `warn`."""
    text = _preview(toolkit, IBKR_DOCUMENTED_PREVIEW)
    assert "blind trading" in text, f"IBKR's warning never reached the model: {text}"
    assert "Warnings (1)" in text, text


def test_preview_does_not_show_a_warning_twice_when_warn_repeats_warns(toolkit):
    """The discriminating half. In every live capture `warn` duplicates `warns[0]`, so
    reading both must not double-count — the count stays at the number of DISTINCT
    warnings."""
    text = _preview(toolkit, LIVE_PREVIEW_ACCEPTED)
    assert "Warnings (2)" in text, text
    assert text.count("exceeds the value limit") == 1, text


def test_preview_shows_a_warn_that_is_NOT_in_warns(toolkit):
    """If the two ever carry different text, neither may be dropped."""
    payload = dict(LIVE_PREVIEW_ACCEPTED, warn="99/A warning IBKR put only in the singular field.")
    text = _preview(toolkit, payload)
    assert "only in the singular field" in text, text
    assert "Confirm Mandatory Cap Price" in text, text
    assert "Warnings (3)" in text, text


def test_preview_surfaces_ibkr_warnings_with_html_stripped_onto_one_line(toolkit):
    text = _preview(toolkit, LIVE_PREVIEW_ACCEPTED)
    assert "Warnings (2)" in text, text
    assert "Confirm Mandatory Cap Price" in text, text
    assert "<h4>" not in text, text
    for line in text.splitlines():
        if "Confirm Mandatory Cap Price" in line:
            assert line.lstrip().startswith("- "), f"warning wrapped off its bullet: {line!r}"
            break
    else:
        raise AssertionError("the cap-price warning never appeared")


def test_a_block_ibkr_omits_is_named_absent_never_rendered_as_a_number(toolkit):
    """No block, no guess — the same rule the Gate 2 rows follow."""
    text = _preview(toolkit, {"amount": {"amount": "1 USD"}})
    assert "not reported by IBKR" in text, text
    assert "None" not in text, text


def test_execute_get_live_orders_filters_filled(toolkit):
    # The client-layer filtering is already tested in test_client.py;
    # this confirms the tool correctly labels an empty working set.
    toolkit._client.get_live_orders.return_value = []
    text, fig = toolkit.execute("get_live_orders", {})
    assert "No open orders" in text
    assert fig is None


def test_execute_get_live_orders_shows_working_orders(toolkit):
    toolkit._client.get_live_orders.return_value = [
        {"orderId": 1, "ticker": "AAPL", "side": "BUY", "totalSize": 100, "price": 185.0, "status": "Submitted"},
    ]
    text, fig = toolkit.execute("get_live_orders", {})
    assert "AAPL" in text
    assert "Submitted" in text
    assert fig is None


def test_preview_order_lmt_includes_price(toolkit):
    toolkit._client.get_accounts.return_value = [{"accountId": "U1234"}]
    toolkit._client.search_contract.return_value = [{"conid": 265598}]
    toolkit._client.get_order_preview.return_value = dict(LIVE_PREVIEW_ACCEPTED)
    text, _fig = toolkit.execute(
        "preview_order",
        {
            "symbol": "AAPL",
            "action": "BUY",
            "quantity": 100,
            "order_type": "LMT",
            "limit_price": 182.50,
        },
    )
    call_order = toolkit._client.get_order_preview.call_args[0][1]
    assert call_order["price"] == 182.50
    assert "Order Preview" in text


def _preview_with(toolkit, **extra):
    """Run a stock limit preview with `extra` inputs; return (text, the order body sent or None)."""
    toolkit._client.get_accounts.return_value = [{"accountId": "U1234"}]
    toolkit._client.search_contract.return_value = [{"conid": 265598}]
    toolkit._client.get_order_preview.return_value = dict(LIVE_PREVIEW_ACCEPTED)
    inputs = {"symbol": "AAPL", "action": "BUY", "quantity": 1, "order_type": "LMT", "limit_price": 150.0}
    text, _ = toolkit.execute("preview_order", {**inputs, **extra})
    sent = toolkit._client.get_order_preview.call_args
    return text, (sent[0][1] if sent else None)


def test_a_preview_is_for_the_time_in_force_it_was_asked_for_and_says_so(toolkit):
    """Register F7: every preview was sent as DAY and said nothing about it, so a GTC order was
    previewed as a different order. Operator, 2026-10-02: it "needs to be specified and
    understood by user — day or gtc"."""
    text, sent = _preview_with(toolkit, tif="GTC")
    assert sent["tif"] == "GTC"
    assert "(LMT, GTC)" in text.splitlines()[0]
    assert "Time in force:" in text and "GTC" in text and "DAY" not in text


def test_a_preview_with_no_time_in_force_says_it_is_for_a_day_order(toolkit):
    """The default is stated, never silent: the reader must not take a DAY preview for the
    order they have in mind."""
    text, sent = _preview_with(toolkit)
    assert sent["tif"] == "DAY"
    assert "(LMT, DAY)" in text.splitlines()[0]
    assert "none was given" in text and "DAY order" in text


def test_a_preview_refuses_a_time_in_force_ibkr_does_not_list_before_the_network(toolkit):
    """IBKR's place-order enum is DAY, GTC, IOC, OPG; anything else is refused before the
    network, by name — since 2.2.0 by `execute()`'s schema check, in the schema's words."""
    text, sent = _preview_with(toolkit, tif="CLOSE")
    assert sent is None
    assert text == "Input validation error: 'CLOSE' is not one of ['DAY', 'GTC', 'IOC', 'OPG']", text


def test_preview_order_mkt_no_price(toolkit):
    toolkit._client.get_accounts.return_value = [{"accountId": "U1234"}]
    toolkit._client.search_contract.return_value = [{"conid": 265598}]
    toolkit._client.get_order_preview.return_value = dict(LIVE_PREVIEW_ACCEPTED)
    toolkit.execute("preview_order", {"symbol": "AAPL", "action": "BUY", "quantity": 10, "order_type": "MKT"})
    call_order = toolkit._client.get_order_preview.call_args[0][1]
    assert "price" not in call_order


def test_preview_order_stp_maps_stop_price_to_price(toolkit):
    """STP orders carry the trigger in `price` — CP API place-order spec:
    "For STP|TRAIL this is the stop price."
    Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order"""
    toolkit._client.get_accounts.return_value = [{"accountId": "U1234"}]
    toolkit._client.search_contract.return_value = [{"conid": 265598}]
    toolkit._client.get_order_preview.return_value = dict(LIVE_PREVIEW_ACCEPTED)
    text, _ = toolkit.execute(
        "preview_order",
        {
            "symbol": "AAPL",
            "action": "SELL",
            "quantity": 10,
            "order_type": "STP",
            "stop_price": 170.0,
        },
    )
    call_order = toolkit._client.get_order_preview.call_args[0][1]
    assert call_order["price"] == 170.0
    assert "auxPrice" not in call_order
    assert "Order Preview" in text


def test_preview_order_stop_limit_maps_limit_to_price_and_stop_to_aux(toolkit):
    """STOP_LIMIT requires both: price = limit price, auxPrice = stop price.
    Spec: "You must specify both price and auxPrice for STOP_LIMIT|TRAILLMT orders."
    Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order"""
    toolkit._client.get_accounts.return_value = [{"accountId": "U1234"}]
    toolkit._client.search_contract.return_value = [{"conid": 265598}]
    toolkit._client.get_order_preview.return_value = dict(LIVE_PREVIEW_ACCEPTED)
    toolkit.execute(
        "preview_order",
        {
            "symbol": "AAPL",
            "action": "SELL",
            "quantity": 10,
            "order_type": "STOP_LIMIT",
            "limit_price": 168.0,
            "stop_price": 170.0,
        },
    )
    call_order = toolkit._client.get_order_preview.call_args[0][1]
    assert call_order["price"] == 168.0
    assert call_order["auxPrice"] == 170.0


def test_preview_order_stp_without_stop_price_errors_before_network(toolkit):
    toolkit._client.get_accounts.return_value = [{"accountId": "U1234"}]
    toolkit._client.search_contract.return_value = [{"conid": 265598}]
    text, _ = toolkit.execute(
        "preview_order",
        {
            "symbol": "AAPL",
            "action": "SELL",
            "quantity": 10,
            "order_type": "STP",
        },
    )
    assert "stop_price" in text
    toolkit._client.get_order_preview.assert_not_called()


def test_preview_order_stop_limit_missing_either_price_errors(toolkit):
    toolkit._client.get_accounts.return_value = [{"accountId": "U1234"}]
    toolkit._client.search_contract.return_value = [{"conid": 265598}]
    text, _ = toolkit.execute(
        "preview_order",
        {
            "symbol": "AAPL",
            "action": "SELL",
            "quantity": 10,
            "order_type": "STOP_LIMIT",
            "limit_price": 168.0,
        },
    )
    assert "stop_price" in text
    text, _ = toolkit.execute(
        "preview_order",
        {
            "symbol": "AAPL",
            "action": "SELL",
            "quantity": 10,
            "order_type": "STOP_LIMIT",
            "stop_price": 170.0,
        },
    )
    assert "limit_price" in text
    toolkit._client.get_order_preview.assert_not_called()


def test_preview_order_lmt_without_limit_price_errors_before_network(toolkit):
    """price is 'Required for LMT' per the CP API spec — previously sent priceless
    and left IBKR to reject it with an unactionable 500."""
    toolkit._client.get_accounts.return_value = [{"accountId": "U1234"}]
    toolkit._client.search_contract.return_value = [{"conid": 265598}]
    text, _ = toolkit.execute(
        "preview_order",
        {
            "symbol": "AAPL",
            "action": "BUY",
            "quantity": 10,
            "order_type": "LMT",
        },
    )
    assert "limit_price" in text
    toolkit._client.get_order_preview.assert_not_called()


def test_preview_order_rejects_types_the_tool_cannot_complete(toolkit):
    """TRAIL/TRAILLMT need trailingAmt/trailingType (not exposed by this tool);
    MOC/LOC are absent from the documented CP API order types. Admitting them
    reproduced the audit's 'whitelist admits what it can't complete' defect."""
    toolkit._client.get_accounts.return_value = [{"accountId": "U1234"}]
    toolkit._client.search_contract.return_value = [{"conid": 265598}]
    for bad_type in ("TRAIL", "TRAILLMT", "MOC", "LOC"):
        text, _ = toolkit.execute(
            "preview_order",
            {
                "symbol": "AAPL",
                "action": "BUY",
                "quantity": 10,
                "order_type": bad_type,
                "stop_price": 170.0,
                "limit_price": 168.0,
            },
        )
        assert "Invalid order_type" in text, bad_type
    toolkit._client.get_order_preview.assert_not_called()


# ---------------------------------------------------------------------------
# _format_coverage — pure formatting helper for trade history summaries
# ---------------------------------------------------------------------------


def test_diagnose_orders_happy_path(toolkit):
    """Returns formatted order lines when orders list is non-empty.

    Uses the public client.get_orders_raw() — the handler must not reach into
    client._get (audit register item 11)."""
    toolkit._client.get_orders_raw.return_value = {
        "orders": [
            {
                "orderId": 99,
                "ticker": "AAPL",
                "side": "BUY",
                "totalSize": 10,
                "price": 182.5,
                "status": "Submitted",
                "clientId": "42",
                "orderRef": "ref1",
            }
        ]
    }
    text, fig = toolkit.execute("diagnose_orders", {})
    assert fig is None
    assert "orderId=99" in text
    assert "AAPL" in text
    assert "/iserver/account/orders" in text
    toolkit._client._get.assert_not_called()


def test_diagnose_orders_empty_list(toolkit):
    """Returns 'genuinely empty' message when orders list is []."""
    toolkit._client.get_orders_raw.return_value = {"orders": []}
    text, fig = toolkit.execute("diagnose_orders", {})
    assert fig is None
    assert "genuinely empty" in text.lower()


def test_diagnose_orders_unexpected_shape(toolkit):
    """Returns shape-error message when IBKR returns a non-list response."""
    toolkit._client.get_orders_raw.return_value = "bad_string"
    text, fig = toolkit.execute("diagnose_orders", {})
    assert fig is None
    assert "Unexpected response shape" in text


def test_diagnose_orders_shows_filtered_status(toolkit):
    """Filled orders are labelled [FILTERED by get_live_orders]."""
    toolkit._client.get_orders_raw.return_value = {
        "orders": [
            {
                "orderId": 1,
                "ticker": "TSLA",
                "side": "SELL",
                "totalSize": 5,
                "price": 200.0,
                "status": "Filled",
                "clientId": "1",
            }
        ]
    }
    text, _fig = toolkit.execute("diagnose_orders", {})
    assert "FILTERED" in text


def test_execute_get_live_orders_labels_claudia_staged_via_order_ref(toolkit):
    """IBKR's real Live Orders field is order_ref (snake_case), not orderRef/cOID —
    2026-07-10 live finding: every order fell through to EXTERNAL because neither
    checked key ever matched a real response."""
    toolkit._client.get_live_orders.return_value = [
        {
            "orderId": 1,
            "ticker": "AAPL",
            "side": "BUY",
            "totalSize": 1,
            "price": 100.0,
            "status": "Submitted",
            "order_ref": "CLAUDIA-1783692527147",
        },
    ]
    text, _fig = toolkit.execute("get_live_orders", {})
    assert "ClaudIA-staged" in text
    assert "EXTERNAL" not in text


def test_execute_get_live_orders_still_falls_back_to_external_without_order_ref(toolkit):
    """Regression guard: an order with no order_ref/orderRef/cOID and clientId=0 must
    still show as EXTERNAL — this is the correct behavior for genuinely external orders."""
    toolkit._client.get_live_orders.return_value = [
        {
            "orderId": 2,
            "ticker": "EEM",
            "side": "BUY",
            "totalSize": 1,
            "price": 50.0,
            "status": "Submitted",
            "clientId": 0,
        },
    ]
    text, _fig = toolkit.execute("get_live_orders", {})
    assert "EXTERNAL" in text


# Where an order was placed does not decide whether this API can change it. Measured 2026-11-12
# (register F47): IBKR accepted a modify and a cancel, through this package's gated writes, of an
# ES and an F order placed on IBKR Mobile, and its order-status flags `cannot_cancel_order` /
# `order_not_editable` read false while each order worked and true once it was cancelled. Until
# then the description told the model such orders "CANNOT be modified or cancelled by the API" and
# each row said "read-only via API" — the TWS API's rule (a socket client manages its own orders)
# carried over to this API without a source, so the model sent its user to the phone for nothing.


def test_get_live_orders_sends_the_model_to_ibkrs_per_order_flags_not_to_origin(toolkit):
    """Regression caught: the disproven sentence back in the description, or the description no
    longer naming IBKR's own per-order answer."""
    description = next(t["description"] for t in toolkit.tools if t["name"] == "get_live_orders")
    assert "get_order_status" in description
    assert "cannot_cancel_order" in description and "order_not_editable" in description
    assert "CANNOT be modified or cancelled" not in description


def test_get_live_orders_labels_an_order_placed_elsewhere_by_origin_only(toolkit):
    """Regression caught: a row's label claiming an order placed elsewhere cannot be changed.
    The row has the fields of the IBKR Mobile order read 2026-11-12 (its id replaced: this repository
    is public): no `order_ref`, no `clientId`."""
    toolkit._client.get_live_orders.return_value = [
        {"orderId": 47, "ticker": "F", "side": "BUY", "totalSize": 1, "price": "10.00", "status": "Submitted"},
    ]
    text, _fig = toolkit.execute("get_live_orders", {})
    line = next(ln for ln in text.splitlines() if "orderId=47" in ln)
    assert "EXTERNAL" in line
    assert "read-only" not in line


# A bracket child carries no reference of its own: IBKR puts `order_ref` on the parent only
# and `parentId` on the child (measured 2026-10-18 on Ford, three children). Until 2026-10-19
# both tools labelled such a child EXTERNAL "read-only via API", and a model told the user a
# ClaudIA-staged stop loss could not be cancelled (claudia_ui #36 live acceptance, step 2).

_BRACKET_PARENT = {
    "orderId": 11,
    "ticker": "F",
    "side": "BUY",
    "totalSize": 1,
    "price": "7.46",
    "status": "PreSubmitted",
    "clientId": 0,
    "order_ref": "CLAUDIA-1792374874525",
}
_BRACKET_CHILD = {
    "orderId": 12,
    "ticker": "F",
    "side": "SELL",
    "totalSize": 1,
    "price": "",
    "status": "PreSubmitted",
    "clientId": 0,
    "parentId": 11,
    "ocaGroupId": "11",
}


def test_get_live_orders_a_bracket_child_inherits_its_parents_origin(toolkit):
    """The child's origin is its parent's, read through `parentId` from the same response;
    the line says it is attached and to which order."""
    toolkit._client.get_live_orders.return_value = [_BRACKET_CHILD, _BRACKET_PARENT]
    text, _fig = toolkit.execute("get_live_orders", {})
    child_line = next(ln for ln in text.splitlines() if "orderId=12" in ln)
    assert "origin=ClaudIA-staged" in child_line
    assert "attached child of order 11" in child_line
    assert "EXTERNAL" not in text


def test_get_live_orders_a_child_whose_parent_is_absent_is_not_called_external(toolkit):
    """A child whose parent has left the list (filled, cancelled) is not read-only by any rule
    this row can see: say the origin is not determinable here and name the parent, never
    EXTERNAL — a label that read "read-only via API" until 2026-11-12, and the model refused a
    cancel on it (claudia_ui #36). Its origin is unknown here, not external."""
    toolkit._client.get_live_orders.return_value = [_BRACKET_CHILD]
    text, _fig = toolkit.execute("get_live_orders", {})
    assert "attached child of order 11" in text
    assert "not in this list" in text and "not determinable" in text
    assert "EXTERNAL" not in text


def test_get_live_orders_a_child_of_an_external_parent_is_external_too(toolkit):
    """The discriminating half: inheritance carries the parent's own origin, whichever it is."""
    parent = {k: v for k, v in _BRACKET_PARENT.items() if k != "order_ref"}
    toolkit._client.get_live_orders.return_value = [parent, _BRACKET_CHILD]
    text, _fig = toolkit.execute("get_live_orders", {})
    child_line = next(ln for ln in text.splitlines() if "orderId=12" in ln)
    assert "origin=EXTERNAL" in child_line and "attached child of order 11" in child_line


def test_diagnose_orders_a_bracket_child_inherits_its_parents_origin(toolkit):
    """The raw view applies the one origin rule the live view does."""
    toolkit._client.get_orders_raw.return_value = {"orders": [_BRACKET_CHILD, _BRACKET_PARENT]}
    text, _fig = toolkit.execute("diagnose_orders", {})
    child_line = next(ln for ln in text.splitlines() if "orderId=12" in ln)
    assert "origin=ClaudIA-staged" in child_line and "attached child of order 11" in child_line


def test_diagnose_orders_labels_claudia_staged_via_order_ref(toolkit):
    """_diagnose_orders must use the same order_ref-first lookup as _get_live_orders —
    they were inconsistent before this fix (get_live_orders computed an origin label,
    diagnose_orders only showed raw clientId/ref with no origin at all)."""
    toolkit._client.get_orders_raw.return_value = {
        "orders": [
            {
                "orderId": 1,
                "ticker": "AAPL",
                "side": "BUY",
                "totalSize": 1,
                "price": 100.0,
                "status": "Submitted",
                "order_ref": "CLAUDIA-1783692527147",
            },
        ]
    }
    text, _fig = toolkit.execute("diagnose_orders", {})
    assert "ClaudIA-staged" in text


# ============================================================================
# _get_pa_performance
# ============================================================================


def test_get_order_status_happy_path(toolkit):
    """Returns JSON order status for the given order ID."""
    toolkit._client.get_order_status.return_value = {"orderId": 42, "status": "Submitted", "filledQuantity": 0}
    text, fig = toolkit.execute("get_order_status", {"order_id": "42"})
    assert fig is None
    assert "Submitted" in text
    assert "42" in text
    toolkit._client.get_order_status.assert_called_once_with("42")


def test_get_order_status_hands_the_model_a_bracket_legs_links(toolkit):
    """A bracket leg's links — `parent_order_id`, `oca_group_id`, `children_order_ids` — reach
    the model exactly as IBKR reports them. They are on no IBKR page (measured 2026-09-22 and
    2026-10-18), so the day this reader is typed into a model that keeps only documented keys,
    the text would lose them silently; this is the guard (claudia_ui #36, plan A6)."""
    toolkit._client.get_order_status.return_value = {
        "order_id": "124",
        "order_status": "PreSubmitted",
        "parent_order_id": "123",
        "oca_group_id": "123",
        "children_order_ids": "125;126",
    }
    text, _fig = toolkit.execute("get_order_status", {"order_id": "124"})
    for key in ("parent_order_id", "oca_group_id", "children_order_ids"):
        assert key in text, key
    assert "125;126" in text


def test_get_order_status_error(toolkit):
    """Propagates exception through _safe_error."""
    toolkit._client.get_order_status.side_effect = RuntimeError("order not found")
    text, fig = toolkit.execute("get_order_status", {"order_id": "99"})
    assert fig is None
    assert_tool_failed(text, containing="unexpected error")


# ============================================================================
# _delete_cache
# ============================================================================


def test_get_live_orders_does_not_report_an_unreadable_response_as_no_orders(toolkit):
    """The tool must not turn "the gateway did not answer" into "you have none".

    get_live_orders now raises IBKRAPIError on an unrecognisable body instead of
    returning []. Routed through _safe_error that would read "IBKR gateway returned an
    error (HTTP 0)" and lose the point, so the handler catches it and says so plainly.
    """
    from ibkr_core_mcp.exceptions import IBKRAPIError

    toolkit._client.get_live_orders.side_effect = IBKRAPIError("returned dict, not the documented array", 0)

    text, fig = toolkit.execute("get_live_orders", {})

    assert fig is None
    assert "No open orders" not in text
    assert "not the same as having none" in text.lower()
    assert "diagnose_orders" in text


def test_get_live_orders_still_reports_a_genuine_empty_list(toolkit):
    """The control: a real empty must keep reading as empty."""
    toolkit._client.get_live_orders.return_value = []

    text, _ = toolkit.execute("get_live_orders", {})

    assert "No open orders." in text


def test_execute_get_live_orders_reports_outside_rth_in_three_states(toolkit):
    """2026-09-04: the live-orders row carries `outsideRTH` (undocumented) — measured False
    on a stock GTC limit and None on an ES futures limit. The model must be able to answer
    "is my stop active overnight?" from the tool, and an unreported attribute must read as
    not reported, never as No."""
    toolkit._client.get_live_orders.return_value = [
        {
            "orderId": 1,
            "ticker": "ES",
            "side": "BUY",
            "totalSize": 1,
            "price": 7725.0,
            "status": "Submitted",
            "timeInForce": "GTC",
            "outsideRTH": True,
        },
        {
            "orderId": 2,
            "ticker": "AAPL",
            "side": "BUY",
            "totalSize": 1,
            "price": 150.0,
            "status": "Submitted",
            "timeInForce": "GTC",
            "outsideRTH": False,
        },
        {
            "orderId": 3,
            "ticker": "ES",
            "side": "BUY",
            "totalSize": 1,
            "price": 7660.0,
            "status": "Submitted",
            "timeInForce": "GTC",
            "outsideRTH": None,
        },
    ]
    text, _ = toolkit.execute("get_live_orders", {})
    lines: dict[int, str] = {}
    for ln in text.splitlines():
        m = re.search(r"orderId=(\d+)", ln)
        if m:
            lines[int(m.group(1))] = ln
    assert "outsideRTH=yes" in lines[1]
    assert "outsideRTH=no" in lines[2]
    assert "outsideRTH=not-reported" in lines[3]


def test_live_orders_show_ibkrs_description_not_the_rows_time_in_force(toolkit):
    """Register F8 / F14: the order row reports a DAY order as `timeInForce: "CLOSE"` — a value
    in no IBKR enum — for a stock (2026-09-24) and for a future (ES stop, 2026-10-02), and the
    tool printed it as `TIF=CLOSE`, which reads as an at-the-close order. IBKR's own sentence
    for the order (`orderDesc`) carries the real one, so that is what the model is given; the
    raw field is shown under its own name only when there is no description."""
    toolkit._client.get_live_orders.return_value = [
        {"orderId": 1, "ticker": "ES", "side": "BUY", "totalSize": 1, "price": "", "status": "PreSubmitted",
         "timeInForce": "CLOSE", "orderDesc": "Buy 1 ES Dec18'26 Stop 8200.00, Day"},
        {"orderId": 2, "ticker": "AAPL", "side": "BUY", "totalSize": 1, "price": 150.0, "status": "Submitted",
         "timeInForce": "GTC"},
    ]  # fmt: skip
    text, _ = toolkit.execute("get_live_orders", {})
    first, second = (ln for ln in text.splitlines() if "orderId=" in ln)
    assert 'IBKR: "Buy 1 ES Dec18\'26 Stop 8200.00, Day"' in first
    assert "CLOSE" not in first and "TIF=" not in text
    assert "timeInForce=GTC" in second


def test_preview_order_fut_sends_manual_indicator_but_not_ext_operator(toolkit):
    """A FUT whatif must carry `manualIndicator` and must NOT carry `extOperator`.

    CME Rule 536-B requires `manualIndicator` on US futures. `extOperator` is documented
    beside it, but IBKR rejects any non-empty value on this account class as undocumented
    field 8089 — the finding that made `place_order` stop sending it (2026-07-23).
    `_preview_order` kept sending `extOperator: "ClaudIA"`, so every futures preview
    failed while the placement path worked.

    Re-confirmed live 2026-09-20 against the gateway, two whatifs on ES Dec-26 (conid
    515416632) identical but for this one field:
      without -> accepted, full margin impact, `"error": null`
      with    -> HTTP 500 {"error":"Can not contain field # 8089"}

    Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order
    """
    toolkit._client.get_accounts.return_value = [{"accountId": "U1234"}]
    toolkit._client.get_futures.return_value = [{"conid": 515416632, "symbol": "ES", "expirationDate": "20261218"}]
    toolkit._client.get_order_preview.return_value = dict(LIVE_PREVIEW_ACCEPTED)

    toolkit.execute(
        "preview_order",
        {
            "symbol": "ES",
            "action": "BUY",
            "quantity": 1,
            "order_type": "LMT",
            "limit_price": 7110.0,
            "sec_type": "FUT",
        },
    )

    call_order = toolkit._client.get_order_preview.call_args[0][1]
    assert call_order["manualIndicator"] is True
    assert "extOperator" not in call_order


_LIVE = _today_date() + timedelta(days=76)
_FUTURE_INFO = {
    "local_symbol": "ESZ6",
    "contract_month": "202612",
    "maturity_date": _LIVE.strftime("%Y%m%d"),
    "company_name": "E-mini S&P 500",
    "multiplier": "50",
    "exchange": "CME",
}


def _preview_future(toolkit, contract_info):
    """Preview a bare-root ES whose one live contract IBKR describes as `contract_info`."""
    live = int(_LIVE.strftime("%Y%m%d"))
    toolkit._client.get_futures.return_value = [
        {"symbol": "ES", "conid": 515416632, "expirationDate": live, "ltd": live}
    ]
    toolkit._client.get_secdef_info.return_value = [{"conid": 515416632, "currency": "USD"}]
    toolkit._client.get_contract_info.return_value = contract_info
    return _preview(toolkit, LIVE_PREVIEW_ACCEPTED, symbol="ES", sec_type="FUT", order_type="LMT", limit_price=6000.0)


@pytest.mark.parametrize(
    ("run", "line"),
    [
        (
            lambda tk: _preview_future(tk, _FUTURE_INFO),
            f"E-mini S&P 500 · ESZ6 · DEC26 · expires {_LIVE.isoformat()}, CME, USD, conid 515416632",
        ),
        (lambda tk: _preview_future(tk, {}), "name unknown, exchange unknown, USD, conid 515416632"),
        (lambda tk: _preview(tk, LIVE_PREVIEW_ACCEPTED), "TEST CO, NASDAQ, USD, conid 265598"),
    ],
    ids=["future-named", "future-ibkr-cannot-describe", "stock"],
)
def test_a_preview_names_the_contract_it_priced_with_its_conid(toolkit, run, line):
    """The preview resolves a contract and used to print only the symbol it was asked for.

    claudia_ui gap #96, 2026-10-08: a preview of `BUY 1 MES` said `Order Preview: BUY 1 MES
    (LMT, GTC)` and nothing else about the contract, so the model proposed without a conid — the one FUT proposal
    in 38 that lacked it, and the one whose session had shown none. Anthropic: an agent needs
    the technical identifier "if only to trigger downstream tool calls"
    (https://www.anthropic.com/engineering/writing-tools-for-agents). A future IBKR cannot
    describe is still named by its conid, never by a guess, and the preview still runs.
    """
    assert run(toolkit).splitlines()[1] == f"  {'Contract:':<22}{line}"


# ── Fractional quantities reach the whatif as given (register F37; claudia_ui #18) ──────────────


def _whatif_body(toolkit):
    """The order body the tool handed to `get_order_preview`."""
    return toolkit._client.get_order_preview.call_args.args[1]


def test_a_fractional_quantity_is_previewed_as_given_and_the_headline_states_it(toolkit):
    """IBKR's whatif accepts a fraction where the contract's rules permit it (measured 2026-10-06:
    EUR.USD SELL 1000.5 previewed with IBKR's own arithmetic on the fraction; CHF.USD 1000.5 →
    IBKR's own HTTP 500). `int(quantity)` previewed 1000 for a 1000.5 ticket, so the preview did
    not describe the order about to be proposed. The quantity goes through unchanged and the
    result says which quantity it priced."""
    text = _preview(toolkit, LIVE_PREVIEW_ACCEPTED, action="SELL", quantity=1000.5)

    assert _whatif_body(toolkit)["quantity"] == 1000.5, _whatif_body(toolkit)
    assert "SELL 1000.5 AAPL" in text, text


def test_a_whole_quantity_stays_a_whole_number_in_the_body_and_the_headline(toolkit):
    """A whole quantity is still sent as IBKR has always received it — `10`, not `10.0` — so
    nothing changes for every order the tool previewed until now."""
    text = _preview(toolkit, LIVE_PREVIEW_ACCEPTED, quantity=10)
    body = _whatif_body(toolkit)

    assert body["quantity"] == 10 and isinstance(body["quantity"], int), body
    assert "BUY 10 AAPL" in text and "10.0" not in text, text

    text = _preview(toolkit, LIVE_PREVIEW_ACCEPTED, quantity=10.0)  # a JSON number that is whole
    body = _whatif_body(toolkit)
    assert body["quantity"] == 10 and isinstance(body["quantity"], int), body
    assert "BUY 10 AAPL" in text and "10.0" not in text, text


def test_a_non_positive_or_non_finite_quantity_is_refused_before_any_call(toolkit):
    """Zero and negatives as before. Not finite too (review 2026-11-07): `1e400` is valid JSON and
    `json.loads` gives `inf`; `inf <= 0` is False, so without this guard it would be POSTed as
    `Infinity` — the one outcome worse than the old `int()`, which raised before any request."""
    for quantity in (0, -1, -0.5, float("inf"), float("-inf"), float("nan"), 1e400):
        toolkit._client.get_order_preview.reset_mock()
        text = _preview(toolkit, LIVE_PREVIEW_ACCEPTED, quantity=quantity)
        assert "Invalid quantity" in text and "positive" in text, (quantity, text)
        assert "integer" not in text, "a fraction is a valid quantity now; the refusal must not say otherwise"
        toolkit._client.get_order_preview.assert_not_called()


def test_a_whole_quantity_above_two_to_the_53_stays_exact(toolkit):
    """Through a float, 2**53 + 1 would round to 2**53; an int stays an int (review 2026-11-07)."""
    _preview(toolkit, LIVE_PREVIEW_ACCEPTED, quantity=2**53 + 1)
    assert _whatif_body(toolkit)["quantity"] == 2**53 + 1


def test_the_preview_schema_takes_a_number_and_says_a_fraction_is_previewed_as_given(tool_definition):
    quantity = tool_definition("preview_order")["input_schema"]["properties"]["quantity"]
    assert quantity["type"] == "number", quantity
    assert "fraction" in quantity["description"].lower(), quantity
