"""The tool-call limit: 60 calls a minute per toolkit, its own tools and the server's two together.

The MCP specification (2026-07-28, Tools § Security Considerations): "Servers **MUST**: … Rate
limit tool invocations". The operator's decision of 2026-12-01: 60 a minute, one budget for a
toolkit and the MCP server's two local tools, refused at once and never waited for, because a wait
inside a tool call holds the whole MCP server (measured that day). `rate_limiter.TOOL_CALL_LIMIT`
and `TOOL_CALL_WINDOW_S` are the one place to change it, with SECURITY.md's sentence, which
`test_documented_controls.py` reads.

A call the limit admits is counted, whatever happens to it next; a call it refuses is not, so a
burst of refusals never pushes the next admission back.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from ibkr_core_mcp import audit
from ibkr_core_mcp.cache import GDriveCache
from ibkr_core_mcp.claude_tools import ClaudeToolkit
from ibkr_core_mcp.mcp_server import _dispatch
from ibkr_core_mcp.rate_limiter import TOOL_CALL_LIMIT, TOOL_CALL_WINDOW_S, ToolCallLimit

pytestmark = pytest.mark.security


class FakeClock:
    """A monotonic clock that moves only when a test moves it."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def records(tmp_path) -> Callable[[], list[dict[str, Any]]]:
    """Point the audit record at this test's own file, and read it back."""
    path: Path = tmp_path / "audit.jsonl"
    audit.configure(path)
    return lambda: [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    """Any sleep fails the test: the limit refuses, it never waits."""

    def refuse(seconds: float) -> None:
        raise AssertionError(f"the tool-call limit slept {seconds} s")

    monkeypatch.setattr(time, "sleep", refuse)


def _toolkit(config, clock):
    toolkit = ClaudeToolkit(MagicMock(), MagicMock(spec=GDriveCache), MagicMock(), config)
    toolkit._call_limit = ToolCallLimit(clock=clock)
    return toolkit


def _is_refusal(text: str) -> bool:
    """The limit's own refusal, not merely some text other than the canary's."""
    return "60 tool calls in 60 seconds" in text and "Nothing ran" in text


def _fill(toolkit, count: int) -> None:
    """Spend `count` of the budget on calls that reach a canary handler."""
    with patch.object(toolkit, "_get_positions", return_value=("ran", None)):
        for _ in range(count):
            assert toolkit.execute("get_positions", {})[0] == "ran"


def test_the_limit_is_60_calls_a_minute():
    assert (TOOL_CALL_LIMIT, TOOL_CALL_WINDOW_S) == (60, 60.0)


def test_60_calls_pass_and_the_61st_is_refused_at_once(mock_config, clock, records):
    toolkit = _toolkit(mock_config, clock)
    with patch.object(toolkit, "_get_positions", return_value=("ran", None)) as handler:
        texts = [toolkit.execute("get_positions", {})[0] for _ in range(61)]
    assert texts[:60] == ["ran"] * 60
    assert handler.call_count == 60
    refusal = texts[60]
    assert "60 tool calls in 60 seconds" in refusal and "wait" in refusal.lower() and "Nothing ran" in refusal


def test_a_refused_call_never_runs_its_handler(mock_config, clock, records):
    toolkit = _toolkit(mock_config, clock)
    _fill(toolkit, 60)
    with patch.object(toolkit, "_get_alerts", return_value=("ran", None)) as handler:
        text, fig = toolkit.execute("get_alerts", {})
    handler.assert_not_called()
    assert fig is None and _is_refusal(text)


def test_a_refused_call_does_not_extend_the_window(mock_config, clock, records):
    toolkit = _toolkit(mock_config, clock)
    _fill(toolkit, 1)  # the oldest admitted call, at t
    clock.now += 30.0
    _fill(toolkit, 59)  # the other 59, at t + 30
    clock.now += 29.0
    for _ in range(100):  # a burst of refusals at t + 59
        assert _is_refusal(toolkit.execute("get_positions", {})[0])
    clock.now += 1.0  # t + 60: the oldest admitted call leaves the window
    _fill(toolkit, 1)
    assert _is_refusal(toolkit.execute("get_positions", {})[0])  # full again
    clock.now += 30.0  # t + 90: the 59 leave
    _fill(toolkit, 59)


def test_an_admitted_call_is_counted_whatever_happens_to_it_next(mock_config, clock, records):
    """§ 5 of the plan: the count comes before the unknown name, the offer, the schema and review."""
    toolkit = _toolkit(mock_config, clock)
    for _ in range(20):
        toolkit.execute("no_such_tool", {})
    for _ in range(20):
        toolkit.execute("get_positions", {"undeclared_argument": 1})
    for _ in range(19):
        toolkit.execute("delete_cache", {"symbol": "AAPL", "timeframe": "1D", "period": "1Y", "end": "2026-05-22"})
    _fill(toolkit, 1)
    assert _is_refusal(toolkit.execute("get_positions", {})[0])
    decisions = [r["decision"] for r in records()]
    assert decisions[:59] == ["unknown_tool"] * 20 + ["invalid_input"] * 20 + ["review_no_approver"] * 19
    assert decisions[59:] == ["executed", "rate_limited"]


def test_an_invalid_actor_is_refused_before_it_is_counted(mock_config, clock, records):
    toolkit = _toolkit(mock_config, clock)
    for _ in range(100):
        toolkit.execute("get_positions", {}, actor="admin")
    _fill(toolkit, 60)


def test_the_local_tools_share_the_budget(mock_config, clock, records):
    toolkit = _toolkit(mock_config, clock)
    store = MagicMock()
    _fill(toolkit, 30)
    with patch("ibkr_core_mcp.mcp_server._local_tool", return_value="ran") as local:
        for _ in range(30):
            assert _dispatch("get_price_alerts", {}, toolkit, store) == "ran"
        assert local.call_count == 30
        refused_locally = _dispatch("get_price_alerts", {}, toolkit, store)
        assert local.call_count == 30
    assert _is_refusal(refused_locally)
    with patch.object(toolkit, "_get_positions", return_value=("ran", None)) as handler:
        refused_in_toolkit, _ = toolkit.execute("get_positions", {})
    handler.assert_not_called()
    assert refused_in_toolkit == refused_locally


def test_each_toolkit_has_its_own_budget(mock_config, clock, records):
    first, second = _toolkit(mock_config, clock), _toolkit(mock_config, clock)
    _fill(first, 60)
    assert _is_refusal(first.execute("get_positions", {})[0])
    _fill(second, 60)


def test_a_toolkit_built_as_hosts_build_it_has_the_limit(mock_config, records):
    """No test seam: the counter a host gets is the one with the package's own limit."""
    toolkit = ClaudeToolkit(MagicMock(), MagicMock(spec=GDriveCache), MagicMock(), mock_config)
    with patch.object(toolkit, "_get_positions", return_value=("ran", None)) as handler:
        texts = [toolkit.execute("get_positions", {})[0] for _ in range(TOOL_CALL_LIMIT + 1)]
    assert handler.call_count == TOOL_CALL_LIMIT
    assert _is_refusal(texts[-1])


def test_the_refusal_is_recorded_rate_limited(mock_config, clock, records):
    toolkit = _toolkit(mock_config, clock)
    _fill(toolkit, 60)
    toolkit.execute("get_alerts", {}, actor="host")
    with patch("ibkr_core_mcp.mcp_server._local_tool", return_value="ran"):
        _dispatch("get_price_alerts", {"active_only": True}, toolkit, MagicMock())
    *_, in_toolkit, local = records()
    assert (in_toolkit["decision"], in_toolkit["tool"], in_toolkit["actor"]) == ("rate_limited", "get_alerts", "host")
    assert (local["decision"], local["tool"], local["actor"]) == ("rate_limited", "get_price_alerts", "model")
    assert "summary" not in in_toolkit and "summary" not in local
