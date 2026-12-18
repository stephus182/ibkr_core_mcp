"""Every tool's input schema is closed, and every string field in it carries a format.

OWASP, *MCP Security Cheat Sheet*, practice 2: "Use strict JSON Schema for tool parameters: set
`additionalProperties: false` and use `pattern` (or similar) on string fields so only declared
parameters and valid formats are accepted."
https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet.html

Until 2026-11-30 no schema of this package said so. JSON Schema admits what it does not forbid,
so `fetch_market_data` validated with an argument nobody had declared (measured in-process that
day; `docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`, gap 4). Invariant 11
(`test_tool_input_validation.py`) held everything the schemas declared and nothing else.

Three properties are held here:

- every object in every tool's schema sets `additionalProperties` to false, at any depth, so a
  nested object added later cannot be left open;
- no handler reads an argument its schema does not declare. With the schemas closed, such an
  argument could no longer arrive over MCP, and the tool would have a parameter that works for a
  host calling `ClaudeToolkit.execute` and is refused for a client of the server;
- since 2.2.0, the other half of the practice: every string field carries an `enum`, one kind's
  anchored `pattern` with its `maxLength` (`claude_tools._STRING_KINDS`), or, for free text and
  code, a `maxLength` alone (`_MAX_LENGTH_ONLY`, each with its reason). A wrong pattern refuses a
  real symbol or a real date, so each kind is also held to accept what the handler already
  accepts: generated values against the handler-side checks, case variants included; the
  documented values, among them those a handler refuses in its own words (`ytd`, `1S`, `TRAIL`,
  `localhost`); and the live capture's. Where a kind is narrower than its handler, the operator
  decided it (2026-12-02), and those values are pinned as refused.

**Where this bites.** On both paths since 2.2.0: the MCP SDK validates before the handler runs,
and so does `ClaudeToolkit.execute` (`test_tool_input_validation.py`). Until then only the MCP
transport did, and a host that called `execute()` directly was not affected.

**Limits of the two probes** (independent review, 2026-11-30; none of these occurs in the code
today, so each is a place a future change could pass unseen, not a gap in what is held now):

- the read probe resolves a callee by its bare name across the module, whatever the receiver,
  so `self._client.foo(inputs)` would be followed into a module function `foo` if one existed;
- a keyword argument that lands in a callee's `**kwargs` gives neither a key nor an opaque
  report; a `cls` first parameter or an unbound call shifts the parameter it follows; the
  handler lookup does not consult the list of names defined twice;
- keys read inside an argument whose value is an object are not checked (no schema has one);
- the schema walk does not follow a list-form `items`, a `$ref`, or a node whose `type` is a
  list such as `["object", "null"]` with no `properties`.

Today the handlers hand their arguments only to `_hours` and `_indicator_settings`, both
followed; aliasing, `.items()`, `**inputs`, iteration and a key that is not a literal are
reported as uses the probe cannot follow, and fail the test.
"""

from __future__ import annotations

import ast
import json
import random
import string
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from jsonschema.validators import validator_for

from ibkr_core_mcp.cache import _SAFE_DATE_RE, _SAFE_PERIOD_RE, _SAFE_SYMBOL_RE
from ibkr_core_mcp.client import _ACCOUNT_ID_RE, _BAR_SECONDS, _NUMERIC_PATH_SEGMENT_RE, _PERIOD_RE, _bar_problem
from ibkr_core_mcp.mcp_server import _ALL_TOOL_DEFS

from .structural import PACKAGE_DIR, function_named

pytestmark = pytest.mark.security

#: The keywords of JSON Schema whose value is one schema, a list of schemas, or a map of them.
_ONE = ("items", "not", "if", "then", "else", "contains", "additionalItems", "propertyNames")
_MANY = ("allOf", "anyOf", "oneOf", "prefixItems")
_MAPS = ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas")


def _nodes(schema: Any, where: str = "$") -> Iterator[tuple[str, dict[str, Any]]]:
    """Every schema object under `schema`, itself included, with the path to it."""
    if not isinstance(schema, dict):
        return
    yield where, schema
    for key in _ONE:
        yield from _nodes(schema.get(key), f"{where}.{key}")
    for key in _MANY:
        for i, sub in enumerate(schema.get(key) or []):
            yield from _nodes(sub, f"{where}.{key}[{i}]")
    for key in _MAPS:
        for name, sub in (schema.get(key) or {}).items():
            yield from _nodes(sub, f"{where}.{key}.{name}")
    extra = schema.get("additionalProperties")
    if isinstance(extra, dict):
        yield from _nodes(extra, f"{where}.additionalProperties")


def open_objects(schema: dict[str, Any]) -> list[str]:
    """Paths of the objects in `schema` that do not set `additionalProperties` to false.

    An object is a node that says `"type": "object"` or declares `properties`. Absent counts as
    open, because absent is what JSON Schema reads as "anything".
    """
    return [
        where
        for where, node in _nodes(schema)
        if (node.get("type") == "object" or "properties" in node) and node.get("additionalProperties") is not False
    ]


def test_every_object_in_every_tool_schema_is_closed():
    offenders = {str(t["name"]): paths for t in _ALL_TOOL_DEFS if (paths := open_objects(t["input_schema"]))}
    assert len(_ALL_TOOL_DEFS) >= 46, "fewer tool definitions than the server lists: the probe read the wrong thing"
    assert not offenders, offenders


# ── No handler reads what its schema does not declare ──────────────────────────


def _str_const(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


_Function = ast.FunctionDef | ast.AsyncFunctionDef


class _Reads:
    """Which string keys one function reads from one of its parameters.

    Follows the parameter into any function or method of the same module it is handed to, and
    records every other use of it (passed to something outside the module, iterated, unpacked,
    read by a key that is not a literal) as *opaque*, because a key read there is one this
    probe cannot see. One indirection is followed rather than reported: a function defined
    inside the one being read, whose own parameter is the key (`def setting(key): return
    inputs.get(key)`), reads the literals it is called with.
    """

    def __init__(self, source: str) -> None:
        self.functions: dict[str, _Function] = {}
        self.ambiguous: set[str] = set()
        for node in ast.parse(source).body:
            members = node.body if isinstance(node, ast.ClassDef) else [node]
            for member in members:
                if isinstance(member, _Function):
                    if member.name in self.functions:
                        self.ambiguous.add(member.name)
                    self.functions[member.name] = member

    def of(self, function: str, param: str) -> tuple[set[str], list[str]]:
        keys: set[str] = set()
        opaque: list[str] = []
        self._walk(function, param, keys, opaque, set())
        return keys, opaque

    @staticmethod
    def _literals_a_local_function_is_called_with(fn: _Function, read: ast.Call) -> set[str] | None:
        """For `param.get(key)` written inside a function local to `fn` that takes `key`: the
        string literals that local function is called with. None when that is not the shape,
        when a call passes something other than a literal, or when the local function is used
        any other way than being called (handed to `map`, say), since its keys then come from
        somewhere this probe does not read."""
        key = read.args[0] if read.args else None
        if not isinstance(key, ast.Name):
            return None
        for local in ast.walk(fn):
            if local is fn or not isinstance(local, _Function):
                continue
            names = [a.arg for a in local.args.args]
            if key.id not in names or not any(node is read for node in ast.walk(local)):
                continue
            position = names.index(key.id)
            called: set[int] = set()
            literals: set[str] = set()
            for site in ast.walk(fn):
                if isinstance(site, ast.Call) and isinstance(site.func, ast.Name) and site.func.id == local.name:
                    called.add(id(site.func))
                    literal = _str_const(site.args[position]) if position < len(site.args) else None
                    if literal is None:
                        return None
                    literals.add(literal)
            used_otherwise = any(
                isinstance(node, ast.Name) and node.id == local.name and id(node) not in called for node in ast.walk(fn)
            )
            return None if used_otherwise or not literals else literals
        return None

    def _walk(self, function: str, param: str, keys: set[str], opaque: list[str], seen: set[tuple[str, str]]) -> None:
        if (function, param) in seen:
            return
        seen.add((function, param))
        fn = self.functions[function]
        explained: set[int] = set()
        for node in ast.walk(fn):
            # inputs["k"]
            if isinstance(node, ast.Subscript) and self._is(node.value, param):
                explained.add(id(node.value))
                key = _str_const(node.slice)
                if key is None:
                    opaque.append(f"{function}:{node.lineno} {param}[<not a literal>]")
                else:
                    keys.add(key)
            # inputs.get("k") / .pop("k") / .setdefault("k", …)
            elif (
                isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and self._is(node.func.value, param)
            ):
                explained.add(id(node.func.value))
                key = _str_const(node.args[0]) if node.args else None
                reads_a_key = node.func.attr in {"get", "pop", "setdefault"}
                if reads_a_key and key is not None:
                    keys.add(key)
                elif reads_a_key and (via := self._literals_a_local_function_is_called_with(fn, node)) is not None:
                    keys |= via
                else:
                    opaque.append(f"{function}:{node.lineno} {param}.{node.func.attr}(…)")
            # "k" in inputs
            elif isinstance(node, ast.Compare) and len(node.comparators) == 1 and self._is(node.comparators[0], param):
                explained.add(id(node.comparators[0]))
                key = _str_const(node.left)
                if isinstance(node.ops[0], (ast.In, ast.NotIn)) and key is not None:
                    keys.add(key)
                else:
                    opaque.append(f"{function}:{node.lineno} comparison with {param}")
            # helper(inputs, …) / self._helper(inputs, …)
            elif isinstance(node, ast.Call):
                callee = (
                    node.func.id
                    if isinstance(node.func, ast.Name)
                    else node.func.attr
                    if isinstance(node.func, ast.Attribute)
                    else None
                )
                target = self.functions.get(callee) if callee and callee not in self.ambiguous else None
                is_method = isinstance(node.func, ast.Attribute)
                for position, arg in enumerate(node.args):
                    if not self._is(arg, param):
                        continue
                    explained.add(id(arg))
                    names = [a.arg for a in target.args.args] if target else []
                    index = position + (1 if is_method and names[:1] == ["self"] else 0)
                    if target is None or index >= len(names):
                        opaque.append(f"{function}:{node.lineno} {param} handed to {callee or '<expression>'}")
                    else:
                        self._walk(target.name, names[index], keys, opaque, seen)
                for kw in node.keywords:
                    if not self._is(kw.value, param):
                        continue
                    explained.add(id(kw.value))
                    if target is None or kw.arg is None:
                        opaque.append(f"{function}:{node.lineno} {param} handed to {callee or '<expression>'}")
                    else:
                        self._walk(target.name, kw.arg, keys, opaque, seen)
        for node in ast.walk(fn):
            if self._is(node, param) and id(node) not in explained:
                opaque.append(f"{function}:{getattr(node, 'lineno', '?')} {param} used whole")

    @staticmethod
    def _is(node: ast.AST | None, param: str) -> bool:
        return isinstance(node, ast.Name) and node.id == param and isinstance(node.ctx, ast.Load)


def _toolkit_handlers(source: str) -> dict[str, str]:
    """Tool name -> handler method name, read from the dict literal in `ClaudeToolkit.execute`."""
    routed: dict[str, str] = {}
    for node in ast.walk(function_named(source, "execute")):
        if not isinstance(node, ast.Dict):
            continue
        for key, value in zip(node.keys, node.values, strict=True):
            name = _str_const(key)
            if not (name and isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name)):
                continue
            if value.value.id == "self":
                routed[name] = value.attr
    return routed


def test_no_handler_reads_an_argument_its_schema_does_not_declare():
    declared = {str(t["name"]): set(t["input_schema"].get("properties", {})) for t in _ALL_TOOL_DEFS}

    toolkit_source = (PACKAGE_DIR / "claude_tools.py").read_text()
    handlers = _toolkit_handlers(toolkit_source)
    reads = _Reads(toolkit_source)
    undeclared: dict[str, list[str]] = {}
    unseen: dict[str, list[str]] = {}
    for tool, method in handlers.items():
        param = reads.functions[method].args.args[1].arg
        keys, opaque = reads.of(method, param)
        if extra := sorted(keys - declared[tool]):
            undeclared[tool] = extra
        if opaque:
            unseen[tool] = opaque

    # The server's own two tools share one function, so its reads are held against the union.
    server_reads = _Reads((PACKAGE_DIR / "mcp_server.py").read_text())
    keys, opaque = server_reads.of("_local_tool", "args")
    local = declared["add_price_alert"] | declared["get_price_alerts"]
    if extra := sorted(keys - local):
        undeclared["_local_tool"] = extra
    if opaque:
        unseen["_local_tool"] = opaque

    assert set(handlers) == set(declared) - {"add_price_alert", "get_price_alerts"}, (
        "the handler table and the tool definitions name different tools"
    )
    assert not undeclared, undeclared
    assert not unseen, f"arguments used where this probe cannot see which keys are read: {unseen}"


# ── Every string field has a format, or says why it has none (2.2.0) ──────────

#: The string fields with no format: free text and code. Each carries a `maxLength` and no
#: `pattern`; the reason is the field's own.
_MAX_LENGTH_ONLY: dict[tuple[str, str], str] = {
    ("firecrawl_search", "query"): "free text: a web search",
    ("search_site", "query"): "free text: what to look for on one site",
    ("create_price_alert", "name"): "free text: an alert's name",
    ("modify_price_alert", "name"): "free text: an alert's new name",
    ("run_backtest", "strategy_name"): "free text: a strategy's name",
    ("generate_pinescript", "strategy_name"): "free text: a script's name",
    ("run_backtest", "code"): "code: the strategy, capped where the sandbox caps it",
}

#: The end anchor every kind's pattern carries. `$` matches before a trailing newline under
#: `re.search`, which is how jsonschema applies `pattern`, so `"AAPL\n"` would pass it.
_END = r"(?![\s\S])"


def _field(where: str) -> str:
    """`$.properties.symbols.items` is `symbols[]`; `$.properties.symbol` is `symbol`."""
    return where.removeprefix("$.properties.").replace(".items", "[]")


def _string_fields(tool: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """Every string node of a tool's schema, at any depth, with its field name."""
    for where, node in _nodes(tool["input_schema"]):
        if node.get("type") == "string":
            yield _field(where), node


def _kinds() -> dict[str, dict[str, Any]]:
    from ibkr_core_mcp.claude_tools import _STRING_KINDS

    return _STRING_KINDS


def string_field_problem(tool: str, field: str, node: dict[str, Any], kinds: dict[str, dict[str, Any]]) -> str | None:
    """Why one string field breaks the rule, or None when it keeps it.

    The rule: an `enum`; or one kind's anchored `pattern` with that kind's `maxLength`; or a
    place on `_MAX_LENGTH_ONLY`, with a `maxLength` and no `pattern`.
    """
    if "enum" in node:
        return None
    if (tool, field) in _MAX_LENGTH_ONLY:
        if "pattern" in node:
            return "on the maxLength-only list, yet carries a pattern"
        return None if isinstance(node.get("maxLength"), int) else "free text without a maxLength"
    pattern = node.get("pattern")
    if not isinstance(pattern, str):
        return "no enum, no pattern, and not on the maxLength-only list"
    if not (pattern.startswith("^") and pattern.endswith(_END)):
        return f"pattern not anchored ^…{_END}: {pattern!r}"
    if not isinstance(node.get("maxLength"), int):
        return "a pattern without a maxLength"
    if not any(k["pattern"] == pattern and k["maxLength"] == node["maxLength"] for k in kinds.values()):
        return "a pattern and maxLength that are no kind's"
    return None


def test_every_string_field_has_an_enum_a_kind_or_a_reason():
    kinds = _kinds()
    seen: set[tuple[str, str]] = set()
    problems: dict[str, str] = {}
    for tool in _ALL_TOOL_DEFS:
        for field, node in _string_fields(tool):
            seen.add((str(tool["name"]), field))
            if problem := string_field_problem(str(tool["name"]), field, node, kinds):
                problems[f"{tool['name']}.{field}"] = problem
    assert len(seen) >= 93, "fewer string fields than the 2026-12-02 census found: the walk read the wrong thing"
    assert not problems, problems
    assert set(_MAX_LENGTH_ONLY) <= seen, f"maxLength-only entries naming no field: {set(_MAX_LENGTH_ONLY) - seen}"


def test_the_code_field_is_capped_where_the_sandbox_caps_it():
    from ibkr_core_mcp.backtest import _MAX_CODE_LEN

    (tool,) = (t for t in _ALL_TOOL_DEFS if t["name"] == "run_backtest")
    assert tool["input_schema"]["properties"]["code"].get("maxLength") == _MAX_CODE_LEN


# ── Each kind refuses a trailing newline, and accepts what the handler accepts ──

#: One ordinary value of each kind. A kind added without one fails the first test below.
_SAMPLES = {
    "symbol": "BRK B",
    "cache_symbol": "ESZ6",
    "short_code": "5min",
    "date": "2026-01-02",
    "sec_type": "CASH",
    "exchange": "ISLAND",
    "currency": "USD",
    "numeric_id": "1234567",
    "account_id": "U1234567",
    "option_month": "JAN26",
    "alert_time": "20270101-12:00:00",
    "ib_code": "STK.US.MAJOR",
    "url": "https://example.com/a?b=c",
    "host": "docs.example.com",
    "file_path": "~/.ibkr_core/flex/statement.xml",
}


def _validator(kind: str) -> Any:
    schema = _kinds()[kind]
    return validator_for(schema)(schema)


def test_every_kind_has_a_sample_and_a_well_formed_schema():
    kinds = _kinds()
    assert set(_SAMPLES) == set(kinds)
    for name, schema in kinds.items():
        validator_for(schema).check_schema(schema)
        assert set(schema) == {"type", "pattern", "maxLength"}, name
        assert schema["type"] == "string", name


@pytest.mark.parametrize("kind", sorted(_SAMPLES))
def test_every_kind_refuses_a_trailing_newline(kind):
    validator = _validator(kind)
    sample = _SAMPLES[kind]
    assert validator.is_valid(sample), sample
    for bad in (sample + "\n", sample + "\r\n", "\n"):
        assert not validator.is_valid(bad), repr(bad)


@pytest.mark.parametrize("kind", sorted(_SAMPLES))
def test_a_pattern_refusal_reads_as_the_sdks_with_the_pattern_whole(kind, monkeypatch):
    """The refusal names the format to retry with, whole, in the MCP SDK's own words.

    `redact_text` reads the `?` of the end anchor as a query string: run over the whole message,
    it cut every kind's pattern at `(?` (the independent review of 2026-12-02, finding 1)."""
    from jsonschema.exceptions import best_match

    from ibkr_core_mcp import claude_tools

    schema = {"type": "object", "properties": {"f": _kinds()[kind]}}
    validator = validator_for(schema)(schema)
    monkeypatch.setitem(claude_tools._INPUT_VALIDATORS, "_probe", validator)
    args = {"f": "\n"}
    error = best_match(validator.iter_errors(args))
    assert error is not None and error.validator == "pattern"
    assert claude_tools._input_refusal("_probe", args) == "Input validation error: " + error.message
    assert repr(_kinds()[kind]["pattern"]) in error.message


def test_a_pattern_refusal_still_redacts_the_value_it_quotes():
    from ibkr_core_mcp.claude_tools import _input_refusal

    text = _input_refusal("get_trades", {"symbol": "https://x.example/p?token=SECRET-QUERY"})
    assert text is not None
    assert "SECRET-QUERY" not in text
    assert text.endswith(f" does not match {_kinds()['symbol']['pattern']!r}"), text


def _random_values(alphabet: str, longest: int, count: int = 4000) -> list[str]:
    rng = random.Random(20261202)  # noqa: S311 (test values, not a secret)
    return ["".join(rng.choice(alphabet) for _ in range(rng.randint(0, longest))) for _ in range(count)]


def _dates(count: int = 2000) -> list[str]:
    """Dates in the `YYYY-MM-DD` shape, real ones and shape-only ones, and noise."""
    rng = random.Random(20261202)  # noqa: S311 (test values, not a secret)
    real = [(date(1990, 1, 1) + timedelta(days=rng.randrange(20000))).isoformat() for _ in range(count)]
    shaped = [f"{rng.randrange(10000):04d}-{rng.randrange(100):02d}-{rng.randrange(100):02d}" for _ in range(count)]
    return [*real, *shaped, *_random_values("0123456789-/ T", 12, count)]


def _periods() -> list[str]:
    """IBKR's period grammar, case variants included, and noise around it."""
    units = ("min", "h", "d", "w", "m", "y")
    grammar = [f"{n}{u}" for n in (0, 1, 2, 5, 10, 30, 120, 9999999) for u in units]
    variants = [v for g in grammar for v in (g, g.upper(), g.title())]
    return [*variants, *_random_values("0123456789minhdwyMINHDWY s", 9)]


def _bars() -> list[str]:
    """Every size in the step table, in every case, and noise around it."""
    sizes = list(_BAR_SECONDS)
    variants = [v for s in sizes for v in (s, s.upper(), s.title(), s.swapcase())]
    return [*variants, *_random_values("0123456789minhdwsMINHDWS", 7)]


#: (kind, the check a handler already makes, the values it is asked about). The kind must accept
#: every value the check accepts. ASCII values only: the kinds refuse non-ASCII by decision
#: (operator, 2026-12-02), pinned in the test after this one.
_HANDLER_CHECKS: list[Any] = [
    pytest.param(
        "cache_symbol",
        lambda s: bool(_SAFE_SYMBOL_RE.match(s.upper())),
        _random_values(string.ascii_letters + string.digits + ".-" + " _/", 22),
        id="cache-symbol",
    ),
    pytest.param(
        "short_code",
        lambda s: bool(_SAFE_PERIOD_RE.match(s.upper())),
        _random_values(string.ascii_letters + string.digits + " ._", 12),
        id="cache-key",
    ),
    pytest.param(
        "short_code",
        lambda s: bool(_PERIOD_RE.match(s)) and len(s) <= 10,
        _periods(),
        id="fetch-period-grammar-as-far-as-the-cache-key-takes-it",
    ),
    pytest.param("short_code", lambda s: _bar_problem(s) is None, _bars(), id="bar-step-table"),
    pytest.param("date", lambda s: bool(_SAFE_DATE_RE.match(s)), _dates(), id="cache-date"),
    pytest.param(
        "account_id",
        lambda s: s == "" or bool(_ACCOUNT_ID_RE.fullmatch(s)),
        _random_values(string.ascii_uppercase + string.digits + "a*_", 14),
        id="account-id-or-blank-for-resolved",
    ),
    pytest.param(
        "numeric_id",
        lambda s: bool(_NUMERIC_PATH_SEGMENT_RE.fullmatch(s)) and len(s) <= 19,
        _random_values(string.digits + "-+. ", 21),
        id="numeric-path-segment",
    ),
]


@pytest.mark.parametrize(("kind", "handler_accepts", "values"), _HANDLER_CHECKS)
def test_each_kind_accepts_every_value_its_handler_side_check_accepts(
    kind: str, handler_accepts: Callable[[str], bool], values: list[str]
):
    validator = _validator(kind)
    accepted = [v for v in values if handler_accepts(v)]
    assert 50 <= len(accepted) < len(values), "the values gave the check nothing to decide"
    refused = sorted({v for v in accepted if not validator.is_valid(v)})
    assert not refused, refused[:20]


#: Where a kind is narrower than the handler, by the operator's decisions of 2026-12-02 on the
#: field-to-kind table: whitespace around a value (2), `YYYY-MM-DD` only for dates (3), ASCII
#: only (4), and an id of at most 19 digits (5).
_NARROWER_BY_DECISION = [
    pytest.param("cache_symbol", "AAPL\n", id="2-trailing-newline"),
    pytest.param("symbol", " AAPL", id="2-leading-space"),
    # The review of 2026-12-02, finding 4: the space inside a symbol also let one end it.
    pytest.param("symbol", "AAPL ", id="2-trailing-space"),
    pytest.param("symbol", "BRK B ", id="2-trailing-space-after-a-share-class"),
    pytest.param("url", " https://example.com/", id="2-padded-url"),
    pytest.param("host", "docs.example.com ", id="2-padded-host"),
    pytest.param("date", " 2026-08-01", id="2-padded-date"),
    pytest.param("short_code", " 1d", id="2-padded-bar-the-step-table-strips"),
    pytest.param("date", "20260801", id="3-basic-iso-date"),
    pytest.param("date", "2026-W31-6", id="3-week-date"),
    pytest.param("cache_symbol", "\u0131bm", id="4-dotless-i-that-upper-maps-to-IBM"),
    pytest.param("date", "\u0662\u0660\u0662\u0666-\u0660\u0668-\u0660\u0661", id="4-arabic-indic-digits"),
    pytest.param("host", "bücher.example", id="4-idn-host-in-unicode-form"),
    pytest.param("numeric_id", "1" * 20, id="5-twenty-digits"),
]


@pytest.mark.parametrize(("kind", "value"), _NARROWER_BY_DECISION)
def test_the_kinds_refuse_what_the_operator_decided_they_refuse(kind, value):
    assert not _validator(kind).is_valid(value)


def _case_variants(values: list[str]) -> list[str]:
    return [v for value in values for v in (value, value.upper(), value.lower(), value.title(), value.swapcase())]


#: Values the tool descriptions, `docs/`, IBKR's pages and the tests give for each kind,
#: including those a handler refuses in its own words (they must reach it: `ytd`, `1S`, `TRAIL`,
#: `localhost`, an IP literal, `/etc/passwd`). Kinds whose handlers take any case get every
#: case variant.
_DOCUMENTED: dict[str, list[str]] = {
    # Blank: `get_trades` reads it as no filter, on both its sources (the review of 2026-12-02,
    # finding 2: the kind refused it, against the decision that blank passes where it means absent).
    "symbol": [*_case_variants(["AAPL", "CL", "SPY", "ES", "IGV", "EUR.USD", "ESU6", "XYZ99"]), ""],
    "cache_symbol": _case_variants(["AAPL", "ES", "ESZ6", "ESU6", "EUR.USD"]),
    "short_code": [
        *_case_variants(["1D", "7D", "MTD", "1M", "YTD", "1Y", "6M", "2Y", "30m", "5min", "ytd", "1S", "weird"]),
        "",
    ],
    "date": ["2026-01-02", "2026-05-22", ""],
    "sec_type": _case_variants(["STK", "FUT", "IND", "BOND", "CASH", "OPT", "FOP", "FX", "CFD", "BAG", "IOPT"]),
    "exchange": [
        *_case_variants(["SMART", "BATS", "MEXI", "LSE", "NYMEX", "ISLAND", "CBOE", "AMS", "NONEXISTENT"]),
        "",
        # IBKR's page "AEB / SBF / ENEXT.BE Exchange Fees", read 2026-12-02; the live capture held
        # no dotted code (the review of 2026-12-02, finding 3).
        *_case_variants(["ENEXT.BE"]),
    ],
    "currency": _case_variants(["USD", "CAD", "BASE"]),
    "numeric_id": ["1", "42", "1234567", "1234567890"],
    "account_id": ["", "U1234567", "DU12345"],
    "option_month": [*_case_variants(["JAN26", "FEB26", "DEC27"]), ""],
    "alert_time": ["20270101-12:00:00", "20261231-16:00:00", ""],
    "ib_code": _case_variants(
        [
            "live",
            "store",
            "indicators",
            "backtest",
            "rsi",
            "macd",
            "bollinger_bands",
            "ema",
            "sma",
            "atr",
            "BUY",
            "SELL",
            "MKT",
            "LMT",
            "STP",
            "STOP_LIMIT",
            "MIDPRICE",
            "TRAIL",
            "TRAILLMT",
            "MOC",
            "LOC",
            "TOP_PERC_GAIN",
            "TOP_VOLUME_RATE",
            "STK",
            "FUT",
            "STK.US.MAJOR",
            "FUT.US",
            # IBKR's scanner-parameters page, read 2026-12-02.
            "ETF.EQ.US",
            "ETF.FI.US",
            "IND.US",
            "STK.US.MINOR",
            "FUT.CME",
        ]
    ),
    "url": [
        "https://example.com/article",
        "HTTPS://EXAMPLE.COM/",
        "http://127.0.0.1:5055/admin",
        "https://93.184.216.34/",
        "https://x.example/page?token=SECRET-QUERY",
        "https://fr.wikipedia.org/wiki/Société_Générale",
        "ftp://example.com/",
    ],
    "host": ["docs.crawl4ai.com", "DOCS.X.DEV", "localhost", "127.0.0.1", "::1", "[::1]", "0x7f000001"],
    "file_path": ["/etc/passwd", "~/.ibkr_core/flex/x.xml", "relative/x.xml", "/Users/a b/Mobile Documents/x.xml"],
}


@pytest.mark.parametrize("kind", sorted(_SAMPLES))
def test_every_kind_accepts_the_documented_values_and_those_a_handler_refuses_in_its_own_words(kind):
    validator = _validator(kind)
    refused = [v for v in _DOCUMENTED[kind] if not validator.is_valid(v)]
    assert not refused, refused


#: Keys of the live-capture fixture whose values a kind must accept, and the kinds.
_FIXTURE_KEYS: dict[str, tuple[str, ...]] = {
    "symbol": ("symbol", "cache_symbol"),
    "ticker": ("symbol", "cache_symbol"),
    "underlyingSymbol": ("symbol", "cache_symbol"),
    "localSymbol": ("symbol", "cache_symbol"),
    "exchange": ("exchange",),
    "listingExchange": ("exchange",),
    "validExchanges": ("exchange",),
    "currency": ("currency",),
    "secType": ("sec_type",),
    "assetClass": ("sec_type",),
    "months": ("option_month",),
    "alertId": ("numeric_id",),
    "order_id": ("numeric_id",),
    "orderId": ("numeric_id",),
}


def _fixture_values(node: Any, found: dict[str, set[str]]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key in _FIXTURE_KEYS and isinstance(value, (str, int)) and not isinstance(value, bool):
                for part in str(value).replace(",", ";").split(";"):
                    if part and part != "REDACTED":
                        found[key].add(part)
            _fixture_values(value, found)
    elif isinstance(node, list):
        for item in node:
            _fixture_values(item, found)


def test_every_kind_accepts_the_values_ibkr_sent_in_the_live_capture():
    fixture = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "ibkr_live_shapes.json").read_text())
    found: dict[str, set[str]] = {key: set() for key in _FIXTURE_KEYS}
    _fixture_values(fixture, found)
    for key in ("symbol", "exchange", "currency", "secType", "months", "orderId"):
        assert found[key], f"the fixture gave no {key!r}: the walk read the wrong thing"
    refused = {
        (key, kind): sorted(v for v in values if not _validator(kind).is_valid(v))
        for key, values in found.items()
        for kind in _FIXTURE_KEYS[key]
    }
    assert not {k: v for k, v in refused.items() if v}, refused


# ── Guards on the guards ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("tool", "field", "node", "expected"),
    [
        pytest.param("t", "f", {"type": "string", "enum": ["a"]}, None, id="enum"),
        pytest.param("t", "f", {"type": "string", "pattern": "^a" + _END, "maxLength": 1}, None, id="a-kind"),
        pytest.param("t", "f", {"type": "string"}, "no enum", id="bare"),
        pytest.param("t", "f", {"type": "string", "maxLength": 9}, "no enum", id="maxLength-not-listed"),
        pytest.param(
            "t", "f", {"type": "string", "pattern": "a" + _END, "maxLength": 1}, "not anchored", id="no-caret"
        ),
        pytest.param("t", "f", {"type": "string", "pattern": "^a$", "maxLength": 1}, "not anchored", id="dollar"),
        pytest.param("t", "f", {"type": "string", "pattern": "^a" + _END}, "without a maxLength", id="no-max"),
        pytest.param(
            "t", "f", {"type": "string", "pattern": "^b" + _END, "maxLength": 1}, "no kind's", id="not-a-kind"
        ),
        pytest.param("search_site", "query", {"type": "string", "maxLength": 9}, None, id="free-text"),
        pytest.param("search_site", "query", {"type": "string"}, "without a maxLength", id="free-text-unbounded"),
        pytest.param(
            "search_site",
            "query",
            {"type": "string", "maxLength": 9, "pattern": "^a" + _END},
            "yet",
            id="free-text-pattern",
        ),
    ],
)
def test_the_string_rule_sees_each_way_a_field_can_break_it(tool, field, node, expected):
    problem = string_field_problem(tool, field, node, {"a": {"type": "string", "pattern": "^a" + _END, "maxLength": 1}})
    assert (problem is None) if expected is None else (problem is not None and expected in problem), problem


def test_the_string_walk_sees_array_items_and_names_them():
    tool = {"input_schema": _closed(properties={"symbols": {"type": "array", "items": {"type": "string"}}})}
    assert [field for field, _ in _string_fields(tool)] == ["symbols[]"]


def _closed(**extra: Any) -> dict[str, Any]:
    return {"type": "object", "properties": {}, "additionalProperties": False, **extra}


@pytest.mark.parametrize(
    "schema, expected",
    [
        pytest.param({"type": "object", "properties": {}}, ["$"], id="absent"),
        pytest.param({"type": "object", "additionalProperties": True}, ["$"], id="true"),
        pytest.param({"type": "object", "additionalProperties": {"type": "string"}}, ["$"], id="a-schema"),
        pytest.param({"properties": {"a": {"type": "string"}}}, ["$"], id="properties-without-a-type"),
        pytest.param(
            _closed(properties={"leg": {"type": "object", "properties": {}}}),
            ["$.properties.leg"],
            id="nested-property",
        ),
        pytest.param(
            _closed(properties={"legs": {"type": "array", "items": {"type": "object"}}}),
            ["$.properties.legs.items"],
            id="array-item",
        ),
        pytest.param(
            _closed(properties={"x": {"anyOf": [{"type": "string"}, {"type": "object"}]}}),
            ["$.properties.x.anyOf[1]"],
            id="inside-anyOf",
        ),
        pytest.param(_closed(), [], id="closed"),
        pytest.param(
            _closed(properties={"legs": {"type": "array", "items": _closed()}}),
            [],
            id="closed-at-every-depth",
        ),
    ],
)
def test_the_walk_sees_an_open_object_at_any_depth(schema, expected):
    assert open_objects(schema) == expected


_PLANTED = """
def helper(payload, why):
    return payload.get("from_helper")

class Kit:
    def _other(self, flag, bag):
        return "from_method" in bag

    def handler(self, inputs):
        a = inputs["subscript"]
        b = inputs.get("getter", 1)
        c = helper(inputs, why="x")
        d = self._other(True, inputs)

        def setting(key):
            return inputs.get(key)

        return a, b, c, d, setting("through_a_local_function"), setting("and_again")

    def opaque_handler(self, inputs):
        for key in inputs:
            print(key)
        return dict(inputs), inputs[self.name]

    def local_function_called_with_a_name(self, inputs, which):
        def setting(key):
            return inputs.get(key)

        return setting(which)

    def local_function_handed_on(self, inputs):
        def setting(key):
            return inputs.get(key)

        return setting("seen"), list(map(setting, self.names))
"""


def test_the_read_probe_sees_each_way_a_key_is_read_and_follows_a_helper():
    keys, opaque = _Reads(_PLANTED).of("handler", "inputs")
    assert keys == {"subscript", "getter", "from_helper", "from_method", "through_a_local_function", "and_again"}
    assert opaque == []


def test_the_read_probe_reports_a_use_it_cannot_follow():
    keys, opaque = _Reads(_PLANTED).of("opaque_handler", "inputs")
    assert keys == set()
    assert len(opaque) == 3, opaque


@pytest.mark.parametrize("handler", ["local_function_called_with_a_name", "local_function_handed_on"])
def test_the_read_probe_reports_a_local_function_whose_keys_it_cannot_list(handler):
    keys, opaque = _Reads(_PLANTED).of(handler, "inputs")
    assert keys == set()
    assert len(opaque) == 1, opaque
