"""The legacy `trades` table: kept in every store, written and read by nothing in the package.

Since 2.2.0 every reader reads the Flex dataset and every writer writes it. The table and its
rows stay (an existing store is never changed): `SQLiteStore.initialize()` still creates it, and
three deprecated `SQLiteStore` methods still open it for a caller outside the package. These
tests fail when the package or its scripts use one of those methods again, or write the table
or change its definition in SQL anywhere but `store.py`'s `initialize` and `upsert_trades`.

Reads in SQL are held by `tests/test_store.py`
(`test_nothing_reads_the_legacy_trades_table_but_the_two_deprecated_methods`). The walk here is
that test's: string constants that are not docstrings, by (file, enclosing function).

Not seen, by construction: a method reached by its name in a string (`getattr(store,
"upsert_trades")`), SQL whose table name is put in at run time (`f"INSERT INTO {table}"`, pandas
`to_sql("trades")`), and code outside `ibkr_core_mcp/` and `scripts/`.
"""

import ast
import re
from pathlib import Path

import ibkr_core_mcp

ROOT = Path(ibkr_core_mcp.__file__).resolve().parent.parent
SCANNED = ("ibkr_core_mcp", "scripts")
LEGACY_METHODS = frozenset({"upsert_trades", "get_all_execution_ids"})
# `get_trades` is two methods: `SQLiteStore`'s deprecated reader of the table and `IBKRClient`'s
# live endpoint. Source alone cannot tell them apart, so each use of the live endpoint is listed
# here. A new `.get_trades` anywhere else fails until someone adds it, which is the decision.
LIVE_GET_TRADES = {
    ("ibkr_core_mcp/claude_tools.py", "_get_trades", "self._client.get_trades"),
    ("scripts/audit/capture_live_response_shapes.py", "main", "client.get_trades"),
}
# Whole statement forms, in any letter case, the name bare, quoted or `main.`-qualified. A
# keyword pair alone ("update trades", "on trades") is also English, and a tool description is
# a string constant too.
_TABLE = r"""(?:main\.)?["'`\[]?trades\b["'`\]]?"""
LEGACY_WRITE_SQL = re.compile(
    "|".join(
        (
            rf"\b(?:INSERT|REPLACE)(?:\s+OR\s+\w+)?\s+INTO\s+{_TABLE}",
            rf"\bUPDATE(?:\s+OR\s+\w+)?\s+{_TABLE}\s+SET\b",
            rf"\bDELETE\s+FROM\s+{_TABLE}",
            rf"\b(?:CREATE|ALTER|DROP)\s+TABLE(?:\s+IF\s+(?:NOT\s+)?EXISTS)?\s+{_TABLE}",
            rf"\bCREATE\s+(?:UNIQUE\s+)?INDEX\b[^;]*?\bON\s+{_TABLE}",
        )
    ),
    re.IGNORECASE,
)
WRITE_SQL_ALLOWED = {("ibkr_core_mcp/store.py", "initialize"), ("ibkr_core_mcp/store.py", "upsert_trades")}


def legacy_uses(source: str, label: str) -> tuple[set[tuple[str, str, str]], set[tuple[str, str]]]:
    """What `source` does with the legacy table.

    Returns the uses of a legacy method as (file, enclosing function, receiver.method): any
    attribute, called or not, so a bound method kept in a variable is seen. And the functions
    holding write or DDL SQL on the table, as (file, enclosing function). A string or use
    outside any function is reported under `<module>`.
    """
    tree = ast.parse(source)
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
    }
    methods: set[tuple[str, str, str]] = set()
    sql: set[tuple[str, str]] = set()

    def visit(node: ast.AST, function: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Attribute) and (child.attr in LEGACY_METHODS or child.attr == "get_trades"):
                methods.add((label, function, f"{ast.unparse(child.value)}.{child.attr}"))
            if (
                isinstance(child, ast.Constant)
                and isinstance(child.value, str)
                and id(child) not in docstrings
                and LEGACY_WRITE_SQL.search(child.value)
            ):
                sql.add((label, function))
            visit(child, child.name if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) else function)

    visit(tree, "<module>")
    return methods, sql


def _scan() -> tuple[set[tuple[str, str, str]], set[tuple[str, str]], int]:
    methods: set[tuple[str, str, str]] = set()
    sql: set[tuple[str, str]] = set()
    scanned = 0
    for directory in SCANNED:
        for py in sorted((ROOT / directory).rglob("*.py")):
            scanned += 1
            found = legacy_uses(py.read_text(encoding="utf-8"), py.relative_to(ROOT).as_posix())
            methods |= found[0]
            sql |= found[1]
    return methods, sql, scanned


def test_the_check_sees_each_shape_of_a_legacy_method_use():
    """Control: a call, a bound method, any receiver name; and the live endpoint is told apart."""
    snippet = '''
def writer(self, rows):
    """Prose: this used to call self._store.upsert_trades(rows)."""
    self._store.upsert_trades(rows)
    save = self._store.upsert_trades
    return list(map(db.get_all_execution_ids, rows))

def reader(cfg):
    db.get_trades()
    SQLiteStore(cfg).get_trades(limit=5)

def _get_trades(self):
    return self._client.get_trades()
'''
    methods, sql = legacy_uses(snippet, "ibkr_core_mcp/claude_tools.py")
    assert sql == set()
    assert methods - LIVE_GET_TRADES == {
        ("ibkr_core_mcp/claude_tools.py", "writer", "self._store.upsert_trades"),
        ("ibkr_core_mcp/claude_tools.py", "writer", "db.get_all_execution_ids"),
        ("ibkr_core_mcp/claude_tools.py", "reader", "db.get_trades"),
        ("ibkr_core_mcp/claude_tools.py", "reader", "SQLiteStore(cfg).get_trades"),
    }


def test_nothing_in_the_package_or_its_scripts_uses_a_legacy_trades_method():
    methods, _, scanned = _scan()

    assert scanned > 25, "the scan found too few files to mean anything"
    assert methods - LIVE_GET_TRADES == set(), (
        "the legacy `trades` table's methods are used again; trade history is read from the Flex "
        "dataset (flex_dataset.FlexDataset) and written by upsert_flex_statement and "
        "upsert_flex_trades_from_live. If the use is IBKRClient.get_trades, add it to LIVE_GET_TRADES"
    )
    assert LIVE_GET_TRADES - methods == set(), "a listed use of the live endpoint is gone; remove it from the list"


def test_the_sql_check_sees_each_write_form_and_not_prose_or_reads():
    """Control: every statement form, in the store's own text and in the shapes it does not use."""
    _, sql = legacy_uses((ROOT / "ibkr_core_mcp" / "store.py").read_text(encoding="utf-8"), "ibkr_core_mcp/store.py")
    assert sql == WRITE_SQL_ALLOWED

    seen = [
        "INSERT INTO trades (execution_id) VALUES (?)",
        "insert or replace into trades values (?)",
        'REPLACE INTO "trades" VALUES (?)',
        "UPDATE trades SET side = ?",
        "update main.trades set side = ?",
        "DELETE FROM trades WHERE execution_id = ?",
        "CREATE TABLE IF NOT EXISTS trades (execution_id TEXT)",
        "ALTER TABLE trades ADD COLUMN x TEXT",
        "drop table if exists trades",
        "CREATE INDEX idx_t ON trades (time)",
    ]
    not_seen = [
        "INSERT INTO flex_trade (trade_id) VALUES (?)",
        "SELECT COUNT(*) FROM trades",  # a read: tests/test_store.py holds those
        "Use this to update trades the operator placed, or to build an index on trades.",
        "rows that come into trades_archive",
        "CREATE INDEX idx_f ON flex_trade (trade_id); SELECT 1 FROM trades",
    ]
    assert [s for s in seen if not LEGACY_WRITE_SQL.search(s)] == []
    assert [s for s in not_seen if LEGACY_WRITE_SQL.search(s)] == []


def test_only_the_store_writes_the_legacy_table_in_sql():
    _, sql, scanned = _scan()

    assert scanned > 25, "the scan found too few files to mean anything"
    assert sql == WRITE_SQL_ALLOWED, (
        f"write or DDL SQL on the legacy `trades` table in {sorted(sql - WRITE_SQL_ALLOWED)} (or an allowed "
        f"place is gone: {sorted(WRITE_SQL_ALLOWED - sql)}); nothing writes that table since 2.2.0"
    )
