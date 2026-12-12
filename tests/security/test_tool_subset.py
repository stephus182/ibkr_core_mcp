"""Offered tools: a host can offer a subset of the 44, and a tool it does not offer never runs.

Gap 5 of the 2026-11-30 read (`docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`):
the brokerage tools and the web tools sit in one server, against the OWASP MCP Security Cheat
Sheet's "Separate sensitive servers (payment, auth, PII) from general-purpose ones". This is the
mechanism only. The operator's decision of 2026-12-01: every tool stays offered ("piece 3 is
only the mechanism, and ClaudIA keeps offering the web tools as today"), so the default is all 44
and `main()` passes nothing.

`ClaudeToolkit(…, tools=names)`: an unknown name raises `ConfigError` at construction; `.tools`
is the offered definitions, computed once; `execute()` refuses a name it does not offer
(`not_offered`, distinct from `unknown_tool`) before the schema and before review. The MCP
server lists the toolkit's offered tools and its two local ones. It still routes all 44 names to
`execute()`, and the SDK does not validate a name it did not list, so the restated invariant 11
is: with a subset, a routed name the server does not list reaches no handler.
"""

from __future__ import annotations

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
from ibkr_core_mcp.claude_tools import PUBLIC_TOOL_DEFINITIONS, TOOL_DEFINITIONS, ClaudeToolkit
from ibkr_core_mcp.exceptions import ConfigError
from ibkr_core_mcp.mcp_server import build_server

pytestmark = pytest.mark.security

#: A closed schema refuses this argument on every tool, so a call carrying it is malformed.
MALFORMED: dict[str, Any] = {"undeclared_argument": 1}


@pytest.fixture
def records(tmp_path) -> Callable[[], list[dict[str, Any]]]:
    """Point the audit record at this test's own file, and read it back."""
    path: Path = tmp_path / "audit.jsonl"
    audit.configure(path)
    return lambda: [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _toolkit(config, **kwargs):
    return ClaudeToolkit(MagicMock(), MagicMock(spec=GDriveCache), MagicMock(), config, **kwargs)


async def _list(server: Server) -> list[str]:
    result = await server.request_handlers[ListToolsRequest](ListToolsRequest(method="tools/list"))
    assert isinstance(result.root, ListToolsResult)
    return [t.name for t in result.root.tools]


async def _call(server: Server, name: str, arguments: dict[str, Any]) -> str:
    """Drive the real `tools/call` request handler, as a connected client would."""
    req = CallToolRequest(method="tools/call", params=CallToolRequestParams(name=name, arguments=arguments))
    result = await server.request_handlers[type(req)](req)
    assert isinstance(result.root, CallToolResult)
    block = result.root.content[0]
    assert isinstance(block, TextContent)
    return block.text


# ── Construction ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "names, unknown",
    [
        pytest.param({"no_such_tool"}, "no_such_tool", id="unknown"),
        pytest.param({"get_positions", "no_such_tool"}, "no_such_tool", id="unknown-among-known"),
        pytest.param({"Get_Positions"}, "Get_Positions", id="case-variant"),
        pytest.param({"add_price_alert"}, "add_price_alert", id="the-server's-own-tool"),
    ],
)
def test_construction_refuses_an_unknown_name(mock_config, names, unknown):
    with pytest.raises(ConfigError) as refused:
        _toolkit(mock_config, tools=names)
    assert str(refused.value).endswith(f": {unknown}"), str(refused.value)


def test_the_default_offers_every_tool_as_before(mock_config):
    for toolkit in (_toolkit(mock_config), _toolkit(mock_config, tools=None)):
        assert toolkit.tools == PUBLIC_TOOL_DEFINITIONS
        assert [t["name"] for t in toolkit.tools] == [t["name"] for t in TOOL_DEFINITIONS]


def test_tools_is_exactly_the_offered_set_in_definition_order(mock_config):
    toolkit = _toolkit(mock_config, tools={"fetch_page", "get_positions"})
    assert [t["name"] for t in toolkit.tools] == ["get_positions", "fetch_page"]
    by_name = {t["name"]: t for t in PUBLIC_TOOL_DEFINITIONS}
    assert all(t == by_name[t["name"]] for t in toolkit.tools)
    assert all("capabilities" not in t and "review" not in t for t in toolkit.tools)


def test_tools_is_computed_once_per_toolkit(mock_config):
    toolkit = _toolkit(mock_config, tools={"get_positions"})
    assert toolkit.tools is toolkit.tools


def test_an_empty_set_offers_nothing_and_never_falls_back_to_all(mock_config, records):
    toolkit = _toolkit(mock_config, tools=set())
    assert toolkit.tools == []
    with patch.object(toolkit, "_get_positions", return_value=("ran", None)) as handler:
        text, _ = toolkit.execute("get_positions", {})
    handler.assert_not_called()
    assert "not offered" in text
    assert [r["decision"] for r in records()] == ["not_offered"]


# ── execute() ─────────────────────────────────────────────────────────────────


def test_a_tool_not_offered_never_runs_and_is_recorded_not_offered(mock_config, records):
    toolkit = _toolkit(mock_config, tools={"get_positions"})
    with patch.object(toolkit, "_get_alerts", return_value=("ran", None)) as handler:
        text, fig = toolkit.execute("get_alerts", {})
    handler.assert_not_called()
    assert fig is None and "not offered" in text and text != "ran"
    (rec,) = records()
    assert (rec["decision"], rec["tool"], rec["actor"]) == ("not_offered", "get_alerts", "model")


def test_not_offered_is_checked_before_the_schema_and_before_review(mock_config, records):
    approver = MagicMock(return_value=True)
    toolkit = _toolkit(mock_config, tools={"get_positions"}, approver=approver)
    with patch.object(toolkit, "_delete_cache", return_value=("ran", None)) as handler:
        text, _ = toolkit.execute("delete_cache", MALFORMED)
    handler.assert_not_called()
    approver.assert_not_called()
    assert "not offered" in text
    assert [r["decision"] for r in records()] == ["not_offered"]


def test_an_unknown_name_is_still_unknown_tool_not_not_offered(mock_config, records):
    toolkit = _toolkit(mock_config, tools={"get_positions"})
    text, _ = toolkit.execute("no_such_tool", {})
    assert text == "Unknown tool: no_such_tool"
    assert [r["decision"] for r in records()] == ["unknown_tool"]


def test_an_offered_tool_runs(mock_config, records):
    toolkit = _toolkit(mock_config, tools={"get_positions"})
    with patch.object(toolkit, "_get_positions", return_value=("ran", None)) as handler:
        text, _ = toolkit.execute("get_positions", {})
    handler.assert_called_once_with({})
    assert text == "ran"
    assert [r["decision"] for r in records()] == ["executed"]


# ── The MCP server ────────────────────────────────────────────────────────────


async def test_the_server_lists_the_subset_and_its_two_local_tools(mock_config):
    server = build_server(_toolkit(mock_config, tools={"fetch_page", "get_positions"}), MagicMock())
    assert await _list(server) == ["get_positions", "fetch_page", "add_price_alert", "get_price_alerts"]


async def test_the_server_lists_all_46_by_default(mock_config):
    names = await _list(build_server(_toolkit(mock_config), MagicMock()))
    assert names == [t["name"] for t in TOOL_DEFINITIONS] + ["add_price_alert", "get_price_alerts"]


async def test_with_a_subset_a_routed_name_the_server_does_not_list_reaches_no_handler(mock_config, records):
    """Invariant 11, restated. The SDK validates only a tool it listed (`if validate_input and
    tool`), so a malformed call to an unlisted name is not refused by the SDK: it reaches
    `_dispatch`, which routes all 44 names to `execute()`, and `execute()` refuses it as not
    offered before its schema, its review or its handler. The decision is `not_offered`, not
    `invalid_input`, which shows the SDK did not validate it."""
    toolkit = _toolkit(mock_config, tools={"get_positions"})
    server = build_server(toolkit, MagicMock())
    with patch.object(toolkit, "_get_alerts", return_value=("ran", None)) as handler:
        text = await _call(server, "get_alerts", MALFORMED)
    handler.assert_not_called()
    assert "not offered" in text
    assert not text.startswith("Input validation error")
    assert [r["decision"] for r in records()] == ["not_offered"]
