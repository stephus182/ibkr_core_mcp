"""Security constitution §11 — on the MCP transport, an argument set that fails a tool's
`inputSchema` never reaches a handler.

The property holds because `mcp_server.build_server` registers `handle_call_tool` through the
SDK's `@server.call_tool(validate_input=True)`, which runs
`jsonschema.validate(arguments, tool.inputSchema)` before calling the handler (mcp 1.29.0,
`mcp/server/lowlevel/server.py`). `True` is also the SDK's default, and until 2026-09-14 that
default was the whole of the guarantee: nothing in this package said so, and no test sent a
malformed argument. That matters because `mcp` is the one dependency with a hard ceiling —
2.0 removed the decorator this handler is registered with (`pyproject.toml`) — so a port could
drop the check while every existing MCP test, all of which send well-formed arguments, stayed
green.

OWASP, *A Practical Guide for Secure MCP Server Development* v1.0 §3: "Define and enforce JSON
Schemas for every tool's inputs (from the model) and outputs (back to the model). Reject any
request that doesn't match the expected schema." The applicability decision is
docs/audits/owasp-mcp-guide-applicability-2026-09-14.md.

**Both paths since 2.2.0.** Until then the Anthropic-API path (`ClaudeToolkit.execute`) had no
schema step: handlers coerced what they read, and a host such as ClaudIA could hand a handler
arguments the MCP server would have refused. `execute()` now validates against the same
schemas with a validator built the way the SDK builds one, refuses with the SDK's own text, and
records the refusal as `invalid_input` (MCP specification, "Servers MUST: Validate all tool
inputs"). The second half of this file holds that path; the MCP server still validates first,
so a call over MCP is checked twice.
"""

from __future__ import annotations

import ast
import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from mcp.server import Server
from mcp.types import CallToolRequest, CallToolRequestParams, CallToolResult, TextContent

from ibkr_core_mcp.claude_tools import PUBLIC_TOOL_DEFINITIONS
from ibkr_core_mcp.mcp_server import _ALL_TOOL_DEFS, _EXISTING_TOOL_NAMES, build_server

from .structural import PACKAGE_DIR, callee_name, function_named, keyword_literal_lines, package_sources
from .test_tool_schema_strictness import _toolkit_handlers

pytestmark = pytest.mark.security

#: One malformed argument set per rejection the schemas are supposed to make, over both a
#: toolkit tool and a server-local one.
MALFORMED = [
    pytest.param("fetch_page", {"url": 123}, id="wrong-type"),
    pytest.param("fetch_page", {}, id="missing-required"),
    pytest.param(
        "add_price_alert",
        {"conid": 1, "symbol": "X", "threshold": 1.0, "direction": "sideways"},
        id="enum-violation",
    ),
    pytest.param(
        "add_price_alert",
        {"conid": "one", "symbol": "X", "threshold": 1.0, "direction": "above"},
        id="wrong-type-server-local",
    ),
    # An argument the schema does not declare, beside arguments that are all valid: refused
    # since 2026-11-30, when every schema was closed with `additionalProperties: false`
    # (`test_tool_schema_strictness.py`). One case per shape the definitions are written in:
    # a toolkit tool with properties, one that declares none, and a server-local one.
    pytest.param(
        "fetch_page",
        {"url": "https://example.com/", "also_fetch": "https://example.org/"},
        id="undeclared-argument",
    ),
    pytest.param("get_positions", {"account": "all"}, id="undeclared-argument-no-properties"),
    pytest.param(
        "get_price_alerts",
        {"active_only": True, "symbol": "X"},
        id="undeclared-argument-server-local",
    ),
]


async def _call(server: Server, name: str, arguments: dict[str, Any]) -> CallToolResult:
    """Drive the real `tools/call` request handler, as a connected client would."""
    req = CallToolRequest(method="tools/call", params=CallToolRequestParams(name=name, arguments=arguments))
    result = await server.request_handlers[type(req)](req)
    assert isinstance(result.root, CallToolResult)
    return result.root


def _text(result: CallToolResult) -> str:
    block = result.content[0]
    assert isinstance(block, TextContent)
    return block.text


@pytest.fixture
def server():
    """A real server over mock collaborators.

    `_dispatch` is the single funnel every tool call passes through after validation, and it
    is patched in each test below, so nothing behind it runs and neither the toolkit nor the
    store needs to be real. The mock offers every tool, as `main()`'s toolkit does: since 2.2.0
    the server lists the names in `toolkit.tools`, and a bare mock's would name none.
    """
    toolkit = MagicMock()
    toolkit.tools = PUBLIC_TOOL_DEFINITIONS
    return build_server(toolkit, MagicMock())


@pytest.mark.parametrize("name, arguments", MALFORMED)
async def test_a_malformed_argument_set_is_rejected_before_any_handler_runs(server, name, arguments):
    with patch("ibkr_core_mcp.mcp_server._dispatch") as dispatch:
        result = await _call(server, name, arguments)
    assert result.isError is True
    assert _text(result).startswith("Input validation error"), _text(result)
    dispatch.assert_not_called()


async def test_a_well_formed_argument_set_reaches_the_handler(server):
    with patch("ibkr_core_mcp.mcp_server._dispatch", return_value="ran") as dispatch:
        result = await _call(server, "fetch_page", {"url": "https://example.com/"})
    assert result.isError is not True
    assert _text(result) == "ran"
    assert dispatch.call_args.args[:2] == ("fetch_page", {"url": "https://example.com/"})


def test_every_name_the_dispatcher_routes_is_a_listed_tool():
    """The SDK validates only `if validate_input and tool`, and `tool` is None for any name
    `tools/list` did not return — it logs "not listed, no validation will be performed" and
    calls the handler anyway (mcp 1.29.0, server.py). So the property above rests on a second
    fact: every name `_dispatch` can route is a listed tool. Invariant 3 holds that for the
    toolkit's 44; this holds it for the two the server adds itself.

    The names are compared in `_dispatch` or in a helper of this module it calls — since
    2026-11-09 the two local tools live in `_local_tool`, so `_dispatch` can record each call's
    audit entry once around them — and the probe follows those calls, so a routed name cannot
    hide one function deeper."""
    source = (PACKAGE_DIR / "mcp_server.py").read_text()
    module_functions = {fn.name for fn in ast.walk(ast.parse(source)) if isinstance(fn, ast.FunctionDef)}
    dispatch = function_named(source, "_dispatch")
    helpers = {
        name
        for node in ast.walk(dispatch)
        if isinstance(node, ast.Call) and (name := callee_name(node)) in module_functions
    }
    routed: set[str] = set()
    for fn_name in ("_dispatch", *sorted(helpers)):
        for node in ast.walk(function_named(source, fn_name)):
            if not (isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == "name"):
                continue
            if not isinstance(node.ops[0], ast.Eq):
                continue
            target = node.comparators[0]
            if isinstance(target, ast.Constant) and isinstance(target.value, str):
                routed.add(target.value)
    listed = {str(t["name"]) for t in _ALL_TOOL_DEFS}
    assert routed, "the dispatch-name probe found no routed names to check"
    assert routed <= listed, sorted(routed - listed)
    assert listed >= _EXISTING_TOOL_NAMES


def test_nothing_in_the_package_opts_out_of_input_validation():
    """Contributor rule 12, as a test rather than a review comment. Structural rather than
    behavioural so it fires on a new registration site that nothing calls yet."""
    offenders = {
        str(path.relative_to(PACKAGE_DIR)): lines
        for path, source in package_sources()
        if (lines := keyword_literal_lines(source, "validate_input", False))
    }
    assert not offenders, offenders


# ── The Anthropic-API path: `ClaudeToolkit.execute` validates too (2.2.0) ──────


#: The malformed sets above whose tool is one of the toolkit's. The other three name the
#: server's two local tools, which `execute()` does not serve: it answers them `unknown_tool`.
TOOLKIT_MALFORMED = [case for case in MALFORMED if case.values[0] in _EXISTING_TOOL_NAMES]
LOCAL_MALFORMED = [case for case in MALFORMED if case.values[0] not in _EXISTING_TOOL_NAMES]

#: ClaudIA's own calls into the toolkit, read in its code on 2026-12-01: the startup Flex sync
#: and coverage check (`claudia/panel_app.py`, through `record_and_execute`), the chart button
#: with every period and bar it offers (`claudia/panel_chart.py`), and the ledger read behind
#: ClaudIA's `get_live_pnl` (`claudia/execution_listener.py`, a model call). The chart also
#: offers bar "30m", which the core's handler already refused before this check (IBKR's step
#: is "30min"), so it is left out: a ClaudIA defect, not a shape this check must admit.
CLAUDIA_CALLS = [
    pytest.param("sync_flex_trades", {}, id="startup-sync"),
    pytest.param("check_flex_coverage", {}, id="startup-coverage"),
    pytest.param("get_ledger", {}, id="live-pnl-ledger"),
    *(
        pytest.param("fetch_market_data", {"symbol": "AAPL", "period": period, "bar": bar}, id=f"chart-{period}-{bar}")
        for period in ("1m", "3m", "6m", "1y", "2y")
        for bar in ("1d", "1h")
    ),
]

#: Tool name -> the toolkit method `execute()` dispatches it to, read from `execute()` itself.
_HANDLERS = _toolkit_handlers((PACKAGE_DIR / "claude_tools.py").read_text())


def _records(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.fixture
def toolkit(mock_config):
    from ibkr_core_mcp.claude_tools import ClaudeToolkit

    return ClaudeToolkit(MagicMock(), MagicMock(), MagicMock(), mock_config)


@contextmanager
def _canary(toolkit: Any, name: str) -> Iterator[MagicMock]:
    """The tool's handler replaced by one that only says it ran."""
    with patch.object(toolkit, _HANDLERS[name], return_value=("ran", None)) as handler:
        yield handler


def test_four_of_the_malformed_sets_are_the_toolkits_and_three_the_servers_own():
    assert len(TOOLKIT_MALFORMED) == 4
    assert {case.values[0] for case in LOCAL_MALFORMED} == {"add_price_alert", "get_price_alerts"}
    assert len(LOCAL_MALFORMED) == 3


@pytest.mark.parametrize("name, arguments", TOOLKIT_MALFORMED)
def test_execute_refuses_a_malformed_argument_set_before_any_handler_runs(toolkit, tmp_path, name, arguments):
    with _canary(toolkit, name) as handler:
        text, fig = toolkit.execute(name, arguments)
    handler.assert_not_called()
    assert text.startswith("Input validation error: "), text
    assert fig is None
    (rec,) = _records(tmp_path / "audit.jsonl")
    assert rec["tool"] == name and rec["decision"] == "invalid_input", rec


@pytest.mark.parametrize("name, arguments", TOOLKIT_MALFORMED)
async def test_execute_refuses_with_the_text_the_mcp_server_refuses_with(server, toolkit, name, arguments):
    """One refusal, one sentence, whichever path the call came by: the SDK's own text."""
    with patch("ibkr_core_mcp.mcp_server._dispatch") as dispatch:
        over_mcp = _text(await _call(server, name, arguments))
    dispatch.assert_not_called()
    with _canary(toolkit, name):
        direct, _ = toolkit.execute(name, arguments)
    assert direct == over_mcp


@pytest.mark.parametrize("name, arguments", LOCAL_MALFORMED)
def test_execute_answers_the_servers_own_tools_unknown(toolkit, tmp_path, name, arguments):
    text, _ = toolkit.execute(name, arguments)
    assert text.startswith("Unknown tool: "), text
    (rec,) = _records(tmp_path / "audit.jsonl")
    assert rec["decision"] == "unknown_tool"


def test_execute_runs_a_well_formed_argument_set(toolkit, tmp_path):
    arguments = {"url": "https://example.com/"}
    with _canary(toolkit, "fetch_page") as handler:
        text, _ = toolkit.execute("fetch_page", arguments)
    assert text == "ran"
    handler.assert_called_once_with(arguments)
    (rec,) = _records(tmp_path / "audit.jsonl")
    assert rec["decision"] == "executed"


def test_every_toolkit_tool_has_one_validator_over_its_own_schema():
    """Built once at import, the way the MCP SDK builds one: `validator_for(schema)(schema)`,
    no format checker. Each schema is itself a valid schema of its draft."""
    from jsonschema.validators import validator_for

    from ibkr_core_mcp.claude_tools import _INPUT_VALIDATORS, TOOL_DEFINITIONS

    assert set(_INPUT_VALIDATORS) == {t["name"] for t in TOOL_DEFINITIONS}
    for tool in TOOL_DEFINITIONS:
        validator = _INPUT_VALIDATORS[str(tool["name"])]
        assert validator.schema is tool["input_schema"], tool["name"]
        assert validator.format_checker is None, tool["name"]
        validator_for(tool["input_schema"]).check_schema(tool["input_schema"])


@pytest.mark.parametrize("name, arguments", CLAUDIA_CALLS)
def test_claudias_own_call_shapes_reach_the_handler(toolkit, name, arguments):
    with _canary(toolkit, name) as handler:
        text, _ = toolkit.execute(name, arguments)
    assert text == "ran", text
    handler.assert_called_once_with(arguments)


# ── Guards on the guards ───────────────────────────────────────────────────────


@pytest.mark.parametrize("name, arguments", MALFORMED)
async def test_the_probe_sees_each_malformed_set_reach_the_handler_when_validation_is_off(name, arguments):
    """Prove every case above can fail. The same request against the same server, with only
    the call handler re-registered to opt out of validation, reaches the handler with the bad
    arguments — so each parametrised case is asserting something that is not true by default.
    (Re-registering overwrites `request_handlers[CallToolRequest]`; the production `list_tools`
    handler stays, which is what makes the tool schemas visible to the SDK at all.)"""
    server = build_server(MagicMock(), MagicMock())
    reached: list[tuple[str, dict[str, Any]]] = []

    async def unvalidated(tool: str, arguments_: dict[str, Any] | None) -> list[TextContent]:
        reached.append((tool, arguments_ or {}))
        return [TextContent(type="text", text="reached")]

    server.call_tool(validate_input=False)(unvalidated)

    result = await _call(server, name, arguments)

    assert result.isError is not True
    assert reached == [(name, arguments)]


def test_the_opt_out_probe_sees_the_keyword():
    snippet = "@server.call_tool(validate_input=False)\nasync def h(n, a):\n    return []\n"
    assert keyword_literal_lines(snippet, "validate_input", False) == [1]
    assert keyword_literal_lines("server.call_tool()(h)\n", "validate_input", False) == []
