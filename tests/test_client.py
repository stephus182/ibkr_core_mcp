import itertools
import json
import pathlib
from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock, call, patch
from unittest.mock import patch as _patch

import pytest
import requests

from ibkr_core_mcp.exceptions import (
    ConfigError,
    ConfirmationDeclinedError,
    ConfirmationTimeoutError,
    HumanAuthError,
    IBKRAPIError,
    IBKRAuthError,
    IBKRRateLimitError,
    OrderValidationError,
    ReplyNotConfirmedError,
)
from tests.security.structural import annotation_names_a_model, response_model_names

# The `client` fixture lives in tests/conftest.py (shared with tests/security/).


def test_ping_returns_false_on_401(client):
    with patch.object(client._session, "get") as mock_get:
        mock_resp = MagicMock()
        mock_resp.status_code = 401
        mock_get.return_value = mock_resp
        assert client.ping() is False


def test_ping_returns_true_when_authenticated(client):
    with patch.object(client._session, "get") as mock_get:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"authenticated": True}
        mock_get.return_value = mock_resp
        assert client.ping() is True


def test_search_contract_returns_list(client):
    with patch.object(client._session, "get") as mock_get:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = [{"conid": 265598, "symbol": "AAPL", "secType": "STK"}]
        mock_get.return_value = mock_resp
        result = client.search_contract("AAPL")
    assert isinstance(result, list)
    assert result[0]["conid"] == 265598


def test_get_market_history_passes_params(client):
    with patch.object(client._session, "get") as mock_get:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"data": []}
        mock_get.return_value = mock_resp
        client.get_market_history(265598, period="1Y", bar="1d")
    call_kwargs = mock_get.call_args
    assert "conid=265598" in str(call_kwargs) or "265598" in str(call_kwargs)


def test_get_alert_calls_correct_endpoint(client):
    """Per official docs (cpapi-v1#get-alert), the endpoint is not account-scoped
    in the URL and requires type=Q — unlike the other alert endpoints, which are
    all /iserver/account/{accountId}/alert...
    """
    with patch.object(client._session, "get") as mock_get:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"orderId": 9876543210, "alertName": "AAPL >= 200"}
        mock_get.return_value = mock_resp
        result = client.get_alert("9876543210")
    url = mock_get.call_args[0][0]
    params = mock_get.call_args.kwargs.get("params")
    assert url == f"{client._base}/iserver/account/alert/9876543210"
    assert params == {"type": "Q"}
    assert result["alertName"] == "AAPL >= 200"


# ── /iserver/accounts prerequisite (get_brokerage_accounts / _ensure_accounts_initialized) ──


def test_get_brokerage_accounts_calls_correct_endpoint(client):
    with patch.object(client._session, "get") as mock_get:
        mock_get.return_value = _make_ok_response({"accounts": ["U1234567"], "selectedAccount": "U1234567"})
        result = client.get_brokerage_accounts()
    url = mock_get.call_args[0][0]
    assert url == f"{client._base}/iserver/accounts"
    assert result["selectedAccount"] == "U1234567"


def test_ensure_accounts_initialized_calls_once(client):
    client._accounts_initialized = False
    with patch.object(client._session, "get") as mock_get:
        mock_get.return_value = _make_ok_response({"accounts": ["U1234567"]})
        client._ensure_accounts_initialized()
        client._ensure_accounts_initialized()
    mock_get.assert_called_once()
    assert client._accounts_initialized is True


def test_get_live_orders_initializes_accounts_first(client):
    client._accounts_initialized = False
    with patch.object(client._session, "get") as mock_get, patch("time.sleep"):
        mock_get.return_value = _make_ok_response({"orders": []})
        client.get_live_orders()
    first_call_url = mock_get.call_args_list[0][0][0]
    assert first_call_url == f"{client._base}/iserver/accounts"
    assert client._accounts_initialized is True


def test_place_order_initializes_accounts_before_touch_id(client):
    client._accounts_initialized = False
    order = {"ticker": "AAPL", "side": "BUY", "quantity": 100}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as mock_tid,
        _patch("ibkr_core_mcp.client.confirm_order_dialog"),
        patch.object(client._session, "get") as mock_get,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_get.return_value = _make_ok_response({"accounts": ["U1234567"]})
        mock_post.return_value = _make_ok_response([{"orderId": "1"}])
        client.place_order("U1234567", order)
    mock_get.assert_called_once_with(f"{client._base}/iserver/accounts", params=None, timeout=30)
    mock_tid.assert_called_once()
    assert client._accounts_initialized is True


def test_get_order_preview_initializes_accounts(client):
    client._accounts_initialized = False
    order = {"ticker": "AAPL", "side": "BUY", "quantity": 100}
    with patch.object(client._session, "get") as mock_get, _patch.object(client._session, "post") as mock_post:
        mock_get.return_value = _make_ok_response({"accounts": ["U1234567"]})
        mock_post.return_value = _make_ok_response({"equity": 5000})
        client.get_order_preview("U1234567", order)
    mock_get.assert_called_once()
    assert client._accounts_initialized is True


# Integration tests — require live gateway
@pytest.mark.integration
def test_live_ping(mock_config):
    from ibkr_core_mcp.auth import BrowserCookieAuth
    from ibkr_core_mcp.client import IBKRClient

    client = IBKRClient(mock_config, auth=BrowserCookieAuth())
    assert client.ping() is True


@pytest.mark.integration
def test_live_search_aapl(mock_config):
    from ibkr_core_mcp.auth import BrowserCookieAuth
    from ibkr_core_mcp.client import IBKRClient

    client = IBKRClient(mock_config, auth=BrowserCookieAuth())
    results = client.search_contract("AAPL")
    assert len(results) > 0
    assert any(r.get("symbol") == "AAPL" for r in results)


# ---------------------------------------------------------------------------
# Order gate tests
# ---------------------------------------------------------------------------


def _make_ok_response(payload=None):
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = payload or {}
    return mock_resp


def test_place_order_calls_touch_id_before_post(client):
    order = {"ticker": "AAPL", "side": "BUY", "quantity": 100, "orderType": "LIMIT", "price": 182.5}
    call_order = []
    with (
        _patch(
            "ibkr_core_mcp.client.require_touch_id", side_effect=lambda r: call_order.append("touch_id")
        ) as mock_tid,
        _patch(
            "ibkr_core_mcp.client.confirm_order_dialog", side_effect=lambda o, a: call_order.append("dialog")
        ) as mock_dlg,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"orderId": "1"}])
        client.place_order("U1234567", order)
    assert call_order == ["touch_id", "dialog"]
    mock_tid.assert_called_once()
    mock_dlg.assert_called_once()
    mock_post.assert_called_once()


def test_place_order_aborts_if_touch_id_fails(client):

    order = {"ticker": "AAPL", "side": "BUY", "quantity": 100}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id", side_effect=HumanAuthError("denied")),
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(HumanAuthError),
    ):
        client.place_order("U1234567", order)
    mock_post.assert_not_called()


def test_place_order_aborts_if_dialog_cancelled(client):

    order = {"ticker": "AAPL", "side": "BUY", "quantity": 100}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_order_dialog", side_effect=HumanAuthError("cancelled")),
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(HumanAuthError),
    ):
        client.place_order("U1234567", order)
    mock_post.assert_not_called()


def test_modify_order_aborts_if_touch_id_fails(client):

    with (
        _patch("ibkr_core_mcp.client.require_touch_id", side_effect=HumanAuthError("denied")),
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(HumanAuthError),
    ):
        client.modify_order("U1234567", "1234567890", {"side": "SELL"})
    mock_post.assert_not_called()


def test_cancel_order_aborts_if_touch_id_fails(client):

    with (
        _patch("ibkr_core_mcp.client.require_touch_id", side_effect=HumanAuthError("denied")),
        _patch.object(client._session, "delete") as mock_del,
        pytest.raises(HumanAuthError),
    ):
        client.cancel_order("U1234567", "9876543210")
    mock_del.assert_not_called()


def test_reply_order_aborts_if_touch_id_fails(client):

    with (
        _patch("ibkr_core_mcp.client.require_touch_id", side_effect=HumanAuthError("denied")),
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(HumanAuthError),
    ):
        client.reply_order("abc123def456")
    mock_post.assert_not_called()


def test_modify_order_calls_both_gates(client):
    call_order = []
    with (
        _patch("ibkr_core_mcp.client.require_touch_id", side_effect=lambda r: call_order.append("touch_id")),
        _patch(
            "ibkr_core_mcp.client.confirm_modify_dialog", side_effect=lambda o_id, o, a: call_order.append("dialog")
        ),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response({"status": "modified"})
        client.modify_order("U1234567", "1234567890", {"side": "SELL"})
    assert call_order == ["touch_id", "dialog"]
    mock_post.assert_called_once()


def test_cancel_order_calls_both_gates(client):
    call_order = []
    with (
        _patch("ibkr_core_mcp.client.require_touch_id", side_effect=lambda r: call_order.append("touch_id")),
        _patch(
            "ibkr_core_mcp.client.confirm_cancel_dialog",
            side_effect=lambda o_id, a, order=None: call_order.append("dialog"),
        ),
        _patch.object(client._session, "delete") as mock_del,
    ):
        mock_del.return_value = _make_ok_response({"status": "cancelled"})
        client.cancel_order("U1234567", "9876543210")
    assert call_order == ["touch_id", "dialog"]
    mock_del.assert_called_once()


def test_cancel_order_passes_order_details_to_dialog(client):
    captured: dict[str, object] = {}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch(
            "ibkr_core_mcp.client.confirm_cancel_dialog",
            side_effect=lambda o_id, a, order=None: captured.update(order or {}),
        ),
        _patch.object(client._session, "delete") as mock_del,
    ):
        mock_del.return_value = _make_ok_response({"status": "cancelled"})
        client.cancel_order("U1234567", "9876543210", order_details={"symbol": "AAPL", "side": "SELL"})
    assert captured == {"symbol": "AAPL", "side": "SELL"}


def test_reply_order_calls_both_gates(client):
    call_order = []
    with (
        _patch("ibkr_core_mcp.client.require_touch_id", side_effect=lambda r: call_order.append("touch_id")),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog", side_effect=lambda r: call_order.append("dialog")),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"status": "submitted"}])
        client.reply_order("abc123def456")
    assert call_order == ["touch_id", "dialog"]
    mock_post.assert_called_once()


def test_modify_order_aborts_if_dialog_cancelled(client):

    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_modify_dialog", side_effect=HumanAuthError("cancelled")),
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(HumanAuthError),
    ):
        client.modify_order("U1234567", "1234567890", {"side": "SELL"})
    mock_post.assert_not_called()


def test_cancel_order_aborts_if_dialog_cancelled(client):

    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_cancel_dialog", side_effect=HumanAuthError("cancelled")),
        _patch.object(client._session, "delete") as mock_del,
        pytest.raises(HumanAuthError),
    ):
        client.cancel_order("U1234567", "9876543210")
    mock_del.assert_not_called()


def test_reply_order_does_not_DISCARD_a_body_that_is_not_a_list(client):
    """All three callers of `/iserver/reply/{id}` must read its body the same way.

    `_as_reply_list` is named for this endpoint — its docstring says so — and
    `place_order_and_confirm` and `place_bracket_and_confirm` both normalise through it.
    `reply_order`, the method whose whole job IS this endpoint, instead did
    `data if isinstance(data, list) else []`, so any non-list body became an empty list
    with whatever IBKR said inside it thrown away. That is the same discard `place_order`
    was fixed for on 2026-09-16, where a documented `{"error": ...}` rejection reached the
    caller as `[]` — indistinguishable from "nothing happened".

    **Evidence level, stated rather than implied:** IBKR documents only the array shape for
    this endpoint, so unlike the place-order case there is no published object shape to
    point at. This closes a difference between three call sites of one endpoint; its worst
    case is that it never fires. It cannot lose information, only keep it.
    Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order-reply-confirmation.md
    """
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response({"error": "We cannot accept an order at the limit price"})
        result = client.reply_order("abc123def456")
    assert result == [{"error": "We cannot accept an order at the limit price"}], (
        f"IBKR's own words were discarded: {result!r}"
    )


def test_reply_order_aborts_if_dialog_cancelled(client):

    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog", side_effect=HumanAuthError("cancelled")),
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(HumanAuthError),
    ):
        client.reply_order("abc123def456")
    mock_post.assert_not_called()


def test_get_order_preview_has_no_gate(client):
    """whatif endpoint is read-only — must NOT trigger Touch ID."""
    order = {"ticker": "AAPL", "side": "BUY", "quantity": 100}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as mock_tid,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response({"equity": 5000})
        client.get_order_preview("U1234567", order)
    mock_tid.assert_not_called()


# ---------------------------------------------------------------------------
# place_order_and_confirm / modify_order_and_confirm — reply-chain orchestration
# ---------------------------------------------------------------------------


def test_place_order_and_confirm_zero_replies(client):
    """place_order returns a terminal response straight through — no reply loop entered."""
    order = {"ticker": "AAPL", "side": "BUY", "quantity": 10}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as mock_tid,
        _patch("ibkr_core_mcp.client.confirm_order_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog") as mock_reply_dlg,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"order_status": "Submitted", "orderId": "1"}])
        result = client.place_order_and_confirm("U1234567", order)
    assert result == [{"order_status": "Submitted", "orderId": "1"}]
    mock_post.assert_called_once()
    mock_reply_dlg.assert_not_called()
    assert mock_tid.call_count == 1  # only place_order's own gate fires


def test_place_order_and_confirm_one_reply(client):
    order = {"ticker": "AAPL", "side": "BUY", "quantity": 10}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as mock_tid,
        _patch("ibkr_core_mcp.client.confirm_order_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog") as mock_reply_dlg,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response(
                [
                    {
                        "id": "11111111-1111-4111-8111-111111111111",
                        "message": ["Order price is outside of the Price Band."],
                    }
                ]
            ),
            _make_ok_response([{"order_status": "Submitted"}]),
        ]
        result = client.place_order_and_confirm("U1234567", order)
    assert result == [{"order_status": "Submitted"}]
    assert mock_post.call_count == 2
    mock_reply_dlg.assert_called_once_with(
        "11111111-1111-4111-8111-111111111111",
        "Order price is outside of the Price Band.",
        None,
        order_label="BUY 10 AAPL",
        modifies=False,
    )
    confirm_call = mock_post.call_args_list[1]
    assert confirm_call[0][0] == f"{client._base}/iserver/reply/11111111-1111-4111-8111-111111111111"
    assert confirm_call.kwargs.get("json") == {"confirmed": True}
    # One Gate 1 for the write; the reply rode on it (2026-09-11). Before that day this
    # line read `== 2` — the write's gate plus one reply gate — which is the defect.
    assert mock_tid.call_count == 1


def test_place_order_and_confirm_three_chained_replies(client):
    """Matches the live-verified shape: reply -> reply -> reply -> terminal (2026-07-06)."""
    order = {"ticker": "AAPL", "side": "BUY", "quantity": 10}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_order_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog") as mock_reply_dlg,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response(
                [{"id": "11111111-1111-4111-8111-111111111111", "message": ["Price is outside of the Price Band."]}]
            ),
            _make_ok_response(
                [{"id": "22222222-2222-4222-8222-222222222222", "message": ["No market data for this contract."]}]
            ),
            _make_ok_response(
                [
                    {
                        "id": "33333333-3333-4333-8333-333333333333",
                        "message": ["This order requires a mandatory cap price."],
                    }
                ]
            ),
            _make_ok_response([{"order_status": "Submitted"}]),
        ]
        result = client.place_order_and_confirm("U1234567", order)
    assert result == [{"order_status": "Submitted"}]
    assert mock_post.call_count == 4
    assert mock_reply_dlg.call_args_list == [
        call(
            "11111111-1111-4111-8111-111111111111",
            "Price is outside of the Price Band.",
            None,
            order_label="BUY 10 AAPL",
            modifies=False,
        ),
        call(
            "22222222-2222-4222-8222-222222222222",
            "No market data for this contract.",
            None,
            order_label="BUY 10 AAPL",
            modifies=False,
        ),
        call(
            "33333333-3333-4333-8333-333333333333",
            "This order requires a mandatory cap price.",
            None,
            order_label="BUY 10 AAPL",
            modifies=False,
        ),
    ]
    urls = [c[0][0] for c in mock_post.call_args_list]
    assert urls[1:] == [
        f"{client._base}/iserver/reply/11111111-1111-4111-8111-111111111111",
        f"{client._base}/iserver/reply/22222222-2222-4222-8222-222222222222",
        f"{client._base}/iserver/reply/33333333-3333-4333-8333-333333333333",
    ]


def test_place_order_and_confirm_passes_message_options(client):
    order = {"ticker": "AAPL", "side": "BUY", "quantity": 10}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_order_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog") as mock_reply_dlg,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response(
                [
                    {
                        "id": "11111111-1111-4111-8111-111111111111",
                        "message": ["Confirm?"],
                        "messageOptions": ["Yes", "No"],
                    }
                ]
            ),
            _make_ok_response([{"order_status": "Submitted"}]),
        ]
        client.place_order_and_confirm("U1234567", order)
    mock_reply_dlg.assert_called_once_with(
        "11111111-1111-4111-8111-111111111111", "Confirm?", ["Yes", "No"], order_label="BUY 10 AAPL", modifies=False
    )


def test_place_order_and_confirm_decline_mid_chain(client):
    """confirm_reply_dialog raises HumanAuthError -> POST confirmed:False sent first, then re-raised.

    Deliberate behavior change vs. reply_order(), which raises without ever contacting
    IBKR on cancel, leaving the order ambiguous on IBKR's side.
    """

    order = {"ticker": "AAPL", "side": "BUY", "quantity": 10}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_order_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog", side_effect=HumanAuthError("cancelled")),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response([{"id": "11111111-1111-4111-8111-111111111111", "message": ["Price band warning."]}]),
            _make_ok_response({"confirmed": False}),
        ]
        with pytest.raises(HumanAuthError):
            client.place_order_and_confirm("U1234567", order)
    assert mock_post.call_count == 2
    decline_call = mock_post.call_args_list[1]
    assert decline_call[0][0] == f"{client._base}/iserver/reply/11111111-1111-4111-8111-111111111111"
    assert decline_call.kwargs.get("json") == {"confirmed": False}


def test_modify_order_and_confirm_zero_replies(client):
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as mock_tid,
        _patch("ibkr_core_mcp.client.confirm_modify_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog") as mock_reply_dlg,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response({"order_status": "Submitted"})
        result = client.modify_order_and_confirm("U1234567", "1234567890", {"price": 180.0})
    assert result == {"order_status": "Submitted"}
    mock_post.assert_called_once()
    mock_reply_dlg.assert_not_called()
    assert mock_tid.call_count == 1


def test_modify_order_and_confirm_chained_replies(client):
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_modify_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog") as mock_reply_dlg,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response({"id": "11111111-1111-4111-8111-111111111111", "message": ["Price band warning."]}),
            _make_ok_response({"id": "22222222-2222-4222-8222-222222222222", "message": ["No market data."]}),
            _make_ok_response({"order_status": "Submitted"}),
        ]
        result = client.modify_order_and_confirm("U1234567", "1234567890", {"price": 180.0})
    assert result == {"order_status": "Submitted"}
    assert mock_post.call_count == 3
    assert mock_reply_dlg.call_args_list == [
        call(
            "11111111-1111-4111-8111-111111111111",
            "Price band warning.",
            None,
            order_label="? ? UNKNOWN (order 1234567890)",
            modifies=True,
        ),
        call(
            "22222222-2222-4222-8222-222222222222",
            "No market data.",
            None,
            order_label="? ? UNKNOWN (order 1234567890)",
            modifies=True,
        ),
    ]


def test_modify_order_and_confirm_decline_mid_chain(client):

    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_modify_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog", side_effect=HumanAuthError("cancelled")),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response({"id": "11111111-1111-4111-8111-111111111111", "message": ["Price band warning."]}),
            _make_ok_response({"confirmed": False}),
        ]
        with pytest.raises(HumanAuthError):
            client.modify_order_and_confirm("U1234567", "1234567890", {"price": 180.0})
    assert mock_post.call_count == 2
    decline_call = mock_post.call_args_list[1]
    assert decline_call[0][0] == f"{client._base}/iserver/reply/11111111-1111-4111-8111-111111111111"
    assert decline_call.kwargs.get("json") == {"confirmed": False}


# ---------------------------------------------------------------------------
# _as_reply_list / _as_reply_dict — shape normalizers for the reply chain
#
# IBKR's official docs (cpapi-v1#place-order-reply and #modify-order, fetched live
# 2026-07-06) document /iserver/reply/{replyId} responses as JSON ARRAYS in every
# example given, for both endpoints and both the reply-required and terminal shapes:
#   [{"id": "...", "message": [...], "isSuppressed": false, "messageIds": [...]}]
#   [{"order_id": "1234567890", "order_status": "Submitted", "encrypt_message": "1"}]
# _as_reply_list() is used by place_order_and_confirm() (list-shaped contract) and
# _as_reply_dict() by modify_order_and_confirm() (dict-shaped contract), regardless of
# which raw shape the reply POST actually returns.
#
# CORRECTED 2026-09-21. This block used to say "modify_order()'s own EXISTING return type
# in this codebase is a bare dict though (unchanged by this task)". **It is not, and never
# was** — `modify_order` returns `self._post(...)` unwrapped, `_post` returns `Any`, and a
# live modify on 2026-09-21 returned
# `[{"order_id": "1234567890", "local_order_id": "CLAUDIA-...", "order_status": "Submitted",
# "encrypt_message": "1"}]` — an array, matching IBKR's documented example to the field.
#
# That one belief was the entire blind spot. Everything around it was right: the docs were
# read, both normalizers were written, and the list-shaped *reply* case was tested
# end-to-end. Only the INITIAL response was left unnormalised, so
# `while "id" in response` ran as a list-MEMBERSHIP test against it — `"id" in [{"id": ...}]`
# is False — and a modify that raised a precaution returned that precaution as though it
# were the result. The human was never shown it, never answered it, and the modification was
# never applied. The tests could not catch it because every one of them mocked the initial
# response as a bare dict, which IBKR does not send.
# ---------------------------------------------------------------------------


def test_as_reply_list_wraps_a_bare_dict():
    from ibkr_core_mcp.client import _as_reply_list

    data = {"order_id": "1234567890", "order_status": "Submitted", "encrypt_message": "1"}
    assert _as_reply_list(data) == [data]


def test_as_reply_list_passes_through_a_list():
    from ibkr_core_mcp.client import _as_reply_list

    data = [{"id": "11111111-1111-4111-8111-111111111111", "message": ["warn"]}]
    assert _as_reply_list(data) == data


def test_as_reply_list_returns_empty_for_unexpected_shape():
    from ibkr_core_mcp.client import _as_reply_list

    assert _as_reply_list(None) == []
    assert _as_reply_list("not json") == []


def test_as_reply_dict_unwraps_a_single_element_list():
    """The reciprocal case: IBKR's documented reply response is list-wrapped
    (per the official example above) even though modify_order_and_confirm() needs
    a dict — a single-element list must be unwrapped, not treated as terminal-with-no-id.
    """
    from ibkr_core_mcp.client import _as_reply_dict

    data = [{"order_id": "1234567890", "order_status": "Submitted", "encrypt_message": "1"}]
    assert _as_reply_dict(data) == data[0]


def test_as_reply_dict_passes_through_a_bare_dict():
    from ibkr_core_mcp.client import _as_reply_dict

    data = {"id": "11111111-1111-4111-8111-111111111111", "message": ["warn"]}
    assert _as_reply_dict(data) == data


def test_as_reply_dict_returns_empty_for_unexpected_shape():
    from ibkr_core_mcp.client import _as_reply_dict

    assert _as_reply_dict([]) == {}
    assert _as_reply_dict(None) == {}


def test_modify_order_and_confirm_handles_ibkr_documented_list_shaped_reply(client):
    """End-to-end (not just the pure normalizer): the reply-confirm POST comes back
    in IBKR's actual documented array shape (see module comment above) even though
    modify_order()'s own initial response is a bare dict — exercises _as_reply_dict()'s
    unwrap branch through the real modify_order_and_confirm() call path.
    """
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_modify_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response({"id": "11111111-1111-4111-8111-111111111111", "message": ["Price band warning."]}),
            _make_ok_response([{"order_id": "1234567890", "order_status": "Submitted", "encrypt_message": "1"}]),
        ]
        result = client.modify_order_and_confirm("U1234567", "1234567890", {"price": 180.0})
    assert result == {"order_id": "1234567890", "order_status": "Submitted", "encrypt_message": "1"}


def test_modify_reply_survives_ibkr_array_shaped_INITIAL_response(client):
    """The case every previous test missed: `modify_order`'s OWN response is an array.

    IBKR documents this endpoint as returning an array and a live modify on 2026-09-21
    returned one. Before the 2026-09-21 fix `while "id" in response` was a membership test
    here, so this precaution was returned as the terminal result: no dialog, no answer, and
    the modification silently not applied. Fails against that code.
    """
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_modify_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog") as mock_reply_dlg,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            # IBKR's documented precaution shape — ARRAY-wrapped, as the module comment says.
            _make_ok_response([{"id": "11111111-1111-4111-8111-111111111111", "message": ["Price band warning."]}]),
            _make_ok_response([{"order_id": "1234567890", "order_status": "Submitted", "encrypt_message": "1"}]),
        ]
        result = client.modify_order_and_confirm("U1234567", "1234567890", {"price": 180.0})

    # The human was asked. That is the property that was lost.
    mock_reply_dlg.assert_called_once()
    assert mock_post.call_count == 2
    assert result == {"order_id": "1234567890", "order_status": "Submitted", "encrypt_message": "1"}


def test_modify_with_no_reply_returns_the_array_wrapped_terminal_unwrapped(client):
    """The live 2026-09-21 shape: an array-wrapped terminal response and no precaution.

    The real modify that day raised no reply at all — the place of the same order raised a
    value-limit precaution and the modify, still over the same limit, raised none. The
    terminal entry must be unwrapped, and no dialog may be shown.
    """
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_modify_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog") as mock_reply_dlg,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response(
            [{"order_id": "1234567890", "order_status": "Submitted", "encrypt_message": "1"}]
        )
        result = client.modify_order_and_confirm("U1234567", "1234567890", {"price": 7250.0})

    mock_reply_dlg.assert_not_called()
    mock_post.assert_called_once()
    assert result == {"order_id": "1234567890", "order_status": "Submitted", "encrypt_message": "1"}


# ---------------------------------------------------------------------------
# account_id validation — path traversal and injection prevention
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "account_id",
    [
        "U1234567",
        "DU123456",
        "F123ABC",
        "ABCDEFGHIJ",
    ],
)
def test_validate_account_id_accepts_valid_ids(client, account_id):
    from unittest.mock import MagicMock

    from ibkr_core_mcp.exceptions import ConfigError

    client._session.get = MagicMock(return_value=MagicMock(status_code=200, json=lambda: {}))
    # Valid IDs must not raise ConfigError — any other exception (e.g. from mock shape) is ignored
    try:
        client.get_account_summary(account_id)
    except ConfigError:
        pytest.fail(f"ConfigError raised for valid account_id {account_id!r}")


@pytest.mark.parametrize(
    "bad_id",
    [
        "",  # empty
        "../etc/passwd",  # path traversal
        "U123/456",  # slash
        "U123#456",  # special char
        "U123 456",  # space
        "U123\r\nX-Header: 1",  # CRLF injection
        "U123\x00null",  # null byte
        "U123-456",  # hyphen
    ],
)
def test_validate_account_id_rejects_invalid_ids(client, bad_id):
    from ibkr_core_mcp.exceptions import ConfigError

    with pytest.raises(ConfigError, match=r"[Ii]nvalid account"):
        client.get_account_summary(bad_id)


def test_validate_account_id_applied_to_write_methods(client):
    """Path traversal must be caught before Touch ID gates are evaluated."""
    from ibkr_core_mcp.exceptions import ConfigError

    order = {"ticker": "AAPL", "side": "BUY", "quantity": 1}
    with _patch("ibkr_core_mcp.client.require_touch_id") as mock_tid, pytest.raises(ConfigError):
        client.place_order("../inject", order)
    mock_tid.assert_not_called()  # validation must fire before biometric gate


@pytest.mark.parametrize(
    "method_name,args",
    [
        ("get_order_status", ("../../etc/passwd",)),
        ("get_alert", ("../../etc/passwd",)),
    ],
)
def test_validate_order_id_rejects_path_traversal_read_methods(client, method_name, args):
    from ibkr_core_mcp.exceptions import ConfigError

    with pytest.raises(ConfigError, match=r"[Ii]nvalid"):
        getattr(client, method_name)(*args)


def test_delete_alert_rejects_path_traversal_alert_id(client):
    """The exact H-2 exploit path: alert_id='../order/<real orderId>' must never
    reach the network. See docs/audits/security-audit-2026-07-11.md H-2."""
    from ibkr_core_mcp.exceptions import ConfigError

    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as mock_tid,
        pytest.raises(ConfigError, match=r"[Ii]nvalid"),
    ):
        client.delete_alert("DU1234567", "../order/987654321")
    mock_tid.assert_not_called()


@pytest.mark.parametrize(
    "bad_order_id",
    [
        "",
        "../order/1",
        "123/456",
        "123#456",
        "123 456",
        "abc123",
        "١٢٣",
    ],
)
def test_validate_order_id_rejects_invalid_ids(client, bad_order_id):
    from ibkr_core_mcp.exceptions import ConfigError

    with pytest.raises(ConfigError, match=r"[Ii]nvalid"):
        client.get_order_status(bad_order_id)


def test_validate_order_id_accepts_valid_id(client):
    client._session.get = MagicMock(return_value=MagicMock(status_code=200, json=lambda: {}))
    client.get_order_status("987654321")  # must not raise ConfigError


# Register F51 (2026-11-12). IBKR's Cancel Order page: "Submitting '-1' will cancel all open orders",
# measured true the same day: one DELETE of -1 cancelled both working orders, one placed through this package
# and one placed on IBKR Mobile (docs/ibkr-api-behaviors-reference.md). IBKR
# also returns order_id "-1" itself, for a bracket child it failed to place
# (test_pairing_keeps_IBKRS_WORDS_for_a_refused_leg_the_M9_shape), so the value can come straight out of an
# IBKR response. Only the numeric rule keeps it from the DELETE. On 2026-11-12, loosening that rule to admit
# a sign, in the code and in SECURITY.md's quote together, passed the whole suite (2,723 passed).
@pytest.mark.parametrize("cancel_all_id", ["-1", -1])
def test_cancel_order_refuses_ibkrs_cancel_all_id_before_any_gate(client, cancel_all_id):
    """Regression caught: a numeric rule that admits a sign, so that one cancel of `-1` removes every open
    order on the account behind one Touch ID and a dialog that names order "-1"."""
    from ibkr_core_mcp.exceptions import ConfigError

    with (
        _patch("ibkr_core_mcp.client.require_touch_id", side_effect=AssertionError("Gate 1 reached")) as mock_tid,
        _patch("ibkr_core_mcp.client.confirm_cancel_dialog", side_effect=AssertionError("Gate 2 reached")),
        _patch.object(client._session, "delete") as mock_del,
        pytest.raises(ConfigError, match=r"[Ii]nvalid"),
    ):
        client.cancel_order("U1234567", cancel_all_id, manual_indicator=True)
    mock_tid.assert_not_called()
    mock_del.assert_not_called()


@pytest.mark.parametrize(
    "bad_reply_id",
    [
        "",
        "../reply/1",
        "abc/def",
        "abc def",
    ],
)
def test_validate_reply_id_rejects_invalid_ids(client, bad_reply_id):
    from ibkr_core_mcp.exceptions import ConfigError

    with pytest.raises(ConfigError, match=r"[Ii]nvalid"):
        client.reply_order(bad_reply_id)


def test_validate_reply_id_accepts_valid_uuid_shaped_id(client):
    """IBKR's documented replyId example: hex + hyphens, non-standard grouping —
    regex must not assume strict 8-4-4-4-12 UUID segments."""
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as mock_tid,
        _patch("ibkr_core_mcp.client.confirm_reply_dialog"),
    ):
        client._session.post = MagicMock(return_value=MagicMock(status_code=200, json=lambda: []))
        client.reply_order("a12b34c5-d678-9e012f-3456-7a890b12cd3e")
    mock_tid.assert_called_once()


# ── get_stocks / get_futures dict-response fix ───────────────────────────────


def test_get_stocks_handles_dict_response(client):
    """IBKR /trsrv/stocks returns {"AAPL": [{conid: ...}]}, not a list."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "AAPL": [{"conid": 265598, "assetClass": "STK"}],
        "MSFT": [{"conid": 272093, "assetClass": "STK"}],
    }
    with patch.object(client._session, "get", return_value=mock_resp):
        result = client.get_stocks(["AAPL", "MSFT"])
    assert len(result) == 2
    conids = {c["conid"] for c in result}
    assert conids == {265598, 272093}


def test_get_stocks_handles_list_response(client):
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = [{"conid": 265598, "symbol": "AAPL"}]
    with patch.object(client._session, "get", return_value=mock_resp):
        result = client.get_stocks(["AAPL"])
    assert len(result) == 1


def test_get_stocks_returns_empty_on_unexpected_type(client):
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = "unexpected"
    with patch.object(client._session, "get", return_value=mock_resp):
        result = client.get_stocks(["AAPL"])
    assert result == []


def test_get_futures_handles_dict_response(client):
    """IBKR /trsrv/futures returns {"ES": [{conid: ...}]}, not a list."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "ES": [{"conid": 495512557, "expiry": "20240920"}],
    }
    with patch.object(client._session, "get", return_value=mock_resp):
        result = client.get_futures(["ES"])
    assert len(result) == 1
    assert result[0]["conid"] == 495512557


def test_get_currency_pairs_handles_dict_response(client):
    """IBKR /iserver/currency/pairs returns {"USD": [{symbol, conid, ccyPair}]}.

    Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/currency-pairs
    """
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "USD": [
            {"symbol": "USD.SGD", "conid": 37928772, "ccyPair": "SGD"},
            {"symbol": "USD.JPY", "conid": 15016062, "ccyPair": "JPY"},
        ],
    }
    with patch.object(client._session, "get", return_value=mock_resp) as mock_get:
        result = client.get_currency_pairs("USD")
    assert len(result) == 2
    assert {c["symbol"] for c in result} == {"USD.SGD", "USD.JPY"}
    called_url = mock_get.call_args[0][0]
    assert "/iserver/currency/pairs" in called_url


def test_get_currency_pairs_returns_empty_on_unexpected_type(client):
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = "unexpected"
    with patch.object(client._session, "get", return_value=mock_resp):
        result = client.get_currency_pairs("USD")
    assert result == []


# ── get_secdef: the array is under a key, not the whole body ─────────────────


def test_get_secdef_unwraps_the_secdef_key(client):
    """IBKR /trsrv/secdef returns {"secdef": [...]}, not a bare array.

    Regression for a silent total failure: the old body was
    `data if isinstance(data, list) else []`, so every call returned [] — the same
    defect, in the same shape, as test_get_currency_pairs_handles_dict_response above.
    A method that always returns empty looks exactly like an instrument with no data.

    Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-the-security-definition-by-contract-id
    """
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "secdef": [
            {"conid": 12658199, "currency": "USD", "listingExchange": "BATS", "isUS": True},
            {"conid": 325209548, "currency": "MXN", "listingExchange": "MEXI", "isUS": False},
        ],
    }
    with patch.object(client._session, "get", return_value=mock_resp) as mock_get:
        result = client.get_secdef([12658199, 325209548])

    assert len(result) == 2
    assert {r["currency"] for r in result} == {"USD", "MXN"}
    called_url = mock_get.call_args[0][0]
    assert "/trsrv/secdef" in called_url


def test_get_secdef_uses_get_with_comma_separated_conids(client):
    """GET with ?conids=, per the endpoint reference. The Additional Usage Limits table
    lists a POST row for `/trsv/secdef` (note IBKR's own path typo); the endpoint page
    documents GET and shows `requests.get(...)`. The endpoint page is the authority —
    a limits table is not a method specification."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"secdef": []}
    with patch.object(client._session, "get", return_value=mock_resp) as mock_get:
        client.get_secdef([1, 2, 3])

    assert mock_get.call_args.kwargs["params"] == {"conids": "1,2,3"}


def test_get_secdef_returns_empty_on_unexpected_shapes(client):
    """A missing or non-list `secdef` key, and a non-dict body, all yield []."""
    for payload in ({"secdef": "nope"}, {}, "unexpected", None):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = payload
        with patch.object(client._session, "get", return_value=mock_resp):
            assert client.get_secdef([1]) == [], payload


def test_get_secdef_still_accepts_a_bare_list(client):
    """Tolerated deliberately: the only cost is accepting an undocumented shape, and the
    alternative failure mode is another silent empty."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = [{"conid": 265598, "currency": "USD"}]
    with patch.object(client._session, "get", return_value=mock_resp):
        result = client.get_secdef([265598])
    # A typed return compares by payload, not by literal: a model is never == a dict.
    assert [dict(c) for c in result] == [{"conid": 265598, "currency": "USD"}]


# ── get_live_orders filtering ─────────────────────────────────────────────────


@contextmanager
def _mock_orders_response(client, orders):
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"orders": orders}
    with patch.object(client._session, "get", return_value=mock_resp), patch("time.sleep"):
        yield


def test_get_live_orders_excludes_filled(client):
    orders = [
        {"orderId": 1, "ticker": "AAPL", "status": "Submitted"},
        {"orderId": 2, "ticker": "CL", "status": "Filled"},
    ]
    with _mock_orders_response(client, orders):
        result = client.get_live_orders()
    assert len(result) == 1
    assert result[0]["status"] == "Submitted"


def test_get_live_orders_excludes_cancelled(client):
    orders = [
        {"orderId": 1, "ticker": "AAPL", "status": "Cancelled"},
        {"orderId": 2, "ticker": "SPY", "status": "ApiCancelled"},
        {"orderId": 3, "ticker": "GLD", "status": "PreSubmitted"},
    ]
    with _mock_orders_response(client, orders):
        result = client.get_live_orders()
    assert len(result) == 1
    assert result[0]["status"] == "PreSubmitted"


def test_get_live_orders_includes_all_working_statuses(client):
    working = ["PreSubmitted", "Submitted", "ApiPending", "PendingSubmit", "PendingCancel", "Inactive"]
    orders = [{"orderId": i, "ticker": "X", "status": s} for i, s in enumerate(working)]
    with _mock_orders_response(client, orders):
        result = client.get_live_orders()
    assert len(result) == len(working)


def test_get_live_orders_empty_when_all_filled(client):
    orders = [
        {"orderId": 1, "ticker": "CL", "status": "Filled"},
        {"orderId": 2, "ticker": "IGV", "status": "Filled"},
    ]
    with _mock_orders_response(client, orders):
        result = client.get_live_orders()
    assert result == []


def test_get_live_orders_handles_missing_status(client):
    # Orders with no status field should be excluded (unknown state, not working)
    orders = [
        {"orderId": 1, "ticker": "AAPL"},
        {"orderId": 2, "ticker": "SPY", "status": "Submitted"},
    ]
    with _mock_orders_response(client, orders):
        result = client.get_live_orders()
    assert len(result) == 1
    assert result[0]["ticker"] == "SPY"


# ── ping() retry behaviour (Fix #2 — IBKR first-call quirk) ─────────────────


def test_ping_retries_once_when_first_call_returns_unauthenticated(client):
    """ping() retries once when first call returns authenticated=false (IBKR quirk)."""
    responses = [
        MagicMock(status_code=200, json=MagicMock(return_value={"authenticated": False})),
        MagicMock(status_code=200, json=MagicMock(return_value={"authenticated": True})),
    ]
    with (
        patch.object(client._session, "get", side_effect=responses),
        patch.object(client, "tickle", return_value=True),
        patch("ibkr_core_mcp.client.time.sleep"),
    ):
        result = client.ping()
    assert result is True


def test_ping_returns_false_when_both_attempts_unauthenticated(client):
    """ping() returns False if authenticated=false on both the first and second attempt."""
    not_authed = MagicMock(status_code=200, json=MagicMock(return_value={"authenticated": False}))
    with (
        patch.object(client._session, "get", return_value=not_authed) as mock_get,
        patch.object(client, "tickle", return_value=True),
        patch("ibkr_core_mcp.client.time.sleep"),
    ):
        result = client.ping()
    assert result is False
    assert mock_get.call_count == 2, "ping() must attempt exactly twice when not authenticated"


def test_ping_calls_tickle_between_first_and_second_attempt(client):
    """ping() must call tickle() exactly once, between the two attempts."""
    responses = [
        MagicMock(status_code=200, json=MagicMock(return_value={"authenticated": False})),
        MagicMock(status_code=200, json=MagicMock(return_value={"authenticated": True})),
    ]
    with (
        patch.object(client._session, "get", side_effect=responses),
        patch.object(client, "tickle", return_value=True) as mock_tickle,
        patch("ibkr_core_mcp.client.time.sleep"),
    ):
        client.ping()
    mock_tickle.assert_called_once()


def test_ping_returns_false_immediately_on_401_without_retry(client):
    """ping() must return False immediately on HTTP 401 — no retry, no tickle."""
    resp_401 = MagicMock(status_code=401)
    with (
        patch.object(client._session, "get", return_value=resp_401) as mock_get,
        patch.object(client, "tickle") as mock_tickle,
    ):
        result = client.ping()
    assert result is False
    assert mock_get.call_count == 1, "Must not retry on 401"
    mock_tickle.assert_not_called()


# ── get_trades — two-call warmup (verified live 2026-07-06) ───────────────────


def test_get_trades_retries_once_when_first_call_empty(client):
    """Live-verified 2026-07-06: a fresh session returns [] on the first call and
    the fills on the second — same subscription warmup as /iserver/account/orders.
    A single empty call must not be reported as 'no trades'."""
    trades = [{"execution_id": "e1", "symbol": "ES", "side": "S", "trade_time": "20260702-05:29:28"}]
    responses = [_make_ok_response([]), _make_ok_response(trades)]
    with (
        patch.object(client._session, "get", side_effect=responses) as mock_get,
        patch("ibkr_core_mcp.client.time.sleep"),
    ):
        client._accounts_initialized = True
        result = client.get_trades()
    assert [dict(t) for t in result] == trades
    assert mock_get.call_count == 2


def test_get_trades_single_call_when_data_returned(client):
    """A primed session answers on the first call — no second request."""
    trades = [{"execution_id": "e1", "symbol": "ES", "side": "B", "trade_time": "20260701-14:32:23"}]
    with patch.object(client._session, "get", return_value=_make_ok_response(trades)) as mock_get:
        client._accounts_initialized = True
        result = client.get_trades()
    assert [dict(t) for t in result] == trades
    assert mock_get.call_count == 1


def test_get_trades_empty_after_retry_returns_empty(client):
    """Two empty responses = genuinely no trades in the window."""
    responses = [_make_ok_response([]), _make_ok_response([])]
    with (
        patch.object(client._session, "get", side_effect=responses) as mock_get,
        patch("ibkr_core_mcp.client.time.sleep"),
    ):
        client._accounts_initialized = True
        result = client.get_trades()
    assert result == []
    assert mock_get.call_count == 2


# ── get_market_history — period/bar case normalization (verified live 2026-07-06) ──


@pytest.mark.parametrize("method", ["get_market_history", "get_market_history_paginated"])
@pytest.mark.parametrize("period", ["ytd", "6 months", "0d", ""])
def test_a_period_outside_ibkrs_grammar_is_refused_before_any_request(client, method, period):
    """IBKR does not reject a period it does not know: it answers with a window of its own
    (`period="6M"` returned four months of dailies, 2026-07-06), and nothing in the response
    says so. `ytd` reached the endpoint twice from the model. Refused here, with the grammar,
    before a request is made — the paginated method used to hand it to the single call."""
    with patch.object(client._session, "get") as mock_get, pytest.raises(ValueError, match="min, h, d, w, m"):
        getattr(client, method)(265598, period=period, bar="1d")
    mock_get.assert_not_called()


@pytest.mark.parametrize("method", ["get_market_history", "get_market_history_paginated"])
@pytest.mark.parametrize(
    ("bar", "reason"),
    [
        ("1S", "stamps 60 seconds apart"),
        ("1s", "stamps 60 seconds apart"),
        ("7min", "1min, 2min, 3min, 5min, 10min, 15min, 30min, 1h, 2h, 3h, 4h, 8h, 1d, 1w, 1m"),
        ("", "1min, 2min"),
    ],
)
def test_a_bar_outside_ibkrs_step_table_is_refused_before_any_request(client, method, bar, reason):
    """Second bars are real at IBKR (`bar=1S`: 300 bars for five minutes) but stamped 60 s
    apart — the last of them reads 18:53:59 ET for a true 13:59:58 — and this package never
    changes a stamp (operator, 2026-10-05), so they are refused with that reason rather than
    lowercased into IBKR's HTTP 500 (register F22). Any other size outside the step table is
    refused with the table; IBKR substitutes a size of its own for one it does not know."""
    with patch.object(client._session, "get") as mock_get, pytest.raises(ValueError, match=reason):
        getattr(client, method)(265598, period="1d", bar=bar)
    mock_get.assert_not_called()


def test_paged_requests_send_the_bar_lowercased(client):
    """The single call lowercased `bar` since 2026-07-06; the paging loop sent it as given."""
    fake, calls = _capped_get(bar_seconds=3600)
    with patch.object(client, "_get", side_effect=fake):
        client.get_market_history_paginated(265598, period="6m", bar="1H")
    assert len(calls) > 1 and all(c["bar"] == "1h" for c in calls), [c["bar"] for c in calls]


def test_get_market_history_normalizes_period_and_bar_case(client):
    """Live-verified 2026-07-06: IBKR treats period='6M' as unrecognized and silently
    returns a ~84-bar default (4 months), while '6m' returns the true 6 months.
    Uppercase inputs must be lowercased before the request (root cause of audit
    register #9, '6 months → 84 bars')."""
    with patch.object(client._session, "get", return_value=_make_ok_response({"data": []})) as mock_get:
        client.get_market_history(265598, period="6M", bar="1D")
    params = mock_get.call_args[1].get("params") or mock_get.call_args[0][1]
    assert params["period"] == "6m"
    assert params["bar"] == "1d"


# ---------------------------------------------------------------------------
# get_option_strikes / get_option_chain — documented secdef flow
# Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-strikes-by-underlying-contract-id
# ---------------------------------------------------------------------------


def test_get_option_strikes_returns_call_and_put_arrays(client):
    """/iserver/secdef/strikes responds {"call": [...], "put": [...]} — there is
    no "strike" key in the documented response (the old code read one)."""
    payload = {"call": [185.0, 190.0], "put": [180.0, 185.0]}
    with patch.object(client._session, "get", return_value=_make_ok_response(payload)) as mock_get:
        result = client.get_option_strikes(265598, "OPT", "JAN26")
    assert result == {"call": [185.0, 190.0], "put": [180.0, 185.0]}
    params = mock_get.call_args[1].get("params") or {}
    assert params["sectype"] == "OPT"
    assert params["month"] == "JAN26"
    assert params["exchange"] == "SMART"


def test_get_option_chain_uses_documented_search_then_strikes_flow(client):
    """Reimplemented per the documented flow: secdef/search (primes the session,
    yields the OPT section's months) then secdef/strikes for one month."""
    search_payload = [
        {
            "conid": "265598",
            "symbol": "AAPL",
            "sections": [
                {"secType": "STK"},
                {"secType": "OPT", "months": "JAN26;FEB26;MAR26"},
            ],
        }
    ]
    strikes_payload = {"call": [185.0], "put": [180.0]}
    with patch.object(client, "_get", side_effect=[search_payload, strikes_payload]) as mock_get:
        chain = client.get_option_chain("AAPL")
    assert chain["conid"] == 265598
    assert chain["months"] == ["JAN26", "FEB26", "MAR26"]
    assert chain["month"] == "JAN26"  # defaults to nearest expiry
    assert chain["call"] == [185.0]
    assert chain["put"] == [180.0]
    first_call = mock_get.call_args_list[0]
    assert "/iserver/secdef/search" in first_call[0][0]
    second_call = mock_get.call_args_list[1]
    assert "/iserver/secdef/strikes" in second_call[0][0]


def test_get_option_chain_honors_requested_month(client):
    search_payload = [
        {
            "conid": "265598",
            "symbol": "AAPL",
            "sections": [{"secType": "OPT", "months": "JAN26;FEB26"}],
        }
    ]
    strikes_payload: dict[str, list[float]] = {"call": [], "put": []}
    with patch.object(client, "_get", side_effect=[search_payload, strikes_payload]) as mock_get:
        chain = client.get_option_chain("AAPL", month="feb26")
    assert chain["month"] == "FEB26"
    params = mock_get.call_args_list[1][0][1]
    assert params["month"] == "FEB26"


def test_get_option_chain_raises_when_no_opt_section(client):
    from ibkr_core_mcp.exceptions import IBKRAPIError

    search_payload = [{"conid": "1", "symbol": "XONE", "sections": [{"secType": "STK"}]}]
    with (
        patch.object(client, "_get", side_effect=[search_payload]),
        pytest.raises(IBKRAPIError, match=r"[Nn]o option"),
    ):
        client.get_option_chain("XONE")


# ---------------------------------------------------------------------------
# get_orders_raw / get_pa_periods_raw — public wrappers replacing the toolkit's
# private-API reach-ins (audit register item 11)
# ---------------------------------------------------------------------------


def test_get_orders_raw_returns_unfiltered_without_re_priming(client):
    """Raw diagnostic dump: no status filtering — terminal orders must survive — and,
    since 2026-09-16, no unconditional `force=true` ahead of the read.

    This asserted the old force-first pair. That pair spent two slots of a 1-req/5-secs
    endpoint on every call to answer one question, and a warm session does not need it
    (measured live: three consecutive plain reads each returned the open order).
    """
    payload = {"orders": [{"orderId": 1, "status": "Filled"}]}
    with (
        patch.object(client, "_get", side_effect=[payload]) as mock_get,
        patch("ibkr_core_mcp.client.time.sleep"),
    ):
        raw = client.get_orders_raw()
    assert raw == payload  # unfiltered — Filled order retained
    assert [c[0][0] for c in mock_get.call_args_list] == ["/iserver/account/orders"]


def test_get_orders_raw_primes_when_the_read_comes_back_empty(client):
    """The cold-session path the warmup exists for, kept for the diagnostic dump too."""
    payload = {"orders": [{"orderId": 1, "status": "Filled"}]}
    with (
        patch.object(client, "_get", side_effect=[{"orders": []}, None, payload]) as mock_get,
        patch("ibkr_core_mcp.client.time.sleep"),
    ):
        raw = client.get_orders_raw()
    assert raw == payload
    assert [c[0][0] for c in mock_get.call_args_list] == [
        "/iserver/account/orders",
        "/iserver/account/orders?force=true",
        "/iserver/account/orders",
    ]


def test_get_pa_periods_raw_posts_account_ids(client):
    payload = {"U1": {"periods": ["1D", "7D"]}}
    with patch.object(client, "_post", return_value=payload) as mock_post:
        raw = client.get_pa_periods_raw(["U1"])
    assert raw == payload
    assert mock_post.call_args[0][0] == "/pa/allperiods"
    assert mock_post.call_args[0][1] == {"acctIds": ["U1"]}


# ── get_market_history_paged — the startTime anchor (live-measured 2026-08-05) ──
#
# `startTime` is the END of the returned window, not the start. IBKR's own OpenAPI spec
# (https://api.ibkr.com/gw/api/v3/api-docs) calls it "a fixed UTC date-time reference point
# ... from which the specified period extends", and measurement settles which way it
# extends: anchored at 20231109 with period=100d, the endpoint returned 2023-06-20 →
# 2023-11-07 with `direction` omitted AND with `direction=-1`, identically. `direction=1`
# — documented as supported whenever startTime is included — returned
# {"error": "Chart data unavailable"}.
#
# The pagination read it as the start, so every chunk was requested a full chunk-width too
# early and the most recent chunk was never fetched at all. Measured against the live
# gateway: SPY 5y/1w returned 2018-04-19 → 2023-10-30 while the raw endpoint returned
# 2021-08-09 → 2026-08-03. Silent: the caller got 291 plausible weekly bars ending 1,010
# days ago and nothing said so.


_BAR_SECONDS = {
    "1min": 60,
    "2min": 120,
    "3min": 180,
    "5min": 300,
    "10min": 600,
    "15min": 900,
    "30min": 1800,
    "1h": 3600,
    "2h": 7200,
    "4h": 14400,
    "8h": 28800,
    "1d": 86400,
    "1w": 604800,
}


def _paged_calls(client, period, bar, monkeypatch_now=None):
    """Run the paged fetch against a faithful stub; return the params of each request.

    The stub used to return a single bar stamped at epoch ~0 for every call. That made the
    double far weaker than the endpoint it stood for: it could never reach the 1000-point
    cap, so it could not express the truncation that silently dropped ~85% of the bars on
    any intraday request (see the block below). It also meant the cursor-advancing loop had
    nothing real to advance along. `_capped_get` returns dated bars and truncates the way
    IBKR does.
    """
    fake, calls = _capped_get(bar_seconds=_BAR_SECONDS.get(bar.lower(), 86400))
    with patch.object(client, "_get", side_effect=fake):
        client.get_market_history_paginated(265598, period=period, bar=bar)
    return calls


def test_paged_newest_chunk_omits_starttime_so_it_reaches_today(client):
    """The regression that mattered: the newest chunk must reach today.

    Anchoring it a chunk-width back (the old behaviour) dropped the most recent chunk
    entirely and shifted every later one by the same amount. Omitting `startTime` is what
    reaches today — measured 2026-08-05 on SPY 30d/1d, omitted returned through 08-05
    while an explicit timestamp of the same moment returned only through 08-04.
    """
    calls = _paged_calls(client, "5y", "1d")

    assert len(calls) > 1, "5y/1d must paginate, or this test proves nothing"
    assert "startTime" not in calls[0]
    assert "direction" not in calls[0]


def test_paged_chunks_anchor_one_bar_after_the_oldest_bar_delivered(client):
    """Each anchor must be one bar after the oldest bar the previous response actually
    held — not where that response was asked to end, and not on the oldest bar itself.

    The request width is the wrong reference because a chunk that hits the 1000-point cap
    returns less than it asked for. The oldest bar itself is the wrong anchor because IBKR
    ends an anchored window BEFORE the anchor (two bars before on intraday bars, one on
    daily and weekly — measured 2026-10-05), so anchoring on it never requested the bar
    just before it: one 1-minute bar lost at every mid-session seam (register F23). One bar
    later, the window ends exactly on that bar; anywhere later wastes an overlap.
    """
    from datetime import datetime, timedelta

    calls = _paged_calls(client, "5y", "1d")
    assert len(calls) > 1, "5y/1d must paginate, or this test proves nothing"

    fake, _ = _capped_get(bar_seconds=86400)
    prev_oldest = None
    for i, params in enumerate(calls):
        if i:
            anchor = datetime.strptime(params["startTime"], "%Y%m%d-%H:%M:%S")
            assert prev_oldest is not None
            assert anchor == prev_oldest + timedelta(days=1), (
                f"chunk {i} anchored at {anchor}, not one bar after the oldest bar chunk {i - 1} "
                f"returned ({prev_oldest}): earlier loses that bar, later repeats bars"
            )
        resp = fake("/iserver/marketdata/history", params)
        prev_oldest = datetime.utcfromtimestamp(min(b["t"] for b in resp["data"]) / 1000)


def test_paged_stops_after_one_window_that_does_not_move_back(client):
    """A response whose oldest bar is no older than the previous one is the end of the data,
    not a reason to ask again.

    Without this stop the loop would send the same anchored request until the 120-chunk
    guard — 118 identical requests against a live gateway whose history endpoint delays
    callers past ~50 requests a minute (measured 2026-10-05). The stop had no test of its
    own; a mutant deleting it survived the whole paging suite.
    """
    import calendar
    from datetime import datetime, timedelta

    calls: list[dict[str, Any]] = []
    now = datetime.utcnow().replace(second=0, microsecond=0)
    window = [
        {"t": calendar.timegm((now - timedelta(minutes=i)).timetuple()) * 1000, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}
        for i in range(1, 11)
    ]

    def same_window_every_time(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        calls.append(params or {})
        return {"data": window}

    with patch.object(client, "_get", side_effect=same_window_every_time):
        out = client.get_market_history_paginated(265598, period="30d", bar="1min")

    assert len(calls) == 2, f"{len(calls)} requests for a window that never moved back"
    assert len(out.get("data", [])) == 10


def test_paged_keeps_walking_past_a_window_IBKR_has_no_data_for(client):
    """An empty window is not the end of the data, and treating it as one lost 5 days of
    bars down to 11 hours — silently.

    Measured live 2026-09-22, AAPL `5d`/`1min` with `outside_rth=True`: the first chunk
    sends no `startTime` and returns today's partial session, oldest bar 08:04 UTC — the
    04:00 ET pre-market open. The cursor anchors there, and an equity "1 trading day"
    window ENDING at pre-market open contains nothing, so IBKR answers `points: 0` with a
    single placeholder bar `{"o": 0.0, "c": 0.0}` carrying no `t`. `data` is therefore
    non-empty, `if not bars` does not fire, and the loop broke on `if not stamps` —
    returning 653 bars spanning 10.9 h of a requested 5 days, with NO truncation warning.

    The data is demonstrably there: the SAME anchor with a wider period returned 960 bars
    of the previous session. So the fix widens and retries rather than stopping.

    `points: 0` is IBKR's own documented shape — `points` is "the total number of data
    points in the bar", and their published example response on the page below carries
    `"points": 0` with `outsideRth: true` and `timePeriod: "1d"`.

    This is narrow and the three controls below pin that: only an EQUITY with
    `outside_rth=True` has a pre-market boundary to anchor into. A future trades nearly
    round the clock, so its cursor lands mid-session and every window is full.

    Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/historical-market-data.md
    """
    from datetime import datetime, timedelta

    now = datetime.utcnow()
    day = 86_400_000
    # Two sessions of real bars, separated by a gap the narrow window lands inside.
    recent = [{"t": int((now - timedelta(minutes=m)).timestamp() * 1000)} for m in range(0, 300)]
    older = [{"t": int((now - timedelta(days=1, minutes=m)).timestamp() * 1000)} for m in range(0, 600)]
    seen_widths: list[str] = []

    def fake(path, params=None):
        params = params or {}
        width = str(params.get("period"))
        seen_widths.append(width)
        if "startTime" not in params:
            return {"data": recent, "points": len(recent)}
        # The narrow retry of an already-walked anchor is the empty window IBKR returns.
        if width == "1d":
            return {"data": [{"o": 0.0, "c": 0.0}], "points": 0}
        return {"data": older, "points": len(older)}

    with patch.object(client, "_get", side_effect=fake):
        out = client.get_market_history_paginated(265598, period="5d", bar="1min", outside_rth=True)

    stamps = {b["t"] for b in out.get("data", []) if b.get("t") is not None}
    assert len(stamps) == len(recent) + len(older), (
        f"the walk stopped at an empty window: {len(stamps)} bars, expected "
        f"{len(recent) + len(older)}. An empty window is not the end of the data."
    )
    assert any(w != "1d" for w in seen_widths), "the empty window was never retried wider"
    assert day  # keeps the constant meaningful if the fixture is edited


def test_paged_gives_up_on_an_endlessly_empty_window_instead_of_looping(client):
    """The counter-case. Widening must be BOUNDED: an instrument with genuinely no more
    history must terminate, not burn the whole chunk guard doubling a window forever.

    The first version of this test was VACUOUS and a mutation proved it — removing the
    bound entirely left it green. Its seed bar was dated 2023, which already satisfies a
    5-day target, so the walk exited on the first chunk and never reached an empty window.
    The seed is now recent, so the loop must actually keep going and meet one.
    """
    from datetime import datetime, timedelta

    now = datetime.utcnow()
    calls: list[str] = []

    def always_empty(path, params=None):
        params = params or {}
        if "startTime" not in params:
            # Recent, so the target is NOT yet met and the walk must continue.
            return {"data": [{"t": int((now - timedelta(minutes=1)).timestamp() * 1000)}], "points": 1}
        calls.append(str(params.get("period")))
        return {"data": [{"o": 0.0, "c": 0.0}], "points": 0}

    with patch.object(client, "_get", side_effect=always_empty):
        out = client.get_market_history_paginated(265598, period="5d", bar="1min", outside_rth=True)

    assert out.get("data"), "a walk that found one real bar must still return it"
    assert calls, "the empty window was never reached — this test would prove nothing"
    assert len(calls) <= 6, f"widening ran away: {len(calls)} retries of one empty window"


def test_paged_narrows_again_after_a_widened_window_delivers(client):
    """Widening is per-window, not a latch. Once a widened request delivers bars, the next
    window starts narrow again — otherwise one empty window permanently inflates every
    later request, asking for far more than the 1000-point cap can return and making the
    chunk guard cover less ground.

    Caught by mutation: not resetting the counter left every other test green.
    """
    from datetime import datetime, timedelta

    now = datetime.utcnow()
    widths: list[str] = []

    def fake(path, params=None):
        params = params or {}
        if "startTime" not in params:
            return {
                "data": [{"t": int((now - timedelta(minutes=m)).timestamp() * 1000)} for m in range(60)],
                "points": 60,
            }
        widths.append(str(params.get("period")))
        if len(widths) == 1:
            return {"data": [{"o": 0.0, "c": 0.0}], "points": 0}  # empty -> must widen
        # Every later window delivers, walking steadily back.
        base = now - timedelta(days=len(widths))
        return {"data": [{"t": int((base - timedelta(minutes=m)).timestamp() * 1000)} for m in range(60)], "points": 60}

    with patch.object(client, "_get", side_effect=fake):
        client.get_market_history_paginated(265598, period="5d", bar="1min", outside_rth=True)

    assert widths[0] == "1d", widths
    assert widths[1] == "2d", f"the empty window was not widened: {widths}"
    assert widths[2] == "1d", f"width stayed inflated after a window delivered: {widths}"


def test_paged_requests_state_the_direction_explicitly(client):
    """`direction` defaults to backwards *by measurement*, not by documentation — the
    spec's own wording implies the opposite, and `direction=1` errors outright. Stating
    -1 means a change to IBKR's default cannot silently reverse every paged request."""
    calls = _paged_calls(client, "5y", "1d")
    anchored = [c for c in calls if "startTime" in c]
    assert anchored, "nothing to check"
    assert all(str(c.get("direction")) == "-1" for c in anchored)


def test_paged_covers_the_whole_requested_span(client):
    """Coverage is what came back, not what was asked for.

    The old assertion summed the `period=` values across chunks. Under truncation those
    two quantities diverge completely — the request widths still summed to 5 years while
    the delivered bars covered a fraction of it.
    """
    from datetime import datetime, timedelta

    fake, _ = _capped_get(bar_seconds=86400)
    with patch.object(client, "_get", side_effect=fake):
        out = client.get_market_history_paginated(265598, period="5y", bar="1d")

    stamps = sorted(b["t"] for b in out.get("data", []))
    oldest = datetime.utcfromtimestamp(stamps[0] / 1000)
    shortfall = (oldest - (datetime.utcnow() - timedelta(days=5 * 365))).total_seconds() / 86400
    assert shortfall < 2, f"5y requested, oldest delivered bar is {shortfall:.1f}d short"


def test_paged_single_chunk_requests_are_not_paginated(client):
    """A period inside one chunk must go through the plain call — no startTime, no
    direction, so the untouched fast path stays untouched."""
    with (
        patch.object(client, "get_market_history", return_value={"data": []}) as plain,
        patch.object(client, "_get") as paged,
    ):
        client.get_market_history_paginated(265598, period="6m", bar="1d")
    plain.assert_called_once()
    paged.assert_not_called()


# ============================================================================
# get_live_orders: an unrecognisable response is not "you have no orders"
# ============================================================================
# The documented response is {"orders": [...], "snapshot": bool}:
# https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/live-orders
# Anything else used to `return []`, answering a safety-relevant question -- "do I
# have working orders?" -- with a confident no. get_orders_raw exists precisely
# because this shape can surprise, which is the tell that it was known to.


def _mock_raw_orders_body(client, body):
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = body
    return patch.object(client._session, "get", return_value=mock_resp)


def test_get_live_orders_raises_on_an_unrecognisable_response(client):
    """A 200 whose body is not the documented shape must not read as "no orders"."""
    from ibkr_core_mcp.exceptions import IBKRAPIError

    with (
        _mock_raw_orders_body(client, {"error": "no subscription", "statusCode": 500}),
        patch("time.sleep"),
        pytest.raises(IBKRAPIError) as excinfo,
    ):
        client.get_live_orders()

    assert "get_orders_raw" in str(excinfo.value), "the message must name the diagnostic escape hatch"


def test_get_live_orders_raises_on_a_scalar_response(client):
    from ibkr_core_mcp.exceptions import IBKRAPIError

    with _mock_raw_orders_body(client, "service unavailable"), patch("time.sleep"), pytest.raises(IBKRAPIError):
        client.get_live_orders()


def test_get_live_orders_returns_empty_for_a_genuine_empty_list(client):
    """The one empty that IS an answer: IBKR said orders, and there were none."""
    with _mock_raw_orders_body(client, {"orders": [], "snapshot": True}), patch("time.sleep"):
        assert client.get_live_orders() == []


def test_get_live_orders_accepts_a_bare_list_response(client):
    """Some gateway builds return the array directly rather than wrapped."""
    with _mock_raw_orders_body(client, [{"orderId": 1, "status": "Submitted"}]), patch("time.sleep"):
        assert len(client.get_live_orders()) == 1


# ----------------------------------------------------------------------
# get_watchlists — the 2026-07-23 silent-empty bug
#
# IBKR returns a *dict* ({"data": {"user_lists": [...], "system_lists": [...]}}),
# never a bare list, so the original `return data if isinstance(data, list) else []`
# discarded every watchlist and reported "none found" for an account with 8.
# Shapes below are from the official endpoint doc, re-fetched 2026-08-11:
# https://www.interactivebrokers.com/docs/web-api/v1/endpoints/watchlists/get-all-watchlists
# ----------------------------------------------------------------------


def _watchlist_response(client, payload):
    with patch.object(client._session, "get") as mock_get:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = payload
        mock_get.return_value = mock_resp
        return client.get_watchlists()


def test_get_watchlists_parses_documented_user_lists(client):
    """The documented nested shape must yield the watchlists, not []."""
    result = _watchlist_response(
        client,
        {
            "data": {
                "scanners_only": False,
                "show_scanners": False,
                "bulk_delete": False,
                "user_lists": [
                    {"is_open": False, "read_only": False, "name": "Test Watchlist", "id": "1234", "type": "watchlist"}
                ],
            },
            "action": "content",
            "MID": "1",
        },
    )
    assert [w["id"] for w in result] == ["1234"]
    assert result[0]["name"] == "Test Watchlist"


def test_get_watchlists_includes_system_lists(client):
    """`system_lists` are IB-created watchlists and count as watchlists too."""
    result = _watchlist_response(
        client,
        {
            "data": {
                "user_lists": [{"id": "u1", "name": "Mine", "read_only": False}],
                "system_lists": [{"id": "s1", "name": "US Indices and ETFs", "read_only": True}],
            }
        },
    )
    assert [w["id"] for w in result] == ["u1", "s1"]
    # IBKR's own read_only flag distinguishes them — no synthetic tagging needed.
    assert result[1]["read_only"] is True


def test_get_watchlists_empty_account_returns_empty_list(client):
    """A genuinely empty account still reports empty — the fix must not invent rows."""
    assert _watchlist_response(client, {"data": {"user_lists": []}, "action": "content"}) == []


def test_get_watchlists_tolerates_bare_list(client):
    """Defensive: if IBKR ever returns a bare list, don't regress to []."""
    result = _watchlist_response(client, [{"id": "wl1", "name": "Legacy"}])
    assert [w["id"] for w in result] == ["wl1"]


def test_get_watchlists_ignores_non_dict_entries(client):
    """Malformed entries are skipped rather than crashing the caller."""
    result = _watchlist_response(client, {"data": {"user_lists": [{"id": "ok", "name": "Good"}, "junk", None]}})
    assert [w["id"] for w in result] == ["ok"]


def test_get_watchlists_handles_unexpected_payload(client):
    """An unrecognised shape yields [] rather than raising."""
    assert _watchlist_response(client, {"unexpected": True}) == []
    assert _watchlist_response(client, "not json at all") == []


def test_place_order_and_confirm_records_each_reply_in_the_callers_log(client):
    """claudia_ui gap #38 (2026-09-10): two human-confirmed IBKR precautions left no trace
    because only the terminal response was returned. The caller-owned list gets one record per
    reply — raw and cleaned text, confirmed flag, UTC stamp — and the return value is unchanged."""
    order = {"ticker": "ES", "side": "BUY", "quantity": 1}
    reply_log: list[dict[str, Any]] = []
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_order_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response(
                [
                    {
                        "id": "11111111-1111-4111-8111-111111111111",
                        "message": ["Value estimate of 395,000 USD exceeds", "the Total Value Limit."],
                        "messageOptions": ["ok"],
                    }
                ]
            ),
            _make_ok_response(
                [{"id": "22222222-2222-4222-8222-222222222222", "message": ["Stop Variant&nbsp;Order Confirmation"]}]
            ),
            _make_ok_response([{"order_id": "975324733", "order_status": "PreSubmitted"}]),
        ]
        result = client.place_order_and_confirm("U1234567", order, reply_log=reply_log)
    assert result == [{"order_id": "975324733", "order_status": "PreSubmitted"}]
    assert [r["reply_id"] for r in reply_log] == [
        "11111111-1111-4111-8111-111111111111",
        "22222222-2222-4222-8222-222222222222",
    ]
    assert reply_log[0]["message"] == "Value estimate of 395,000 USD exceeds the Total Value Limit."
    assert reply_log[0]["message_options"] == ["ok"]
    assert reply_log[1]["message"] == "Stop Variant&nbsp;Order Confirmation"  # raw, never cleaned
    assert reply_log[1]["message_text"] == "Stop Variant\xa0Order Confirmation"
    assert all(r["confirmed"] is True for r in reply_log)
    assert all(r["at"].endswith("Z") for r in reply_log)


def test_place_order_and_confirm_logs_a_declined_reply_as_not_confirmed(client):
    """A decline is recorded (confirmed False) before the decline POST and the re-raise."""

    order = {"ticker": "ES", "side": "BUY", "quantity": 1}
    reply_log: list[dict[str, Any]] = []
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_order_dialog"),
        _patch(
            "ibkr_core_mcp.client.confirm_reply_dialog",
            side_effect=[None, HumanAuthError("cancelled")],
        ),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response([{"id": "11111111-1111-4111-8111-111111111111", "message": ["first"]}]),
            _make_ok_response([{"id": "22222222-2222-4222-8222-222222222222", "message": ["second"]}]),
            _make_ok_response({"confirmed": False}),
        ]
        with pytest.raises(ReplyNotConfirmedError):
            client.place_order_and_confirm("U1234567", order, reply_log=reply_log)
    assert [(r["reply_id"], r["confirmed"]) for r in reply_log] == [
        ("11111111-1111-4111-8111-111111111111", True),
        ("22222222-2222-4222-8222-222222222222", False),
    ]
    assert mock_post.call_args_list[2].kwargs.get("json") == {"confirmed": False}


# ---------------------------------------------------------------------------
# Register F34 (2026-10-01): a reply that was not confirmed says what happened and why
# ---------------------------------------------------------------------------

_REPLY_ID = "11111111-1111-4111-8111-111111111111"
_REPLY_ENTRY: dict[str, Any] = {
    "id": _REPLY_ID,
    "message": ["You are about to submit a stop order.<br/>Please be aware of the&nbsp;risks.", "Are you sure?"],
}
_ASKED_AND = "IBKR asked for a confirmation before accepting the request, and "
_ANSWERED_NO = " — IBKR was answered no."
_THE_QUESTION = ' IBKR\'s question: "You are about to submit a stop order. Please be aware of the risks. Are you sure?"'


def _resolve_a_reply_the_dialog_refuses(
    client: Any, refusal: HumanAuthError, entry: dict[str, Any] | None = None
) -> tuple[ReplyNotConfirmedError, MagicMock]:
    """Run one reply whose dialog ends in `refusal`; hand back the error raised and the POSTs."""
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog", side_effect=refusal),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response({"confirmed": False})
        with pytest.raises(ReplyNotConfirmedError) as caught:
            client._resolve_one_reply(dict(_REPLY_ENTRY if entry is None else entry))
    return caught.value, mock_post


def _resolve_a_reply_whose_touch_id_is_not_passed(
    client: Any, refusal: HumanAuthError, reply_log: list[dict[str, Any]] | None = None
) -> tuple[HumanAuthError, MagicMock, MagicMock, MagicMock]:
    """Run one reply the chain's authorization no longer covers (its 300 s have run out), Touch
    ID ending in `refusal`; hand back what was raised, the POSTs, the reply dialog and Touch ID.
    Any `HumanAuthError` is caught, so each test fails on its own assertion: the one about the
    type asks for it."""
    import time as _time

    from ibkr_core_mcp.human_auth import OrderWriteAuthorization

    stale = OrderWriteAuthorization("place:x", "BUY 1 ES", granted_at=_time.monotonic() - 10_000.0, ttl_s=1.0)
    with (
        _patch("ibkr_core_mcp.client.require_touch_id", side_effect=refusal) as touch_id,
        _patch("ibkr_core_mcp.client.confirm_reply_dialog") as dialog,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response({"confirmed": False})
        with pytest.raises(HumanAuthError) as caught:
            client._resolve_one_reply(dict(_REPLY_ENTRY), reply_log, authorization=stale, scope="place:x")
    return caught.value, mock_post, dialog, touch_id


def test_a_declined_reply_says_what_ibkr_asked_and_that_it_was_declined(client):
    """What happened, why, and the question itself on one line — tags, entities and line
    breaks cleaned as the dialog showed it — so the sentence can be shown as it is."""
    declined = ConfirmationDeclinedError("Not confirmed — the order was not placed.")

    error, posts = _resolve_a_reply_the_dialog_refuses(client, declined)

    assert str(error) == _ASKED_AND + "it was declined at the dialog" + _ANSWERED_NO + _THE_QUESTION
    assert error.__cause__ is declined
    posts.assert_called_once()
    assert posts.call_args.kwargs.get("json") == {"confirmed": False}


def test_a_reply_nobody_answered_is_not_reported_as_declined(client):
    """The defect: a dialog left to dismiss itself read "User declined IBKR order reply". And
    the Gate 2 timeout's own words do not fit either — a no WAS sent to IBKR."""
    timed_out = ConfirmationTimeoutError(
        "Confirmation dialog timed out after 60 s with no decision — nothing was sent to IBKR; the order is as it was"
    )

    error, posts = _resolve_a_reply_the_dialog_refuses(client, timed_out)

    assert str(error) == _ASKED_AND + "nobody answered the dialog in time" + _ANSWERED_NO + _THE_QUESTION
    assert "declined" not in str(error)
    assert "nothing was sent" not in str(error)
    assert error.__cause__ is timed_out
    assert posts.call_args.kwargs.get("json") == {"confirmed": False}


@pytest.mark.parametrize(
    "touch_id_failed",
    [
        HumanAuthError("Touch ID denied: 'Authentication was cancelled by the user.'"),
        HumanAuthError("Touch ID timed out after 60s"),
        HumanAuthError("Touch ID unavailable: pyobjc-framework-LocalAuthentication not installed"),
    ],
    ids=["refused", "no-answer-in-60-s", "unavailable"],
)
def test_a_reply_whose_touch_id_is_not_passed_says_so_in_one_sentence(client, touch_id_failed):
    """Feedback A3. One sentence for the three ways Touch ID is not passed, in the three forms
    `require_touch_id` raises (the denial's detail stands in for the OS error it quotes); the
    detail stays in `__cause__`. Not the fallback "the dialog could not be completed (…)": no
    dialog was shown. And none of the words a consumer reads as "nothing happened": a no WAS
    sent, after the write itself."""
    error, _posts, _dialog, _touch_id = _resolve_a_reply_whose_touch_id_is_not_passed(client, touch_id_failed)

    assert str(error) == _ASKED_AND + "Touch ID was not passed for it" + _ANSWERED_NO + _THE_QUESTION
    for phrase in ("timed out", "cancelled", "nothing was sent", "dialog"):
        assert phrase not in str(error).lower()
    assert error.__cause__ is touch_id_failed


def test_a_covered_question_declined_at_its_dialog_is_not_reported_as_touch_id(client):
    """Feedback A3, from its independent review (its M11). Inside the 300 s the chain's
    authorization covers the question and Touch ID is not asked; a dialog declined there keeps
    the dialog's reason. The sentence tests above run with no authorization or with one that has
    run out, so a flag set before the check, true for every question, went unseen."""
    import time as _time

    from ibkr_core_mcp.human_auth import OrderWriteAuthorization

    covering = OrderWriteAuthorization("place:x", "BUY 1 ES", granted_at=_time.monotonic(), ttl_s=300.0)
    declined = ConfirmationDeclinedError("Not confirmed — the order was not placed.")
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as touch_id,
        _patch("ibkr_core_mcp.client.confirm_reply_dialog", side_effect=declined),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response({"confirmed": False})
        with pytest.raises(ReplyNotConfirmedError) as caught:
            client._resolve_one_reply(dict(_REPLY_ENTRY), authorization=covering, scope="place:x")

    touch_id.assert_not_called()
    assert str(caught.value) == _ASKED_AND + "it was declined at the dialog" + _ANSWERED_NO + _THE_QUESTION


def test_reply_not_confirmed_is_its_own_public_type():
    """A `HumanAuthError`, so every existing handler still catches it; neither Gate 2 type, so
    a consumer's rows for a declined or timed-out DIALOG cannot claim it."""
    import ibkr_core_mcp

    assert issubclass(ReplyNotConfirmedError, HumanAuthError)
    assert not issubclass(ReplyNotConfirmedError, (ConfirmationDeclinedError, ConfirmationTimeoutError))
    assert ibkr_core_mcp.ReplyNotConfirmedError is ReplyNotConfirmedError
    assert "ReplyNotConfirmedError" in ibkr_core_mcp.__all__


def test_place_order_and_confirm_without_a_log_is_unchanged(client):
    """`reply_log` is optional: callers that pass nothing get exactly the old behaviour."""
    order = {"ticker": "AAPL", "side": "BUY", "quantity": 10}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_order_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response([{"id": "11111111-1111-4111-8111-111111111111", "message": ["x"]}]),
            _make_ok_response([{"order_status": "Submitted"}]),
        ]
        assert client.place_order_and_confirm("U1234567", order) == [{"order_status": "Submitted"}]


def test_modify_order_and_confirm_records_replies_too(client):
    """The modify chain records its replies the same way as the place chain."""
    reply_log: list[dict[str, Any]] = []
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_modify_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response({"id": "99999999-9999-4999-8999-999999999999", "message": ["price band"]}),
            _make_ok_response({"order_id": "1", "order_status": "Submitted"}),
        ]
        result = client.modify_order_and_confirm("U1234567", "1", {"side": "BUY"}, reply_log=reply_log)
    assert result == {"order_id": "1", "order_status": "Submitted"}
    assert [(r["reply_id"], r["confirmed"]) for r in reply_log] == [("99999999-9999-4999-8999-999999999999", True)]


def test_modify_order_strips_display_only_keys_before_posting(client):
    """The `_`-prefixed display convention (label, multiplier, currency, `_changes`,
    `_current_description`) now applies to modify exactly as to place (2026-09-10)."""
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_modify_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response({"order_id": "1", "order_status": "Submitted"})
        client.modify_order(
            "U1234567",
            "1",
            {"side": "SELL", "price": 10.0, "_currency": "USD", "_changes": [], "_current_description": "x"},
        )
    assert mock_post.call_args.kwargs.get("json") == {"side": "SELL", "price": 10.0}


# ---------------------------------------------------------------------------
# One authorization per order write (claudia_ui gap #47, user rule 2026-09-11)
# ---------------------------------------------------------------------------


def test_order_write_scope_is_the_account_and_the_canonical_body():
    """Dynamic linking: the same order to the same account gives the same scope; any
    change — the body, the order id, or the account — gives a different one.

    Display-only `_` keys never leave the machine and must not move the scope. The account
    was added on 2026-09-17 (SEC-07): without it an authorization earned for one account
    covered a byte-identical body sent to another."""
    from ibkr_core_mcp.client import _order_write_scope

    body = {
        "conid": 649180671,
        "side": "BUY",
        "quantity": 1,
        "orderType": "STP",
        "auxPrice": 7900,
        "tif": "GTC",
        "cOID": "CLAUDIA-1",
    }
    same = dict(reversed(list(body.items())))
    acct, other = "U1111111", "U9999999"
    assert _order_write_scope("place", acct, body) == _order_write_scope("place", acct, same)
    assert _order_write_scope("place", acct, {**body, "_companyName": "x"}) == _order_write_scope("place", acct, body)
    assert _order_write_scope("place", acct, {**body, "auxPrice": 7901}) != _order_write_scope("place", acct, body)
    assert _order_write_scope("place", acct, body).startswith(f"place:{acct}:")
    assert _order_write_scope("modify", acct, body, order_id="42").startswith(f"modify:{acct}:42:")
    assert _order_write_scope("modify", acct, body, order_id="42") != _order_write_scope(
        "modify", acct, body, order_id="43"
    )
    # SEC-07: the account moves the scope, for both kinds.
    assert _order_write_scope("place", acct, body) != _order_write_scope("place", other, body)
    assert _order_write_scope("modify", acct, body, order_id="42") != _order_write_scope(
        "modify", other, body, order_id="42"
    )


def test_order_label_is_side_quantity_symbol_from_either_spelling():
    """The one line every prompt and dialog names the order by."""
    from ibkr_core_mcp.client import _order_label

    assert _order_label({"side": "BUY", "quantity": 1, "ticker": "ES"}) == "BUY 1 ES"
    assert _order_label({"side": "SELL", "quantity": 2, "symbol": "AAPL"}) == "SELL 2 AAPL"
    assert _order_label({"conid": 1}) == "? ? UNKNOWN"


def _three_reply_chain():
    """The live-verified shape: reply → reply → reply → terminal."""
    return [
        _make_ok_response(
            [{"id": "11111111-1111-4111-8111-111111111111", "message": ["Price is outside of the Price Band."]}]
        ),
        _make_ok_response(
            [{"id": "22222222-2222-4222-8222-222222222222", "message": ["No market data for this contract."]}]
        ),
        _make_ok_response(
            [{"id": "33333333-3333-4333-8333-333333333333", "message": ["This order requires a mandatory cap price."]}]
        ),
        _make_ok_response([{"order_status": "Submitted"}]),
    ]


def test_place_order_and_confirm_asks_for_one_fingerprint_and_four_dialogs(client):
    """The user's rule (2026-09-11): authenticate once per write, validate every message.

    Measured 2026-09-10: this chain cost FOUR Touch IDs. IBKR Mobile and TWS ask once."""
    order = {"ticker": "ES", "side": "BUY", "quantity": 1, "conid": 649180671}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as touch_id,
        _patch("ibkr_core_mcp.client.confirm_order_dialog") as order_dlg,
        _patch("ibkr_core_mcp.client.confirm_reply_dialog") as reply_dlg,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = _three_reply_chain()
        client.place_order_and_confirm("U1234567", order)
    assert touch_id.call_count == 1
    assert touch_id.call_args.args[0] == "place an IBKR order — BUY 1 ES"
    assert order_dlg.call_count == 1
    assert reply_dlg.call_count == 3
    assert all(c.kwargs.get("order_label") == "BUY 1 ES" for c in reply_dlg.call_args_list)


def test_a_reply_with_no_authorization_still_prompts(client):
    """Fail closed: the standalone paths behave exactly as before."""
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as touch_id,
        _patch("ibkr_core_mcp.client.confirm_reply_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"order_status": "Submitted"}])
        client._resolve_one_reply({"id": "11111111-1111-4111-8111-111111111111", "message": ["x"]})
    touch_id.assert_called_once()


def test_a_reply_with_an_expired_or_foreign_authorization_prompts_again(client):
    """Expiry and mismatch both fail closed — never a silent pass on presence alone."""
    import time as _time

    from ibkr_core_mcp.human_auth import OrderWriteAuthorization

    stale = OrderWriteAuthorization("place:x", "BUY 1 ES", granted_at=_time.monotonic() - 10_000.0, ttl_s=1.0)
    foreign = OrderWriteAuthorization("place:other", "SELL 1 ES", granted_at=_time.monotonic(), ttl_s=300.0)
    for auth in (stale, foreign):
        with (
            _patch("ibkr_core_mcp.client.require_touch_id") as touch_id,
            _patch("ibkr_core_mcp.client.confirm_reply_dialog"),
            _patch.object(client._session, "post") as mock_post,
        ):
            mock_post.return_value = _make_ok_response([{"order_status": "Submitted"}])
            client._resolve_one_reply(
                {"id": "11111111-1111-4111-8111-111111111111", "message": ["x"]}, authorization=auth, scope="place:x"
            )
        touch_id.assert_called_once()


def test_a_reply_whose_own_touch_id_is_not_passed_answers_ibkr_no(client):
    """Feedback A3 (register F34). Inside a chain the write was posted when IBKR asked. Once the
    chain's 300 s have run out, the question asks for Touch ID again, once; when that is not
    passed, IBKR is answered no, as for a declined dialog, and `ReplyNotConfirmedError` is raised
    with Touch ID's error as its cause. It was a bare `HumanAuthError`, which reads like "nothing
    was sent", and IBKR's question was left unanswered. Asked once: no retry rule (the
    independent review's M4)."""
    touch_id_failed = HumanAuthError("Touch ID timed out after 60s")
    reply_log: list[dict[str, Any]] = []

    error, posts, dialog, touch_id = _resolve_a_reply_whose_touch_id_is_not_passed(client, touch_id_failed, reply_log)

    touch_id.assert_called_once()
    posts.assert_called_once()
    assert posts.call_args.args[0].endswith(f"/iserver/reply/{_REPLY_ID}")
    assert posts.call_args.kwargs.get("json") == {"confirmed": False}
    assert isinstance(error, ReplyNotConfirmedError)
    assert error.__cause__ is touch_id_failed
    dialog.assert_not_called()
    (record,) = reply_log
    assert record["confirmed"] is False


def test_place_order_prompts_when_the_body_no_longer_matches_the_authorization(client):
    """Mutation: an authorization for one body does not cover another (dynamic linking)."""
    import time as _time

    from ibkr_core_mcp.client import _order_write_scope
    from ibkr_core_mcp.human_auth import OrderWriteAuthorization

    body = {"ticker": "ES", "side": "BUY", "quantity": 1, "conid": 649180671, "auxPrice": 7900}
    auth = OrderWriteAuthorization(_order_write_scope("place", "U1234567", body), "BUY 1 ES", _time.monotonic(), 300.0)
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as touch_id,
        _patch("ibkr_core_mcp.client.confirm_order_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"order_status": "Submitted"}])
        client.place_order("U1234567", {**body, "auxPrice": 7800}, authorization=auth)
        touch_id.assert_called_once()
        touch_id.reset_mock()
        client.place_order("U1234567", body, authorization=auth)
        touch_id.assert_not_called()


def test_place_order_prompts_when_the_authorization_was_for_another_account(client):
    """SEC-07. The scope bound the body and the order id but not the account.

    So an authorization earned for one account covered a byte-identical body sent to
    another: the human approved a write against account A and the same authorization would
    have carried it to account B without a second prompt. The account is part of the
    transaction, so it belongs in the transaction's own data.

    Both ids here are from the frozen placeholder set in
    `tests/security/test_published_identifiers.py` — this is a PUBLIC repository and any
    other account-shaped string fails that scan.
    """
    import time as _time

    from ibkr_core_mcp.client import _order_write_scope
    from ibkr_core_mcp.human_auth import OrderWriteAuthorization

    body = {"ticker": "ES", "side": "BUY", "quantity": 1, "conid": 649180671, "auxPrice": 7900}
    auth = OrderWriteAuthorization(_order_write_scope("place", "U1111111", body), "BUY 1 ES", _time.monotonic(), 300.0)
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as touch_id,
        _patch("ibkr_core_mcp.client.confirm_order_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"order_status": "Submitted"}])
        client.place_order("U9999999", body, authorization=auth)
        touch_id.assert_called_once()
        touch_id.reset_mock()
        client.place_order("U1111111", body, authorization=auth)
        touch_id.assert_not_called()


def test_declining_a_reply_still_ends_the_chain_after_one_fingerprint(client):
    """DO NOT REPLY declines to IBKR and aborts (the existing decline test pins the POST);
    the authorization dies with the call frame — no second fingerprint was ever asked."""
    order = {"ticker": "ES", "side": "BUY", "quantity": 1, "conid": 649180671}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as touch_id,
        _patch("ibkr_core_mcp.client.confirm_order_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog", side_effect=[None, HumanAuthError("declined")]),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [*_three_reply_chain()[:2], _make_ok_response([])]
        with pytest.raises(HumanAuthError):
            client.place_order_and_confirm("U1234567", order)
    assert touch_id.call_count == 1


def test_authorize_order_write_is_touch_id_then_a_frozen_value(monkeypatch):
    """Gate 1 through the one seam this module holds, then the token it grants."""
    from ibkr_core_mcp import client as client_mod
    from ibkr_core_mcp.human_auth import OrderWriteAuthorization

    calls: list[str] = []
    monkeypatch.setattr(client_mod, "require_touch_id", lambda reason: calls.append(reason))
    monkeypatch.setattr("ibkr_core_mcp.client.time.monotonic", lambda: 42.0)
    auth = client_mod._authorize_order_write("place an IBKR order — BUY 1 ES", "place:abc", "BUY 1 ES")
    assert calls == ["place an IBKR order — BUY 1 ES"]
    assert auth == OrderWriteAuthorization("place:abc", "BUY 1 ES", 42.0, 300.0)


def test_authorize_order_write_grants_nothing_when_touch_id_is_denied(monkeypatch):
    """A refused fingerprint raises before any value exists."""
    from ibkr_core_mcp import client as client_mod

    def deny(reason: str) -> None:
        raise HumanAuthError("Touch ID denied")

    monkeypatch.setattr(client_mod, "require_touch_id", deny)
    with pytest.raises(HumanAuthError):
        client_mod._authorize_order_write("place an IBKR order — BUY 1 ES", "place:abc", "BUY 1 ES")


def test_modify_order_and_confirm_asks_for_one_fingerprint(client):
    """Modify is its own transaction — its own Touch ID — and its replies ride on it."""
    order = {
        "conid": 649180671,
        "side": "BUY",
        "quantity": 1,
        "orderType": "STP",
        "auxPrice": 7950,
        "tif": "GTC",
        "ticker": "ES",
    }
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as touch_id,
        _patch("ibkr_core_mcp.client.confirm_modify_dialog") as modify_dlg,
        _patch("ibkr_core_mcp.client.confirm_reply_dialog") as reply_dlg,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response({"id": "11111111-1111-4111-8111-111111111111", "message": ["Confirm?"]}),
            _make_ok_response({"order_id": "42", "order_status": "Submitted"}),
        ]
        client.modify_order_and_confirm("U1234567", "42", order)
    assert touch_id.call_count == 1
    assert touch_id.call_args.args[0] == "modify IBKR order 42"
    assert modify_dlg.call_count == 1 and reply_dlg.call_count == 1
    assert reply_dlg.call_args.kwargs["order_label"] == "BUY 1 ES (order 42)"


def test_cancel_order_logs_its_gate1_grant(client, caplog):
    """The server log is the independent witness of the fingerprint count: on 2026-09-11 it
    showed 8 of 12 prompts because the four cancels wrote no `Gate 1` line. Now they do."""
    import logging

    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_cancel_dialog"),
        _patch.object(client._session, "delete") as mock_del,
        caplog.at_level(logging.INFO, logger="ibkr_core_mcp.client"),
    ):
        mock_del.return_value = _make_ok_response({"msg": "Request was submitted", "order_id": 9876543210})
        client.cancel_order("U1234567", "9876543210")
    assert "Gate 1: granted for cancel:9876543210" in caplog.text


# ============================================================================
# Paginated history must not silently truncate — measured defect, 2026-09-15
# ============================================================================
#
# The endpoint returns at most 1000 data points per request (officially documented:
# https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/historical-market-data
# "This endpoint provides a maximum of 1000 data points"). It does NOT error when a
# window would exceed that — it silently returns the newest 1000 and drops the rest.
#
# `_chunk_days_for_bar` sized chunks from `_BARS_PER_CALENDAR_DAY`, which was wrong for
# every intraday bar size, and then floored the result at 7 days. Measured live against a
# real gateway on 2026-09-15 (GLD, outsideRth=true), asking for exactly one chunk width:
#
#     bar     declared bpd   chunk asked   actually spanned   true bpd
#     1min    135            7d            1.03d              ~971
#     5min    27             29d           7.14d              ~140
#     30min   4.5            177d          43.15d             ~23
#     1h      3.25           246d          89.25d             ~11
#     4h      0.8            1000d         331d               ~3
#     1d      0.69           1000d         1456d              0.687   (correct)
#     1w      0.143          1000d         1454d              0.144   (correct)
#
# Only the daily and weekly entries were calibrated. Every intraday size was wrong by
# 2.7x to 7x, so the loop advanced its cursor a full chunk width while the response
# covered a fraction of it — leaving an unannounced hole between every pair of chunks.
# `get_market_history_paginated(conid, period="30d", bar="1min")` returned a well-formed
# result missing roughly 85% of its bars.
#
# It stayed green because the existing stub returns ONE bar per call and therefore never
# reaches the cap — a double easier than the real thing. The stub below caps like the
# real endpoint does, which is the whole point of it.


def _capped_get(bar_seconds: int, max_points: int = 1000, bars_per_day: float = 86400.0):
    """A `_get` double that truncates like IBKR: newest `max_points` bars, silently.

    `bars_per_day` defaults to a continuously-traded instrument (a 24h futures session),
    which is the worst case and the one that must not lose data.
    """
    import calendar
    from datetime import datetime, timedelta

    calls: list[dict[str, Any]] = []

    def _fake(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        params = params or {}
        calls.append(params)
        end = (
            datetime.strptime(params["startTime"], "%Y%m%d-%H:%M:%S") if params.get("startTime") else datetime.utcnow()
        )
        days = float(str(params["period"]).rstrip("dhwmy") or 0)
        unit = str(params["period"]).lstrip("0123456789.")
        days = days / 24.0 if unit == "h" else days
        start = end - timedelta(days=days)
        step = timedelta(seconds=bar_seconds)
        # IBKR ends an anchored window BEFORE the anchor: two bars before it for intraday
        # bars, one for daily and weekly bars (measured 2026-10-05 — 1min: anchor 14:00:00
        # → newest 13:58; 1h: 14:00 → 12:00; 1S: 14:00:00 → 13:59:58; 1d: any time on Friday
        # → Thursday; 1w: a bar's own stamp → the bar before). Until that day this double
        # ended ON the anchor, which is how a bar lost at every mid-session seam stayed
        # green here (register F23).
        newest = end - step * (2 if bar_seconds < 86400 else 1) if params.get("startTime") else end
        stamps: list[datetime] = []
        t = newest
        while t > start and len(stamps) < 10 * max_points:
            stamps.append(t)
            t -= step
        stamps = stamps[:max_points]  # IBKR keeps the NEWEST 1000 and drops the rest
        # `stamps` are naive datetimes holding UTC, matching client.py's `datetime.utcnow()`.
        # `.timestamp()` would read them as LOCAL time and shift every bar by the machine's
        # UTC offset, while client.py decodes with the naive-UTC `utcfromtimestamp` — the two
        # then disagree by that offset, silently, and the disagreement is zero on a UTC CI
        # runner. `calendar.timegm` is the naive-UTC inverse and keeps the double honest.
        return {
            "data": [
                {"t": calendar.timegm(s.timetuple()) * 1000, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}
                for s in sorted(stamps)
            ]
        }

    return _fake, calls


def test_paged_intraday_leaves_no_gap_when_the_endpoint_caps_at_1000(client):
    """The defect, stated as a property: no hole may open between chunks.

    A chunk that hits the 1000-point cap covers less ground than it asked for. If the
    loop still advances by the requested width, the difference is lost silently. This is
    the assertion the old day-counting loop cannot satisfy for any intraday bar.
    """
    fake, _ = _capped_get(bar_seconds=60)
    with patch.object(client, "_get", side_effect=fake):
        out = client.get_market_history_paginated(265598, period="30d", bar="1min")

    stamps = sorted(b["t"] for b in out.get("data", []))
    assert stamps, "no bars returned at all"
    gaps = [(b - a) / 1000 for a, b in itertools.pairwise(stamps) if b - a > 60_000]
    assert not gaps, (
        f"{len(gaps)} gap(s) in a 1-minute series; largest {max(gaps) / 3600:.1f}h. "
        "A chunk hit the 1000-point cap and the cursor advanced past what it returned."
    )


def test_paged_intraday_reaches_back_the_full_requested_period(client):
    """Coverage measured in delivered bars, not in requested chunk widths.

    The old test summed `period=` values across chunks, which is what the caller asked
    for, not what arrived. Under truncation those two diverge completely.
    """
    from datetime import datetime, timedelta

    fake, _ = _capped_get(bar_seconds=60)
    with patch.object(client, "_get", side_effect=fake):
        out = client.get_market_history_paginated(265598, period="30d", bar="1min")

    stamps = sorted(b["t"] for b in out.get("data", []))
    oldest = datetime.utcfromtimestamp(stamps[0] / 1000)
    wanted = datetime.utcnow() - timedelta(days=30)
    short_by = (oldest - wanted).total_seconds() / 86400
    assert short_by < 1.0, f"30d requested, oldest bar is only {30 - short_by:.1f}d back"


def test_chunk_width_never_exceeds_ibkrs_permitted_period_for_that_bar():
    """Staying inside the Step Size table is a correctness property, not tidiness.

    A period outside the permitted range for a bar is not rejected — and this endpoint is
    already known to answer an out-of-range input by silently substituting a *different*
    bar size (measured for uppercase units: `6M` returned ~84 bars where `6m` returned six
    months). A chunk wider than the table allows is therefore a request whose returned bar
    size is not guaranteed to be the one asked for.

    Source, scraped 2026-09-15:
    https://www.interactivebrokers.com/docs/web-api/v1/endpoints/market-data/historical-market-data
    """
    from ibkr_core_mcp.client import _MAX_PERIOD_DAYS_FOR_BAR, _chunk_days_for_bar

    for bar, permitted in _MAX_PERIOD_DAYS_FOR_BAR.items():
        assert _chunk_days_for_bar(bar) <= permitted, (
            f"{bar}: chunk of {_chunk_days_for_bar(bar)}d exceeds IBKR's permitted "
            f"maximum period of {permitted}d for that bar size"
        )


def test_chunk_width_stays_within_the_1000_point_cap():
    """Over the cap the newest 1000 bars come back and the rest are dropped with no error.

    Because the loop advances by what it *receives*, a truncated chunk is safe — and for the
    finest bars it is actually optimal: `1d/1min` on a 24h instrument asks for 1440 and gets
    a full 1000, advancing further per request than any narrower window could. There is no
    `{n}d` period below one day, so that case is a floor, not a miscalculation.

    What is a defect is a chunk over the cap for a bar where a narrower period **does**
    exist — the old behaviour asked seven days of 1-minute bars, ~10,000 points against a
    cap of 1000, when a 1-day window was available and fits far better.
    """
    from ibkr_core_mcp.client import _BARS_PER_CALENDAR_DAY, _MAX_POINTS, _chunk_days_for_bar

    for bar, bpd in _BARS_PER_CALENDAR_DAY.items():
        days = _chunk_days_for_bar(bar)
        points = days * bpd
        assert points <= _MAX_POINTS or days == 1, (
            f"{bar}: a {days}d chunk implies {points:.0f} points against a "
            f"{_MAX_POINTS}-point cap, and a narrower period was available"
        )


def test_intraday_bars_per_day_are_sized_for_a_24h_session_not_equity_hours():
    """The regression that produced the defect: the table was calibrated for US equity
    regular hours, so every futures request under-counted by ~3.7x and over-asked by the
    same factor. Measured live 2026-09-15 — GLD with `outsideRth=true` returns ~960
    one-minute bars per calendar day, and a 24h future would return 1440.
    """
    from ibkr_core_mcp.client import _BARS_PER_CALENDAR_DAY

    assert _BARS_PER_CALENDAR_DAY["1min"] >= 960, (
        "1-minute bars must be sized for a continuously-traded session; "
        "anything lower under-counts a futures day and silently over-asks"
    )
    for bar, minutes in (("5min", 5), ("15min", 15), ("1h", 60)):
        assert _BARS_PER_CALENDAR_DAY[bar] == pytest.approx(1440 / minutes), (
            f"{bar} must scale with the 1-minute figure over a 24h session"
        )


def test_paged_single_chunk_intraday_still_reaches_back_the_full_period(client):
    """The branch `2a228d7` did not reach: a request that fits in ONE chunk width but not
    in one 1000-point call.

    `_chunk_days_for_bar("1min")` floors at 1 day, and one day of 1-minute bars is 1440
    points against a 1000-point cap. Because `total_days <= chunk_days` is then true, the
    method short-circuited to a single un-paginated `get_market_history` — bypassing the
    very loop whose cursor makes correctness independent of the size estimate — and
    returned the newest 1000 bars with no error and no warning: 69.4% of the day.

    `1min` is the only bar size whose one-day floor exceeds the cap, and it is the most
    used intraday size. The 2026-09-15 live verification used 5d/1min and 30d/5min, both
    of which take the loop, so this branch was never exercised.

    The fast path is an optimisation, and it is only sound when a single call demonstrably
    fits. That is what this test pins.
    """
    from datetime import datetime, timedelta

    fake, calls = _capped_get(bar_seconds=60)
    with patch.object(client, "_get", side_effect=fake):
        out = client.get_market_history_paginated(265598, period="1d", bar="1min")

    stamps = sorted(b["t"] for b in out.get("data", []))
    assert stamps, "no bars returned at all"
    oldest = datetime.utcfromtimestamp(stamps[0] / 1000)
    short_by = (oldest - (datetime.utcnow() - timedelta(days=1))).total_seconds() / 86400
    assert short_by < 0.05, (
        f"1d of 1-minute bars requested, oldest bar is only {1 - short_by:.2f}d back "
        f"({len(stamps)} bars in {len(calls)} request(s)). The single-chunk fast path "
        "returned one capped call instead of paginating."
    )


def test_paged_daily_bars_that_fit_in_one_call_are_not_paginated(client):
    """The counter-case that stops the fix becoming "always paginate".

    A request whose whole span fits inside one 1000-point call must still cost exactly one
    request — 1 day of DAILY bars is one bar, and paginating it would both waste a request
    and over-fetch, since the loop asks for a full `chunk_days` width (1000 days here).
    """
    fake, calls = _capped_get(bar_seconds=86400, bars_per_day=1.0)
    with patch.object(client, "_get", side_effect=fake):
        client.get_market_history_paginated(265598, period="1d", bar="1d")

    assert len(calls) == 1, f"a one-bar request should cost one call, took {len(calls)}: {calls}"
    assert "startTime" not in calls[0], "a single-call request must not paginate"
    # The over-fetch assertion, and the one with teeth: the loop asks for a full
    # `chunk_days` width (1000d for daily bars), so a fix that simply always paginated
    # would still cost one call here while silently requesting a thousand days of history
    # for a one-day question. Counting calls alone does not catch that.
    assert calls[0]["period"] == "1d", f"asked IBKR for {calls[0]['period']!r}, caller asked for '1d'"


def test_capped_get_stub_timestamps_are_utc_regardless_of_local_timezone():
    """The pagination doubles must not shift with the developer's timezone.

    `_capped_get` builds bars from `datetime.utcnow()` — a naive datetime holding UTC —
    and encodes them with `.timestamp()`, which interprets a naive datetime as LOCAL time.
    `client.py` decodes with `datetime.utcfromtimestamp()`, which is naive-UTC. The two
    disagree by the local UTC offset, so every coverage assertion in this file silently
    moved by that offset: on a UTC runner (CI) the skew is zero, on UTC-4 it is four hours.

    That is how a test can be "green everywhere it runs" and still be measuring something
    other than what it claims. Found 2026-09-16 while sweeping the period/bar matrix, where
    it made eight correct combinations look short.
    """
    import os
    import time
    from datetime import datetime

    # Pin a non-UTC zone for the duration. Without this the test is vacuous on a UTC
    # runner — which is exactly why CI never noticed, and why asserting it only on the
    # developer's machine would be no guard at all.
    previous = os.environ.get("TZ")
    os.environ["TZ"] = "America/New_York"
    time.tzset()
    try:
        fake, _ = _capped_get(bar_seconds=60)
        result = fake("/iserver/marketdata/history", {"conid": 1, "period": "1d", "bar": "1min"})
        newest = max(b["t"] for b in result["data"])

        # Decode exactly as client.py does, and compare to the clock the stub itself read.
        decoded = datetime.utcfromtimestamp(newest / 1000)
        skew_hours = abs((decoded - datetime.utcnow()).total_seconds()) / 3600
    finally:
        if previous is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = previous
        time.tzset()

    assert skew_hours < 1.0, (
        f"stub bars land {skew_hours:.1f}h from UTC now — the double disagrees with the "
        "code it stands in for, by exactly the local UTC offset"
    )


# ---------------------------------------------------------------------------
# The "object wrapping the array" class of silent empty.
#
# `return data if isinstance(data, list) else []` reports "none" for a response that is
# an OBJECT keying the array under a name. Found and fixed three times already —
# get_currency_pairs (2026-06-30), get_secdef (2026-07-28), get_watchlists (found live
# 2026-07-23, fixed 2026-08-11) — and never swept. These three are the remaining live
# instances, each confirmed against a real gateway on 2026-09-16 with real data being
# discarded: 10 algos, an open position, and 11 transactions.
# ---------------------------------------------------------------------------


def test_get_contract_algos_reads_the_algos_array_out_of_its_wrapper(client):
    """`{"algos": [...]}` — documented as "algos: Array of objects", measured live at 10.

    Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-algo-params-by-contract-id.md
    """
    payload = {"algos": [{"id": "Adaptive", "name": "Adaptive"}, {"id": "TWAP", "name": "TWAP"}]}
    with patch.object(client, "_get", return_value=payload):
        # `Algo` rows since 2026-09-17; compare the payload they carry, because
        # `IBKRResponse.__eq__` is pydantic's, not a dict's.
        assert [dict(a) for a in client.get_contract_algos(51529211)] == payload["algos"]


def test_get_positions_by_conid_flattens_the_account_keyed_wrapper(client):
    """Live 2026-09-16 the gateway returned `{"<acct>": [...], "<acct>C": [...]}`.

    The published sample shows a bare array instead, so both shapes are accepted — the
    documented one and the one the gateway actually sends. Recorded as a verified-not-
    assumed divergence in docs/ibkr-api-behaviors-reference.md.

    Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio/positions-by-conid.md
    """
    payload = {
        "U1111111": [{"acctId": "U1111111", "conid": 51529211, "position": 10.0}],
        "U1111111C": [{"acctId": "U1111111C", "conid": 51529211, "position": 4.0}],
    }
    with patch.object(client, "_get", return_value=payload):
        rows = client.get_positions_by_conid(51529211)
    assert len(rows) == 2, "both account buckets must survive"
    assert {r["acctId"] for r in rows} == {"U1111111", "U1111111C"}


def test_get_positions_by_conid_still_accepts_the_documented_bare_array(client):
    """The counter-case: the published sample is a bare array, so it must keep working."""
    rows = [{"acctId": "U1111111", "conid": 265598, "position": 614.2639}]
    with patch.object(client, "_get", return_value=rows):
        assert client.get_positions_by_conid(265598) == rows


def test_get_pa_transactions_reads_the_transactions_array_out_of_its_wrapper(client):
    """`{"transactions": [...], "rpnl": {...}, "currency": ..., "from": ..., "to": ...}`.

    The endpoint is documented as returning an object and never a bare array, so the
    `isinstance(data, list)` check could not match on any response: the method returned
    `[]` for every account, always. Measured live 2026-09-16 against an account holding
    the queried contract: 11 transactions returned by IBKR, 0 by this method.

    Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/portfolio-analyst/transaction-history.md
    """
    txns = [{"acctid": "U1111111", "conid": 51529211, "amt": "-100.0", "date": "20260804", "type": "BUY"}]
    payload = {
        "id": "getTransactions",
        "currency": "USD",
        "from": 1757980800000,
        "to": 1789516800000,
        "nd": 366,
        "rpnl": {"amt": 1.0, "data": []},
        "transactions": txns,
    }
    with patch.object(client, "_post", return_value=payload):
        assert client.get_pa_transactions(["U1111111"], [51529211], "USD", 365) == txns


# Endpoints whose top-level response is a BARE ARRAY, so `data if isinstance(data, list)
# else []` is correct for them.
#
# How each line was established, 2026-09-16 — page names were NOT guessed. Every page under
# `v1/endpoints/` in `llms.txt` (123 of them) was fetched, each page's own endpoint
# declaration was extracted (`GET /portfolio/positions/{conid}` and the unbackticked and
# `{{ jinja }}` variants), and the method was matched to the page DECLARING ITS ENDPOINT.
# That matters: `positions-by-conid.md` and `position-contract-info.md` are both plausible
# names for `get_positions_by_conid`, and the first one documents a different endpoint
# entirely — matching by name picked the wrong page and produced a wrong "divergence".
# Matched this way, all 14 `Source:` URLs already in client.py are correct.
#
# "documented" is the top-level bracket of the JSON sample under that page's own
# "Response Object" heading. "live" is the raw type observed against an authenticated
# gateway the same day. A fabricated control URL was fetched in the same batch and
# correctly returned "# Page Not Found", so the check was capable of failing.
_BARE_ARRAY_ENDPOINTS = {
    "get_market_snapshot": "market-data/live-market-data-snapshot: documented ARRAY; live list",
    "search_contract": "contract/search-contract-by-symbol: documented ARRAY; live list of 3",
    "get_accounts": "portfolio/portfolio-accounts: documented ARRAY; live list of 1",
    "get_subaccounts": "portfolio/portfolio-subaccounts: documented ARRAY; live list of 1",
    "get_positions": "portfolio/positions: documented ARRAY; live list of 2",
    "get_trades": "order-monitoring/trades: documented ARRAY; live list of 4",
    "get_notifications": "fy-is-and-notifications/get-a-list-of-notifications: documented ARRAY; live list of 3",
    "get_alerts": "alerts/get-a-list-of-available-alerts: documented ARRAY; live list, empty (account holds no alerts)",
    "get_combo_positions": (
        "portfolio/combination-positions: documented ARRAY; live UNCONFIRMED — HTTP 500, "
        "the account holds no combo positions, so no payload was observed"
    ),
    "reply_order": (
        "orders/place-order-reply-confirmation: documented ARRAY, and the only shape that page "
        "publishes; live UNVERIFIED — a reply is an order write and is never driven by a test"
    ),
    "get_forecast_market": (
        "trading-event-contracts/get-forecast-markets: documented OBJECT with a `contracts` list; "
        "live UNVERIFIED — event contracts need a subscription this account does not hold, so no "
        "response has ever been observed. The row it replaced, `get_event_contracts`, called a "
        "path absent from IBKR's documentation entirely (API-R4)"
    ),
}


def test_no_new_endpoint_silently_discards_an_object_response():
    """Guard against a defect class this repo has now fixed four times.

    `return data if isinstance(data, list) else []` turns "the response was an object"
    into "there was no data" — silently, with no error and no log. It has been found and
    fixed in `get_currency_pairs` (2026-06-30), `get_secdef` (2026-07-28), `get_watchlists`
    (found live 2026-07-23, fixed 2026-08-11) and, on 2026-09-16, in `get_contract_algos`,
    `get_positions_by_conid` and `get_pa_transactions` — the last of which had returned an
    empty list for every account since it was written, while IBKR was returning 11
    transactions.

    Four point-fixes and no sweep is what let the fourth happen, so this is the sweep made
    permanent: a method may use the bare pattern only if its endpoint is on
    `_BARE_ARRAY_ENDPOINTS` with the evidence that says why. A new method using it fails
    here until someone checks the actual response shape — which is the whole point, because
    every instance of this bug was invisible until somebody looked at a real payload.
    """
    import ast
    import pathlib

    from ibkr_core_mcp import client as client_mod

    # The module actually imported, not a path relative to wherever pytest was started:
    # from outside the repo root this raised FileNotFoundError (API-R7, 2026-09-17).
    source = pathlib.Path(client_mod.__file__).read_text()
    lines = source.splitlines()
    offenders = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.FunctionDef):
            continue
        # The code, not the docstring: a method whose docstring QUOTES the bare pattern to
        # explain its own fix tripped this guard on 2026-09-17 the moment its code stopped
        # carrying the `isinstance(data, dict)` exemption (API-R10) — the third guard in two
        # days to read prose. Matching starts at the first statement after the docstring.
        statements = node.body[1:] if ast.get_docstring(node) is not None else node.body
        if not statements:
            continue
        body = "\n".join(lines[statements[0].lineno - 1 : node.end_lineno])
        if "isinstance(data, list) else []" not in body:
            continue
        if "isinstance(data, dict)" in body:
            continue  # already unwraps an object before falling back
        if node.name not in _BARE_ARRAY_ENDPOINTS:
            offenders.append(f"{node.name} (line {node.lineno})")

    assert not offenders, (
        "These methods collapse an object response to [] without unwrapping it, and are "
        "not recorded as returning a bare array:\n  "
        + "\n  ".join(offenders)
        + "\n\nCheck the endpoint's real response against a live gateway AND its published "
        "sample. If it truly returns a bare array, add it to _BARE_ARRAY_ENDPOINTS with "
        "that evidence. If it returns an object, unwrap the array — see get_secdef."
    )


def test_place_order_surfaces_ibkrs_rejection_object_instead_of_an_empty_list(client):
    """IBKR's documented rejection is a top-level OBJECT, and it must reach the caller.

    `place-order.md` documents three response shapes: the normal array, the Alternate
    (reply-required) array, and — under that same Alternate heading — a bare object:

        {"error": "We cannot accept an order at the limit price you selected. Please
                   submit your order using a limit price that is closer to the current
                   market price of 197.79. ..."}

    `return data if isinstance(data, list) else []` collapsed that to `[]`, so an order
    IBKR refused for a stated reason was reported to the caller as an empty response —
    indistinguishable from "nothing happened", with the reason discarded. On the order
    path that is the one place where losing IBKR's own words is least acceptable.

    `_as_reply_list` already existed to turn a bare dict into a one-element list, but it
    is applied by `place_order_and_confirm` one layer OUTSIDE `place_order`, so the dict
    was destroyed before the defence ever saw it.

    Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/place-order
    """
    rejection = {
        "error": "We cannot accept an order at the limit price you selected. "
        "Please submit your order using a limit price that is closer to the current market price."
    }
    order = {"ticker": "AAPL", "side": "BUY", "quantity": 100, "orderType": "LIMIT", "price": 1.0}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_order_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response(rejection)
        result = client.place_order("U1234567", order)

    assert result, "IBKR's rejection reason was discarded — the caller sees nothing"
    assert result[0].get("error") == rejection["error"]


def test_place_order_still_returns_the_documented_array_unchanged(client):
    """The counter-case: the normal and reply-required responses are arrays and must pass
    through untouched, so the fix above cannot quietly re-wrap them."""
    payload = [{"id": "07a13a5a", "message": ["price exceeds the Percentage constraint of 3%"]}]
    order = {"ticker": "AAPL", "side": "BUY", "quantity": 100, "orderType": "LIMIT", "price": 182.5}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_order_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response(payload)
        assert client.place_order("U1234567", order) == payload


def _orders_paths(mock_get, client):
    """Just the /iserver/account/orders request paths, in order."""
    return [
        call[0][0].replace(client._base, "")
        for call in mock_get.call_args_list
        if "/iserver/account/orders" in call[0][0]
    ]


def test_get_live_orders_does_not_re_prime_when_the_first_read_returns_orders(client):
    """The `force=true` call was made before EVERY read. It is a subscription warmup —
    "A fresh brokerage session returns an EMPTY list on the first call" — so it is needed
    once per session, not once per call, and the sibling `get_trades` already reads first
    and only retries on empty.

    Measured live 2026-09-16 on a warm session: three consecutive plain reads with no
    `force=true` ahead of them each returned the open order. Meanwhile the endpoint is
    published at 1 req/5 secs, so the unconditional pair cost a full extra slot of a
    rate-limited endpoint every single time — `get_live_orders()` took 5.17 s, and 10.07 s
    when called twice in a row.
    """
    client._accounts_initialized = True
    orders = [{"orderId": 1, "ticker": "AAPL", "status": "Submitted"}]
    with patch.object(client._session, "get") as mock_get, patch("time.sleep"):
        mock_get.return_value = _make_ok_response({"orders": orders})
        result = client.get_live_orders()

    paths = _orders_paths(mock_get, client)
    assert result and result[0]["orderId"] == 1
    assert paths == ["/iserver/account/orders"], f"expected one plain read, got {paths}"
    assert not any("force=true" in p for p in paths), "warmup fired despite data arriving"


def test_get_live_orders_primes_the_subscription_when_the_first_read_is_empty(client):
    """The counter-case, and the reason the warmup exists at all. Without it, "read once
    and trust the empty" would satisfy the test above while breaking a cold session —
    which is the exact bug the unconditional warmup was guarding against.
    """
    client._accounts_initialized = True
    orders = [{"orderId": 7, "ticker": "SPY", "status": "PreSubmitted"}]
    with patch.object(client._session, "get") as mock_get, patch("time.sleep"):
        mock_get.side_effect = [
            _make_ok_response({"orders": []}),  # cold session
            _make_ok_response({"orders": []}),  # force=true, documented to return blank
            _make_ok_response({"orders": orders}),  # primed
        ]
        result = client.get_live_orders()

    paths = _orders_paths(mock_get, client)
    assert result and result[0]["orderId"] == 7
    assert paths == [
        "/iserver/account/orders",
        "/iserver/account/orders?force=true",
        "/iserver/account/orders",
    ], paths


def test_get_live_orders_still_reports_a_genuine_empty_after_priming(client):
    """An empty list is a real answer — "that empty is an answer". Priming must not turn
    "no live orders" into an error or an endless retry."""
    client._accounts_initialized = True
    with patch.object(client._session, "get") as mock_get, patch("time.sleep"):
        mock_get.return_value = _make_ok_response({"orders": []})
        result = client.get_live_orders()

    assert result == []
    assert len(_orders_paths(mock_get, client)) == 3, "must prime exactly once, then stop"


def test_paginated_history_declares_it_when_the_chunk_guard_truncates(client):
    """`_MAX_CHUNKS` produced a well-formed short answer and only a log line.

    A `log.warning` reaches no caller, no model and no cache. Measured against the
    IBKR-accurate truncating stub, the shortfall is not marginal:

        180d/1min  ->  120 chunks, 83.2 of 180 days  =  46% of what was asked
        1y/5min    ->  120 chunks, 119.6 of 365 days =  33%

    A backtest labelled "1 year" that silently covers four months draws a conclusion
    about a period it never saw. The response must say so in the response.
    """
    fake, calls = _capped_get(bar_seconds=60, bars_per_day=1440.0)
    with patch.object(client, "_get", side_effect=fake):
        out = client.get_market_history_paginated(265598, period="180d", bar="1min")

    from ibkr_core_mcp.client import _MAX_CHUNKS

    assert len(calls) == _MAX_CHUNKS, "this request must actually hit the guard"
    assert out.get("data"), "bars still come back — they are real, just fewer"
    warning = out.get("ibkr_core_warning")
    assert warning, "a truncated result must carry a warning the caller can read"
    assert "180d" in warning, warning
    assert str(_MAX_CHUNKS) in warning, warning


def test_paginated_history_says_nothing_when_it_covered_the_whole_request(client):
    """The counter-case. A warning on every response is a warning on none, and
    "always warn" would satisfy the test above."""
    fake, calls = _capped_get(bar_seconds=60, bars_per_day=1440.0)
    with patch.object(client, "_get", side_effect=fake):
        out = client.get_market_history_paginated(265598, period="30d", bar="1min")

    from ibkr_core_mcp.client import _MAX_CHUNKS

    assert len(calls) < _MAX_CHUNKS, "this request must NOT hit the guard"
    assert "ibkr_core_warning" not in out, f"unexpected warning: {out.get('ibkr_core_warning')}"


def test_paginated_history_removes_bars_repeated_across_a_chunk_seam():
    """De-duplication had no test of its own, and live data cannot supply one.

    Measured against the real gateway 2026-09-16, consecutive chunks came back with no
    overlap at all (5d/5min: 299 bars from the chunks, 299 unique; 5d/1min: 1495 and
    1495), so the live suite cannot exercise this — a mutant removing the de-dup survives
    there. In the unit suite that mutant was "caught" only by accident: the early return
    it introduced also skipped the API-02 truncation warning, so an unrelated test failed.
    That is not coverage, which is why this exists.

    `get_market_history_paginated` anchors each chunk at the previous chunk's OLDEST
    timestamp, so a boundary bar returned by both chunks is exactly what the cursor
    protocol invites.

    Note the parameters: `30d`/`1min` is chosen because it does NOT satisfy
    `_fits_in_one_call`, so the pagination loop actually runs. A first attempt used
    `30d`/`1d`, which takes the un-paginated fast path — the stub's chunks came straight
    back untouched and the test was measuring nothing. That is the same fast-path blind
    spot as API-01.
    """
    import calendar
    import pathlib
    from datetime import datetime, timedelta

    from ibkr_core_mcp.auth import NoAuth
    from ibkr_core_mcp.client import IBKRClient
    from ibkr_core_mcp.config import Config

    cfg = Config(
        gateway_url="https://localhost:5055/v1/api",
        gdrive_folder_id="x",
        sqlite_path=pathlib.Path("/tmp/x.db"),
        gdrive_token_file=pathlib.Path("/tmp/t.json"),
        gdrive_credentials_file=pathlib.Path("/tmp/c.json"),
    )
    # `NoAuth()`, as every other client in the suite: the default `BrowserCookieAuth()` reads
    # the operator's keychain on macOS (`security find-generic-password … "Chrome Safe Storage"`
    # through browser_cookie3) — a real credential read from a unit test, found by the door-6
    # inventory of 2026-11-09 (register F45). This test patches the HTTP and needs no cookie.
    c = IBKRClient(cfg, auth=NoAuth())

    def ms(dt):
        return calendar.timegm(dt.timetuple()) * 1000

    # Recent bars, so the loop does not stop on its first chunk for being past the target.
    now = datetime.utcnow()
    minute = timedelta(minutes=1)

    def chunk(first, count):
        return {
            "data": [
                {"t": ms(now - (first + i) * minute), "o": 1, "h": 1, "l": 1, "c": 1, "v": 1} for i in range(count)
            ]
        }

    # The second chunk repeats the first's oldest bar — the shared seam.
    no_more: dict[str, Any] = {"data": []}  # declared: mypy 2.5 cannot infer the list's item type
    served = iter([chunk(0, 500), chunk(499, 500), no_more])

    with patch.object(c, "_get", side_effect=lambda *a, **k: next(served, {"data": []})):
        out = c.get_market_history_paginated(265598, period="30d", bar="1min")

    stamps = [b["t"] for b in out["data"]]
    assert len(stamps) > 900, f"the pagination loop did not run — only {len(stamps)} bars"
    assert len(stamps) == len(set(stamps)), (
        f"the shared boundary bar survived: {len(stamps)} bars, {len(set(stamps))} unique"
    )
    assert stamps == sorted(stamps), "bars must come back in ascending time order"


# ---------------------------------------------------------------------------
# FYI writes — both methods contradicted the pages they cite (API-20, API-21)
# ---------------------------------------------------------------------------


def test_mark_notification_read_uses_the_documented_verb_and_path(client):
    """IBKR documents `PUT /fyi/notifications/{notificationId}` with an empty body.

    This method sent `POST /fyi/notifications/{id}/read` — a verb and a path IBKR
    publishes nowhere. Two independent documentation families agree:
    v1/endpoints/fy-is-and-notifications/mark-notification-read.md and
    api-reference/trading/trading-fy-is-and-notifications/read-fyi-notification.md.

    The live test that was meant to cover this accepted success, 400, 404 and 423 —
    every outcome the call can produce — so it passed whether or not the endpoint existed.
    """
    with patch.object(client._session, "put") as mock_put:
        mock_put.return_value = _make_ok_response({"V": 1, "T": 12})
        result = client.mark_notification_read("2026091616556319")

    url = mock_put.call_args.args[0] if mock_put.call_args.args else mock_put.call_args.kwargs["url"]
    assert url.endswith("/fyi/notifications/2026091616556319")
    assert not url.endswith("/read")
    assert result == {"V": 1, "T": 12}


def test_mark_notification_read_rejects_a_traversing_id(client):
    with patch.object(client._session, "put") as mock_put, pytest.raises(ConfigError):
        client.mark_notification_read("../../iserver/account/orders")
    mock_put.assert_not_called()


def test_update_delivery_option_device_sends_the_four_documented_fields(client):
    """`device` is POST /fyi/deliveryoptions/device with a JSON body.

    The body was `{"deviceId", "enabled"}` — 2 of the 4 fields the endpoint documents,
    the same shape of defect as the alert-modify body (TOOL-01).
    """
    with patch.object(client._session, "post") as mock_post:
        mock_post.return_value = _make_ok_response({"V": 1})
        client.update_delivery_option("apn://mtws@ABC", "device", True, device_name="iPhone", ui_name="iPhone")

    url = mock_post.call_args.args[0] if mock_post.call_args.args else mock_post.call_args.kwargs["url"]
    assert url.endswith("/fyi/deliveryoptions/device")
    assert mock_post.call_args.kwargs["json"] == {
        "deviceName": "iPhone",
        "deviceId": "apn://mtws@ABC",
        "uiName": "iPhone",
        "enabled": True,
    }


def test_update_delivery_option_email_is_a_put_with_a_query_parameter(client):
    """`email` is PUT /fyi/deliveryoptions/email?enabled=… — a different verb and a
    different parameter style from `device`, which is why one parameterised path could
    not serve both."""
    with patch.object(client._session, "put") as mock_put:
        mock_put.return_value = _make_ok_response({"V": 1})
        client.update_delivery_option(None, "email", False)

    url = mock_put.call_args.args[0] if mock_put.call_args.args else mock_put.call_args.kwargs["url"]
    assert url.endswith("/fyi/deliveryoptions/email")
    assert mock_put.call_args.kwargs["params"] == {"enabled": "false"}


def test_update_delivery_option_rejects_an_undocumented_channel(client):
    with (
        patch.object(client._session, "post") as mock_post,
        patch.object(client._session, "put") as mock_put,
        pytest.raises(ConfigError),
    ):
        client.update_delivery_option("d", "sms", True)
    mock_post.assert_not_called()
    mock_put.assert_not_called()


def test_get_trading_schedule_sends_conid_instead_of_symbol_not_alongside_it(client):
    """IBKR's page marks **both** `conid` and `symbol` Required. The live gateway disagrees:

        {"error":"Bad Request: assetClass and exactly one of symbol/conid are required"}

    Measured 2026-09-16 against an authenticated gateway. Sending both is an HTTP 400 every
    time, so the first version of this fix — which appended `conid` beside `symbol` because
    the documentation called it Required — shipped a guaranteed error. The documentation is
    wrong and the gateway is the authority.
    """
    from unittest.mock import patch

    with patch.object(client, "_get", return_value=[]) as get:
        client.get_trading_schedule("STK", exchange="ISLAND", conid=265598)

    params = get.call_args.args[1]
    assert params["conid"] == "265598"
    assert "symbol" not in params, "symbol must not be sent alongside conid — IBKR returns 400"
    assert params["assetClass"] == "STK"


def test_get_trading_schedule_sends_symbol_when_no_conid_is_given(client):
    """The counter-case, and the ordinary call: symbol alone, no `conid` key at all."""
    from unittest.mock import patch

    with patch.object(client, "_get", return_value=[]) as get:
        client.get_trading_schedule("STK", "AAPL", "ISLAND")

    params = get.call_args.args[1]
    assert params["symbol"] == "AAPL"
    assert "conid" not in params


def test_get_trading_schedule_refuses_both_symbol_and_conid_before_the_network(client):
    """Fail fast and locally, rather than spending a request to be told 400 by IBKR. The
    message names the constraint the gateway enforces, in IBKR's own words."""
    from unittest.mock import patch

    from ibkr_core_mcp.exceptions import ConfigError

    with patch.object(client, "_get") as get, pytest.raises(ConfigError, match="exactly one"):
        client.get_trading_schedule("STK", "AAPL", "ISLAND", conid=265598)

    get.assert_not_called()


def test_get_trading_schedule_refuses_neither_symbol_nor_conid(client):
    """`assetClass` alone is also a 400. Both arms, so the check cannot be satisfied by
    always raising or never raising."""
    from unittest.mock import patch

    from ibkr_core_mcp.exceptions import ConfigError

    with patch.object(client, "_get") as get, pytest.raises(ConfigError, match="exactly one"):
        client.get_trading_schedule("STK", exchange="ISLAND")

    get.assert_not_called()


# ── API-17: every caller read page 0 and stopped ──────────────────────────────


def test_get_all_positions_pages_until_an_empty_page(client):
    """A page past the end returns `[]`, not an error — measured live 2026-09-16 on an
    account holding 2 positions: page 0 → `['GLD', 'IGV']`, pages 1, 2 and 5 → `[]`.

    That settles API-17 without settling API-05. The documented page size is 100 and this
    gateway build returns no `pageSize` field at all, so the boundary is unobservable here
    — but a loop that reads until a page comes back empty never needs to know the size.
    """
    from unittest.mock import patch

    pages = {0: [{"conid": 1}] * 100, 1: [{"conid": 2}] * 100, 2: [{"conid": 3}] * 7, 3: []}
    with patch.object(client, "get_positions", side_effect=lambda a, page=0: pages[page]) as gp:
        result = client.get_all_positions("U1234567")

    assert len(result) == 207
    # Pages 0, 1, 2 — and NOT 3. Page 2 is short, which already identifies it as the last;
    # the first version of this test expected a fourth call and contradicted
    # `test_get_all_positions_stops_on_a_short_page_without_an_extra_request` below.
    assert [c.kwargs["page"] for c in gp.call_args_list] == [0, 1, 2]


def test_get_all_positions_stops_on_a_short_page_without_an_extra_request(client):
    """A page shorter than the previous one is the last page, so there is no reason to spend
    another request confirming it. `/portfolio/{id}/positions` is rate-limited and the
    account this was measured on would otherwise pay a second call to learn nothing."""
    from unittest.mock import patch

    pages = {0: [{"conid": 1}] * 100, 1: [{"conid": 2}] * 3, 2: []}
    with patch.object(client, "get_positions", side_effect=lambda a, page=0: pages[page]) as gp:
        result = client.get_all_positions("U1234567")

    assert len(result) == 103
    assert gp.call_count == 2, "a short page is the last page — no confirming request"


def test_get_all_positions_tells_the_caller_when_it_hits_the_guard(client):
    """API-02 was 'a short answer announced only to a log file'. A runaway guard that
    silently truncates is the same defect, so hitting it raises rather than returning a
    quietly incomplete list — there is no envelope on this endpoint to carry a warning."""
    from unittest.mock import patch

    from ibkr_core_mcp.exceptions import IBKRAPIError

    with (
        patch.object(client, "get_positions", side_effect=lambda a, page=0: [{"conid": page}] * 100),
        pytest.raises(IBKRAPIError, match="max_pages"),
    ):
        client.get_all_positions("U1234567", max_pages=3)


def test_get_all_positions_handles_an_account_with_nothing(client):
    """The empty case must not loop and must not raise."""
    from unittest.mock import patch

    with patch.object(client, "get_positions", return_value=[]) as gp:
        assert client.get_all_positions("U1234567") == []
    assert gp.call_count == 1


# ---------------------------------------------------------------------------
# Docstrings that restate what the code computes (API-08, API-12)
# ---------------------------------------------------------------------------


def test_the_documented_chunk_table_matches_what_the_code_computes():
    """API-08. The table said `1h -> 246-calendar-day chunks`; the function returns 30.

    The 2026-09-15 live re-measurement of `_BARS_PER_CALENDAR_DAY` moved every intraday
    chunk width — 246 was the *old* 1h value, and it is still printed in the measurement
    table above the constant as the width that was asked for. The prose followed the
    correction nowhere.
    """
    import ast
    import inspect
    import re

    from ibkr_core_mcp.client import IBKRClient, _chunk_days_for_bar

    doc = inspect.getdoc(IBKRClient.get_market_history_paginated) or ""
    rows = re.findall(r"^\s*(\w+)\s*→\s*([\d,]+)-calendar-day chunks", doc, re.M)
    assert rows, "the chunk table is gone from the docstring; update or remove this guard"

    wrong = {
        bar: (int(claimed.replace(",", "")), _chunk_days_for_bar(bar))
        for bar, claimed in rows
        if int(claimed.replace(",", "")) != _chunk_days_for_bar(bar)
    }
    assert not wrong, f"documented chunk width vs computed, per bar: {wrong}"

    # Completeness, not just correctness. Checking only the rows that are present lets a
    # deleted row pass unnoticed — the table would still be internally consistent and
    # silently cover fewer bars, which is how it came to list four of fifteen.
    from ibkr_core_mcp.client import _BARS_PER_CALENDAR_DAY

    documented = {bar for bar, _ in rows}
    assert documented == set(_BARS_PER_CALENDAR_DAY), (
        f"the table documents {sorted(documented)}; the function supports {sorted(_BARS_PER_CALENDAR_DAY)}"
    )
    assert ast is not None  # keep the import meaningful if the parse above changes


def test_the_module_docstring_names_every_method_that_returns_a_model():
    """API-12. It said "Six endpoints return models", then named seven.

    Eight actually did: `get_all_positions` was added for API-17 and never reached the list.
    The docstring exists so the claim can be checked rather than believed (CLAUDE.md), which
    only works if something checks it — and on 2026-09-17 this guard was itself found not to,
    for any model added after it was written, because its model set was six hand-typed names.
    The set is derived from `models.py` now.
    """
    import ast
    import re

    from ibkr_core_mcp import client as client_mod

    source = pathlib.Path(client_mod.__file__).read_text()
    tree = ast.parse(source)
    module_doc = ast.get_docstring(tree) or ""

    # Derived from models.py, never hand-typed. The first version of this guard froze the
    # six models that existed when it was written, so the six methods added by the
    # 2026-09-17 tranche — Account, AuthStatus, Alert, Watchlist, CurrencyPair — were
    # invisible to it and the docstring went stale without a single test failing. A check
    # whose oracle is a hand-kept list stops checking the day the list stops being kept.
    models = response_model_names()
    assert len(models) >= 6, f"only {len(models)} response models found — the derivation is broken"
    returning = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
        and not node.name.startswith("_")
        and node.returns is not None
        and annotation_names_a_model(ast.unparse(node.returns), models)
    }
    assert returning, "no method returns a model any more; update or remove this guard"

    block = module_doc[module_doc.index("**Return types.**") :].split("\n\n")[0]
    named = {
        m for m in re.findall(r"`(\w+)`", block) if m in returning or m.startswith("get_") or m == "search_contract"
    }
    named -= models

    assert named == returning, (
        f"the module docstring names {sorted(named)}; the code returns models from {sorted(returning)}"
    )

    # The count was an English number word against a hand-written map from `Four` to
    # `Twenty`, and the map ran out at 23 on 2026-09-17 — the guard would then have failed
    # for every future tranche regardless of whether the docstring was right. A numeral
    # needs no map, and a map nobody maintains is the defect this file keeps finding.
    stated = re.search(r"\*\*Return types\.\*\*\s+(\d+) endpoints return models", module_doc)
    assert stated, "the docstring no longer states how many endpoints return models"
    assert int(stated.group(1)) == len(returning), (
        f"the docstring says {stated.group(1)} endpoints; {len(returning)} return models"
    )


# ---------------------------------------------------------------------------
# API-15 — a 200 whose body is not JSON must stay inside the package's hierarchy
# ---------------------------------------------------------------------------


def _non_json_200(body: str) -> MagicMock:
    """A 2xx response whose body will not decode — what `requests` really raises."""
    import requests

    resp = MagicMock()
    resp.status_code = 200
    resp.text = body
    resp.json.side_effect = requests.exceptions.JSONDecodeError("Expecting value", body, 0)
    return resp


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("<html><body>Sign in to IBKR</body></html>", id="the gateway's HTML page"),
        pytest.param("", id="an empty 200"),
    ],
)
def test_a_200_that_is_not_json_raises_inside_the_package_hierarchy(client, body):
    """`exceptions.py` opens with "Every error raised by this package derives from
    `IBKRCoreError`". It did not: `with_retry` raises on any non-2xx, so `resp.json()` only
    ever sees a 2xx — but a 2xx is not a promise of JSON. The gateway serves an HTML page
    once its session lapses, and `requests.exceptions.JSONDecodeError` then escaped a
    caller's `except IBKRCoreError` with a message naming neither the endpoint nor what
    arrived (audit finding API-15, reproduced 2026-09-17).
    """
    from ibkr_core_mcp.exceptions import IBKRAPIError, IBKRCoreError

    with (
        patch.object(client._session, "get", return_value=_non_json_200(body)),
        pytest.raises(IBKRCoreError) as caught,
    ):
        client.get_auth_status()

    assert isinstance(caught.value, IBKRAPIError)
    assert caught.value.status_code == 200
    assert "/iserver/auth/status" in str(caught.value), "the message must name the endpoint"
    assert body[:40] in str(caught.value) or not body, "the message must show what arrived instead"


def test_every_client_request_helper_decodes_through_the_same_guard():
    """The guard is one function, not a habit repeated at six call sites.

    `_get`, `_post` and `_put` each decoded with a bare `resp.json()`, and so did the three
    methods that call `self._session.delete` directly — `cancel_order`, `delete_alert`,
    `delete_watchlist`. Six places to keep in step is the shape that produced API-10
    (`IBKR_AUTH_BROWSER` honoured at one construction site of three), so the decode lives in
    one place and this test fails if a seventh appears beside it rather than through it.
    """
    import ast

    from ibkr_core_mcp import client as client_mod

    tree = ast.parse(pathlib.Path(client_mod.__file__).read_text())
    bare: set[str] = set()
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef):
            continue
        for node in ast.walk(function):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "json":
                bare.add(function.name)

    assert bare == {"ping", "_decode"}, (
        f"these functions decode a response outside `_decode`: {sorted(bare - {'ping', '_decode'})}. "
        "`ping` is the one exemption — a liveness probe with its own try/except that answers "
        "False rather than raising, so it has no error to put in the hierarchy."
    )


# ── API-R10: a 2xx error object is a rejection, not a bucket of rows ──────────


@pytest.mark.parametrize(
    "call",
    [
        pytest.param(lambda c: c.get_futures(["ES"]), id="get_futures"),
        pytest.param(lambda c: c.get_stocks(["AAPL"]), id="get_stocks"),
        pytest.param(lambda c: c.get_currency_pairs("USD"), id="get_currency_pairs"),
        pytest.param(lambda c: c.get_positions_by_conid(265598), id="get_positions_by_conid"),
    ],
)
def test_a_keyed_list_endpoint_raises_on_an_error_object_rather_than_fabricating_rows(client, call):
    """Four methods flatten `{"KEY": [...], ...}` into one list, in four spellings.

    Three of them iterated whatever the object's values were, so a 2xx `{"error": "…"}` —
    the shape IBKR uses for a rejection — became the characters of the message, and
    `parse_many` was handed one-character rows: `get_futures` answered
    `["n", "o", " ", "b", "r", "i", "d", "g", "e"]` for `{"error": "no bridge"}`, with the
    message discarded (API-R10, 2026-09-17). The fourth returned `[]`, which is what
    "no positions" looks like. An error is an error: it is raised, with IBKR's words.
    """
    from ibkr_core_mcp.exceptions import IBKRAPIError

    with (
        patch.object(client, "_get", return_value={"error": "no bridge"}),
        pytest.raises(IBKRAPIError, match="no bridge"),
    ):
        call(client)


def test_an_empty_keyed_object_is_simply_no_rows(client):
    """The counter-case: `{"XYZ": []}` and `{}` are legitimate empty answers, not errors."""
    with patch.object(client, "_get", return_value={"XYZ": []}):
        assert client.get_futures(["XYZ"]) == []
    with patch.object(client, "_get", return_value={}):
        assert client.get_stocks(["XYZ"]) == []


# ---------------------------------------------------------------------------
# place_bracket_and_confirm — one request, one Gate 1, one Gate 2, every reply
# answered (claudia_ui gap #36, Phase 1 Task 1.2)
# ---------------------------------------------------------------------------

_RID_1 = "11111111-1111-4111-8111-111111111111"
_RID_2 = "22222222-2222-4222-8222-222222222222"


def _bracket_pair() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    parent = {
        "conid": 649180671,
        "cOID": "CLAUDIA-1",
        "ticker": "ES",
        "side": "SELL",
        "quantity": 1,
        "orderType": "LMT",
        "price": 7725.0,
        "tif": "GTC",
        "_companyName": "ESU6 · SEP26",
        "_multiplier": 50,
    }
    child = {
        "conid": 649180671,
        "parentId": "CLAUDIA-1",
        "ticker": "ES",
        "side": "BUY",
        "quantity": 1,
        "orderType": "LMT",
        "price": 7700.0,
        "tif": "GTC",
    }
    return parent, [child]


def test_place_bracket_posts_one_array_carrying_the_link_and_no_display_keys(client):
    """One request, not two: the pair is atomic at IBKR, with no window in which the child
    is live alone."""
    parent, children = _bracket_pair()
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"order_id": "1"}, {"order_id": "2"}])
        client.place_bracket_and_confirm("U1234567", parent, children)
    mock_post.assert_called_once()
    assert mock_post.call_args[0][0] == f"{client._base}/iserver/account/U1234567/orders"
    body = mock_post.call_args.kwargs["json"]
    assert [o.get("cOID") for o in body["orders"]] == ["CLAUDIA-1", None]
    assert [o.get("parentId") for o in body["orders"]] == [None, "CLAUDIA-1"]
    assert all(not k.startswith("_") for o in body["orders"] for k in o), "display-only keys reached IBKR"


def test_the_dialogs_inherited_keys_never_reach_the_wire(client):
    """`confirm_bracket_dialog` fills a child's MISSING contract keys from the parent so the
    two legs are described alike on one screen (`_CONTRACT_DISPLAY_KEYS`,
    `_CONTRACT_CLASS_KEYS`). Those keys must stay on the screen: the child the caller wrote
    is the child IBKR receives.

    `order_confirm.py` has cited this test by name since the inheritance shipped, and it did
    not exist — a comment asserting a guard nobody wrote (found 2026-09-22). It matters more
    now that `ticker` is inherited too: `secType` and `ticker` are REAL IBKR body fields, not
    `_`-prefixed display keys, so a leak would put fields on the wire the caller never sent.

    The real dialog runs here — only `_show_confirm_dialog` is stubbed — because mocking
    `confirm_bracket_dialog` away is precisely what would hide the leak this guards.

    **This property is over-determined today, and that is worth writing down rather than
    mistaking for strength.** Two independent mechanisms hold it: the dialog inherits into a
    LOCAL dict, and `place_bracket_and_confirm` builds its tickets from private copies
    *before* the dialog runs. Measured 2026-09-22 — making the dialog mutate the caller's
    child in place does NOT fail this test, because the tickets were already built. So this
    is a regression guard against a future reordering, and the dialog's own half is held by
    `test_the_bracket_dialog_does_not_mutate_the_tickets_it_is_given` in
    `tests/test_order_confirm.py`, which IS mutation-discriminating. Neither alone is enough.
    """
    parent, children = _bracket_pair()
    parent["secType"] = "649180671:FUT"
    # The shared fixture repeats `ticker` on the child; this package's OWN documented example
    # does not, and that is the case inheritance exists for. Strip it so there is something
    # to inherit — otherwise this test passes without the mechanism running at all.
    children = [{k: v for k, v in kid.items() if k != "ticker"} for kid in children]
    child_keys_before = [set(kid) for kid in children]
    assert not any("ticker" in kid or "secType" in kid for kid in children), "fixture must omit them"

    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.order_confirm._show_confirm_dialog") as mock_show,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"order_id": "1"}, {"order_id": "2"}])
        client.place_bracket_and_confirm("U1234567", parent, children)

    # The screen DID inherit — otherwise this test would pass by the dialog doing nothing.
    # Before `ticker` joined the inherited set this row read `UNKNOWN (conid 649180671)`.
    details = mock_show.call_args.kwargs["details"]
    assert details["Profit taker"]["Symbol"] == "ES — ESU6 · SEP26", details

    # The wire did NOT.
    posted = mock_post.call_args.kwargs["json"]["orders"]
    for kid in posted[1:]:
        assert "ticker" not in kid, f"an inherited display key reached IBKR: {kid}"
        assert "secType" not in kid, f"an inherited display key reached IBKR: {kid}"
    # And the caller's own dicts were not mutated behind its back.
    assert [set(kid) for kid in children] == child_keys_before


def test_place_bracket_runs_touch_id_once_then_the_bracket_dialog_then_posts(client):
    """D4: one Touch ID and ONE Gate 2 for the pair. Two dialogs would permit the parent to
    go with the child declined — the state a bracket exists to prevent."""
    parent, children = _bracket_pair()
    seq: list[str] = []
    with (
        _patch("ibkr_core_mcp.client.require_touch_id", side_effect=lambda r: seq.append("touch")),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog", side_effect=lambda *a: seq.append("dialog")),
        _patch("ibkr_core_mcp.client.confirm_order_dialog", side_effect=lambda *a: seq.append("SINGLE-DIALOG")),
        _patch.object(client._session, "post") as mock_post,
    ):

        def _record_post(*_a: Any, **_k: Any) -> Any:
            seq.append("post")
            return _make_ok_response([{"order_id": "1"}])

        mock_post.side_effect = _record_post
        client.place_bracket_and_confirm("U1234567", parent, children)
    assert seq == ["touch", "dialog", "post"]


def test_place_bracket_resolves_a_reply_that_arrives_on_the_SECOND_ticket(client):
    """THE defect review item 1 names (2026-09-08).

    The reply array's indices correspond to the indices of the tickets in the submission.
    `while response and "id" in response[0]` — correct for one ticket — inspects the parent
    only, so a precaution raised against the CHILD is never shown, never answered, and the
    child is silently dropped while the parent goes live alone: a resting position with no
    exit, which is the one outcome a bracket exists to prevent.
    """
    parent, children = _bracket_pair()
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog") as mock_reply_dlg,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response([{"order_id": "1"}, {"id": _RID_2, "message": ["Child precaution."]}]),
            _make_ok_response([{"order_id": "2", "order_status": "PreSubmitted"}]),
        ]
        result = client.place_bracket_and_confirm("U1234567", parent, children)
    mock_reply_dlg.assert_called_once()
    assert mock_reply_dlg.call_args[0][0] == _RID_2
    assert {e.get("order_id") for e in result} == {"1", "2"}


def test_place_bracket_keeps_a_terminal_leg_while_another_leg_still_replies(client):
    """The plan's loop replaces the whole response with the reply's response, which DROPS the
    parent's terminal entry — and the read-back needs its order id to confirm the leg."""
    parent, children = _bracket_pair()
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response([{"order_id": "PARENT-1"}, {"id": _RID_2, "message": ["Child precaution."]}]),
            # A per-ticket reply response: it says nothing about the parent.
            _make_ok_response([{"order_id": "CHILD-2", "order_status": "PreSubmitted"}]),
        ]
        result = client.place_bracket_and_confirm("U1234567", parent, children)
    assert {e.get("order_id") for e in result} == {"PARENT-1", "CHILD-2"}


def test_place_bracket_does_not_duplicate_when_a_reply_returns_the_whole_array(client):
    """The other plausible shape (M6 is unmeasured): the reply's response repeats every
    ticket. The terminal set must not then carry the parent twice."""
    parent, children = _bracket_pair()
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response([{"order_id": "PARENT-1"}, {"id": _RID_2, "message": ["Child precaution."]}]),
            _make_ok_response([{"order_id": "PARENT-1"}, {"order_id": "CHILD-2"}]),
        ]
        result = client.place_bracket_and_confirm("U1234567", parent, children)
    assert [e.get("order_id") for e in result] == ["PARENT-1", "CHILD-2"]


def test_place_bracket_answers_every_pending_reply_in_index_order_back_to_back(client):
    """IBKR 503s a reply left pending while other requests are made, so the chain runs
    back-to-back; index order is the order the human sees the legs in."""
    parent, children = _bracket_pair()
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog") as mock_reply_dlg,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response(
                [{"id": _RID_1, "message": ["Parent precaution."]}, {"id": _RID_2, "message": ["Child."]}]
            ),
            _make_ok_response([{"order_id": "PARENT-1"}]),
            _make_ok_response([{"order_id": "CHILD-2"}]),
        ]
        result = client.place_bracket_and_confirm("U1234567", parent, children)
    assert [c[0][0] for c in mock_reply_dlg.call_args_list] == [_RID_1, _RID_2]
    posted = [c[0][0] for c in mock_post.call_args_list]
    assert posted[1] == f"{client._base}/iserver/reply/{_RID_1}"
    assert posted[2] == f"{client._base}/iserver/reply/{_RID_2}"
    assert {e.get("order_id") for e in result} == {"PARENT-1", "CHILD-2"}


def test_place_bracket_refuses_a_reply_id_it_has_already_answered(client):
    """A precaution re-sent after it was confirmed is a loop, not a chain. Each round needs a
    human dialog, so this would otherwise prompt forever."""
    parent, children = _bracket_pair()
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = itertools.repeat(
            _make_ok_response([{"id": _RID_1, "message": ["Same precaution, again."]}])
        )
        with pytest.raises(IBKRAPIError, match="already"):
            client.place_bracket_and_confirm("U1234567", parent, children)


def test_place_bracket_gate_1_is_bound_to_every_leg_not_just_the_parent(client):
    """One Gate 1 covers the whole transaction, so the scope must hash the whole ticket
    ARRAY. Bound to the parent alone, a child could be altered after Touch ID and still ride
    the authorization (the defect SEC-07 fixed for the account, pointed at the child)."""
    parent, children = _bracket_pair()
    altered = [dict(children[0], price=1.0)]
    scopes: list[str] = []

    def _capture(reason, scope, label, *a, **k):
        scopes.append(scope)
        from ibkr_core_mcp.human_auth import OrderWriteAuthorization

        return OrderWriteAuthorization(scope, label, __import__("time").monotonic(), 300.0)

    for kids in (children, altered):
        with (
            _patch("ibkr_core_mcp.client._authorize_order_write", side_effect=_capture),
            _patch("ibkr_core_mcp.client.confirm_bracket_dialog"),
            _patch.object(client._session, "post") as mock_post,
        ):
            mock_post.return_value = _make_ok_response([{"order_id": "1"}])
            client.place_bracket_and_confirm("U1234567", parent, kids)
    assert scopes[0] != scopes[1], "the child's price is outside the authorization's scope"


def test_place_bracket_refuses_an_unlinked_child_before_any_gate(client):
    """Two unlinked tickets are two INDEPENDENT live orders; the opposite-side one can open a
    position rather than close one. Refused before Touch ID — nothing to authorise."""
    parent, _ = _bracket_pair()
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as mock_tid,
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog") as mock_dlg,
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(ValueError),
    ):
        client.place_bracket_and_confirm("U1234567", parent, [{"side": "BUY", "quantity": 1}])
    mock_tid.assert_not_called()
    mock_dlg.assert_not_called()
    mock_post.assert_not_called()


def test_place_bracket_declining_a_reply_tells_ibkr_and_raises(client):
    """Same decline semantics as the single-order chain: IBKR is told {"confirmed": false}
    before the raise, rather than left with the reply pending."""
    parent, children = _bracket_pair()
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog", side_effect=HumanAuthError("no")),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response([{"order_id": "1"}, {"id": _RID_2, "message": ["Child precaution."]}]),
            _make_ok_response({}),
        ]
        with pytest.raises(HumanAuthError):
            client.place_bracket_and_confirm("U1234567", parent, children)
    assert mock_post.call_args_list[-1].kwargs.get("json") == {"confirmed": False}


def test_place_bracket_logs_every_reply_when_a_reply_log_is_given(client):
    """gap #38: a waved-through precaution must leave a trace. The bracket needs it doubly —
    its chain is per ticket."""
    parent, children = _bracket_pair()
    reply_log: list[dict[str, Any]] = []
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.side_effect = [
            _make_ok_response([{"id": _RID_1, "message": ["Parent."]}, {"id": _RID_2, "message": ["Child."]}]),
            _make_ok_response([{"order_id": "PARENT-1"}]),
            _make_ok_response([{"order_id": "CHILD-2"}]),
        ]
        client.place_bracket_and_confirm("U1234567", parent, children, reply_log=reply_log)
    assert [r["reply_id"] for r in reply_log] == [_RID_1, _RID_2]
    assert all(r["confirmed"] for r in reply_log)


def test_place_bracket_keeps_ibkrs_words_when_it_refuses_the_bracket(client):
    """IBKR's documented Alternate Response Object is a bare OBJECT, not an array.

    Read as a list it becomes `[]` — an order IBKR refused for a stated reason, reported to
    the caller as an empty response with IBKR's own words discarded. That was live on the
    single-order path until 2026-09-16; the bracket path must not reintroduce it.
    """
    parent, children = _bracket_pair()
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response(
            {"error": "We cannot accept an order at the limit price you selected."}
        )
        result = client.place_bracket_and_confirm("U1234567", parent, children)
    assert result == [{"error": "We cannot accept an order at the limit price you selected."}]


def test_place_bracket_refuses_a_child_on_another_contract_before_touch_id(client):
    """A mismatched contract is refused with the other structural rules, BEFORE Gate 1.

    It used to be caught only by `confirm_bracket_dialog`, which runs after Touch ID — so
    the human was fingerprinted for a bracket that was then refused. The dialog keeps its own
    copy of the check as defence in depth (it is public API), but nothing reaches it here.
    """
    parent, children = _bracket_pair()
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as mock_tid,
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog") as mock_dlg,
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(ValueError, match="same contract"),
    ):
        client.place_bracket_and_confirm("U1234567", parent, [dict(children[0], conid=999999999)])
    mock_tid.assert_not_called()
    mock_dlg.assert_not_called()
    mock_post.assert_not_called()


# --- cancel_order fetches its own dialog detail when the caller supplies none -------------
# User-flagged 2026-09-21 after a probe script reproduced it live: the Gate 2 cancel dialog
# rendered an order id and an account number and nothing else. An order id is not something
# a human can verify against the order they mean, and a cancel cannot be undone.


def test_cancel_without_details_FETCHES_them_so_the_dialog_is_never_an_opaque_id(client):
    """The fix. The caller passes nothing; the dialog still receives real order detail."""
    status = {
        "symbol": "AAPL",
        "side": "S",
        "total_size": "10.0",
        "order_type": "LIMIT",
        "limit_price": "150.00",
        "tif": "GTC",
        "company_name": "APPLE INC",
        "currency": "USD",
        "sec_type": "STK",
        "order_description_with_contract": "Sell 10 AAPL Limit 150.00, GTC",
    }
    seen = {}
    with (
        _patch.object(client, "get_order_status", return_value=status),
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch(
            "ibkr_core_mcp.client.confirm_cancel_dialog",
            side_effect=lambda o_id, a, order=None: seen.update({"det": order}),
        ),
        _patch.object(client._session, "delete") as mock_del,
    ):
        mock_del.return_value = _make_ok_response({"msg": "Request was submitted"})
        client.cancel_order("U1234567", "9876543210")
    det = seen["det"]
    assert det["ticker"] == "AAPL"
    assert det["side"] == "SELL"  # IBKR's 'S' mapped to a word a human reads
    assert det["price"] == "150.00"
    assert det["_current_description"] == "Sell 10 AAPL Limit 150.00, GTC"


def test_cancel_detail_fetch_marks_a_FUTURE_multiplier_unknown(client):
    """An order-status read never carries the contract multiplier, and price x quantity on a
    future is the notional divided by it — so the dialog must be told to refuse the number."""
    status = {
        "symbol": "ES",
        "side": "B",
        "total_size": "1.0",
        "order_type": "LIMIT",
        "limit_price": "7300.00",
        "tif": "DAY",
        "sec_type": "FUT",
    }
    seen = {}
    with (
        _patch.object(client, "get_order_status", return_value=status),
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch(
            "ibkr_core_mcp.client.confirm_cancel_dialog",
            side_effect=lambda o_id, a, order=None: seen.update({"det": order}),
        ),
        _patch.object(client._session, "delete") as mock_del,
    ):
        mock_del.return_value = _make_ok_response({"msg": "Request was submitted"})
        client.cancel_order("U1234567", "9876543210")
    assert seen["det"]["_multiplier_unknown"] is True


# The same rule for an option, on the two dialogs built from an order-status READ rather than
# from the caller's body. IBKR's `/iserver/secdef/info` example is an AAPL put with
# `"multiplier": "100"`, and a status read carries no multiplier for it either.
# NOT MEASURED: that the status endpoint spells an option's `sec_type` as `"OPT"`. IBKR's
# order-status page types the field as a string and shows `"STK"` only, and no option order has
# been placed live through this package (2026-11-12). `"FUT"` is measured; `"OPT"` is IBKR's
# spelling on the contract endpoints and is assumed here. If the status spells it otherwise
# these two dialogs fall back to today's behaviour — they get no worse.
# Sources: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/contract/search-sec-def-information-by-conid.md
#          https://www.interactivebrokers.com/docs/web-api/v1/endpoints/order-monitoring/order-status.md
_OPTION_STATUS: dict[str, Any] = {
    "symbol": "AAPL",
    "side": "B",
    "total_size": "10.0",
    "size": "10.0",
    "order_type": "LIMIT",
    "limit_price": "2.50",
    "tif": "DAY",
    "currency": "USD",
    "sec_type": "OPT",
    "order_status": "Submitted",
    "conid": "667629330",
}


def test_the_cancel_dialog_never_prints_price_times_quantity_for_an_OPTION(client):
    """Driven through the real reader and the real dialog: ten contracts at 2.50 are 2,500,
    and the cancel dialog may not call them 25.00."""
    from ibkr_core_mcp.order_confirm import confirm_cancel_dialog

    with _patch.object(client, "get_order_status", return_value=dict(_OPTION_STATUS)):
        details = client._cancel_dialog_details("1")
    with _patch("ibkr_core_mcp.order_confirm._show_confirm_dialog") as mock_show:
        confirm_cancel_dialog("1", "U1234567", details)
    total = str(mock_show.call_args.kwargs["details"].get("Total (est.)"))
    assert "25.00" not in total, f"printed a 100x-wrong total as fact: {total!r}"
    assert "multiplier unknown" in total


def test_an_attach_to_an_OPTION_parent_marks_the_multiplier_unknown_and_claims_no_536B():
    """The attach dialog's parent is built from the same status read. It needs the multiplier
    flag — and must NOT gain `manualIndicator`, which is CME Rule 536-B and is sent for
    futures and futures options only. Widening one test of `sec_type` would have put it on
    the wire for an equity option."""
    from ibkr_core_mcp.client import _parent_from_status

    parent = _parent_from_status("1", dict(_OPTION_STATUS))
    assert parent.get("_multiplier_unknown") is True
    assert "manualIndicator" not in parent


def test_a_failed_detail_read_does_NOT_block_the_cancel(client):
    """Display is not permission. `/iserver/account/order/status` is rate-limited — measured
    HTTP 503 live on 2026-09-21 — and a cancel must not become impossible because a display
    read failed. The dialog names the gap instead (see test_order_confirm)."""
    seen = {}
    with (
        _patch.object(client, "get_order_status", side_effect=RuntimeError("HTTP 503")),
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch(
            "ibkr_core_mcp.client.confirm_cancel_dialog",
            side_effect=lambda o_id, a, order=None: seen.update({"det": order}),
        ),
        _patch.object(client._session, "delete") as mock_del,
    ):
        mock_del.return_value = _make_ok_response({"msg": "Request was submitted"})
        client.cancel_order("U1234567", "9876543210")
    assert seen["det"] is None
    mock_del.assert_called_once()


def test_caller_supplied_details_are_NOT_overwritten_by_a_fetch(client):
    """claudia_ui already reads the order before Touch ID and passes richer detail than a
    status read gives. The fetch is a fallback, never a second source of truth."""
    mine = {"ticker": "GLD", "side": "SELL", "quantity": 1, "_multiplier": 50}
    seen = {}
    with (
        _patch.object(client, "get_order_status", side_effect=AssertionError("must not fetch")),
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch(
            "ibkr_core_mcp.client.confirm_cancel_dialog",
            side_effect=lambda o_id, a, order=None: seen.update({"det": order}),
        ),
        _patch.object(client._session, "delete") as mock_del,
    ):
        mock_del.return_value = _make_ok_response({"msg": "Request was submitted"})
        client.cancel_order("U1234567", "9876543210", mine)
    assert seen["det"] is mine


# --- H1: the child is NEVER larger than the parent ----------------------------------------
# User hard rule, 2026-09-21: "Obviously your child can NEVER be larger than the parent !!
# hard rule !!" Enforced here, with the other structural rules, so a violating bracket is
# refused BEFORE Touch ID and `get_bracket_preview` inherits the check by construction.
#
# Why it belongs in code at all, when the child's quantity is DERIVED from the parent's: the
# derivation lives in claudia_ui, and this is public API. The same reasoning as the link and
# contract checks — a rule that only holds because every caller remembers is not enforced.


def test_place_bracket_refuses_a_child_LARGER_than_the_parent_before_touch_id(client):
    """The hard rule. A child of 2 against a parent of 1 would, once released, close 1 and
    OPEN 1 in the opposite direction — the exact harm the never-split rule exists to prevent,
    reached through quantity instead of through an unlinked ticket."""
    parent, children = _bracket_pair()
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as mock_tid,
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog") as mock_dlg,
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(ValueError, match="larger than the parent"),
    ):
        client.place_bracket_and_confirm("U1234567", parent, [dict(children[0], quantity=2)])
    mock_tid.assert_not_called()
    mock_dlg.assert_not_called()
    mock_post.assert_not_called()


def test_bracket_preview_refuses_a_child_larger_than_the_parent_too(client):
    """The preview runs the same validation, so a violating pair cannot be priced either —
    and the whatif would have priced it happily, being blind to the child (measured
    2026-09-20)."""
    parent, children = _bracket_pair()
    with (
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(ValueError, match="larger than the parent"),
    ):
        client.get_bracket_preview("U1234567", parent, [dict(children[0], quantity=99)])
    mock_post.assert_not_called()


def test_a_child_EQUAL_to_the_parent_is_accepted(client):
    """The discriminating half, and the normal case: IBKR's own published bracket sizes BOTH
    children at the full parent quantity (50 / 50 / 50, bracket-orders-oca-groups), so a rule
    that refused an equal child would refuse every real bracket — IBKR's documented one first.

    This docstring quoted IBKR as defining a profit taker as 'the same order quantity as the
    parent'. Searched 2026-09-22, that sentence is on no IBKR page; de-quoted in favour of the
    50/50/50 example, which is citable. The property under test is unchanged."""
    parent, children = _bracket_pair()
    tickets = client._bracket_tickets(parent, [dict(children[0], quantity=1)])
    assert [t["quantity"] for t in tickets] == [1, 1]


def test_a_child_SMALLER_than_the_parent_is_accepted(client):
    """Scaling out is legitimate — take profit on part of the position. H1 is a ceiling, not
    an equality."""
    parent, children = _bracket_pair()
    tickets = client._bracket_tickets(dict(parent, quantity=5), [dict(children[0], quantity=2)])
    assert [t["quantity"] for t in tickets] == [5, 2]


def test_a_child_with_NO_quantity_is_accepted_because_it_is_derived(client):
    """Only a STATED violation is refused — the same convention as the conid check. A child
    carrying no quantity is normal; it is derived from the parent."""
    parent, children = _bracket_pair()
    kid = {k: v for k, v in children[0].items() if k != "quantity"}
    tickets = client._bracket_tickets(parent, [kid])
    assert "quantity" not in tickets[1]


def test_an_unparseable_quantity_does_not_silently_pass_the_H1_check(client):
    """A quantity that cannot be compared must not be treated as compliant. Refuse rather
    than guess — the alternative is a hard rule that any malformed value walks through."""
    parent, children = _bracket_pair()
    with pytest.raises(ValueError, match="quantity"):
        client._bracket_tickets(parent, [dict(children[0], quantity="two")])


# --- The two bracket rule sets must agree, ticket by ticket ------------------------------
# `_bracket_tickets` and `confirm_bracket_dialog` hold the same seven rules deliberately: the
# builder so a violating bracket is refused before Gate 1 and so `get_bracket_preview`
# inherits it, the dialog because it is public API callable without the builder. "The same
# rules" was asserted in prose and nowhere checked, and a parity harness driving both with
# malformed brackets found three disagreements the prose had missed.
#
# Parity alone is NOT sufficient and must not be the only guard here: a rule both sides get
# wrong agrees perfectly. NaN was exactly that — `float("nan") > 1.0` is False, so an
# uncomparable quantity walked through H1 on BOTH paths while the comment added beside it
# said such a quantity is refused rather than assumed compliant. Hence the absolute tests
# below as well.


def _builder_verdict(client, parent, child):
    try:
        client._bracket_tickets(parent, [child])
        return "accept"
    except ValueError:
        return "refuse"


def _dialog_verdict(parent, child):
    from ibkr_core_mcp.order_confirm import confirm_bracket_dialog

    try:
        with _patch("ibkr_core_mcp.order_confirm._show_confirm_dialog"):
            confirm_bracket_dialog(parent, [child], "U1234567")
        return "accept"
    except HumanAuthError:
        return "refuse"


_PARITY_PARENT = {"conid": 1, "side": "SELL", "quantity": 1, "cOID": "C-1", "orderType": "LMT", "price": 10}
_PARITY_CHILD = {"conid": 1, "side": "BUY", "quantity": 1, "parentId": "C-1", "orderType": "LMT", "price": 9}

_PARITY_CASES = [
    ("a valid bracket", {}, {}, "accept"),
    ("an oversized child", {}, {"quantity": 9}, "refuse"),
    ("a same-side child", {}, {"side": "SELL"}, "refuse"),
    ("a child with no side", {}, {"side": None}, "refuse"),
    ("a parent with no side", {"side": None}, {}, "refuse"),
    ("a child on another contract", {}, {"conid": 2}, "refuse"),
    ("a child with its own cOID", {}, {"cOID": "OWN"}, "refuse"),
    ("a child with no parentId", {}, {"parentId": None}, "refuse"),
    ("a child naming another parent", {}, {"parentId": "OTHER"}, "refuse"),
    ("an unparseable child quantity", {}, {"quantity": "two"}, "refuse"),
    ("a parent stating no quantity", {"quantity": None}, {"quantity": 5}, "refuse"),
    # The three the parity harness found on 2026-09-21.
    ("a parentId padded with spaces", {}, {"parentId": " C-1 "}, "refuse"),
    ("an int cOID against a str parentId", {"cOID": 1}, {"parentId": "1"}, "refuse"),
    ("a whitespace-only parent cOID", {"cOID": "   "}, {"parentId": "   "}, "refuse"),
    # Both sides got this one wrong, so parity could never have caught it.
    ("a NaN child quantity", {}, {"quantity": float("nan")}, "refuse"),
    ("a NaN child quantity as text", {}, {"quantity": "nan"}, "refuse"),
]


@pytest.mark.parametrize(
    ("why", "parent_over", "child_over", "expected"), _PARITY_CASES, ids=[c[0] for c in _PARITY_CASES]
)
def test_the_two_bracket_rule_sets_reach_the_SAME_verdict(client, why, parent_over, child_over, expected):
    """Both the pre-Gate-1 builder and the Gate 2 dialog, on one ticket pair, must agree —
    and must agree on the RIGHT answer, which is why `expected` is asserted and not merely
    that the two match."""
    parent = {k: v for k, v in (_PARITY_PARENT | parent_over).items() if v is not None}
    child = {k: v for k, v in (_PARITY_CHILD | child_over).items() if v is not None}
    builder = _builder_verdict(client, parent, child)
    dialog = _dialog_verdict(parent, child)
    assert builder == dialog, f"_bracket_tickets says {builder}, confirm_bracket_dialog says {dialog}, for {why}"
    assert builder == expected, f"both paths {builder} {why}; expected {expected}"


def test_a_NaN_quantity_cannot_walk_through_H1_on_either_path(client):
    """NaN defeats every comparison — `float("nan") > 1.0` is False — so it is the purest
    case of "a quantity that cannot be compared", which both docstrings say is refused
    rather than assumed compliant. Both said it and neither did it."""
    from ibkr_core_mcp.order_confirm import confirm_bracket_dialog

    parent = dict(_PARITY_PARENT)
    child = dict(_PARITY_CHILD, quantity=float("nan"))
    with pytest.raises(ValueError, match="number"):
        client._bracket_tickets(parent, [child])
    with (
        _patch("ibkr_core_mcp.order_confirm._show_confirm_dialog") as mock_show,
        pytest.raises(HumanAuthError, match="number"),
    ):
        confirm_bracket_dialog(parent, [child], "U1234567")
    mock_show.assert_not_called()


# --- A typed IBKR row is a Mapping and is NOT a dict -------------------------------------
# CLAUDE.md states the rule and the incident behind it: "`isinstance(row, dict)` filters
# turned 21 futures rows into 0", and "when you type a method: grep its callers for
# `isinstance(..., dict)` and widen them to `dict | IBKRResponse` (or `Mapping`, which both
# are)". The 2.1.0 bracket seam added four new `isinstance(..., dict)` filters while its own
# new preview reader used `Mapping` — two conventions in one release.
#
# Two of the four read data that is raw JSON from `_post` by construction and can never be a
# model; those keep `dict` and say why in a comment. The two below read data that can be a
# model TODAY if a caller supplies one, or TOMORROW when `get_order_status` is typed — 29 of
# 74 client methods already are. Both fail closed and SILENTLY: the cancel dialog degrades to
# "NOT AVAILABLE", the pairing reports every leg missing. Neither raises.


def test_pair_bracket_response_pairs_TYPED_rows_not_only_raw_dicts(client):
    """`pair_bracket_response` is public API. A caller holding typed rows — from
    `get_live_orders`, say — must not have every entry silently discarded."""
    from ibkr_core_mcp.client import pair_bracket_response
    from ibkr_core_mcp.models import IBKRResponse

    parent_entry = IBKRResponse.model_validate(
        {"order_id": "900", "order_status": "Submitted", "local_order_id": "CLAUDIA-1"}
    )
    child_entry = IBKRResponse.model_validate(
        {"order_id": "901", "order_status": "PreSubmitted", "parent_order_id": "900"}
    )
    paired = pair_bracket_response([_PARENT_TICKET, _CHILD_TICKET], [child_entry, parent_entry])
    assert paired.ok, paired.problems
    assert paired.parent is parent_entry
    assert paired.children == (child_entry,)


def test_cancel_dialog_detail_survives_a_TYPED_order_status(client):
    """`_cancel_dialog_details` narrows `get_order_status`'s return with
    `isinstance(status, dict)`. That method returns a raw dict today, so nothing is broken
    — and the day it is typed, like the 29 already are, every cancel dialog silently loses
    its order detail and shows "NOT AVAILABLE" instead. The unit suite would stay green
    throughout, because its mocks are dicts. This is the test that would not be."""
    from ibkr_core_mcp.models import IBKRResponse

    status = IBKRResponse.model_validate(
        {
            "symbol": "ES",
            "side": "S",
            "total_size": "1.0",
            "order_type": "LIMIT",
            "tif": "GTC",
            "company_name": "E-mini S&P 500",
            "currency": "USD",
            "limit_price": "7725.00",
            "sec_type": "FUT",
            "order_status": "Submitted",
            "order_description_with_contract": "Sell 1 ES Dec18'26 Limit 7725.00, GTC",
        }
    )
    with _patch.object(client, "get_order_status", return_value=status):
        details = client._cancel_dialog_details("9999999999")
    assert details is not None, "a typed status silently produced NO dialog detail at all"
    assert details["ticker"] == "ES"
    assert details["side"] == "SELL"
    assert details["price"] == "7725.00"
    assert "Submitted" in details["_current_description"]


# --- A5: H1 after submission -------------------------------------------------------------
#
# `_bracket_tickets` refuses an oversized child at SUBMISSION; nothing stopped a later modify
# from raising one, and IBKR permits it. Measured live 2026-09-22 with the parent filled at 1:
# the released child was raised to SELL 2 and IBKR accepted it. Had it filled, 2 sold against
# 1 long is SHORT 1 — the harm H1 exists to prevent, reached through modify.
#
# Field spellings and value TYPES below are from a live order-status read the same day:
# `total_size`, `cum_fill` and `size` all arrive as STRINGS.


def _h1_client(client, child, parent=None):
    """Drive modify_order with both gates stubbed and `get_order_status` answering a bracket."""

    def _status(order_id):
        if parent is not None and str(order_id) == "2222222222":
            return parent
        return child

    return _patch.object(client, "get_order_status", side_effect=_status)


_H1_CHILD = {"order_id": "1111111111", "parent_order_id": "2222222222", "symbol": "F", "side": "S",
             "order_status": "PreSubmitted", "total_size": "1.0", "cum_fill": "0", "size": "1.0"}  # fmt: skip


def test_modify_refuses_raising_a_released_child_above_what_the_parent_filled(client):
    """The defect, and the one IBKR itself allows. The parent filled 1; raising the child to
    2 would, if it filled, leave the account SHORT 1."""
    from ibkr_core_mcp.exceptions import OrderValidationError

    parent = {"order_id": "2222222222", "cum_fill": "1", "total_size": "1.0", "size": "0.0"}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_modify_dialog") as dialog,
        _h1_client(client, _H1_CHILD, parent),
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(OrderValidationError, match="never be larger"),
    ):
        client.modify_order("U1234567", "1111111111", {"quantity": 2})
    mock_post.assert_not_called(), "an order write was sent despite the refusal"
    dialog.assert_not_called(), "Gate 2 ran for an order that was never going to be sent"


def test_the_h1_refusal_is_catchable_as_BOTH_of_the_types_callers_are_told_to_catch(client):
    """`exceptions.py` tells callers to catch `IBKRCoreError`; `_bracket_tickets` raises
    `ValueError` for this same rule and the docs show callers catching that. One rule broken
    on two paths must not need two `except` clauses — hence the dual base.

    And the NAME must not contain "HumanAuth": claudia_ui classifies failures by exception
    type name and would otherwise report this as "Touch ID authentication failed or was
    cancelled", sending the operator to debug an authentication that worked perfectly."""
    from ibkr_core_mcp.exceptions import IBKRCoreError, OrderValidationError

    assert issubclass(OrderValidationError, IBKRCoreError)
    assert issubclass(OrderValidationError, ValueError)
    assert "HumanAuth" not in OrderValidationError.__name__


@pytest.mark.parametrize(
    ("why", "requested", "parent"),
    [
        ("reducing a child is always safe", 1, {"cum_fill": "2", "total_size": "2.0"}),
        ("equal to the filled quantity is the normal case", 2, {"cum_fill": "2", "total_size": "2.0"}),
        (
            "a parent that has filled NOTHING holds a child IBKR ignores anyway",
            5,
            {"cum_fill": "0", "total_size": "5.0"},
        ),
    ],
)
def test_the_h1_check_does_not_over_refuse(client, why, requested, parent):
    """The counter-cases. A guard that refused these would block ordinary work, and they are
    what make the refusal above discriminating rather than a blanket veto on bracket
    children."""
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_modify_dialog"),
        _h1_client(client, _H1_CHILD, dict(parent, order_id="2222222222")),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"order_id": "1111111111"}])
        client.modify_order("U1234567", "1111111111", {"quantity": requested})
    mock_post.assert_called_once(), why


def test_the_h1_check_compares_against_cum_fill_and_never_against_size(client):
    """`size` is IBKR's REMAINING unfilled quantity — "will reflect 0.0 if order is filled in
    full". A parent fully filled at 2 reports `cum_fill: '2'` and `size: '0.0'`, so comparing
    against `size` would refuse EVERY modify exactly when the parent is done filling. The
    display reader `_cancel_dialog_details` falls back `total_size or size`, which is
    harmless for a row and would be a silent inversion here."""
    parent = {"order_id": "2222222222", "cum_fill": "2", "total_size": "2.0", "size": "0.0"}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_modify_dialog"),
        _h1_client(client, _H1_CHILD, parent),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"order_id": "1111111111"}])
        client.modify_order("U1234567", "1111111111", {"quantity": 2})
    mock_post.assert_called_once(), "compared against `size` (0.0) instead of cum_fill (2)"


def test_the_h1_check_compares_against_cum_fill_and_never_against_total_size(client):
    """FILLED, not ORDERED — the distinction the whole rule rests on, and the one a test
    using a fully-filled parent cannot see.

    A parent WORKING for 5 with only 1 filled has created a position of 1. A child of 2 is
    oversized against that position and must be refused, even though 2 is comfortably under
    the parent's ordered size. Comparing against `total_size` would wave it through and leave
    the account short by 1 if it filled.

    Added 2026-09-22 after a mutation survived: swapping `cum_fill` for `total_size` passed
    every other test in this block, because each of them used a parent whose ordered and
    filled quantities were the same number.
    """
    from ibkr_core_mcp.exceptions import OrderValidationError

    parent = {"order_id": "2222222222", "cum_fill": "1", "total_size": "5.0", "size": "4.0"}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_modify_dialog"),
        _h1_client(client, _H1_CHILD, parent),
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(OrderValidationError, match="parent filled 1"),
    ):
        client.modify_order("U1234567", "1111111111", {"quantity": 2})
    mock_post.assert_not_called()


def test_a_plain_order_is_not_subjected_to_the_bracket_rule(client):
    """No `parent_order_id` means no bracket, so nothing to compare. One read, no refusal."""
    plain = {"order_id": "3333333333", "symbol": "AAPL", "total_size": "1.0", "cum_fill": "0"}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_modify_dialog"),
        _patch.object(client, "get_order_status", return_value=plain) as read,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"order_id": "3333333333"}])
        client.modify_order("U1234567", "3333333333", {"quantity": 9})
    mock_post.assert_called_once()
    assert read.call_count == 1, "a non-bracket modify paid for a second status read"


def test_a_failed_read_names_the_gap_on_gate_2_instead_of_blocking_the_modify(client):
    """`/iserver/account/order/status` is rate-limited — measured HTTP 503 after a dense run
    — and a read that fails must never block an urgent modify. But a control that skips in
    SILENCE is not a control, so the dialog says it could not check. Same pattern
    `confirm_cancel_dialog` uses when it cannot read the order at all."""
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_modify_dialog") as dialog,
        _patch.object(client, "get_order_status", side_effect=RuntimeError("503")),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"order_id": "3333333333"}])
        client.modify_order("U1234567", "3333333333", {"quantity": 2})
    mock_post.assert_called_once(), "a failed DISPLAY read blocked a modify"
    body = dialog.call_args[0][1]
    assert "NOT CHECKED" in body["_h1_check"]


def test_a_modify_that_changes_no_quantity_costs_no_read_at_all(client):
    """A price-only modify cannot break H1, so it must not pay a rate-limited read."""
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_modify_dialog"),
        _patch.object(client, "get_order_status") as read,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"order_id": "3333333333"}])
        client.modify_order("U1234567", "3333333333", {"price": 12.5})
    read.assert_not_called()
    mock_post.assert_called_once()


# --- A6: the cancel dialog discloses OCA membership ----------------------------------------
#
# Every field name and value type below is copied from a LIVE read on 2026-09-22 of two
# resting CL Nov'26 brackets. The measurement: on each CHILD, `oca_group_id` equals that
# child's `parent_order_id` AND the parent's own `order_id`, with `oca_group_type`
# "ReduceOnFillNonBlock"; the PARENT carries neither key, but does carry
# `children_order_ids`. IBKR documents none of them.
_LIVE_BRACKET_CHILD_STATUS: dict[str, Any] = {
    "symbol": "CL",
    "side": "S",
    "total_size": "1.0",
    "size": "1.0",
    "cum_fill": "0",
    "order_type": "LIMIT",
    "tif": "GTC",
    "company_name": "Light Sweet Crude Oil",
    "currency": "USD",
    "limit_price": "90.50",
    "sec_type": "FUT",
    "order_status": "PreSubmitted",
    "order_description_with_contract": "Sell 1 CL Nov'26 Limit 90.50, GTC",
    "parent_order_id": "<parent>",
    "oca_group_id": "<parent>",
    "oca_group_type": "ReduceOnFillNonBlock",
}
_LIVE_BRACKET_PARENT_STATUS: dict[str, Any] = {
    "symbol": "CL",
    "side": "B",
    "total_size": "1.0",
    "size": "1.0",
    "cum_fill": "0",
    "order_type": "LIMIT",
    "tif": "GTC",
    "company_name": "Light Sweet Crude Oil",
    "currency": "USD",
    "limit_price": "88.50",
    "sec_type": "FUT",
    "order_status": "Submitted",
    "order_description_with_contract": "Buy 1 CL Nov'26 Limit 88.50, GTC",
    "children_order_ids": "<child>",
}


def _cancel_dialog_rows(client, status):
    """Drive the real reader and the real dialog; only the renderer is stubbed."""
    from ibkr_core_mcp.order_confirm import confirm_cancel_dialog

    with _patch.object(client, "get_order_status", return_value=status):
        details = client._cancel_dialog_details("1")
    with _patch("ibkr_core_mcp.order_confirm._show_confirm_dialog") as mock_show:
        confirm_cancel_dialog("1", "U1234567", details)
    return mock_show.call_args.kwargs["details"]


def test_cancelling_a_bracket_child_warns_that_the_linked_legs_go_too(client):
    """The dialog shows ONE order and the human approves ONE order, but cancelling a leg of
    an OCA group takes the group with it. The HELD case is the worse one: both children die
    while the parent stays working, so the position opens later with no protection and there
    is no moment at which the user could notice — the position did not exist when its
    protection was removed.

    `get_order_status` returns the membership and `_cancel_dialog_details` dropped it: core
    knew and did not say."""
    rows = _cancel_dialog_rows(client, _LIVE_BRACKET_CHILD_STATUS)
    warning = rows["⚠ Linked orders"]
    assert "ReduceOnFillNonBlock" in warning
    assert "WILL LIKELY CANCEL THE OTHER ORDERS" in warning
    # The measured harm, not a theory: cancelling ONE held child removed the sibling while
    # the parent stayed working, leaving a position that would open with no protection.
    assert "SIBLING" in warning
    assert "parent stayed working" in warning
    # Dated, and sourced since 2026-10-18: the TWS guide documents the group rule (a member the
    # client cancels takes the group; one the system cancels does not); the fields stay unnamed.
    assert "2026-09-22" in warning
    assert "TWS guide documents the group rule" in warning and "on no page" in warning


def test_cancelling_a_bracket_PARENT_warns_from_its_own_field_not_from_an_absent_one(client):
    """The asymmetry, and the thing not to over-claim. A parent carries NO `oca_group_id`, so
    no parent-side warning may be synthesised from it. The same live read shows a parent DOES
    carry `children_order_ids` — so the warning is made from a field that is present, saying
    what can be said from the data in hand."""
    rows = _cancel_dialog_rows(client, _LIVE_BRACKET_PARENT_STATUS)
    assert "⚠ Attached orders" in rows
    assert "child orders attached" in rows["⚠ Attached orders"]
    # Not the child's warning: a parent is not in an OCA group and must not claim to be.
    assert "⚠ Linked orders" not in rows


def test_the_cancel_dialog_shows_an_execution_attribute_IBKR_SENDS_BACK(client):
    """A1 site (b), the stronger form: not "the caller did not tell us" but "we knew and did
    not say". `get_order_status` returns `all_or_none` and `outside_rth`, and this reader
    built its display dict from eight named fields and dropped both.

    Measured live 2026-09-22 on a resting AAPL order: both present as real booleans. A
    FUTURE carries neither, because IBKR refuses All-or-None on futures outright — so an
    earlier pass that sampled only futures wrongly concluded the field does not exist.
    """
    status = dict(_LIVE_BRACKET_PARENT_STATUS, sec_type="STK", symbol="AAPL")
    status.pop("children_order_ids")
    status |= {"all_or_none": True, "outside_rth": True}
    rows = _cancel_dialog_rows(client, status)
    assert rows["All-or-None"] == "Yes"
    assert rows["Outside RTH"] == "Yes"


def test_the_cancel_dialog_stays_quiet_about_an_attribute_that_is_merely_DEFAULT(client):
    """The counter-case, and the reason the rule is "surface when TRUE" rather than "copy the
    field". Both attributes are effectively ALWAYS present on a stock — measured `False` on
    the live AAPL order — so copying them unconditionally would stamp "All-or-None: No" and
    "Outside RTH: No" on every cancel dialog. That is the noise claudia_ui gap #40 cleaned
    off this screen, and re-adding it would be a regression dressed as a feature."""
    status = dict(_LIVE_BRACKET_PARENT_STATUS, sec_type="STK", symbol="AAPL")
    status.pop("children_order_ids")
    status |= {"all_or_none": False, "outside_rth": False}
    rows = _cancel_dialog_rows(client, status)
    assert "All-or-None" not in rows
    assert "Outside RTH" not in rows


def test_an_unlinked_order_gets_no_linkage_warning_at_all(client):
    """The counter-case, and what makes the two tests above discriminating. A warning printed
    on every cancel is a warning read on none, and this dialog was cleaned up precisely to
    stop it carrying noise (claudia_ui gap #40)."""
    plain = {k: v for k, v in _LIVE_BRACKET_PARENT_STATUS.items() if k != "children_order_ids"}
    rows = _cancel_dialog_rows(client, plain)
    assert not [key for key in rows if str(key).startswith("⚠")], rows


# --- The opposite-side rule, enforced with the other structural rules ---------------------
# Found 2026-09-21 by asking which of `confirm_bracket_dialog`'s refusals `_bracket_tickets`
# does NOT repeat. The contract rule and H1 were both moved here precisely so a violating
# bracket is refused BEFORE Touch ID and so `get_bracket_preview` inherits the check; the
# side rules — the third and fourth members of the same class — were left behind in the
# dialog. Measured before the fix: a BUY parent + BUY child previewed clean and POSTed both
# tickets to the whatif, and on the place path Touch ID was taken and only THEN was the pair
# refused. A child on the parent's own side is the most direct form of the harm H1 exists to
# prevent: released, it OPENS exposure instead of closing it.
#
# `side` is required, not merely checked-when-stated, and that is not a departure from the
# `conid`/`quantity` convention but a consequence of it: those two are legitimately DERIVED
# from the parent, so an absence is normal. A child's side is the parent's INVERSE, which
# IBKR cannot derive and does not document deriving, and a parent's side is derivable from
# nothing at all. An absent side is a malformed ticket, not an inherited one.
# Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/bracket-orders-oca-groups.md


def test_place_bracket_refuses_a_child_on_the_PARENTS_OWN_SIDE_before_touch_id(client):
    """A same-side child does not close the position — released, it doubles it. Refused with
    the other structural rules, so the human is never fingerprinted for it."""
    parent, children = _bracket_pair()
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as mock_tid,
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog") as mock_dlg,
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(ValueError, match="opposite side"),
    ):
        client.place_bracket_and_confirm("U1234567", parent, [dict(children[0], side=parent["side"])])
    mock_tid.assert_not_called()
    mock_dlg.assert_not_called()
    mock_post.assert_not_called()


def test_bracket_preview_refuses_a_same_side_child_too(client):
    """The preview inherits the rule, as it does for the contract and for H1 — and the whatif
    would have priced it happily, being blind to the child (measured 2026-09-20)."""
    parent, children = _bracket_pair()
    with (
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(ValueError, match="opposite side"),
    ):
        client.get_bracket_preview("U1234567", parent, [dict(children[0], side=parent["side"])])
    mock_post.assert_not_called()


def test_place_bracket_refuses_a_parent_carrying_NO_side_before_touch_id(client):
    """Without the parent's side the opposite-side rule cannot be evaluated at all, so the
    pair is unverifiable rather than valid."""
    parent, children = _bracket_pair()
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as mock_tid,
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(ValueError, match="side"),
    ):
        client.place_bracket_and_confirm("U1234567", {k: v for k, v in parent.items() if k != "side"}, children)
    mock_tid.assert_not_called()
    mock_post.assert_not_called()


def test_bracket_tickets_refuses_a_child_carrying_NO_side(client):
    """Unlike `conid` and `quantity`, a side is not derived from the parent — it is the
    parent's inverse, which nothing downstream infers. An absence is a malformed ticket."""
    parent, children = _bracket_pair()
    with pytest.raises(ValueError, match="side"):
        client._bracket_tickets(parent, [{k: v for k, v in children[0].items() if k != "side"}])


def test_bracket_tickets_ACCEPTS_the_normal_opposite_side_pair_in_IBKRS_OWN_CASING(client):
    """The discriminating half. IBKR's own bracket example writes `"side": "Buy"` and
    `"Sell"` in mixed case, so a case-sensitive comparison would refuse every bracket built
    from the documented body.
    Source: https://www.interactivebrokers.com/docs/web-api/v1/endpoints/orders/bracket-orders-oca-groups.md
    """
    parent, children = _bracket_pair()
    tickets = client._bracket_tickets(
        dict(parent, side="Buy"),
        [dict(children[0], side="Sell")],
    )
    assert [t["side"] for t in tickets] == ["Buy", "Sell"], "the casing the caller sent must reach IBKR unchanged"


# --- the child's TIF: equal to or shorter than the parent's (IBKR's rule, 2026-10-18) ------
# TWS guide, Using the Orders Panel: "You must set the TIF for a child order equal to or shorter
# than that of the parent. Otherwise, the TIF of the parent order will override that of the
# child order." Refused before any gate rather than rewritten by IBKR after Gate 2.


def test_bracket_tickets_refuses_a_child_tif_longer_than_the_parents(client):
    """A GTC child on a DAY parent: IBKR would send it as DAY after the human approved GTC."""
    parent, children = _bracket_pair()
    with pytest.raises(ValueError, match="TIF"):
        client._bracket_tickets(dict(parent, tif="DAY"), [dict(children[0], tif="GTC")])


@pytest.mark.parametrize(
    "parent_tif, child_tif",
    [("GTC", "GTC"), ("GTC", "DAY"), ("DAY", "IOC"), ("DAY", "opg"), ("GTC", None)],
)
def test_bracket_tickets_accepts_a_child_tif_equal_shorter_or_absent(client, parent_tif, child_tif):
    """The discriminating half: a ceiling, not an equality — equal and shorter pass, the caller's
    casing is kept, and an absent child TIF (derived from the parent downstream) is no violation."""
    parent, children = _bracket_pair()
    child = (
        dict(children[0], tif=child_tif)
        if child_tif is not None
        else {k: v for k, v in children[0].items() if k != "tif"}
    )
    tickets = client._bracket_tickets(dict(parent, tif=parent_tif), [child])
    assert tickets[1].get("tif") == child_tif


def test_place_bracket_refuses_a_longer_child_tif_before_touch_id(client):
    """The refusal costs no fingerprint and no POST, like the side and contract rules."""
    parent, children = _bracket_pair()
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as mock_tid,
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(ValueError, match="TIF"),
    ):
        client.place_bracket_and_confirm("U1234567", dict(parent, tif="DAY"), [dict(children[0], tif="GTC")])
    mock_tid.assert_not_called()
    mock_post.assert_not_called()


# --- pair_bracket_response: which entry belongs to which ticket ---------------------------
# Three gaps found 2026-09-21, all live: nothing confirmed IBKR had ATTACHED the child,
# nothing asserted one entry per ticket, and the response order is not the submission order.

_PARENT_TICKET = {"cOID": "CLAUDIA-1", "conid": 1, "side": "SELL", "quantity": 1}
_CHILD_TICKET = {"parentId": "CLAUDIA-1", "conid": 1, "side": "BUY", "quantity": 1}
_PARENT_ENTRY = {"order_id": "900", "order_status": "Submitted", "local_order_id": "CLAUDIA-1"}
_CHILD_ENTRY = {"order_id": "901", "order_status": "PreSubmitted", "parent_order_id": "900"}


def test_pairing_matches_by_identifier_when_the_response_is_REVERSED():
    """The live shape. Both sends on 2026-09-21 returned [child, parent] for a [parent, child]
    submission, so index pairing would swap the legs — reading the parent's status off the
    child and vice versa."""
    from ibkr_core_mcp.client import pair_bracket_response

    paired = pair_bracket_response([_PARENT_TICKET, _CHILD_TICKET], [_CHILD_ENTRY, _PARENT_ENTRY])
    assert paired.ok, paired.problems
    assert paired.parent is _PARENT_ENTRY
    assert paired.children == (_CHILD_ENTRY,)


def test_pairing_reports_a_child_attached_to_SOMETHING_ELSE():
    """The catastrophic shape, and the one nothing checked: IBKR accepts the array but the
    child is not attached to our parent. It is then a live independent opposite-side order."""
    from ibkr_core_mcp.client import pair_bracket_response

    stray = dict(_CHILD_ENTRY, parent_order_id="777")
    paired = pair_bracket_response([_PARENT_TICKET, _CHILD_TICKET], [_PARENT_ENTRY, stray])
    assert not paired.ok
    assert any("not this parent" in p for p in paired.problems), paired.problems
    assert paired.children == ()


def test_pairing_reports_a_DROPPED_leg():
    """One entry per ticket was documented and never asserted."""
    from ibkr_core_mcp.client import pair_bracket_response

    paired = pair_bracket_response([_PARENT_TICKET, _CHILD_TICKET], [_PARENT_ENTRY])
    assert not paired.ok
    assert any("child ticket(s) submitted, 0 linked back" in p for p in paired.problems), paired.problems


def test_pairing_keeps_IBKRS_WORDS_for_a_refused_leg_the_M9_shape():
    """Measured live: a non-tick child came back as order_id '-1', order_status 'Failed', with
    the reason in `text` and NO parent_order_id — while the parent landed anyway. The pairing
    must surface that sentence, not drop the entry."""
    from ibkr_core_mcp.client import pair_bracket_response

    failed = {
        "order_id": "-1",
        "order_status": "Failed",
        "text": "The price 7330.10 does not conform to the minimum price variation of 0.25.",
    }
    inactive_parent = dict(_PARENT_ENTRY, order_status="Inactive")
    paired = pair_bracket_response([_PARENT_TICKET, _CHILD_TICKET], [failed, inactive_parent])
    assert not paired.ok
    assert paired.parent is inactive_parent
    assert paired.unmatched == (failed,)
    assert any("minimum price variation" in p for p in paired.problems), paired.problems


def test_pairing_reports_a_missing_parent_rather_than_guessing_one():
    from ibkr_core_mcp.client import pair_bracket_response

    paired = pair_bracket_response([_PARENT_TICKET, _CHILD_TICKET], [_CHILD_ENTRY])
    assert paired.parent is None
    assert any("cOID" in p for p in paired.problems), paired.problems


def test_pairing_does_NOT_claim_a_per_child_mapping():
    """IBKR echoes no identifier of ours on a child, so two children cannot be told apart in
    the response. `children` is a SET of entries, never a per-ticket list — the type itself
    has to refuse to imply otherwise."""
    from ibkr_core_mcp.client import pair_bracket_response

    kid2 = {"order_id": "902", "order_status": "PreSubmitted", "parent_order_id": "900"}
    paired = pair_bracket_response(
        [_PARENT_TICKET, _CHILD_TICKET, dict(_CHILD_TICKET)],
        [_PARENT_ENTRY, _CHILD_ENTRY, kid2],
    )
    assert paired.ok, paired.problems
    assert {id(c) for c in paired.children} == {id(_CHILD_ENTRY), id(kid2)}


def test_place_bracket_LOGS_a_response_that_does_not_pair(client, caplog):
    """The check must not be opt-in. A caller that never calls `pair_bracket_response` still
    leaves a record — and the bracket is NOT raised over, because the orders are already
    placed and throwing would destroy the only account of what happened."""
    import logging

    parent, children = _bracket_pair()
    stray = {"order_id": "901", "order_status": "PreSubmitted", "parent_order_id": "999"}
    landed = {"order_id": "900", "order_status": "Submitted", "local_order_id": "CLAUDIA-1"}
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog"),
        _patch.object(client._session, "post") as mock_post,
        caplog.at_level(logging.ERROR, logger="ibkr_core_mcp.client"),
    ):
        mock_post.return_value = _make_ok_response([landed, stray])
        result = client.place_bracket_and_confirm("U1234567", parent, children)
    assert result == [landed, stray], "IBKR's response must survive the check intact"
    assert any("not this parent" in r.getMessage() for r in caplog.records), caplog.text


def test_cancel_detail_shows_WHICH_STATE_the_order_is_in(client):
    """An `Inactive` order shows in the live book, presents as cancellable through both gates,
    and then answers HTTP 400 "OrderID ... doesn't exist" — observed live 2026-09-21, after the
    human had already authorised it. IBKR's own description names the order but not its state,
    which is the fact someone about to cancel most needs."""
    status = {
        "symbol": "ES",
        "order_status": "Inactive",
        "order_description_with_contract": "Sell 1 ES Dec18'26 Limit 8332.50, Day",
    }
    seen = {}
    with (
        _patch.object(client, "get_order_status", return_value=status),
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch(
            "ibkr_core_mcp.client.confirm_cancel_dialog",
            side_effect=lambda o_id, a, order=None: seen.update({"det": order}),
        ),
        _patch.object(client._session, "delete") as mock_del,
    ):
        mock_del.return_value = _make_ok_response({"msg": "Request was submitted"})
        client.cancel_order("U1234567", "9876543210")
    assert seen["det"]["_current_description"] == "Sell 1 ES Dec18'26 Limit 8332.50, Day (Inactive)"


def test_cancel_detail_does_not_append_an_EMPTY_state(client):
    """No status, no parenthesis — never a bare '()' where a fact should be."""
    status = {"symbol": "AAPL", "order_description_with_contract": "Sell 10 AAPL Limit 150.00, GTC"}
    seen = {}
    with (
        _patch.object(client, "get_order_status", return_value=status),
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch(
            "ibkr_core_mcp.client.confirm_cancel_dialog",
            side_effect=lambda o_id, a, order=None: seen.update({"det": order}),
        ),
        _patch.object(client._session, "delete") as mock_del,
    ):
        mock_del.return_value = _make_ok_response({"msg": "Request was submitted"})
        client.cancel_order("U1234567", "9876543210")
    assert seen["det"]["_current_description"] == "Sell 10 AAPL Limit 150.00, GTC"


def test_an_INACTIVE_order_is_NOT_filtered_out_of_the_live_book(client):
    """`Inactive` must stay visible, and this pins that against a plausible "fix".

    IBKR defines the status as covering two situations at once — "it is invalid or triggered
    an error" and "the order is to short shares but the order is being held while shares are
    being located" (tws-api order_submission). The second can still become working, so adding
    `Inactive` to `_TERMINAL_STATUSES` would hide a live order. The status alone cannot tell
    the two apart, which is exactly why the filter must not try.
    """
    rows = [
        {"orderId": 1, "status": "Inactive", "ticker": "ES", "side": "SELL", "totalSize": 1},
        {"orderId": 2, "status": "Filled", "ticker": "ES", "side": "BUY", "totalSize": 1},
        {"orderId": 3, "status": "Submitted", "ticker": "AAPL", "side": "BUY", "totalSize": 10},
    ]
    with _patch.object(client, "_read_live_orders", return_value=rows):
        live = client.get_live_orders()
    statuses = {o["status"] for o in live}
    assert "Inactive" in statuses, "an Inactive order can still become working — never filter it"
    assert "Filled" not in statuses, "a fill is an execution, not a live order"


def test_the_bracket_submission_pairing_stays_marked_unvalidated():
    """`pair_bracket_response` maps IBKR's *submission* response back onto the legs sent, and
    that response only exists when a real bracket is really placed. There is no `whatif`
    equivalent, and the placement path is gated behind Touch ID and a dialog precisely so no
    automated run can take it — so this is a **known and accepted** gap, not an oversight.

    Its sibling `get_bracket_preview` *is* live-verified (2026-09-21), which is exactly the
    risk: the two ship together, read alike, and only one has ever met the wire. The two other
    not-covered areas in `docs/audits/live-test-log.md` each carry a guard like this one; this
    one did not until 2026-09-21, which is the "a rule held on one path and not its twin"
    shape the 2.1.0 review was looking for.

    Three properties, each an unlock path rather than a prohibition:

    1. No live test references it. A live test that can only ever skip reads as coverage and
       is not — the failure that let a rewritten scraper test go unverified on 2026-07-30.
    2. No captured bracket *submission* shape. **If one appears, this test fails** — it means
       a real bracket was placed, and whoever captured it should validate the mapping against
       it rather than against responses written to match it.
    3. The live-test log still says so. If the note is deleted while the gap remains, the
       absence stops being recorded and silently reads as coverage.
    """
    import json
    import pathlib

    tests_dir = pathlib.Path(__file__).parent

    live = (tests_dir / "test_client_live.py").read_text()
    assert "pair_bracket_response" not in live, (
        "the live suite references pair_bracket_response, which cannot run without placing a "
        "real bracket order — a live test that always skips reads as coverage and is not. If a "
        "real placement was captured, validate the mapping against it and delete this test."
    )

    fixture = json.loads((tests_dir / "fixtures" / "ibkr_live_shapes.json").read_text())
    captured = sorted(k for k in fixture if "bracket" in k.lower() and "preview" not in k.lower())
    assert not captured, (
        f"a bracket submission response is now captured ({captured}) — a real bracket was "
        "placed. Validate pair_bracket_response against that capture, give it live coverage, "
        "and delete this test."
    )

    log = (tests_dir.parent / "docs" / "audits" / "live-test-log.md").read_text()
    heading = "## Deliberately not covered — bracket submission pairing (`pair_bracket_response`)"
    assert heading in log, (
        "docs/audits/live-test-log.md no longer records that bracket submission pairing is "
        "unvalidated, but nothing here shows it became validated. Either restore the section "
        "or close the gap for real."
    )


def test_every_public_name_in_client_py_is_exported_from_the_package():
    """`client.py`'s public module-level names must all be in `ibkr_core_mcp.__all__`.

    This rule is specific to `client.py` and the reason is structural, not stylistic.
    `indicators`, `analytics` and `pinescript` are exported as **module namespaces**, so
    `ibkr_core_mcp.indicators.rsi` reaches a public function that is deliberately not in
    `__all__` itself. `client` is not exported that way. So a public name in `client.py` is
    reachable from the package only if `__all__` carries it — otherwise a consumer must
    reach into the submodule, and CLAUDE.md's "`__init__.py` — Public API — import everything
    from here" is false for that name.

    It was false for two of the three, and both were introduced by 2.1.0:
    `pair_bracket_response` and `BracketPairing` were declared public, documented in
    `docs/api-reference.md` and `docs/consumers.md`, and absent from `__all__` — while
    `IBKRClient` beside them was exported. The same one-of-two-paths asymmetry this release
    was reviewed for, in the package's own front door.

    Deriving the list from the module rather than restating it is the point: a future public
    name in `client.py` joins this check automatically.
    """
    import ast
    import pathlib
    import sys

    import ibkr_core_mcp
    from ibkr_core_mcp.client import IBKRClient

    source = pathlib.Path(sys.modules[IBKRClient.__module__].__file__ or "")
    tree = ast.parse(source.read_text())
    public = [
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and not node.name.startswith("_")
    ]
    assert public, "found no public definitions in client.py — this guard is measuring nothing"

    missing = [name for name in public if name not in ibkr_core_mcp.__all__]
    assert not missing, (
        f"{missing} are public in client.py but absent from ibkr_core_mcp.__all__. `client` is "
        "not exported as a module namespace, so a consumer cannot reach them without importing "
        "the submodule. Export them or make them private."
    )
    for name in public:
        assert hasattr(ibkr_core_mcp, name), f"__all__ names {name!r} but it does not resolve"


# ── cancel_order's manualIndicator — CME Rule 536-B on the cancel (claudia_ui gap #7) ──
#
# IBKR's Cancel Order page lists `manualIndicator` as a query parameter "required when trading
# Futures and Futures Options contracts to remain in compliance with CME Group Rule 536-B", and
# says "Regardless of original submission, the cancellation must also include the
# manualIndicator tag". The caller states it, as it does on place and modify; the core sends
# exactly what it was told, and nothing when it was told nothing.


@contextmanager
def _cancel_through_open_gates(client):
    """Both gates pass and the DELETE answers; yields the DELETE mock."""
    with (
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_cancel_dialog"),
        _patch.object(client._session, "delete") as mock_del,
    ):
        mock_del.return_value = _make_ok_response({"msg": "Request was submitted"})
        yield mock_del


def _query(mock_del):
    """The query parameters of the one DELETE that was sent; None when it carried none."""
    mock_del.assert_called_once()
    return mock_del.call_args.kwargs.get("params")


def test_a_cancel_told_nothing_stays_the_bare_DELETE(client):
    """The default is the request five live futures cancels were accepted with: no query."""
    with _cancel_through_open_gates(client) as mock_del:
        client.cancel_order("U1234567", "9876543210", order_details={"ticker": "AAPL"})
    assert _query(mock_del) is None
    assert mock_del.call_args.args == ("https://localhost:5055/v1/api/iserver/account/U1234567/order/9876543210",)


@pytest.mark.parametrize(("stated", "sent"), [(True, "true"), (False, "false")], ids=["manual", "automated"])
def test_a_cancel_carries_the_manual_indicator_the_caller_states(client, stated, sent):
    """IBKR's own spelling — `?manualIndicator=true` — never Python's `True`."""
    with _cancel_through_open_gates(client) as mock_del:
        client.cancel_order("U1234567", "9876543210", order_details={"ticker": "ESZ6"}, manual_indicator=stated)
    assert _query(mock_del) == {"manualIndicator": sent}


@pytest.mark.parametrize("not_a_bool", ["false", "true", 1, 0, "yes"], ids=repr)
def test_a_manual_indicator_that_is_not_a_bool_is_refused_before_any_gate(client, not_a_bool):
    """A compliance tag is stated, never coerced: the string "false" is truthy, and would have
    been sent as `true`. Refused before Touch ID, so nothing is asked of the human and nothing
    reaches IBKR."""
    with (
        _patch("ibkr_core_mcp.client.require_touch_id") as touch_id,
        _patch("ibkr_core_mcp.client.confirm_cancel_dialog") as dialog,
        _patch.object(client._session, "delete") as mock_del,
        pytest.raises(OrderValidationError, match="manual_indicator"),
    ):
        client.cancel_order("U1234567", "9876543210", manual_indicator=not_a_bool)
    touch_id.assert_not_called()
    dialog.assert_not_called()
    mock_del.assert_not_called()


# ---------------------------------------------------------------------------
# Attach — ONE child to an order already working at IBKR (claudia_ui gap #36, design 2026-10-17)
# ---------------------------------------------------------------------------


def _working_parent_status(**over: Any) -> dict[str, Any]:
    """A parent as IBKR's order-status read reports it (field names measured 2026-09-22;
    `total_size` and the prices arrive as strings, `children_order_ids` is a string)."""
    status: dict[str, Any] = {
        "order_id": "123",
        "order_status": "Submitted",
        "conid": 265598,
        "side": "B",
        "total_size": "2",
        "order_type": "LIMIT",
        "limit_price": "150.0",
        "tif": "GTC",
        "symbol": "AAPL",
        "sec_type": "STK",
        "children_order_ids": "",
    }
    status.update(over)
    return status


def test_attach_refuses_a_parent_that_is_not_working_before_any_gate(client):
    """A filled, cancelled or inactive order cannot take a child; refused before Touch ID."""
    with (
        _patch.object(client, "get_order_status", return_value=_working_parent_status(order_status="Filled")),
        _patch("ibkr_core_mcp.client.require_touch_id") as touch,
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog") as dialog,
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(ValueError, match="not working"),
    ):
        client.attach_order_and_confirm("U1234567", "123", {"orderType": "STP", "price": 140.0})
    touch.assert_not_called()
    dialog.assert_not_called()
    mock_post.assert_not_called()


def test_attach_derives_contract_side_size_and_tif_from_ibkr_not_from_the_caller(client):
    """The caller's conid, side and quantity are overridden by the parent as IBKR holds it;
    an absent child TIF is the parent's, written as a literal."""
    with (
        _patch.object(client, "get_order_status", return_value=_working_parent_status()),
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"order_id": "124", "parent_order_id": "123"}])
        client.attach_order_and_confirm(
            "U1234567", "123", {"conid": 1, "side": "BUY", "quantity": 9, "orderType": "STP", "price": 140.0}
        )
    mock_post.assert_called_once()
    assert mock_post.call_args[0][0] == f"{client._base}/iserver/account/U1234567/orders"
    (ticket,) = mock_post.call_args.kwargs["json"]["orders"]
    assert (ticket["conid"], ticket["side"], ticket["quantity"], ticket["tif"]) == (265598, "SELL", 2, "GTC")
    assert ticket["parentId"] == "123" and "cOID" not in ticket and ticket["acctId"] == "U1234567"
    assert "ticker" not in ticket, "the contract on the wire is the conid"
    assert all(not k.startswith("_") for k in ticket), "display-only keys reached IBKR"


def test_attach_runs_touch_id_once_then_the_bracket_dialog_then_posts_one_ticket(client):
    """One Touch ID, the BRACKET dialog (never the single-order one), one POST."""
    seq: list[str] = []
    with (
        _patch.object(client, "get_order_status", return_value=_working_parent_status()),
        _patch("ibkr_core_mcp.client.require_touch_id", side_effect=lambda r: seq.append("touch")),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog", side_effect=lambda *a: seq.append("dialog")),
        _patch("ibkr_core_mcp.client.confirm_order_dialog", side_effect=lambda *a: seq.append("SINGLE-DIALOG")),
        _patch.object(client._session, "post") as mock_post,
    ):

        def _record_post(*_a: Any, **_k: Any) -> Any:
            seq.append("post")
            return _make_ok_response([{"order_id": "124", "parent_order_id": "123"}])

        mock_post.side_effect = _record_post
        client.attach_order_and_confirm("U1234567", "123", {"orderType": "LMT", "price": 170.0})
    assert seq == ["touch", "dialog", "post"]


def test_attach_shows_the_parent_as_working_at_ibkr_on_the_dialog(client):
    """The dialog's parent row says the parent is IBKR's, its state, and what it already carries.
    `children_order_ids` is SEMICOLON-separated (measured 2026-10-18 with two children); a
    comma-split counted two children as one."""
    with (
        _patch.object(
            client,
            "get_order_status",
            return_value=_working_parent_status(children_order_ids="130;131", company_name="APPLE INC", currency="USD"),
        ),
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog") as dialog,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"order_id": "124", "parent_order_id": "123"}])
        client.attach_order_and_confirm("U1234567", "123", {"orderType": "LMT", "price": 170.0})
    parent = dialog.call_args.args[0]
    assert parent["_working_at_ibkr"] == "order 123 · Submitted · 2 attached"
    # The company name and currency the cancel dialog derives from the same read (live
    # 2026-10-18 the parent's rows showed `F` and `7.39` with no name and no currency).
    assert (parent["_companyName"], parent["_currency"]) == ("APPLE INC", "USD")


def test_attach_gate_1_scope_names_the_kind_and_the_parent(client):
    """An authorization earned for an attach to one parent never covers a child of another,
    nor a bracket placed at entry: the kind and the parent's id are both in the scope."""
    scopes: list[str] = []

    def _grant(reason: str, scope: str, label: str) -> object:
        scopes.append(scope)
        return object()

    with (
        _patch.object(client, "get_order_status", return_value=_working_parent_status()),
        _patch("ibkr_core_mcp.client._authorize_order_write", side_effect=_grant),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"order_id": "124", "parent_order_id": "123"}])
        client.attach_order_and_confirm("U1234567", "123", {"orderType": "LMT", "price": 170.0})
    assert scopes[0].startswith("attach:U1234567:123:")


def test_attach_names_the_child_it_sends_on_gate_1_and_the_reply_dialogs(client):
    """The label every reply dialog of this write carries names the CHILD being sent, never the
    parent: a SELL stop attached to a BUY parent is "SELL 2 AAPL (attached to order 123)".
    Live 2026-10-18 the reply dialog for a SELL stop was titled with the parent's "BUY 1 F"."""
    seen: dict[str, str] = {}

    def _grant(reason: str, scope: str, label: str) -> object:
        seen.update(reason=reason, label=label)
        return object()

    with (
        _patch.object(client, "get_order_status", return_value=_working_parent_status()),
        _patch("ibkr_core_mcp.client._authorize_order_write", side_effect=_grant),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog"),
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"order_id": "124", "parent_order_id": "123"}])
        client.attach_order_and_confirm("U1234567", "123", {"orderType": "STP", "price": 140.0})
    assert seen["label"] == "SELL 2 AAPL (attached to order 123)"
    assert seen["reason"] == "attach SELL 2 AAPL to IBKR order 123 (BUY 2 AAPL)"


def test_attach_logs_a_response_that_does_not_report_the_link(client, caplog):
    """The one post-send check: the response entry's `parent_order_id` equals the parent, else
    the result is logged at ERROR and returned intact — never raised over (the order is placed
    by now) and never treated as success."""
    import logging

    with (
        _patch.object(client, "get_order_status", return_value=_working_parent_status()),
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog"),
        _patch.object(client._session, "post") as mock_post,
        caplog.at_level(logging.ERROR, logger="ibkr_core_mcp.client"),
    ):
        mock_post.return_value = _make_ok_response([{"order_id": "124"}])
        terminal = client.attach_order_and_confirm("U1234567", "123", {"orderType": "LMT", "price": 170.0})
    assert terminal == [{"order_id": "124"}]
    assert "not report the order attached to 123" in caplog.text


@pytest.mark.parametrize(
    ("entries", "expected"),
    [
        ([{"order_id": "9"}, {"order_id": "124", "parent_order_id": "123"}], "124"),
        ([{"order_id": "124", "parent_order_id": 123}], "124"),
        ([{"order_id": "124"}], None),
    ],
    ids=["second-entry", "numeric-link", "no-link"],
)
def test_attached_entry_finds_the_child_by_its_parent_link_whatever_the_order(entries, expected):
    """IBKR's response order is arbitrary (measured 2026-09-21/22): the link is found by the
    `parent_order_id` IBKR echoes, never by position."""
    from ibkr_core_mcp import attached_entry

    found = attached_entry("123", entries)
    assert (found or {}).get("order_id") == expected


# ---------------------------------------------------------------------------
# The attach dialog on a FUTURE names the contract (claudia_ui's feedback of 2026-11-25, A2)
# ---------------------------------------------------------------------------
# Seen live 2026-11-06 on one MES lot at 7,070.00: the Parent section showed no contract
# month, `1 (multiplier unknown)` and no notional, so with two months of one root working
# only the order id and the price told the two parents apart. Two facts close it. IBKR's own
# sentence for the order names the month, and it is in the read the attach already makes.
# The multiplier is not in that read; the host may state it for the child, and the ticket
# sent is the parent's contract by construction. A child that names another contract states
# it for that one, and lends the parent nothing.
#
# Scope, the operator's of 2026-12-06: a FUTURE parent only. The stock attach dialog was
# accepted live on 2026-10-18 and is not changed; an option parent goes with the options
# plan (the feedback's A, third row). Both are pinned below, so neither moves by accident.

_MES_SENTENCE = "Buy 1 MES Dec18'26 Limit 7070.00, Day"
_MES_STOP: dict[str, Any] = {"orderType": "STP", "price": 6999.25}
_MULTIPLIER_UNKNOWN_TOTAL = "— (contract multiplier unknown; not price × quantity)"


def _mes_parent_status(**over: Any) -> dict[str, Any]:
    """The MES parent of 2026-11-06 as the order-status read reports it (ClaudIA's capture,
    `attach-dialog-rows.txt` in its probe folder of 2026-11-23)."""
    fields: dict[str, Any] = {
        "sec_type": "FUT",
        "conid": 815824257,
        "symbol": "MES",
        "company_name": "Micro E-Mini S&P 500 Stock Price Index",
        "currency": "USD",
        "total_size": "1",
        "limit_price": "7070.00",
        "tif": "DAY",
        "order_description_with_contract": _MES_SENTENCE,
    }
    fields.update(over)
    return _working_parent_status(**fields)


def _attach_through_the_real_dialog(client, status: dict[str, Any], child: dict[str, Any]) -> dict[str, Any]:
    """One attach driven through the REAL `confirm_bracket_dialog`, only its renderer captured.

    Returns the dialog's rows, the one ticket posted and the Gate 1 scope, so a test can say
    what the human saw, what IBKR received and what the fingerprint covered — of one write.
    """
    scopes: list[str] = []

    def _grant(reason: str, scope: str, label: str) -> object:
        scopes.append(scope)
        return object()

    with (
        _patch.object(client, "get_order_status", return_value=status),
        _patch("ibkr_core_mcp.client._authorize_order_write", side_effect=_grant),
        _patch("ibkr_core_mcp.order_confirm._show_confirm_dialog") as show,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response([{"order_id": "124", "parent_order_id": "123"}])
        client.attach_order_and_confirm("U1234567", "123", child)
    (ticket,) = mock_post.call_args.kwargs["json"]["orders"]
    (scope,) = scopes
    return {"details": show.call_args.kwargs["details"], "ticket": ticket, "scope": scope}


def test_attach_on_a_future_shows_ibkrs_own_sentence_for_the_parent(client):
    """The month: IBKR's `order_description_with_contract`, with the order's state, under the
    label the cancel and modify dialogs already use for it — one label for one fact."""
    parent = _attach_through_the_real_dialog(client, _mes_parent_status(), dict(_MES_STOP))["details"]["Parent"]
    assert parent["Currently at IBKR"] == f"{_MES_SENTENCE} (Submitted)"
    assert parent["At IBKR"] == "order 123 · Submitted · 0 attached"


def test_attach_on_a_future_with_no_sentence_from_ibkr_shows_no_such_row(client):
    """An absent description is an absent row, as on a cancel: never the word `None`."""
    status = _mes_parent_status()
    del status["order_description_with_contract"]
    parent = _attach_through_the_real_dialog(client, status, dict(_MES_STOP))["details"]["Parent"]
    assert "Currently at IBKR" not in parent


def test_attach_on_a_future_takes_the_parents_multiplier_from_the_child(client):
    """The ticket sent IS the parent's contract (`_complete_child` derives its conid), so a
    multiplier the host states for a child that names no other contract is the parent's too:
    one MES lot at 7,070.00 reads ×5 and 35,350.00 USD in the Parent section, as on a bracket
    placed at entry. Beside IBKR's sentence, not instead of it: this is the whole screen a
    host that states the multiplier produces."""
    details = _attach_through_the_real_dialog(client, _mes_parent_status(), {**_MES_STOP, "_multiplier": 5})["details"]
    assert details["Parent"]["Quantity"] == "1 (×5 per contract)"
    assert details["Parent"]["Notional (est.)"] == "35,350.00 USD (×5 multiplier)"
    assert details["Parent"]["Currently at IBKR"] == f"{_MES_SENTENCE} (Submitted)"
    assert details["Stop loss"]["Quantity"] == "1 (×5 per contract)"


def test_attach_lends_the_parent_nothing_from_a_child_that_names_another_contract(client):
    """A child's conid is overridden and never sent (`_complete_child`), so a child naming
    another contract is not refused here as it is on a bracket placed at entry. What it
    states is then about that other contract: an ES multiplier of 50 on a child attached to
    an MES parent must not make the Parent section read ×50 and 353,500.00 USD under IBKR's
    record (the independent review of 2026-12-06). The parent stays unknown, as before this
    point; IBKR's sentence is IBKR's and stays."""
    child = {**_MES_STOP, "conid": 495512563, "_multiplier": 50}
    result = _attach_through_the_real_dialog(client, _mes_parent_status(), child)
    parent = result["details"]["Parent"]
    assert parent["Quantity"] == "1 (multiplier unknown)"
    assert parent["Notional (est.)"] == _MULTIPLIER_UNKNOWN_TOTAL
    assert parent["Currently at IBKR"] == f"{_MES_SENTENCE} (Submitted)"
    assert result["ticket"]["conid"] == 815824257


@pytest.mark.parametrize("named", [815824257, "815824257", None], ids=["number", "string", "none"])
def test_attach_lends_the_multiplier_of_a_child_that_names_the_parents_own_contract(client, named):
    """Only a STATED mismatch withholds it, the test `_bracket_tickets` applies to a bracket
    placed at entry: a child that names the parent's conid, as a number or as IBKR's string,
    or carries the key with nothing in it, states the multiplier for this contract."""
    child = {**_MES_STOP, "conid": named, "_multiplier": 5}
    parent = _attach_through_the_real_dialog(client, _mes_parent_status(), child)["details"]["Parent"]
    assert parent["Quantity"] == "1 (×5 per contract)"
    assert parent["Notional (est.)"] == "35,350.00 USD (×5 multiplier)"


def test_attach_takes_the_parents_sentence_from_ibkr_and_never_from_the_child(client):
    """The two rows that say what is at IBKR are IBKR's. A child carrying the parent-only
    display keys changes neither, shows them nowhere and sends them nowhere."""
    child = {**_MES_STOP, "_current_description": "HOST TEXT", "_working_at_ibkr": "HOST ROW"}
    result = _attach_through_the_real_dialog(client, _mes_parent_status(), child)
    assert result["details"]["Parent"]["Currently at IBKR"] == f"{_MES_SENTENCE} (Submitted)"
    assert result["details"]["Parent"]["At IBKR"] == "order 123 · Submitted · 0 attached"
    assert "HOST" not in json.dumps(result["details"], default=str)
    assert "HOST" not in json.dumps(result["ticket"], default=str)


def test_attach_on_a_future_without_a_stated_multiplier_still_says_unknown(client):
    """Nothing is guessed: with no `_multiplier` from the host both sections say so and no
    notional is printed — the screen seen live on 2026-11-06."""
    details = _attach_through_the_real_dialog(client, _mes_parent_status(), dict(_MES_STOP))["details"]
    assert details["Parent"]["Quantity"] == "1 (multiplier unknown)"
    assert details["Parent"]["Notional (est.)"] == _MULTIPLIER_UNKNOWN_TOTAL
    assert details["Stop loss"]["Quantity"] == "1 (multiplier unknown)"


def test_attach_believes_a_host_that_calls_the_multiplier_unknown(client):
    """A child carrying `_multiplier_unknown` beside a `_multiplier` contradicts itself, and
    the unknown wins for the parent — the rule `_order_rows` applies to its own total."""
    child = {**_MES_STOP, "_multiplier": 5, "_multiplier_unknown": True}
    parent = _attach_through_the_real_dialog(client, _mes_parent_status(), child)["details"]["Parent"]
    assert parent["Quantity"] == "1 (multiplier unknown)"
    assert parent["Notional (est.)"] == _MULTIPLIER_UNKNOWN_TOTAL


def test_attach_on_a_future_keeps_ibkrs_name_for_the_parent_and_the_hosts_for_the_child(client):
    """The parent's name is IBKR's and is not a gap to fill: a host's `_companyName` stays on
    the child's rows."""
    child = {**_MES_STOP, "_multiplier": 5, "_companyName": "MESZ6 · expires 2026-12-18"}
    details = _attach_through_the_real_dialog(client, _mes_parent_status(), child)["details"]
    assert details["Parent"]["Symbol"] == "MES — Micro E-Mini S&P 500 Stock Price Index"
    assert details["Stop loss"]["Symbol"] == "MES — MESZ6 · expires 2026-12-18"


def test_the_attach_dialogs_new_facts_reach_neither_the_wire_nor_the_gate_1_scope(client):
    """Display only. The ticket IBKR receives and the scope the fingerprint covers are the
    same with the host's multiplier as without it, and the same whatever IBKR's sentence
    says; the ticket carries neither a display key nor the sentence."""
    bare = _attach_through_the_real_dialog(client, _mes_parent_status(), dict(_MES_STOP))
    told = _attach_through_the_real_dialog(client, _mes_parent_status(), {**_MES_STOP, "_multiplier": 5})
    assert told["ticket"] == bare["ticket"]
    assert told["scope"] == bare["scope"]
    worded = _mes_parent_status(order_description_with_contract="Buy 1 MES Mar19'27 Limit 7070.00, Day")
    other = _attach_through_the_real_dialog(client, worded, dict(_MES_STOP))
    assert other["details"]["Parent"]["Currently at IBKR"] != bare["details"]["Parent"]["Currently at IBKR"]
    assert other["ticket"] == bare["ticket"]
    assert other["scope"] == bare["scope"]
    assert set(told["ticket"]) == {
        "conid", "side", "quantity", "orderType", "price", "tif", "parentId", "manualIndicator", "acctId",
    }  # fmt: skip
    assert _MES_SENTENCE not in json.dumps(told["ticket"])


def test_attach_on_a_stock_is_the_screen_accepted_live_and_gains_no_row(client):
    """Not this point's: the stock attach dialog (live 2026-10-18) names its contract by symbol
    and company, so IBKR's sentence is not added to it even when IBKR sends one."""
    status = _working_parent_status(
        company_name="APPLE INC", currency="USD", order_description_with_contract="Buy 2 AAPL Limit 150.00, GTC"
    )
    parent = _attach_through_the_real_dialog(client, status, {"orderType": "STP", "price": 140.0})["details"]["Parent"]
    assert set(parent) == {
        "Action", "Symbol", "Quantity", "Order Type", "Price", "TIF", "Notional (est.)", "At IBKR", "⚠ Partial fill",
    }  # fmt: skip


def test_attach_on_a_stock_ignores_a_multiplier_stated_for_the_child(client):
    """A stock has no contract multiplier: a host that states one for the child changes no
    row of the Parent section accepted live on 2026-10-18."""
    status = _working_parent_status(company_name="APPLE INC", currency="USD")
    stop = {"orderType": "STP", "price": 140.0}
    bare = _attach_through_the_real_dialog(client, status, dict(stop))["details"]["Parent"]
    told = _attach_through_the_real_dialog(client, status, {**stop, "_multiplier": 5})["details"]["Parent"]
    assert told == bare
    assert "×" not in told["Quantity"]


@pytest.mark.parametrize("sec_type", ["OPT", "FOP"])
def test_attach_on_an_option_parent_is_left_to_the_options_plan(client, sec_type):
    """Not this point's either (the feedback's A, third row): an option parent's rows, an
    equity option's and a futures option's alike, are as they were — no sentence row, and
    the multiplier unknown even when the host states one for the child. Pinned so that the
    options plan changes them on purpose."""
    option = {**_OPTION_STATUS, "sec_type": sec_type}
    status = _working_parent_status(**option, order_description_with_contract="Buy 10 AAPL Limit 2.50, Day")
    child = {"orderType": "STP", "price": 1.5, "_multiplier": 100}
    parent = _attach_through_the_real_dialog(client, status, child)["details"]["Parent"]
    assert "Currently at IBKR" not in parent
    assert parent["Quantity"] == "10 (multiplier unknown)"
    assert parent["Notional (est.)"] == _MULTIPLIER_UNKNOWN_TOTAL


def test_attach_reads_the_childs_multiplier_without_refusing_a_child_ahead_of_its_own_check(client):
    """A child that is no mapping at all is refused where it always was — `_complete_child`,
    with the `TypeError` of `dict(None)` — and not earlier with another error by the new read
    of its multiplier. Before any gate, and with nothing sent, either way."""
    with (
        _patch.object(client, "get_order_status", return_value=_mes_parent_status()),
        _patch("ibkr_core_mcp.client.require_touch_id") as touch,
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog") as dialog,
        _patch.object(client._session, "post") as mock_post,
        pytest.raises(TypeError),
    ):
        client.attach_order_and_confirm("U1234567", "123", None)
    touch.assert_not_called()
    dialog.assert_not_called()
    mock_post.assert_not_called()


def test_the_second_bar_refusal_names_who_refuses_and_who_returns():
    """Register F39: the refusal text, like the tool description, says that IBKR DOES return
    second bars and that this package is the one refusing them — never a passive "are refused"
    a model could pin on IBKR."""
    from ibkr_core_mcp.client import _bar_problem

    problem = _bar_problem("1S")
    assert problem is not None
    assert "this package does not offer second bars" in problem, problem
    assert "IBKR does return them" in problem, problem
    assert "stamps 60 seconds apart" in problem, problem
    assert "are not offered" not in problem and "are refused" not in problem, problem


def test_whole_or_fraction_shapes_a_quantity_as_ibkr_should_see_it():
    """One rule for the attach parent and the preview (register F37; review 2026-11-07): a whole
    number is an int whether it arrived as `10`, `10.0` or `"10"`; a fraction stays itself; an int
    never rounds through float; finiteness is the caller's refusal, not this function's."""
    from ibkr_core_mcp.client import _whole_or_fraction

    assert _whole_or_fraction(10) == 10 and isinstance(_whole_or_fraction(10), int)
    assert _whole_or_fraction(10.0) == 10 and isinstance(_whole_or_fraction(10.0), int)
    assert _whole_or_fraction("10") == 10 and isinstance(_whole_or_fraction("10"), int)
    assert _whole_or_fraction(1000.5) == 1000.5
    assert _whole_or_fraction("10.5") == 10.5
    assert _whole_or_fraction(2**53 + 1) == 2**53 + 1, "an int must not round through float"
    assert _whole_or_fraction(True) == 1, "a bool was always the number 1 here (int(True)); unchanged"


# ── The two session writes a client could make are deprecated: the owner is the one path (F45) ──


@pytest.mark.parametrize(
    ("method", "endpoint"),
    [("logout", "/logout"), ("reauthenticate", "/iserver/reauthenticate")],
)
def test_logout_and_reauthenticate_warn_of_their_deprecation_and_still_post(client, method, endpoint):
    """Register F45, step 2: the gateway session has one owner (`ibkr_core_mcp.gateway.session`),
    and a client method that ends or re-establishes the session is a second authority over it.
    Both methods stay until 3.0 and still send — a host that calls them is warned, not broken —
    and the warning names where the session writes live now."""
    with (
        pytest.warns(DeprecationWarning, match="ibkr_core_mcp.gateway.session") as warned,
        _patch.object(client._session, "post") as mock_post,
    ):
        mock_post.return_value = _make_ok_response({"status": True})
        getattr(client, method)()
    mock_post.assert_called_once()
    assert mock_post.call_args.args[0].endswith(endpoint)
    assert len(warned) == 1 and "3.0" in str(warned[0].message)


# ---------------------------------------------------------------------------
# A gated write is sent once (feedback A8 from the ClaudIA side; operator 2026-11-28)
# ---------------------------------------------------------------------------
#
# One Touch ID and one dialog authorise one request. `with_retry` sends a request again on a
# 429 and on a 503 with no text of IBKR's, and an empty 503 does not say whether IBKR took the
# order, so a second request can be a second order nobody authorised. Stand-ins only: the
# gateway below is a dict of queues, the gates are patched, `time.sleep` is replaced, and every
# id is invented.

_A8_ACCOUNT = "U1234567"
_A8_ORDER = {
    "conid": 265598,
    "side": "BUY",
    "quantity": 1,
    "orderType": "LMT",
    "price": 150.0,
    "tif": "DAY",
    "ticker": "AAPL",
    "cOID": "A8-INVENTED-1",
}
_A8_DONE = [{"order_id": "999", "order_status": "Submitted"}]
_A8_ASKED = [{"id": _RID_1, "message": ["An invented precaution."]}]
_A8_PLACE = f"/iserver/account/{_A8_ACCOUNT}/orders"
_A8_ONE_ORDER = f"/iserver/account/{_A8_ACCOUNT}/order/123"
_A8_REPLY = f"/iserver/reply/{_RID_1}"


def _wire(status: int, payload: Any = None) -> requests.Response:
    """A real `requests.Response`. `None` is an empty body, which does not decode as JSON."""
    resp = requests.Response()
    resp.status_code = status
    resp._content = b"" if payload is None else json.dumps(payload).encode()
    return resp


class _Gateway:
    """Answers each (method, path) from its own queue, in order, and records every request.

    A request nothing was queued for fails the test at once, so a write sent a third time
    cannot pass by meeting a default answer. An exception in a queue is raised in the
    response's place: a request that got no answer at all.
    """

    def __init__(self, base: str, answers: dict[tuple[str, str], list[Any]]) -> None:
        self.base = base
        self.answers = answers
        self.sent: list[tuple[str, str, Any]] = []

    def __call__(self, method: str) -> Any:
        def send(url: str, *args: Any, **kwargs: Any) -> requests.Response:
            path = url.removeprefix(self.base)
            self.sent.append((method, path, kwargs.get("json")))
            queue = self.answers.get((method, path))
            if not queue:
                raise AssertionError(f"nothing queued for {method} {path}")
            answer: requests.Response | BaseException = queue.pop(0)
            if isinstance(answer, BaseException):
                raise answer
            return answer

        return send

    def count(self, method: str, path: str) -> int:
        return sum(1 for m, p, _ in self.sent if (m, p) == (method, path))


@contextmanager
def _a8_gateway(client: Any, answers: dict[tuple[str, str], list[requests.Response]], *, reply_dialog: Any = None):
    """The client's session answered by `_Gateway`, both gates passing, no real sleep."""
    gateway = _Gateway(client._base, answers)
    with (
        _patch.object(client._session, "get", side_effect=gateway("GET")),
        _patch.object(client._session, "post", side_effect=gateway("POST")),
        _patch.object(client._session, "delete", side_effect=gateway("DELETE")),
        _patch("ibkr_core_mcp.client.require_touch_id"),
        _patch("ibkr_core_mcp.client.confirm_order_dialog"),
        _patch("ibkr_core_mcp.client.confirm_modify_dialog"),
        _patch("ibkr_core_mcp.client.confirm_cancel_dialog"),
        _patch("ibkr_core_mcp.client.confirm_bracket_dialog"),
        _patch("ibkr_core_mcp.client.confirm_reply_dialog", side_effect=reply_dialog),
        _patch("time.sleep"),
    ):
        yield gateway


# The seven sent-once requests: the write's own request, what IBKR answers it when it is taken,
# the answers that come before it, and the call that sends it. The eighth order-write request,
# the chain's decline, keeps its retries (the controls below).
_SENT_ONCE: dict[str, tuple[tuple[str, str], Any, dict[tuple[str, str], list[Any]], Any]] = {
    "place": (("POST", _A8_PLACE), _A8_DONE, {}, lambda c: c.place_order_and_confirm(_A8_ACCOUNT, dict(_A8_ORDER))),
    "modify": (
        ("POST", _A8_ONE_ORDER),
        _A8_DONE,
        {},
        # No quantity: H1's status read before the dialog has nothing to compare.
        lambda c: c.modify_order_and_confirm(
            _A8_ACCOUNT, "123", {"conid": 265598, "side": "BUY", "orderType": "LMT", "price": 151.0, "tif": "DAY"}
        ),
    ),
    "cancel": (
        ("DELETE", _A8_ONE_ORDER),
        {"msg": "Request was submitted"},
        {},
        lambda c: c.cancel_order(_A8_ACCOUNT, "123", order_details={"ticker": "AAPL"}),
    ),
    "reply": (("POST", _A8_REPLY), _A8_DONE, {}, lambda c: c.reply_order(_RID_1)),
    "chain-confirm": (
        ("POST", _A8_REPLY),
        _A8_DONE,
        {("POST", _A8_PLACE): [_A8_ASKED]},
        lambda c: c.place_order_and_confirm(_A8_ACCOUNT, dict(_A8_ORDER)),
    ),
    "bracket": (
        ("POST", _A8_PLACE),
        [{"order_id": "1"}, {"order_id": "2"}],
        {},
        lambda c: c.place_bracket_and_confirm(_A8_ACCOUNT, *_bracket_pair()),
    ),
    "attach": (
        ("POST", _A8_PLACE),
        [{"order_id": "124", "parent_order_id": "123"}],
        # Two reads of the parent: before the gates, and again after the dialog (S1, finding 4).
        {("GET", "/iserver/account/order/status/123"): [_working_parent_status(), _working_parent_status()]},
        lambda c: c.attach_order_and_confirm(_A8_ACCOUNT, "123", {"orderType": "STP", "price": 140.0}),
    ),
}


@pytest.mark.parametrize("status", [503, 429])
@pytest.mark.parametrize("site", sorted(_SENT_ONCE))
def test_a_gated_write_answered_an_empty_503_or_a_429_is_sent_once_and_raises(client, site, status):
    """After one Touch ID and one dialog the write's own request goes out once.

    The feedback's probe, on both cores: a placement answered an empty 503 and then accepted was
    sent twice and returned the accepted answer, with one Touch ID and one dialog. Now the first
    answer is raised, as `IBKRRateLimitError` with its status, and the request is not sent again.
    """
    write, accepted, before, send = _SENT_ONCE[site]
    answers = {key: [_wire(200, payload) for payload in queue] for key, queue in before.items()}
    answers[write] = [_wire(status), _wire(200, accepted)]
    outcome = None
    with _a8_gateway(client, answers) as gateway:
        try:
            send(client)
        except IBKRRateLimitError as exc:
            outcome = exc
    sent = gateway.count(*write)
    assert sent == 1, f"{site}: the write's own request was sent {sent} times after one Touch ID and one dialog"
    assert outcome is not None, f"{site}: the accepted answer of a second request was returned"
    assert outcome.status_code == status


def test_a_read_answered_an_empty_503_is_still_sent_again(client):
    """Control: a read keeps its retries — the 503 may be the gateway down for a moment."""
    answers = {("GET", "/portfolio/accounts"): [_wire(503), _wire(200, [])]}
    with _a8_gateway(client, answers) as gateway:
        assert client.get_accounts() == []
    assert gateway.count("GET", "/portfolio/accounts") == 2


def test_a_preview_answered_an_empty_503_is_still_sent_again(client):
    """Control: `whatif` simulates and never executes, so it keeps its retries."""
    whatif = f"/iserver/account/{_A8_ACCOUNT}/orders/whatif"
    answers = {("POST", whatif): [_wire(503), _wire(200, {"amount": {"total": "1.00"}})]}
    with _a8_gateway(client, answers) as gateway:
        client.get_order_preview(_A8_ACCOUNT, dict(_A8_ORDER))
    assert gateway.count("POST", whatif) == 2


def test_the_chains_decline_answered_an_empty_503_is_still_sent_again(client):
    """Control: the one order-write request that keeps its retries. A "no" can place, change
    or cancel nothing, and sent once, a declined question that meets an empty 503 stays
    unanswered at IBKR with nobody left to answer it: the chain raises next. The guard in
    `tests/security/test_order_write_boundary.py` names it as its one exemption."""
    answers = {
        ("POST", _A8_PLACE): [_wire(200, _A8_ASKED)],
        ("POST", _A8_REPLY): [_wire(503), _wire(200, {})],
    }
    with (
        _a8_gateway(client, answers, reply_dialog=HumanAuthError("declined")) as gateway,
        pytest.raises(ReplyNotConfirmedError),
    ):
        client.place_order_and_confirm(_A8_ACCOUNT, dict(_A8_ORDER))
    declines = [body for method, path, body in gateway.sent if (method, path) == ("POST", _A8_REPLY)]
    assert declines == [{"confirmed": False}, {"confirmed": False}]


def test_the_no_after_a_touch_id_not_passed_answered_an_empty_503_is_still_sent_again(client):
    """Control, feedback A3, from its independent review (its M3): when a question's own Touch ID
    is not passed, the no IBKR is answered is the same decline and keeps the same retries. Sent
    once, a no that met an empty 503 would leave the question unanswered, as above."""
    import time as _time

    from ibkr_core_mcp.human_auth import OrderWriteAuthorization

    run_out = OrderWriteAuthorization("place:x", "BUY 1 AAPL", granted_at=_time.monotonic() - 10_000.0, ttl_s=1.0)
    answers = {("POST", _A8_REPLY): [_wire(503), _wire(200, {})]}
    with (
        _a8_gateway(client, answers) as gateway,
        _patch("ibkr_core_mcp.client.require_touch_id", side_effect=HumanAuthError("Touch ID timed out after 60s")),
        pytest.raises(ReplyNotConfirmedError),
    ):
        client._resolve_one_reply(dict(_A8_ASKED[0]), authorization=run_out, scope="place:x")
    declines = [body for method, path, body in gateway.sent if (method, path) == ("POST", _A8_REPLY)]
    assert declines == [{"confirmed": False}, {"confirmed": False}]


# ---------------------------------------------------------------------------
# Attach: the parent is read AGAIN after the dialog (review of 2026-12-17, segment S1, finding 4)
# ---------------------------------------------------------------------------
#
# The parent was read once, before Touch ID, and never again. Touch ID and the dialog can take
# about two minutes between them: a parent cancelled, filled or cut from 5 to 1 in that time
# still had its child sent, after a dialog that had said "Submitted". The parent is now read a
# second time after the dialog, and the child goes out only when that read gives the parent the
# dialog showed. The operator's rule (2026-12-18): this is checked while the order is being
# placed; once the child is placed, a parent that changes is the trader's to manage.

_PARENT_STATUS = "/iserver/account/order/status/123"
_STOP_CHILD = {"orderType": "STP", "price": 140.0}


@contextmanager
def _attach_gateway(client: Any, first: dict[str, Any], second: Any):
    """The wire stand-in for ONE attach: `first` answers the read before the gates, `second`
    the read after the dialog (a dict is a 200 carrying it, an exception a read that got no
    answer). Touch ID and the dialog pass and are marked among the requests, so
    `_attach_order` gives one order of events."""
    again: Any = second if isinstance(second, requests.Response | BaseException) else _wire(200, second)
    answers = {
        ("GET", _PARENT_STATUS): [_wire(200, first), again],
        ("POST", _A8_PLACE): [_wire(200, [{"order_id": "124", "parent_order_id": "123"}])],
    }
    with _a8_gateway(client, answers) as gateway:

        def mark(gate: str) -> Any:
            def _passed(*_a: Any, **_k: Any) -> None:
                gateway.sent.append(("GATE", gate, None))

            return _passed

        with (
            _patch("ibkr_core_mcp.client.require_touch_id", side_effect=mark("touch id")),
            _patch("ibkr_core_mcp.client.confirm_bracket_dialog", side_effect=mark("dialog")),
        ):
            yield gateway


def _attach_order(gateway: Any) -> list[str]:
    """Every request and gate of the attach, in order, each as a few words."""
    words = {("GET", _PARENT_STATUS): "read the parent", ("POST", _A8_PLACE): "POST the child"}
    return [path if method == "GATE" else words[(method, path)] for method, path, _ in gateway.sent]


_BOTH_GATES_THEN_THE_SECOND_READ = ["read the parent", "touch id", "dialog", "read the parent"]


def test_attach_reads_the_parent_again_after_the_dialog_and_before_the_post(client):
    """An unchanged parent: read, Touch ID, dialog, read again, and only then the child."""
    with _attach_gateway(client, _working_parent_status(), _working_parent_status()) as gateway:
        client.attach_order_and_confirm(_A8_ACCOUNT, "123", dict(_STOP_CHILD))
    assert _attach_order(gateway) == [*_BOTH_GATES_THEN_THE_SECOND_READ, "POST the child"]
    (ticket,) = gateway.sent[-1][2]["orders"]
    assert (ticket["side"], ticket["quantity"], ticket["parentId"]) == ("SELL", 2, "123")


@pytest.mark.parametrize("state", ["Cancelled", "Filled", "Inactive", "PendingCancel"])
def test_attach_sends_nothing_when_the_parent_stopped_working_during_the_dialog(client, state):
    """The review's case: the first read says Submitted, the read after the dialog does not.
    Both gates were passed, so the refusal says the child was not sent, and names the state.
    `PendingCancel` is what a cancel made seconds earlier is most likely to read."""
    with (
        _attach_gateway(client, _working_parent_status(), _working_parent_status(order_status=state)) as gateway,
        pytest.raises(OrderValidationError, match=f"Order 123 is {state}, not working") as refused,
    ):
        client.attach_order_and_confirm(_A8_ACCOUNT, "123", dict(_STOP_CHILD))
    assert _attach_order(gateway) == _BOTH_GATES_THEN_THE_SECOND_READ, "the child reached IBKR"
    assert "read again after the confirmation" in str(refused.value)
    assert str(refused.value).endswith("The attached order was not sent.")


_STOP_LIMIT_PARENT = {"order_type": "STOP_LIMIT", "limit_price": "150.0", "stop_price": "149.0"}
_AT_IBKR = "at IBKR: order 123 · Submitted · 0 attached, now order 123 · "


@pytest.mark.parametrize(
    ("first", "change", "said"),
    [
        (_working_parent_status(), {"total_size": "1"}, "size: 2, now 1"),
        (_working_parent_status(), {"side": "S"}, "side: BUY, now SELL"),
        (_working_parent_status(), {"conid": 756733}, "contract: 265598, now 756733"),
        (_working_parent_status(), {"limit_price": "135.0"}, "price: 150.0, now 135.0"),
        (_working_parent_status(**_STOP_LIMIT_PARENT), {"stop_price": "148.0"}, "stop price: 149.0, now 148.0"),
        (_working_parent_status(), {"order_type": "STOP", "stop_price": "150.0"}, "order type: LMT, now STP"),
        (_working_parent_status(), {"order_type": "MARKET", "limit_price": ""}, "price: 150.0, now absent"),
        (_working_parent_status(), {"tif": "DAY"}, "time in force: GTC, now DAY"),
        (_working_parent_status(), {"children_order_ids": "130"}, _AT_IBKR + "Submitted · 1 attached"),
        (_working_parent_status(), {"order_status": "PreSubmitted"}, _AT_IBKR + "PreSubmitted · 0 attached"),
        (
            _mes_parent_status(),
            {"order_description_with_contract": "Buy 1 MES Mar19'27 Limit 7070.00, Day"},
            f"IBKR's description: {_MES_SENTENCE} (Submitted), now Buy 1 MES Mar19'27 Limit 7070.00, Day (Submitted)",
        ),
        (_working_parent_status(), {"company_name": "APPLE INC"}, "company name: absent, now APPLE INC"),
    ],
    ids=[
        "cut",
        "side",
        "contract",
        "price",
        "stop-price",
        "type",
        "price-gone",
        "tif",
        "another-child",
        "state-still-working",
        "futures-sentence",
        "a-fact-only-the-second-read-has",
    ],
)
def test_attach_sends_nothing_when_the_parent_changed_during_the_dialog(client, first, change, said):
    """The parent is still working and no longer reads as the dialog showed: its size cut (the
    review's "from 5 to 1"), its side, contract, a price, its type or time in force changed,
    another child attached meanwhile, its state moved, or IBKR's own sentence for a future
    changed. Each is named in the dialog's words, with both values."""
    with (
        _attach_gateway(client, first, {**first, **change}) as gateway,
        pytest.raises(OrderValidationError, match="no longer reads as the dialog showed") as refused,
    ):
        client.attach_order_and_confirm(_A8_ACCOUNT, "123", dict(_STOP_CHILD))
    assert _attach_order(gateway) == _BOTH_GATES_THEN_THE_SECOND_READ, "the child reached IBKR"
    assert said in str(refused.value)
    assert str(refused.value).endswith("The attached order was not sent.")


# A second read that fails, each way seen or possible: what it is answered, the cause the
# refusal keeps, and words of that cause the refusal repeats. Built when used, never shared.
_SECOND_READS_THAT_FAIL: dict[str, tuple[Any, type[BaseException], str]] = {
    "ibkrs-sentence": (
        lambda: _wire(503, {"error": "Order 123 is not found", "statusCode": 503}),
        IBKRRateLimitError,
        "Order 123 is not found",
    ),
    "not-signed-in": (lambda: _wire(401), IBKRAuthError, "401"),
    "no-answer": (
        lambda: requests.exceptions.ConnectionError("Connection refused"),
        requests.exceptions.ConnectionError,
        "Connection refused",
    ),
    "not-an-order-record": (lambda: _wire(200, []), AttributeError, "AttributeError"),
    "a-size-that-is-no-number": (
        lambda: _wire(200, _working_parent_status(total_size=[2])),
        TypeError,
        "TypeError",
    ),
}


@pytest.mark.parametrize("failure", sorted(_SECOND_READS_THAT_FAIL))
def test_attach_sends_nothing_when_the_parent_cannot_be_read_again(client, failure):
    """The read after the dialog fails: IBKR's own sentence for an order it no longer holds, a
    session no longer signed in, no answer at all (the gateway down or slow), or an answer that
    is not an order record. What cannot be read cannot be compared: nothing is sent, and the
    refusal is the package's own, with the read's error as its cause. So a host is never left to
    read a transport error out of an attach as "the order may have reached IBKR" when it is the
    read that failed (the review of this fix, its first finding)."""
    second, cause, said = _SECOND_READS_THAT_FAIL[failure]
    with (
        _attach_gateway(client, _working_parent_status(), second()) as gateway,
        pytest.raises(OrderValidationError, match="could not be read again after the confirmation") as refused,
    ):
        client.attach_order_and_confirm(_A8_ACCOUNT, "123", dict(_STOP_CHILD))
    assert _attach_order(gateway) == _BOTH_GATES_THEN_THE_SECOND_READ, "the child reached IBKR"
    assert type(refused.value.__cause__) is cause
    assert said in str(refused.value)
    assert str(refused.value).endswith("The attached order was not sent.")
