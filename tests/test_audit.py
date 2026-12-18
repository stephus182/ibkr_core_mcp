"""Tests for `ibkr_core_mcp.audit` — the redacted, append-only record of every tool call and every
order and session write (MCP security checklist 8.1, 2026-11-09).

The record is evidence, not a gate: it never raises into the path it records, every string in it
has passed the package's one redaction (secret shapes, the home directory, account ids), nothing
of a response body is kept, and the file is the operator's alone (0600 in a 0700 directory).
"""

from __future__ import annotations

import json
import logging
import stat
import uuid
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from ibkr_core_mcp import audit
from ibkr_core_mcp.exceptions import ConfirmationDeclinedError, ConfirmationTimeoutError, HumanAuthError


def _lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()]


# ── The record ──────────────────────────────────────────────────────────────────


def test_a_record_is_one_json_line_with_the_fields(tmp_path):
    path = tmp_path / "logs" / "audit.jsonl"
    audit.configure(path)
    audit.record(
        "tool_call",
        actor="model",
        tool="get_positions",
        params={"page": 0},
        decision="executed",
        outcome="ok",
        summary="1234 chars",
        duration_ms=12,
    )
    (rec,) = _lines(path)
    assert rec["kind"] == "tool_call" and rec["tool"] == "get_positions" and rec["decision"] == "executed"
    assert rec["ts"].endswith("Z") and uuid.UUID(rec["id"])
    assert rec["actor"] == "model" and rec["outcome"] == "ok" and rec["duration_ms"] == 12
    assert rec["params"] == {"page": 0}
    assert rec["client"] == "unknown" and rec["agent"] == "unknown"


def test_params_are_redacted_capped_depth_limited_and_account_ids_masked(tmp_path, monkeypatch):
    """The 2026-09-14 objection to a parameter log — model-supplied URLs and paths in a channel
    `redact_error` does not cover — answered: every string passes the same patterns, the home
    directory collapses, an account id is masked, a value is capped, nesting is bounded."""
    monkeypatch.setenv("HOME", str(tmp_path))
    path = tmp_path / "audit.jsonl"
    audit.configure(path)
    audit.record(
        "tool_call",
        actor="model",
        tool="fetch_page",
        params={
            "url": "https://x.example/x?t=SECRET-FLEX-TOKEN&q=1",
            "path": f"{tmp_path}/.ibkr_core/flex/a.xml",
            "account_id": "U1234567",
            "header": "Authorization: Bearer fc-SECRETSECRETSECRET1234",
            "nested": {"d1": {"d2": {"d3": {"d4": "too deep"}}}},
            "long": "y" * 1000,
            "number": 3,
            "flag": True,
        },
        decision="executed",
    )
    (rec,) = _lines(path)
    text = json.dumps(rec)
    assert "SECRET" not in text
    assert str(tmp_path) not in text and "~/.ibkr_core/flex/a.xml" in text
    assert "U1234567" not in text and "U******" in text
    assert len(rec["params"]["long"]) <= 201
    assert rec["params"]["nested"]["d1"]["d2"]["d3"] == "…"
    assert rec["params"]["number"] == 3 and rec["params"]["flag"] is True


def test_the_file_is_0600_in_a_0700_directory(tmp_path):
    path = tmp_path / "private" / "audit.jsonl"
    audit.configure(path)
    audit.record("tool_call", actor="model", tool="t", decision="executed")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_an_existing_file_left_open_to_others_is_narrowed(tmp_path):
    path = tmp_path / "audit.jsonl"
    path.write_text("")
    path.chmod(0o644)
    audit.configure(path)
    audit.record("tool_call", actor="model", tool="t", decision="executed")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_the_record_rotates_once_at_the_size_cap(tmp_path, monkeypatch):
    """One backup, never unbounded growth: past the cap the file becomes `.1` and a new one starts."""
    monkeypatch.setattr(audit, "_MAX_BYTES", 300)
    path = tmp_path / "audit.jsonl"
    audit.configure(path)
    for i in range(6):
        audit.record("tool_call", actor="model", tool=f"tool{i}", decision="executed")
    backup = path.with_name("audit.jsonl.1")
    assert backup.exists() and _lines(backup)
    assert _lines(path)
    assert not path.with_name("audit.jsonl.2").exists()


def test_records_inside_one_call_share_its_correlation_id(tmp_path):
    path = tmp_path / "audit.jsonl"
    audit.configure(path)
    with audit.call() as call_id:
        audit.record("tool_call", actor="model", tool="t", decision="executed")
        audit.record("order_write", actor="operator", action="place_order", decision="sent")
    audit.record("tool_call", actor="model", tool="t", decision="executed")
    first, second, third = _lines(path)
    assert first["id"] == second["id"] == call_id
    assert third["id"] != call_id


def test_the_host_names_its_client_and_agent(tmp_path):
    path = tmp_path / "audit.jsonl"
    audit.configure(path)
    with audit.context(client="host 1.0", agent="model-x"):
        audit.record("tool_call", actor="model", tool="t", decision="executed")
    audit.record("tool_call", actor="model", tool="t", decision="executed")
    inside, outside = _lines(path)
    assert inside["client"] == "host 1.0" and inside["agent"] == "model-x"
    assert outside["client"] == "unknown" and outside["agent"] == "unknown"


def test_a_write_failure_is_one_redacted_warning_and_never_raises(tmp_path, monkeypatch, caplog):
    """Fail-open: the record is evidence, not a gate. The warning names the file with `~`, never
    the account name (the `collapse_home` inventory)."""
    monkeypatch.setenv("HOME", str(tmp_path))
    blocker = tmp_path / "blocker"
    blocker.write_text("")  # a file where the directory should be
    path = blocker / "audit.jsonl"
    audit.configure(path)
    with caplog.at_level(logging.WARNING, logger="ibkr_core_mcp.audit"):
        audit.record("tool_call", actor="model", tool="t", decision="executed")
        audit.record("tool_call", actor="model", tool="t", decision="executed")
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert str(tmp_path) not in warnings[0] and "~/blocker/audit.jsonl" in warnings[0]


def test_the_summary_is_a_count_never_the_text():
    assert audit.summary_of("a" * 300) == "300 chars"
    assert audit.summary_of("") == "0 chars"


def test_the_default_path_is_under_the_operator_directory():
    assert audit.default_path() == Path.home() / ".ibkr_core" / "audit.jsonl"


def test_call_arguments_are_summarised_to_what_an_order_record_needs():
    """An order dict keeps the fields a reader needs to recognise the order and the names of the
    rest; a list is its length; a scalar is itself (redacted later with every other string)."""
    order = {
        "conid": 265598,
        "side": "BUY",
        "quantity": 1,
        "orderType": "LMT",
        "price": 150.5,
        "tif": "DAY",
        "ticker": "AAPL",
        "acctId": "U1234567",
        "cOID": "x",
    }
    summarised = audit.summarise(("U1234567", order, [order, order]), {"manual_indicator": True})
    assert summarised["arg0"] == "U1234567"  # masked at record time
    assert summarised["arg1"] == {
        "conid": 265598,
        "side": "BUY",
        "quantity": 1,
        "orderType": "LMT",
        "price": 150.5,
        "tif": "DAY",
        "ticker": "AAPL",
        "keys": ["acctId", "cOID", "conid", "orderType", "price", "quantity", "side", "ticker", "tif"],
    }
    assert summarised["arg2"] == "2 items"
    assert summarised["manual_indicator"] is True


# ── The order writes record through the gates' own outcomes ─────────────────────


_ORDER = {"conid": 265598, "side": "BUY", "quantity": 1, "orderType": "MKT", "tif": "DAY", "ticker": "AAPL"}


def _order_records(path: Path) -> list[dict[str, Any]]:
    return [r for r in _lines(path) if r["kind"] == "order_write"]


def test_a_sent_order_write_records_sent_with_its_label_and_a_masked_account(client, tmp_path):
    path = tmp_path / "audit.jsonl"
    audit.configure(path)
    with (
        patch("ibkr_core_mcp.client.require_touch_id"),
        patch("ibkr_core_mcp.client.confirm_order_dialog"),
        patch.object(client, "_post", return_value=[{"order_id": "1"}]),
    ):
        client.place_order("U1234567", _ORDER)
    (rec,) = _order_records(path)
    assert rec["action"] == "place_order" and rec["decision"] == "sent" and rec["outcome"] == "ok"
    assert rec["actor"] == "operator"
    text = json.dumps(rec)
    assert "BUY" in text and "AAPL" in text and "U1234567" not in text and "U******" in text


def test_a_denied_gate_1_records_denied_and_nothing_was_sent(client, tmp_path):
    path = tmp_path / "audit.jsonl"
    audit.configure(path)
    with (
        patch("ibkr_core_mcp.client.require_touch_id", side_effect=HumanAuthError("denied")),
        patch.object(client, "_post") as post,
        pytest.raises(HumanAuthError),
    ):
        client.cancel_order("U1234567", "123")
    post.assert_not_called()
    (rec,) = _order_records(path)
    assert rec["action"] == "cancel_order" and rec["decision"] == "denied" and rec["outcome"] == "HumanAuthError"


@pytest.mark.parametrize(
    ("gated", "chain"),
    [
        (
            lambda c: c.place_order("U1234567", _ORDER),
            lambda c: c.place_order_and_confirm("U1234567", _ORDER),
        ),
        (
            lambda c: c.modify_order("U1234567", "123", _ORDER),
            lambda c: c.modify_order_and_confirm("U1234567", "123", _ORDER),
        ),
    ],
    ids=["place", "modify"],
)
def test_a_touch_id_refused_on_a_chain_entry_point_is_recorded_as_on_its_gated_method(client, tmp_path, gated, chain):
    """Review of 2026-12-17, segment S1, finding 1. `place_order_and_confirm` and
    `modify_order_and_confirm` ask for Touch ID themselves, once for the whole chain, before they
    enter the gated method that carries the record. Refused there, the write ended with no line.
    The record is the one the gated method writes for the same refusal: its own name, the order's
    fields, the account masked, `denied`. Compared with that record, not with a copy typed here."""
    records = []
    for label, call in (("gated", gated), ("chain", chain)):
        path = tmp_path / f"{label}.jsonl"
        audit.configure(path)
        with (
            patch("ibkr_core_mcp.client.require_touch_id", side_effect=HumanAuthError("denied")),
            patch.object(client, "_session") as session,
            pytest.raises(HumanAuthError),
        ):
            call(client)
        assert session.mock_calls == []  # nothing reached IBKR
        written = _order_records(path) if path.exists() else []
        assert len(written) == 1, f"{label}: {len(written)} order records for one refused Touch ID"
        records.append({key: written[0][key] for key in ("actor", "action", "decision", "outcome", "params")})
    on_the_gated_method, on_the_chain = records
    assert on_the_gated_method["decision"] == "denied"
    assert "U******" in json.dumps(on_the_gated_method) and "AAPL" in json.dumps(on_the_gated_method)
    assert on_the_chain == on_the_gated_method


@pytest.mark.parametrize(
    ("action", "chain"),
    [
        ("place_order", lambda c, body: c.place_order_and_confirm("U1234567", body)),
        ("modify_order", lambda c, body: c.modify_order_and_confirm("U1234567", "123", body)),
    ],
    ids=["place", "modify"],
)
def test_a_body_a_chain_entry_point_cannot_read_is_recorded_before_any_gate(client, tmp_path, action, chain):
    """A chain entry point reads the body for the Touch ID scope before it asks for Touch ID. A
    body that is not a mapping ends the write on that line: no gate was asked and nothing was
    sent. The record says `error` under the gated method's name. Called directly, that method
    files the same body under the same name and word; only the exception's type differs
    (`TypeError` there, raised on its own first read of the body)."""
    path = tmp_path / "audit.jsonl"
    audit.configure(path)
    with (
        patch("ibkr_core_mcp.client.require_touch_id") as touch_id,
        patch.object(client, "_session") as session,
        pytest.raises(AttributeError),
    ):
        chain(client, None)
    touch_id.assert_not_called()
    assert session.mock_calls == []  # nothing reached IBKR
    written = _order_records(path) if path.exists() else []
    assert [(r["action"], r["decision"], r["outcome"]) for r in written] == [(action, "error", "AttributeError")]


@pytest.mark.parametrize(
    ("action", "chain"),
    [
        ("place_order", lambda c: c.place_order_and_confirm("U1234567", _ORDER)),
        ("modify_order", lambda c: c.modify_order_and_confirm("U1234567", "123", _ORDER)),
    ],
    ids=["place", "modify"],
)
def test_a_write_sent_through_a_chain_entry_point_is_recorded_once(client, tmp_path, action, chain):
    """A chain entry point records only what ends before its gated method is entered. A write
    that goes on is recorded by that method, once. With `_audited_write` on the entry point as
    well, every order sent through it would be counted twice (measured 2026-12-17)."""
    path = tmp_path / "audit.jsonl"
    audit.configure(path)
    with (
        patch("ibkr_core_mcp.client.require_touch_id"),
        patch("ibkr_core_mcp.client.confirm_order_dialog"),
        patch("ibkr_core_mcp.client.confirm_modify_dialog"),
        patch.object(client, "get_order_status", return_value={"order_status": "Submitted"}),
        patch.object(client, "_post", return_value=[{"order_id": "1", "order_status": "Submitted"}]) as post,
    ):
        chain(client)
    post.assert_called_once()
    assert [(r["action"], r["decision"]) for r in _order_records(path)] == [(action, "sent")]


@pytest.mark.parametrize(
    ("action", "chain"),
    [
        ("place_order", lambda c: c.place_order_and_confirm("U1234567", _ORDER)),
        ("modify_order", lambda c: c.modify_order_and_confirm("U1234567", "123", _ORDER)),
    ],
    ids=["place", "modify"],
)
def test_a_write_declined_at_gate_2_through_a_chain_entry_point_is_recorded_once(client, tmp_path, action, chain):
    """The block on a chain entry point closes before its gated method is entered. Gate 2 is
    declined inside that method, which records it, once. With the gated call moved into the
    block the same refusal was written twice, and every other test stayed green (the independent
    review of 2026-12-17, F1): "recorded once" was held for a write that is sent, and for no
    other ending."""
    path = tmp_path / "audit.jsonl"
    audit.configure(path)
    declined = ConfirmationDeclinedError("Not sent — nothing reached IBKR.")
    with (
        patch("ibkr_core_mcp.client.require_touch_id"),
        patch("ibkr_core_mcp.client.confirm_order_dialog", side_effect=declined),
        patch("ibkr_core_mcp.client.confirm_modify_dialog", side_effect=declined),
        patch.object(client, "get_order_status", return_value={"order_status": "Submitted"}),
        patch.object(client, "_post") as post,
        pytest.raises(ConfirmationDeclinedError),
    ):
        chain(client)
    post.assert_not_called()
    assert [(r["action"], r["decision"]) for r in _order_records(path)] == [(action, "declined")]


def test_a_reply_whose_touch_id_is_not_passed_records_declined(client, tmp_path):
    """Feedback A3. Once a chain's authorization has run out, IBKR's question asks for Touch ID
    again; not passed, the question is answered no. The write had been posted when IBKR asked,
    so the record is `declined`, the word for every question answered no, and not Gate 1's
    `denied`, which a reader takes for "nothing was sent"."""
    import time

    from ibkr_core_mcp.human_auth import OrderWriteAuthorization

    path = tmp_path / "audit.jsonl"
    audit.configure(path)
    stale = OrderWriteAuthorization("place:x", "BUY 1 AAPL", granted_at=time.monotonic() - 10_000.0, ttl_s=1.0)
    with (
        patch("ibkr_core_mcp.client.require_touch_id", side_effect=HumanAuthError("Touch ID timed out after 60s")),
        patch("ibkr_core_mcp.client.confirm_reply_dialog"),
        patch.object(client, "_post"),
        pytest.raises(HumanAuthError),
    ):
        client._resolve_one_reply(
            {"id": "11111111-1111-4111-8111-111111111111", "message": ["x"]}, authorization=stale, scope="place:x"
        )
    (rec,) = _order_records(path)
    assert rec["action"] == "_resolve_one_reply"
    assert rec["decision"] == "declined" and rec["outcome"] == "ReplyNotConfirmedError"


@pytest.mark.parametrize(
    ("error", "decision"),
    [
        (ConfirmationDeclinedError("Not sent — nothing reached IBKR."), "declined"),
        (ConfirmationTimeoutError("timed out"), "timed_out"),
    ],
    ids=["declined", "timed-out"],
)
def test_a_gate_2_outcome_records_its_own_decision(client, tmp_path, error, decision):
    path = tmp_path / "audit.jsonl"
    audit.configure(path)
    with (
        patch("ibkr_core_mcp.client.require_touch_id"),
        patch("ibkr_core_mcp.client.confirm_order_dialog", side_effect=error),
        patch.object(client, "_post") as post,
        pytest.raises(HumanAuthError),
    ):
        client.place_order("U1234567", _ORDER)
    post.assert_not_called()
    (rec,) = _order_records(path)
    assert rec["decision"] == decision and rec["outcome"] == type(error).__name__


def test_a_gate_2_that_cannot_be_started_records_error_and_nothing_was_sent(client, tmp_path):
    """Feedback A6. Touch ID passed, then the dialog could not be started: Gate 2 ended with no
    human decision. The record is `error`, its outcome the type, never Gate 1's `denied`, which
    says Touch ID was not passed. The real dialog code runs, its process start failing under both
    macOS renderers, on whatever machine runs the test."""
    import subprocess
    import sys

    path = tmp_path / "audit.jsonl"
    audit.configure(path)
    with (
        patch("ibkr_core_mcp.client.require_touch_id") as touch_id,
        patch.object(sys, "platform", "darwin"),
        patch.object(subprocess, "run", side_effect=FileNotFoundError(2, "No such file or directory")) as started,
        patch.object(client, "_session") as session,
        pytest.raises(HumanAuthError, match="Confirmation dialog failed") as caught,
    ):
        client.cancel_order("U1234567", "123", order_details={"ticker": "AAPL", "side": "BUY", "quantity": 1})
    touch_id.assert_called_once()
    assert started.call_count == 2  # the AppKit process, then osascript's: neither started
    assert session.mock_calls == []  # nothing reached IBKR
    (rec,) = _order_records(path)
    assert rec["action"] == "cancel_order"
    assert (rec["decision"], rec["outcome"]) == ("error", "ConfirmationFailedError")
    from ibkr_core_mcp.exceptions import ConfirmationFailedError

    assert type(caught.value) is ConfirmationFailedError


def test_a_refused_order_records_refused(client, tmp_path):
    """A refusal before any gate — an invalid identifier — is `refused`, not `error`."""
    from ibkr_core_mcp.exceptions import ConfigError

    path = tmp_path / "audit.jsonl"
    audit.configure(path)
    with patch.object(client, "_post") as post, pytest.raises(ConfigError):
        client.cancel_order("not an account", "123")
    post.assert_not_called()
    (rec,) = _order_records(path)
    assert rec["decision"] == "refused" and rec["outcome"] == "ConfigError"


def test_an_attach_refused_after_both_gates_records_refused(client, tmp_path):
    """Review of 2026-12-17, segment S1, finding 4. The parent is read again after the dialog;
    a parent cancelled meanwhile ends the write with nothing sent. The record says `refused`,
    the library's own word, and never `sent`, `denied` or `declined`: both gates were passed."""
    from ibkr_core_mcp.exceptions import OrderValidationError

    working = {
        "order_status": "Submitted",
        "side": "B",
        "total_size": "1",
        "conid": 265598,
        "order_type": "LIMIT",
        "limit_price": "150.0",
        "tif": "DAY",
        "symbol": "AAPL",
    }
    path = tmp_path / "audit.jsonl"
    audit.configure(path)
    with (
        patch.object(client, "get_order_status", side_effect=[working, {**working, "order_status": "Cancelled"}]),
        patch("ibkr_core_mcp.client.require_touch_id") as touch_id,
        patch("ibkr_core_mcp.client.confirm_bracket_dialog") as dialog,
        patch.object(client, "_post") as post,
        pytest.raises(OrderValidationError),
    ):
        client.attach_order_and_confirm("U1234567", "123", {"orderType": "STP", "price": 140.0})
    touch_id.assert_called_once()
    dialog.assert_called_once()
    post.assert_not_called()
    (rec,) = _order_records(path)
    assert rec["action"] == "attach_order_and_confirm"
    assert (rec["decision"], rec["outcome"]) == ("refused", "OrderValidationError")
