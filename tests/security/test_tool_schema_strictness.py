"""Every tool's input schema is closed: it admits no argument it does not declare.

OWASP, *MCP Security Cheat Sheet*, practice 2: "Use strict JSON Schema for tool parameters: set
`additionalProperties: false` and use `pattern` (or similar) on string fields so only declared
parameters and valid formats are accepted."
https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet.html

Until 2026-11-30 no schema of this package said so. JSON Schema admits what it does not forbid,
so `fetch_market_data` validated with an argument nobody had declared (measured in-process that
day; `docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`, gap 4). Invariant 11
(`test_tool_input_validation.py`) held everything the schemas declared and nothing else.

Two properties are held here:

- every object in every tool's schema sets `additionalProperties` to false, at any depth, so a
  nested object added later cannot be left open;
- no handler reads an argument its schema does not declare. With the schemas closed, such an
  argument could no longer arrive over MCP, and the tool would have a parameter that works for a
  host calling `ClaudeToolkit.execute` and is refused for a client of the server.

**Not held: the other half of the practice.** No string field carries a `pattern`. A pattern
that is wrong refuses a real symbol or a real date, and the formats differ by instrument, so that
is a pass of its own, field by field. Some string fields carry an `enum`; the others are
checked by the handler that reads them, or not at all.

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
from collections.abc import Iterator
from typing import Any

import pytest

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


# ── Guards on the guards ───────────────────────────────────────────────────────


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
