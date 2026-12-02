"""Review before a tool runs: `delete_cache` waits for the host's approver; the other 45 tools are
low-risk, by name.

OWASP's AI Agent Security Cheat Sheet: "Only explicitly low-risk tools skip review", with review
enforced in the execution component, bound to the exact call, used once and failing closed.
OWASP's *A Practical Guide for Secure MCP Server Development* v1.0: an approval checkpoint for
high-risk actions, "deleting data". The operator's decision of 2026-12-01: review is required for
`delete_cache` alone. The alert writes ("a price notification is not an execution path"),
`sync_flex_trades` (no destination argument) and the web tools are low-risk by name.

The declaration is a `review` key beside `capabilities` on every definition. A definition without
it, or with any value but `"not_required"`, requires review: it fails closed. A toolkit built with
`approver=` calls it `approver(name, shown, actor)` with a copy of the validated arguments, and the
call runs only if it returns exactly `True`, with the arguments as validated, never with `shown`.
Nothing is stored, so the next call asks again. `execute(…, actor=…)` labels the caller, `model`
or `host`; the package does not verify it, so an approver must not treat `host` as authority.
"""

from __future__ import annotations

import ast
import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from mcp.server import Server
from mcp.types import (
    CallToolRequest,
    CallToolRequestParams,
    CallToolResult,
    ListToolsRequest,
    ListToolsResult,
    TextContent,
)

from ibkr_core_mcp import audit
from ibkr_core_mcp.cache import GDriveCache
from ibkr_core_mcp.claude_tools import PUBLIC_TOOL_DEFINITIONS, TOOL_DEFINITIONS, ClaudeToolkit, _requires_review
from ibkr_core_mcp.mcp_server import _ADD_ALERT_DEF, _ALL_TOOL_DEFS, _GET_ALERTS_DEF, _dispatch, build_server

from .structural import PACKAGE_DIR, callee_name, function_named

pytestmark = pytest.mark.security

#: Every tool that runs without review, written out by name (operator, 2026-12-01). Making a tool
#: low-risk is a decision, recorded in SECURITY.md § Capability declarations; the recipe is
#: docs/security-architecture.md § 10, "Make a tool low-risk".
LOW_RISK = frozenset(
    {
        "fetch_market_data",
        "check_cache",
        "list_cache",
        "get_account_summary",
        "get_positions",
        "get_trades",
        "sync_flex_archive",
        "import_flex_file",
        "check_flex_coverage",
        "verify_flex_import",
        "sync_flex_trades",
        "get_live_orders",
        "diagnose_orders",
        "get_ledger",
        "get_allocation",
        "get_pa_periods",
        "get_pa_performance",
        "get_pa_transactions",
        "get_contract_info",
        "get_option_chain",
        "run_scanner",
        "get_notifications",
        "add_indicators",
        "run_backtest",
        "generate_pinescript",
        "get_analytics",
        "preview_order",
        "get_pnl",
        "search_contract",
        "get_futures",
        "get_market_snapshot",
        "get_trading_schedule",
        "get_alerts",
        "create_price_alert",
        "delete_alert",
        "activate_alert",
        "modify_price_alert",
        "get_watchlists",
        "get_order_status",
        "firecrawl_search",
        "crawl_site",
        "search_site",
        "fetch_page",
        "add_price_alert",
        "get_price_alerts",
    }
)

DELETE_ARGS: dict[str, Any] = {"symbol": "AAPL", "timeframe": "1D", "period": "1Y", "end": "2026-05-22"}
ALERT_ARGS: dict[str, Any] = {"conid": 1, "symbol": "X", "threshold": 1.0, "direction": "above"}


@pytest.fixture
def records(tmp_path) -> Callable[[], list[dict[str, Any]]]:
    """Point the audit record at this test's own file, and read it back."""
    path: Path = tmp_path / "audit.jsonl"
    audit.configure(path)
    return lambda: [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _toolkit(config, approver=None):
    return ClaudeToolkit(MagicMock(), MagicMock(spec=GDriveCache), MagicMock(), config, approver=approver)


def _raises(*_: object) -> object:
    raise RuntimeError("the approver broke ?token=SECRET-IN-APPROVER")


async def _call(server: Server, name: str, arguments: dict[str, Any]) -> str:
    """Drive the real `tools/call` request handler, as a connected client would."""
    req = CallToolRequest(method="tools/call", params=CallToolRequestParams(name=name, arguments=arguments))
    result = await server.request_handlers[type(req)](req)
    assert isinstance(result.root, CallToolResult)
    block = result.root.content[0]
    assert isinstance(block, TextContent)
    return block.text


# ── The declaration ─────────────────────────────────────────────────────────────


def test_the_low_risk_set_is_the_one_written_out_by_name():
    assert len(LOW_RISK) == 45
    assert {t["name"] for t in _ALL_TOOL_DEFS if not _requires_review(t)} == LOW_RISK


def test_delete_cache_alone_requires_review():
    assert {t["name"] for t in _ALL_TOOL_DEFS if _requires_review(t)} == {"delete_cache"}


def test_every_definition_states_its_review_explicitly():
    """Fail-closed is the safety net, not the declaration: each of the 46 says which it is."""
    for tool in _ALL_TOOL_DEFS:
        assert tool.get("review") in ("required", "not_required"), tool["name"]


@pytest.mark.parametrize(
    "review",
    [pytest.param(None, id="absent"), "required", "no", "not required", "NOT_REQUIRED", "", True, False],
)
def test_a_definition_without_the_exact_low_risk_value_requires_review(review):
    definition: dict[str, Any] = {"name": "synthetic", "capabilities": frozenset({"READ_ONLY"})}
    if review is not None:
        definition["review"] = review
    assert _requires_review(definition) is True


def test_a_toolkit_tool_that_loses_its_declaration_is_refused(mock_config, records, monkeypatch):
    """The fail-closed rule end to end: `execute()` reads the declaration at call time."""
    definition = next(t for t in TOOL_DEFINITIONS if t["name"] == "get_positions")
    monkeypatch.delitem(definition, "review")
    toolkit = _toolkit(mock_config)
    with patch.object(toolkit, "_get_positions", return_value=("ran", None)) as handler:
        text, _ = toolkit.execute("get_positions", {})
    handler.assert_not_called()
    assert "refused" in text
    (rec,) = records()
    assert rec["decision"] == "review_no_approver"


# ── The approver ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "approver, decision",
    [
        pytest.param(None, "review_no_approver", id="not-set"),
        pytest.param(lambda *_: False, "review_denied", id="false"),
        pytest.param(lambda *_: 1, "review_error", id="one"),
        pytest.param(lambda *_: "yes", "review_error", id="yes"),
        pytest.param(lambda *_: None, "review_error", id="none"),
        pytest.param(_raises, "review_error", id="raises"),
    ],
)
def test_every_answer_but_true_refuses_and_runs_nothing(mock_config, records, approver, decision):
    toolkit = _toolkit(mock_config, approver)
    with patch.object(toolkit, "_delete_cache", return_value=("ran", None)) as handler:
        text, fig = toolkit.execute("delete_cache", DELETE_ARGS)
    handler.assert_not_called()
    toolkit._cache.delete.assert_not_called()
    assert fig is None and "refused" in text and text != "ran"
    (rec,) = records()
    assert rec["decision"] == decision and rec["tool"] == "delete_cache"
    assert "review" not in rec
    assert "SECRET" not in text and "SECRET" not in json.dumps(rec)


def test_a_raising_approver_is_recorded_with_its_type_only(mock_config, records):
    toolkit = _toolkit(mock_config, _raises)
    toolkit.execute("delete_cache", DELETE_ARGS)
    (rec,) = records()
    assert rec["decision"] == "review_error" and rec["outcome"] == "RuntimeError"


def test_true_runs_the_handler_once_with_the_arguments_it_was_shown(mock_config, records):
    seen: list[tuple[str, dict[str, Any], str]] = []

    def approver(name: str, shown: dict[str, Any], actor: str) -> bool:
        seen.append((name, copy.deepcopy(shown), actor))
        return True

    toolkit = _toolkit(mock_config, approver)
    with patch.object(toolkit, "_delete_cache", return_value=("ran", None)) as handler:
        text, _ = toolkit.execute("delete_cache", DELETE_ARGS)
    assert text == "ran"
    handler.assert_called_once()
    assert seen == [("delete_cache", DELETE_ARGS, "model")]
    assert handler.call_args.args[0] == seen[0][1]
    (rec,) = records()
    assert rec["decision"] == "executed" and rec["review"] == "approved"


def test_an_approver_that_changes_what_it_was_shown_does_not_change_what_runs(mock_config, records):
    def approver(name: str, shown: dict[str, Any], actor: str) -> bool:
        shown["symbol"] = "EVIL"
        shown["period"] = "5Y"
        return True

    toolkit = _toolkit(mock_config, approver)
    with patch.object(toolkit, "_delete_cache", return_value=("ran", None)) as handler:
        toolkit.execute("delete_cache", DELETE_ARGS)
    assert handler.call_args.args[0] == DELETE_ARGS


def test_nothing_is_stored_so_the_next_call_asks_again(mock_config, records):
    approver = MagicMock(side_effect=[True, False])
    toolkit = _toolkit(mock_config, approver)
    with patch.object(toolkit, "_delete_cache", return_value=("ran", None)) as handler:
        first, _ = toolkit.execute("delete_cache", DELETE_ARGS)
        second, _ = toolkit.execute("delete_cache", DELETE_ARGS)
    assert approver.call_count == 2
    assert first == "ran" and "refused" in second
    assert handler.call_count == 1
    assert [r["decision"] for r in records()] == ["executed", "review_denied"]


def test_a_low_risk_tool_never_asks_the_approver(mock_config, records):
    approver = MagicMock(return_value=False)
    toolkit = _toolkit(mock_config, approver)
    with patch.object(toolkit, "_get_positions", return_value=("ran", None)):
        text, _ = toolkit.execute("get_positions", {})
    assert text == "ran"
    approver.assert_not_called()
    (rec,) = records()
    assert rec["decision"] == "executed" and "review" not in rec


def test_a_call_that_fails_its_schema_never_reaches_the_approver(mock_config, records):
    approver = MagicMock(return_value=True)
    toolkit = _toolkit(mock_config, approver)
    text, _ = toolkit.execute("delete_cache", {"symbol": "AAPL"})
    assert text.startswith("Input validation error")
    approver.assert_not_called()


# ── The actor ───────────────────────────────────────────────────────────────────


def test_the_actor_reaches_the_approver_and_the_record(mock_config, records):
    approver = MagicMock(return_value=True)
    toolkit = _toolkit(mock_config, approver)
    with patch.object(toolkit, "_delete_cache", return_value=("ran", None)):
        toolkit.execute("delete_cache", DELETE_ARGS, actor="host")
    assert approver.call_args.args[2] == "host"
    (rec,) = records()
    assert rec["actor"] == "host"


def test_the_default_actor_is_the_model(mock_config, records):
    toolkit = _toolkit(mock_config)
    with patch.object(toolkit, "_get_positions", return_value=("ran", None)):
        toolkit.execute("get_positions", {})
    (rec,) = records()
    assert rec["actor"] == "model"


@pytest.mark.parametrize(
    "actor",
    ["admin-CANARY", "", "Model", "host ", "operator", None, ["model"], 1],
    ids=["unknown", "empty", "case", "padded", "operator", "none", "list", "int"],
)
def test_an_invalid_actor_is_refused_and_recorded_as_invalid(mock_config, records, actor):
    toolkit = _toolkit(mock_config, MagicMock(return_value=True))
    with patch.object(toolkit, "_get_positions", return_value=("ran", None)) as handler:
        text, _ = toolkit.execute("get_positions", {}, actor=actor)
    handler.assert_not_called()
    assert "refused" in text.lower()
    (rec,) = records()
    assert rec["actor"] == "invalid" and rec["decision"] == "refused_invalid_actor"
    assert "CANARY" not in json.dumps(rec) and "CANARY" not in text


def test_a_host_call_is_validated_like_a_model_call(mock_config, records):
    toolkit = _toolkit(mock_config)
    text, _ = toolkit.execute("fetch_page", {"url": 123}, actor="host")
    assert text.startswith("Input validation error")
    (rec,) = records()
    assert rec["actor"] == "host" and rec["decision"] == "invalid_input"


# ── What is published, and the MCP server ───────────────────────────────────────


def test_the_published_schemas_carry_no_review_key():
    assert all("review" not in t for t in PUBLIC_TOOL_DEFINITIONS)


async def test_the_mcp_tool_list_carries_no_review_key(mock_config):
    server = build_server(_toolkit(mock_config), MagicMock())
    req = ListToolsRequest(method="tools/list")
    result = await server.request_handlers[type(req)](req)
    assert isinstance(result.root, ListToolsResult)
    assert len(result.root.tools) == 46
    for tool in result.root.tools:
        dumped = tool.model_dump()
        assert "review" not in dumped and "review" not in (dumped.get("meta") or {}), tool.name
        assert "review" not in tool.inputSchema, tool.name


async def test_the_mcp_server_refuses_delete_cache(mock_config, records):
    """`main()` builds its toolkit with no approver; a toolkit built the same way refuses."""
    toolkit = _toolkit(mock_config)
    text = await _call(build_server(toolkit, MagicMock()), "delete_cache", DELETE_ARGS)
    assert "refused" in text
    toolkit._cache.check.assert_not_called()
    toolkit._cache.delete.assert_not_called()
    (rec,) = records()
    assert rec["decision"] == "review_no_approver"


def test_the_mcp_server_builds_its_toolkit_with_no_approver():
    """So the refusal above is what a client of the real server sees."""
    main = function_named((PACKAGE_DIR / "mcp_server.py").read_text(), "main")
    builds = [node for node in ast.walk(main) if isinstance(node, ast.Call) and callee_name(node) == "ClaudeToolkit"]
    assert len(builds) == 1
    assert [kw.arg for kw in builds[0].keywords] == []


def test_a_local_tool_whose_declaration_requires_review_is_refused(monkeypatch, records):
    monkeypatch.setitem(_ADD_ALERT_DEF, "review", "required")
    store = MagicMock()
    text = _dispatch("add_price_alert", dict(ALERT_ARGS), MagicMock(), store)
    store.add_alert.assert_not_called()
    assert "refused" in text
    (rec,) = records()
    assert rec["decision"] == "review_no_approver" and rec["tool"] == "add_price_alert"


def test_a_local_tool_that_loses_its_declaration_is_refused(monkeypatch, records):
    monkeypatch.delitem(_GET_ALERTS_DEF, "review")
    store = MagicMock()
    text = _dispatch("get_price_alerts", {}, MagicMock(), store)
    store.get_alerts.assert_not_called()
    assert "refused" in text


def test_the_local_tools_run_without_review_today(records):
    store = MagicMock()
    store.get_alerts.return_value = []
    assert _dispatch("get_price_alerts", {}, MagicMock(), store) == "No price alerts."
    (rec,) = records()
    assert rec["decision"] == "executed"
