"""SQLite persistence for trades, signals, positions, and backtest results.

The durable local record of what actually happened, as distinct from `cache.py`,
which holds re-fetchable market data. Flex import manifests live here too, so a
historical trade sync can be verified after the fact.

Also memoises market-calendar context per (date, exchanges) in a process-level
dict: the exchange_calendars lookup is pure for a given trading date, so it is
recomputed only when the date rolls over.
"""

from __future__ import annotations

import contextlib
import json
import logging
import sqlite3
import stat
import warnings
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import pandas as pd

from ibkr_core_mcp.config import Config
from ibkr_core_mcp.redaction import collapse_home

log = logging.getLogger(__name__)

#: IBKR's statement day is decided on the Eastern calendar (`newest_statement_day`).
_ET = ZoneInfo("America/New_York")


def newest_statement_day(now: datetime) -> date:
    """The newest daily Flex statement that can exist at `now`: the weekday before today (ET).

    IBKR issues one statement per weekday and publishes what a day's statement *includes*, not
    when it can be retrieved — "The statement cutoff time for commodities is generally 5:15 PM
    EST, and the statement cutoff time for securities is generally 8:20 PM EST" (Client Portal
    statements guide, https://www.ibkrguides.com/clientportal/performanceandstatements/statements.htm,
    scraped 2026-09-29); no page states an availability time. Measured on the statements' own
    `toDate` — every one claudia_ui pulled, 29 of them 2026-06-26 → 09-28, at hours from 08:17
    to 22:09 ET — each carried the weekday before the pull's own ET date, never the same day,
    and weekdays rather than exchange days (the Monday 07-06 pull came back through Friday
    07-03, a US holiday). So the day is decided by the calendar alone: no clock time and no
    exchange calendar; a weekend steps back to the Friday. Operator rule, claudia_ui
    2026-09-28: "pull unless the store holds the statement for the weekday before today".

    Args:
        now: An aware datetime — the day is read on the ET calendar, and a naive value has
            no ET date.

    Raises:
        ValueError: If `now` is naive.
    """
    if now.tzinfo is None or now.tzinfo.utcoffset(now) is None:
        raise ValueError("newest_statement_day needs an aware datetime; a naive one has no ET date")
    day = now.astimezone(_ET).date() - timedelta(days=1)
    while day.weekday() >= 5:  # Saturday, Sunday
        day -= timedelta(days=1)
    return day


# Process-level cache for market calendar context.
# Key: (date_str, tuple(exchange_codes)) — recomputed only when the date changes.
_market_calendar_cache: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}


def _restrict(path: Path, mode: int) -> None:
    """Narrow `path` to `mode` if it exists and differs. Never raises.

    A permissions repair must not be able to take the store down — a read that would
    have succeeded at 0644 still succeeds, and refusing to open the database because a
    chmod failed would trade a confidentiality gap for an availability outage. It is
    logged rather than swallowed, because a chmod that silently never lands is
    indistinguishable from a control that was never written.

    The existence check is not a race guard; it is what keeps the WAL sidecars optional
    (they do not exist before the first connection, and `-shm` never exists in the
    single-process case).
    """
    try:
        if path.exists() and stat.S_IMODE(path.stat().st_mode) != mode:
            path.chmod(mode)
    except OSError as exc:
        log.warning("Could not restrict %s to %o: %s", collapse_home(str(path)), mode, exc)


def _iso_trade_time(value: Any) -> Any:
    """IBKR's compact `YYYYMMDD-HH:MM:SS` as ISO `YYYY-MM-DDTHH:MM:SS`.

    Anything already ISO, or not a string, or not matching the compact shape, is returned
    untouched — this normalises a known format, it does not guess at unknown ones. A
    timestamp we cannot parse is left exactly as the API gave it rather than coerced into
    something plausible.
    """
    if not isinstance(value, str) or len(value) < 9 or value[8] != "-" or not value[:8].isdigit():
        return value
    return f"{value[:4]}-{value[4:6]}-{value[6:8]}T{value[9:]}"


# Static CME Globex product schedule.
# Futures are NOT securities — most trade ~23h/day with a 1h maintenance break.
# All times are CT (Chicago Time). IBKR routes all CME products via Globex (electronic).
# Source: CME Group — cmegroup.com/trading-hours.html
_FUTURES_SCHEDULE: dict[str, Any] = {
    "note": (
        "Futures are not securities. Most CME Globex products trade ~23h/day "
        "Sunday 5:00 PM CT → Friday 4:00 PM CT, with a daily 4:00–5:00 PM CT maintenance break. "
        "CME stays open on several NYSE holidays (see cme_open_nyse_closed). "
        "On those days and on the days around them Globex runs a HOLIDAY SCHEDULE whose hours "
        "differ by product group, and Good Friday differs by year (holiday_schedule_today says "
        "when today is one): the hours are CME's own, not stated here — "
        "https://www.cmegroup.com/tools-information/holiday-calendar.html. "
        "IBKR routes all CME products electronically via Globex — no pit sessions."
    ),
    "maintenance_break_ct": "4:00 PM – 5:00 PM CT daily (Mon–Thu)",
    "product_groups": {
        "equity_index": {
            "exchange": "CME",
            "products": ["ES", "NQ", "RTY", "YM", "MES", "MNQ"],
            "globex_hours_ct": "Sun 5:00 PM – Fri 4:00 PM",
            "hours_per_day": "~23h (maintenance break 4–5 PM CT)",
        },
        "energy": {
            "exchange": "NYMEX",
            "products": ["CL", "NG", "RB", "HO", "MCL"],
            "globex_hours_ct": "Sun 5:00 PM – Fri 4:00 PM",
            "hours_per_day": "~23h (maintenance break 4–5 PM CT)",
        },
        "metals": {
            "exchange": "COMEX",
            "products": ["GC", "SI", "HG", "PL", "PA", "MGC"],
            "globex_hours_ct": "Sun 5:00 PM – Fri 4:00 PM",
            "hours_per_day": "~23h (maintenance break 4–5 PM CT)",
        },
        "foreign_currency": {
            "exchange": "CME",
            "products": ["6E", "6J", "6B", "6A", "6C", "6S", "M6E"],
            "globex_hours_ct": "Sun 5:00 PM – Fri 4:00 PM",
            "hours_per_day": "~23h (maintenance break 4–5 PM CT)",
        },
        "interest_rates": {
            "exchange": "CBOT",
            "products": ["ZN", "ZB", "ZF", "ZT", "ZQ", "SR3"],
            "globex_hours_ct": "Sun 5:00 PM – Fri 4:00 PM",
            "hours_per_day": "~23h (maintenance break 4–5 PM CT)",
        },
        "agriculture_grains": {
            "exchange": "CBOT",
            "products": ["ZC", "ZS", "ZW", "ZO", "ZR", "KE"],
            "globex_hours_ct": "Sun 7:00 PM – Fri 1:20 PM (with 45-min break 7:45–8:30 AM CT)",
            "hours_per_day": "~17h — significantly shorter than other CME products",
            "note": "Grains close at 1:20 PM CT, not 4:00 PM. Thin liquidity after 1 PM CT.",
        },
        "softs_livestock": {
            "exchange": "CME/CBOT",
            "products": ["LE", "GF", "HE", "CC", "KC", "SB", "CT", "OJ"],
            "globex_hours_ct": "Varies by product — generally shorter than financial futures",
            "note": "Check CME product specs individually. Hours vary more than financial products.",
        },
    },
}


def _warn_legacy_trades(method: str, instead: str) -> None:
    """The one deprecation notice of the three methods on the legacy `trades` table (2.2.0)."""
    warnings.warn(
        f"SQLiteStore.{method} is deprecated since 2.2.0 and will be removed in 3.0: "
        "ibkr_core_mcp no longer writes or reads the legacy `trades` table, so its rows stop at "
        f"the upgrade. {instead}",
        DeprecationWarning,
        stacklevel=3,
    )


class SQLiteStore:
    """Persistent SQLite store for ibkr_core_mcp local data.

    Default path: ~/.ibkr_core/store.db (IBKR_SQLITE_PATH env var).
    WAL journal mode is enabled on every connection for safe concurrent reads.

    Tables:
      trades             — LEGACY: ten fields a row; kept with its rows, written and read by
                           nothing in the package since 2.2.0 (register F20). `initialize()`
                           still creates it, and three deprecated methods still open it,
                           and warn. The trade record is the generated `flex_*` dataset
                           (`flex_store`), read through `flex_dataset`
      flex_import_log    — SHA-256 integrity manifest for imported Flex XML files
      position_snapshots — timestamped position snapshots
      backtest_results   — vectorised backtest run history
      price_alerts       — local price alert records (separate from IBKR server alerts)
      signals            — ML/indicator signal log
      session_log        — operational event log (flex_sync, startup, errors)
      pnl_snapshots      — append-only account P&L ticks (WebSocket spl topic)

    This store is NOT the claudia.db conversation store (see ConversationStore in
    claudia_ui). It holds IBKR market and trade data only.
    """

    def __init__(self, config: Config) -> None:
        """Resolve the database path and ensure its parent directory exists, mode 0700.

        Creating the directory here (rather than at first query) means a fresh
        checkout with a default `~/.ibkr_core/` path works without manual setup.
        The database file and schema are created by `initialize()`.

        `mkdir(mode=...)` applies only to a directory this call actually creates, and it
        is masked by the umask besides — so the existing-directory case is corrected
        explicitly below. That distinction is the whole finding: the live
        `~/.ibkr_core/` was `0755` because it had been created long before anyone thought
        about its mode, and a create-time-only fix would have left it that way forever.
        The directory holds the trade store, the Flex XML archive and the Drive OAuth
        token, so 0700 is the floor.

        Args:
            config: Supplies `sqlite_path`.
        """
        self._db_path = str(config.sqlite_path)
        parent = Path(self._db_path).parent
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        _restrict(parent, 0o700)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        self._restrict_db_permissions()
        return conn

    def _restrict_db_permissions(self) -> None:
        """Hold the database and both WAL sidecars at 0600. Never raises.

        `sqlite3.connect()` creates the database with `0666 & ~umask` — 0644 in practice,
        i.e. every trade this account has ever made, world-readable. It was exactly that
        on the live store — a multi-year, tens-of-megabytes trade history — until the
        2026-08-05 claudia_ui security audit measured it.

        **`-wal` and `-shm` are not incidental.** The WAL holds committed transactions
        that have not been checkpointed yet, so it carries the same content as the
        database and is created by SQLite with the same permissive default. Securing the
        main file alone would leave the most recent writes readable.

        Called from `_connect()` rather than `initialize()` because the sidecars do not
        exist until a connection opens, and because this must be **self-healing**: the
        files already on disk predate this code, so a create-time-only fix would never
        reach them. The mode is compared before chmod'ing, so the steady-state cost is
        three `stat` calls per connection and no syscall churn.
        """
        for suffix in ("", "-wal", "-shm"):
            _restrict(Path(self._db_path + suffix), 0o600)

    def initialize(self) -> None:
        """Create every table and index this store uses, if absent. Safe to re-run.

        One `executescript` covering `trades`, `position_snapshots`, `signals`,
        `backtest_results`, `price_alerts`, `pnl_snapshots`, `session_log` and
        `flex_import_log`. It does NOT create the generated `flex_*` dataset tables —
        those come from `flex_store` against `flex_schema`. There is no migration
        framework: every statement is
        `CREATE TABLE IF NOT EXISTS`, so adding a COLUMN to an existing table needs an
        explicit `ALTER` here, not just an edit to the CREATE.

        Most getters call this defensively before querying, so a caller that never
        calls it explicitly still gets a valid schema.
        """
        with self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS trades (
                    execution_id TEXT PRIMARY KEY,
                    symbol       TEXT NOT NULL,
                    side         TEXT NOT NULL,
                    size         REAL NOT NULL,
                    price        REAL NOT NULL,
                    time         TEXT NOT NULL,
                    commission   REAL DEFAULT 0.0,
                    account      TEXT DEFAULT '',
                    asset_class  TEXT DEFAULT '',
                    realized_pnl REAL DEFAULT NULL
                );

                CREATE TABLE IF NOT EXISTS position_snapshots (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    snapshot_at  TEXT NOT NULL,
                    conid        INTEGER,
                    symbol       TEXT NOT NULL,
                    position     REAL NOT NULL,
                    mkt_price    REAL DEFAULT 0.0,
                    mkt_value    REAL DEFAULT 0.0,
                    unrealized_pnl REAL DEFAULT 0.0
                );

                CREATE TABLE IF NOT EXISTS signals (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    logged_at   TEXT NOT NULL,
                    symbol      TEXT NOT NULL,
                    signal_type TEXT NOT NULL,
                    value       REAL,
                    metadata    TEXT
                );

                -- Migrations: add columns introduced in later versions
                -- These are no-ops when the column already exists (OperationalError is caught below)
            """)
            for col, defn in [
                ("asset_class", "TEXT DEFAULT ''"),
                ("realized_pnl", "REAL DEFAULT NULL"),
            ]:
                with contextlib.suppress(sqlite3.OperationalError):  # column already exists
                    conn.execute(f"ALTER TABLE trades ADD COLUMN {col} {defn}")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS backtest_results (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_at        TEXT NOT NULL,
                    symbol        TEXT NOT NULL,
                    strategy_name TEXT NOT NULL,
                    total_return  REAL,
                    sharpe        REAL,
                    sortino       REAL,
                    max_drawdown  REAL,
                    num_trades    INTEGER,
                    win_rate      REAL,
                    metadata      TEXT
                );

                CREATE TABLE IF NOT EXISTS price_alerts (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    conid        INTEGER NOT NULL,
                    symbol       TEXT    NOT NULL,
                    threshold    REAL    NOT NULL,
                    direction    TEXT    NOT NULL CHECK (direction IN ('above', 'below')),
                    created_at   TEXT    NOT NULL,
                    triggered_at TEXT
                );

                CREATE TABLE IF NOT EXISTS session_log (
                    id       INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts       TEXT NOT NULL,
                    event    TEXT NOT NULL,
                    data     TEXT
                );

                -- Import manifest: one row per Flex XML file archived to Drive.
                -- source='manual'  → user-downloaded historical archive, pre-validated.
                -- source='auto'    → ClaudIA auto-sync via Flex Web Service.
                -- sha256           → SHA-256 of XML bytes at log time; used to detect
                --                    if the Drive file was modified after import.
                -- raw_trade_count  → raw <Trade> element count in the XML.
                -- trade_id_count   → unique tradeID count (== raw unless IBKR emitted
                --                    a within-file duplicate, which should never occur).
                -- verified_at      → set when the statement is stored (by the pull, or later
                --                    by importing the file) and on each successful check;
                --                    NULL only when the pull's statement was refused (2.2.0;
                --                    no earlier version wrote NULL).
                CREATE TABLE IF NOT EXISTS flex_import_log (
                    id               INTEGER PRIMARY KEY AUTOINCREMENT,
                    filename         TEXT NOT NULL UNIQUE,
                    sha256           TEXT NOT NULL,
                    trade_id_count   INTEGER NOT NULL,
                    raw_trade_count  INTEGER NOT NULL,
                    source           TEXT NOT NULL CHECK (source IN ('manual', 'auto')),
                    imported_at      TEXT NOT NULL,
                    verified_at      TEXT
                );

                CREATE TABLE IF NOT EXISTS pnl_snapshots (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    account      TEXT NOT NULL,
                    row_type     INTEGER,
                    dpl          REAL,
                    nl           REAL,
                    upl          REAL,
                    uel          REAL,
                    mv           REAL,
                    recorded_at  TEXT NOT NULL
                );
            """)

    def upsert_trades(self, trades: list[dict[str, Any]]) -> None:
        """Insert or update trades by execution_id.

        **Deprecated since 2.2.0:** nothing in this package calls it, and the table it writes is
        read by nothing. It warns.

        `time` is normalised to ISO on the way in. Until 2.2.0 three paths wrote this table, and
        two of them disagreed about the format: `flex_query` wrote ISO (`2026-08-04T14:21:42`)
        while the live CP API path and the streaming path wrote IBKR's compact
        `20260804-14:21:42`. Because the ON CONFLICT clause below deliberately does not update
        `time` — the first observation of a fill is the authoritative one — a row captured live
        kept the compact form permanently.

        Measured on the live store 2026-08-05: 38 of 1,206 rows (3%). They were invisible
        to `get_trade_date_coverage`, which matched on the ISO shape, so the newest date
        it could report was 2026-08-04 while the table already held 2026-08-05. Normalising
        here means the read side no longer has to know that two formats ever existed.
        """
        _warn_legacy_trades(
            "upsert_trades",
            "A statement is stored by FlexQueryClient; a live fill by SQLiteStore.upsert_flex_trades_from_live.",
        )
        self.initialize()
        # Ensure new optional columns exist in every row — older callers omit them
        rows = [
            {
                "asset_class": "",
                "realized_pnl": None,
                **t,
                "time": _iso_trade_time(t.get("time")),
            }
            for t in trades
        ]
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO trades
                    (execution_id, symbol, side, size, price, time, commission, account,
                     asset_class, realized_pnl)
                VALUES
                    (:execution_id, :symbol, :side, :size, :price, :time, :commission, :account,
                     :asset_class, :realized_pnl)
                ON CONFLICT(execution_id) DO UPDATE SET
                    price=excluded.price,
                    commission=excluded.commission,
                    asset_class=COALESCE(NULLIF(excluded.asset_class,''), asset_class),
                    realized_pnl=COALESCE(excluded.realized_pnl, realized_pnl)
                """,
                rows,
            )

    # ── Complete Flex archive (one table per XML element type) ─────────────────

    def initialize_flex_tables(self) -> None:
        """Create the generated flex_* tables. Idempotent.

        Separate from initialize() because these tables are generated from
        :mod:`ibkr_core_mcp.flex_schema` rather than hand-written DDL.
        """
        from .flex_store import create_flex_tables

        self.initialize()
        with self._connect() as conn:
            create_flex_tables(conn)

    def upsert_flex_statement(self, parsed: Any) -> dict[str, int]:
        """Store every element of one parsed Flex statement. Returns rows offered per tag.

        `parsed` is a :class:`ibkr_core_mcp.flex_import.ParsedStatement`. Typed as Any to
        keep this module free of an import cycle (flex_store imports flex_import, which
        imports flex_schema — none of which should import store).
        """
        from .flex_store import upsert_flex_rows

        self.initialize_flex_tables()
        written: dict[str, int] = {}
        with self._connect() as conn:
            for tag, rows in parsed.rows.items():
                written[tag] = upsert_flex_rows(conn, tag, rows)
        return written

    def upsert_flex_trades_from_live(self, records: list[dict[str, Any]]) -> int:
        """Store live Client Portal fills into flex_trade, keyed to merge with Flex later.

        A live record carries a handful of fields; the Flex statement for the same fill
        carries 85 and arrives T+1. Both derive the same ``execution_key`` from IBKR's
        exec id, so the later Flex row lands on the same row rather than creating the
        duplicate this design previously produced 75 of.
        """
        from .flex_import import live_trade_rows
        from .flex_store import upsert_flex_rows

        rows = live_trade_rows(records)
        if not rows:
            return 0
        self.initialize_flex_tables()
        with self._connect() as conn:
            return upsert_flex_rows(conn, "Trade", rows)

    # ── Flex import manifest ───────────────────────────────────────────────────

    def log_flex_import(
        self,
        filename: str,
        sha256: str,
        trade_id_count: int,
        raw_trade_count: int,
        source: str,
        imported_at: str,
        verified_at: str | None = None,
    ) -> None:
        """Insert or replace a Flex XML import record in the manifest.

        ON CONFLICT(filename) updates all fields except filename itself. The conflict
        case arises when fetch_trades is retried for the same account+date (producing
        the same filename), e.g. after a transient error or the double-start bug seen
        in session_log. Hash and counts are updated to reflect the latest fetch.

        source must be 'manual' (user-downloaded historical archive, pre-validated)
        or 'auto' (ClaudIA Flex Web Service sync).
        """
        self.initialize()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO flex_import_log
                    (filename, sha256, trade_id_count, raw_trade_count, source,
                     imported_at, verified_at)
                VALUES
                    (:filename, :sha256, :trade_id_count, :raw_trade_count, :source,
                     :imported_at, :verified_at)
                ON CONFLICT(filename) DO UPDATE SET
                    sha256          = excluded.sha256,
                    trade_id_count  = excluded.trade_id_count,
                    raw_trade_count = excluded.raw_trade_count,
                    imported_at     = excluded.imported_at,
                    verified_at     = excluded.verified_at
                """,
                {
                    "filename": filename,
                    "sha256": sha256,
                    "trade_id_count": trade_id_count,
                    "raw_trade_count": raw_trade_count,
                    "source": source,
                    "imported_at": imported_at,
                    "verified_at": verified_at,
                },
            )

    def get_flex_import_entry(self, filename: str) -> dict[str, Any] | None:
        """Return the manifest entry for a filename, or None if not yet logged."""
        self.initialize()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM flex_import_log WHERE filename = ?", (filename,)).fetchone()
        return dict(row) if row else None

    def get_flex_import_log(self) -> list[dict[str, Any]]:
        """Return all manifest entries ordered by imported_at ascending."""
        self.initialize()
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM flex_import_log ORDER BY imported_at ASC").fetchall()
        return [dict(r) for r in rows]

    def mark_flex_import_verified(self, filename: str, verified_at: str) -> None:
        """Set verified_at for a manifest entry after a successful integrity check."""
        self.initialize()
        with self._connect() as conn:
            conn.execute(
                "UPDATE flex_import_log SET verified_at = ? WHERE filename = ?",
                (verified_at, filename),
            )

    def mark_refused_flex_import_stored(self, filename: str, verified_at: str) -> bool:
        """Set verified_at on the manifest row a refused pull left NULL, now that its file is stored.

        Only a NULL is set: a row already verified keeps its time. Returns whether a row
        changed. `verify_flex_import` lists a NULL row "refused at pull, re-import" and never
        sets it from a tradeID check (review finding 1, 2026-12-11), so this, called when the
        file itself is stored again, is what ends that mark.
        """
        self.initialize()
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE flex_import_log SET verified_at = ? WHERE filename = ? AND verified_at IS NULL",
                (verified_at, filename),
            )
        return cursor.rowcount > 0

    def get_all_execution_ids(self) -> set[str]:
        """Return the set of all execution_ids stored in the LEGACY `trades` table.

        **Deprecated since 2.2.0, with the table (register F20).** It warns; the table is no
        longer written (2.2.0). `verify_flex_import` no longer calls it: it compares an
        archive's tradeIDs with the Flex dataset's (`flex_dataset.FlexDataset.trade_ids`),
        because that is the dataset every reader reports from. The set this returns mixes two
        id spaces — IBKR's `tradeID` for a row a statement wrote, IBKR's exec id for a row
        captured live — which is why it is not redefined in place. Does not modify data.
        """
        _warn_legacy_trades("get_all_execution_ids", "Use FlexDataset.trade_ids.")
        self.initialize()
        with self._connect() as conn:
            rows = conn.execute("SELECT execution_id FROM trades").fetchall()
        return {r["execution_id"] for r in rows}

    @staticmethod
    def _settled_newest_date(conn: sqlite3.Connection) -> str | Literal[False] | None:
        """Newest **settled** trade date — `flex_trade` rows sourced from a statement.

        Three distinct answers, because two of them used to be one:

        * a date — the newest settled trade;
        * ``None`` — **no Flex dataset exists** (an older store, or one that has never
          synced), so the caller should fall back to the whole-table answer;
        * ``False`` — the table exists and is **empty**, which is not the same thing at
          all. Falling back there reports the legacy table's freshness on behalf of a
          Flex dataset that holds nothing, and that is exactly the state a rebuild
          importing zero statements leaves behind. It drives `flex_dataset_empty`; the
          staleness verdict itself reads the statement's `toDate` (`_statement_through`),
          which is None in that state and so reads stale as well.

        Deliberately excludes `source='live'`: those are the fills whose statement has
        not arrived, and counting them would mark the store current precisely when a
        pull is due.
        """
        try:
            row = conn.execute("SELECT MAX(trade_date_iso) FROM flex_trade WHERE source = 'flex'").fetchone()
        except sqlite3.DatabaseError:
            return None  # table absent — store predates the Flex dataset
        if row and row[0]:
            return str(row[0])
        return False  # table present, no settled rows — a wiped or never-imported dataset

    @staticmethod
    def _statement_through(conn: sqlite3.Connection) -> date | None:
        """The newest statement day the store holds — IBKR's own `toDate` — or None.

        Read from `flex_change_in_nav`, one row per statement, falling back to the settled rows
        of `flex_trade` (every archive row carries its statement's header dates). It is the
        statement's date, not a trade's: a weekday with no fills still has a statement, and a
        store holding it is current. Anything unreadable or unparseable is None — never a
        guess — and None reads as stale.
        """
        for sql in (
            "SELECT MAX(stmt_to_date) FROM flex_change_in_nav",
            "SELECT MAX(stmt_to_date) FROM flex_trade WHERE source = 'flex'",
        ):
            try:
                row = conn.execute(sql).fetchone()
            except sqlite3.DatabaseError:
                continue  # table absent — an older store, or a differently shaped archive
            if row and row[0]:
                try:
                    return datetime.strptime(str(row[0]), "%Y%m%d").date()
                except ValueError:
                    log.warning("unparseable stmt_to_date %r in the Flex archive", row[0])
                    return None
        return None

    def get_trade_date_coverage(self, gap_threshold_days: int = 45, *, now: datetime | None = None) -> dict[str, Any]:
        """Return trade activity distribution from the Flex dataset, and whether it is current.

        Reports the date range and periods with no recorded executions.
        This is an ACTIVITY REPORT, not an import integrity check:
        - Periods with no trades may reflect genuine inactivity (e.g. a 30-day hold)
          or missing imports — only the account holder can distinguish the two.
        - Data values are never validated or modified: IBKR is the authoritative source.
        - To verify import completeness against source XMLs, use verify_flex_import.

        **The report and the staleness flag answer two different questions and read two
        different things.**

        The *report* (oldest / newest / total / gaps) covers **every execution in
        `flex_trade`, once** — the operator's 2026-08-05 rule, "the activity report must see
        every row", applied to the table every other reader uses. A statement row is dated by
        IBKR's trade date. A placeholder — a fill captured from the Client Portal before its
        statement — is dated by its own fill time, the only date it has, so a stretch of
        live-only activity is never reported as a gap (ClaudIA's system prompt tells the model
        that date gaps are verified inactivity; a fabricated one would be passed on as fact).
        When the statement arrives it lands on the placeholder's row, so the execution is
        still counted once.

        Until 2.2.0 the report read the legacy `trades` table (register F20), where a fill
        captured live and later delivered by Flex sits under two ids: measured 2026-09-30 on
        the operator's store, 1,388 rows for 1,255 executions, and 413 "trade dates" — the
        calendar date of each fill's clock time — for 393 IBKR trade dates; one of the five
        45-day gaps moved by three calendar days, because its edge was a Friday-evening FX fill
        after the IdealPro day roll, which IBKR books to the Monday. Since 2.2.0 the package
        neither reads nor writes the legacy table: `initialize()` still creates it, and three
        deprecated public methods still open it.

        The *staleness* flag is one sentence (operator rule, claudia_ui 2026-09-28): **the
        store is current when it holds the statement for the weekday before today (ET)**.
        "Holds" is read from IBKR's own `toDate` in the Flex archive (`_statement_through`),
        never from a trade date — a weekday with no fills still has a statement. "The weekday
        before today" is `newest_statement_day(now)`: no clock time and no exchange calendar,
        because IBKR issues statements on weekdays, holidays included (measured on 29
        statements). Until 2026-09-29 (claudia_ui #72, register F19) the flag compared the
        newest settled TRADE date with the NYSE session before the last one, so on day D a
        store through D-2 read `stale: False` all day — measured 2026-09-24 at 13:01Z and
        16:33Z — and the consumer that trusted it pulled nothing. Flex is T+1, so today's
        live fill is precisely the trade whose settled record has *not* arrived:
        `settled_newest` (the newest settled trade) is reported beside the flag and never
        decides it.

        Args:
            gap_threshold_days: A run of calendar days without a trade longer than this is
                reported as a gap.
            now: The instant the verdict is for — the current time by default. Aware,
                because the day is decided on the ET calendar (`newest_statement_day`).

        Returns:
            The same keys on every path, an empty table included (F1: the empty path used to
            return four of them, so a consumer's `cov.get("stale")` could not tell "no
            verdict" from "current"): `oldest`, `newest`, `days_since_newest` (None when the
            table is empty), `settled_newest`, `days_since_settled` (None when no settled
            trade exists), `flex_dataset_empty` (the Flex tables exist and hold no settled
            row), `statement_through` (IBKR's `toDate` of the newest statement held, ISO, or
            None), `newest_statement_day` (the weekday before today in ET, ISO), `stale`
            (`statement_through` is None or earlier than `newest_statement_day`),
            `total_trades`, `gaps`. Both day counts use the ET date of `now`.
        """
        self.initialize()
        with self._connect() as conn:
            try:
                rows = conn.execute(
                    "SELECT DISTINCT CASE WHEN source = 'flex' THEN trade_date_iso"
                    " ELSE substr(date_time_iso, 1, 10) END AS d"
                    " FROM flex_trade WHERE d IS NOT NULL ORDER BY d"
                ).fetchall()
                total = conn.execute("SELECT COUNT(*) FROM flex_trade").fetchone()[0]
            except sqlite3.DatabaseError:
                rows, total = [], 0  # no Flex dataset in this store — nothing to report
            settled_newest = self._settled_newest_date(conn)
            held = self._statement_through(conn)

        moment = now if now is not None else datetime.now(tz=_ET)
        today = moment.astimezone(_ET).date()
        expected = newest_statement_day(moment)

        dates = [date.fromisoformat(r["d"]) for r in rows]
        gaps: list[dict[str, Any]] = []
        for i in range(1, len(dates)):
            delta = (dates[i] - dates[i - 1]).days
            if delta > gap_threshold_days:
                # The missing window starts the day after the last trade and ends
                # the day before the next trade — that's the exact range to request.
                fill_from = (dates[i - 1] + timedelta(days=1)).isoformat()
                fill_to = (dates[i] - timedelta(days=1)).isoformat()
                gaps.append(
                    {
                        "gap_start": dates[i - 1].isoformat(),
                        "gap_end": dates[i].isoformat(),
                        "calendar_days": delta,
                        "request_from": fill_from,
                        "request_to": fill_to,
                    }
                )

        newest = dates[-1] if dates else None
        settled = date.fromisoformat(settled_newest) if isinstance(settled_newest, str) else None
        return {
            "oldest": dates[0].isoformat() if dates else None,
            "newest": newest.isoformat() if newest else None,
            "days_since_newest": (today - newest).days if newest else None,
            # `newest` counts a placeholder's fill date; `settled_newest` is the newest
            # statement trade date. They differ exactly when a fill is waiting for its
            # statement, and a caller never has to mix them.
            "settled_newest": settled.isoformat() if settled else None,
            "days_since_settled": (today - settled).days if settled else None,
            "flex_dataset_empty": settled_newest is False,
            "statement_through": held.isoformat() if held else None,
            "newest_statement_day": expected.isoformat(),
            "stale": held is None or held < expected,
            "total_trades": total,
            "gaps": gaps,
        }

    @staticmethod
    def get_market_calendar_context(
        exchanges: list[str] | None = None,
        *,
        today: date | None = None,
    ) -> dict[str, Any]:
        """Return trading calendar context for one or more exchanges.

        Covers the full current year (past + future) plus the next calendar year,
        giving complete holiday visibility with minimal data (~10-15 holidays/exchange/year).

        **Who holds a session today is answered per exchange** (`sessions_today`, claudia_ui
        #78, register F24, 2026-09-29): `is_trading_day` is the *primary* exchange's flag and
        `holidays_by_exchange` is built from weekdays, so a consumer asking "who is open?" on a
        Saturday found nobody in any holiday list and read every exchange as open. Each
        exchange's own calendar answers `is_session(today)`: a Saturday is False everywhere, a
        Friday is False for Tadawul (Sun–Thu), a NYSE holiday says nothing about CME or London.
        Operator rule (claudia_ui 2026-09-26): the regular weekly schedule decides first,
        holidays only subtract, no exchange opens on its weekend — which is exactly what a
        calendar's session set encodes. On the failure marker the key is None: unknown, never
        an empty map that reads as "nobody open".

        **A half day is said, with its time** (`early_closes_today`, register F18, 2026-10-02):
        `{code: {"close": "HH:MM", "tz": IANA zone}}` for each exchange whose session today ends
        early, in that exchange's own time; empty on an ordinary day, None on the failure marker.
        The data is the calendar library's; the exchanges' own pages are the witness
        (`scripts/calendar_half_days.py` lists what to compare). Checked 2026-10-02 against
        eight exchanges: open / closed / half day agreed on 17 of 17 dates; the time agreed for
        NYSE, London, Sydney and Toronto and differed by thirty minutes for Istanbul.
        **CME is never given a time**: its holiday hours differ by product group and the library
        holds one closing time for all of them, so `futures["holiday_schedule_today"]` says only
        that today is such a day (None when unknown) and the note points at CME's own calendar.

        Args:
            exchanges: MIC codes; None for the 20-exchange default below. A list REPLACES
                the default rather than extending it.
            today: The day the verdicts are for; the current local date by default. With a
                date given, `last_trading_day` / `next_trading_day` are relative to that
                day's midnight UTC, and the process cache keys on it.

        Default: 20 exchanges covering full G20 + Eurex (XNYS, CME, XLON, XETR, XEUR,
        XPAR, XMIL, XTKS, XHKG, XSHG, XBOM, XKRX, XASX, XTSE, BVMF, XMEX, XJSE,
        XSAU, XIDX, XIST). Pass a custom list to restrict to a subset.

        Uses the exchange_calendars library (MIC codes, not IBKR venue codes).
        Process-level cache keyed by (today's date, tuple of exchange codes): first
        call per day is ~3.4s (numpy array loading for 20 exchanges); subsequent calls
        are ~0.01ms. Cache auto-invalidates at midnight (new date = new cache key).

        CME futures schedule injected from _FUTURES_SCHEDULE (static, CT hours).
        cme_open_nyse_closed: computed dynamically — CME sessions where NYSE is closed
        (MLK Day, Presidents Day, Memorial Day, Juneteenth, Labor Day, etc.).

        Source (exchange_calendars library): https://github.com/gerrymanoim/exchange_calendars
        Source (CME product hours): https://www.cmegroup.com/trading-hours.html
        """
        if exchanges is None:
            # Full G20 coverage + Eurex futures. Excludes Russia (XMOS — IBKR
            # suspended most Russian securities since 2022 sanctions) and
            # Argentina (XBUE — capital controls, very limited IBKR access).
            # Saudi Arabia (XSAU) trades Sun–Thu; Fridays appear as "holidays"
            # from a Mon–Fri perspective — this is correct, not a data error.
            exchanges = [
                # US
                "XNYS",
                "CME",
                # Europe — equities + Eurex derivatives
                "XLON",
                "XETR",
                "XEUR",
                "XPAR",
                "XMIL",
                # Asia-Pacific
                "XTKS",
                "XHKG",
                "XSHG",
                "XBOM",
                "XKRX",
                "XASX",
                # Americas (ex-US)
                "XTSE",
                "BVMF",
                "XMEX",
                # Africa / Middle East
                "XJSE",
                "XSAU",
                # Other G20
                "XIDX",
                "XIST",
            ]
        try:
            asked = today
            today = asked if asked is not None else date.today()
            _cache_key = (today.isoformat(), tuple(exchanges))
            if _cache_key in _market_calendar_cache:
                return _market_calendar_cache[_cache_key]

            import exchange_calendars as ec
            from pandas import Timestamp

            now = Timestamp.now(tz="UTC") if asked is None else Timestamp(asked, tz="UTC")
            year_start = date(today.year, 1, 1)
            year_end = date(today.year + 1, 12, 31)

            primary = ec.get_calendar(exchanges[0])
            last_td = primary.previous_close(now).date()
            next_td = primary.next_open(now).date()
            is_trading_day = bool(primary.is_session(Timestamp(today)))

            # Build all weekdays in current year + next year
            all_weekdays = {
                year_start + timedelta(days=i)
                for i in range((year_end - year_start).days + 1)
                if (year_start + timedelta(days=i)).weekday() < 5
            }

            import contextlib

            holidays_by_exchange: dict[str, list[str]] = {}
            sessions_today: dict[str, bool] = {}
            early_closes_today: dict[str, dict[str, str]] = {}
            for xcode in exchanges:
                with contextlib.suppress(Exception):
                    cal = ec.get_calendar(xcode)
                    # Cap end to calendar's precomputed range (~1 year from today)
                    cal_end = min(year_end, cal.last_session.date())
                    cal_start = max(year_start, cal.first_session.date())
                    sessions = set(cal.sessions_in_range(Timestamp(cal_start), Timestamp(cal_end)).date)
                    weekdays_in_range = {d for d in all_weekdays if cal_start <= d <= cal_end}
                    # Both verdicts from this exchange's own calendar, assigned together so a
                    # failure on either leaves the exchange out of both maps, never in one.
                    holidays = sorted(d.isoformat() for d in (weekdays_in_range - sessions))
                    open_today = bool(cal.is_session(Timestamp(today)))
                    # A half day, in the exchange's own time and zone. Never for CME: the
                    # library holds one closing time and CME's differ by product (below).
                    closes_early = xcode != "CME" and open_today and Timestamp(today) in cal.early_closes
                    close = (
                        cal.session_close(Timestamp(today)).tz_convert(cal.tz).strftime("%H:%M") if closes_early else ""
                    )
                    holidays_by_exchange[xcode] = holidays
                    sessions_today[xcode] = open_today
                    if closes_early:
                        early_closes_today[xcode] = {"close": close, "tz": str(cal.tz)}

            # Days CME trades when NYSE is closed — futures keep going on equity holidays
            cme_extra: list[str] = []
            # Whether Globex runs a holiday schedule today: the library's CME early-close days
            # are the days CME's own calendar lists as holiday schedules (checked 2026-10-02).
            # None when the calendar could not be read — unknown, not "a regular day".
            holiday_schedule_today: bool | None = None
            with contextlib.suppress(Exception):
                cme_cal = ec.get_calendar("CME")
                holiday_schedule_today = bool(Timestamp(today) in cme_cal.early_closes)
                nyse_cal = ec.get_calendar("XNYS")
                cme_cap = min(year_end, cme_cal.last_session.date())
                nyse_cap = min(year_end, nyse_cal.last_session.date())
                range_cap = min(cme_cap, nyse_cap)
                cme_sessions = set(cme_cal.sessions_in_range(Timestamp(year_start), Timestamp(range_cap)).date)
                nyse_sessions = set(nyse_cal.sessions_in_range(Timestamp(year_start), Timestamp(range_cap)).date)
                cme_extra = sorted(d.isoformat() for d in (cme_sessions - nyse_sessions))

            result = {
                "today": today.isoformat(),
                "is_trading_day": is_trading_day,
                "last_trading_day": last_td.isoformat(),
                "next_trading_day": next_td.isoformat(),
                "primary_exchange": exchanges[0],
                "sessions_today": sessions_today,
                "early_closes_today": early_closes_today,
                "holidays_by_exchange": holidays_by_exchange,
                "futures": _FUTURES_SCHEDULE
                | {"cme_open_nyse_closed": cme_extra, "holiday_schedule_today": holiday_schedule_today},
            }
            _market_calendar_cache[_cache_key] = result
            return result
        except Exception as exc:
            # An error MARKER, not {}. A bare empty dict made every caller's
            # `cal.get("is_trading_day")` return None — falsy, i.e. "the market is
            # closed" — from a failed exchange_calendars import or a bad MIC lookup.
            # is_trading_day is explicitly None so that reading it as a boolean is
            # wrong in a way someone notices, rather than wrong in the safe-looking
            # direction. Public API, consumed by claudia_ui.
            log.warning("get_market_calendar_context failed: %s: %s", type(exc).__name__, exc)
            return {
                "error": f"{type(exc).__name__}: {exc}",
                "is_trading_day": None,
                "sessions_today": None,
                "early_closes_today": None,
            }

    _ALLOWED_TIME_COLS = frozenset({"time", "snapshot_at", "logged_at"})

    @staticmethod
    def _apply_filters(
        query: str,
        params: list[Any],
        symbol: str | None,
        start: str | None,
        end: str | None,
        time_col: str,
    ) -> tuple[str, list[Any]]:
        if time_col not in SQLiteStore._ALLOWED_TIME_COLS:
            raise ValueError(f"Invalid time_col {time_col!r}. Allowed: {sorted(SQLiteStore._ALLOWED_TIME_COLS)}")
        if symbol:
            query += " AND symbol = ?"
            params.append(symbol.upper())
        if start:
            query += f" AND {time_col} >= ?"
            params.append(start)
        if end:
            query += f" AND {time_col} <= ?"
            params.append(end)
        return query, params

    def get_trades(
        self,
        symbol: str | None = None,
        start: str | None = None,
        end: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return rows of the LEGACY `trades` table, optionally filtered by symbol and time.

        **Deprecated since 2.2.0 (register F20): nothing in this package reads this table any
        more, and a consumer should not either.** It carries no realised P&L for the 822 rows imported
        before 2026-05-26, and holds a fill captured live and later delivered by Flex under
        two ids. Trade history and realised P&L are `flex_dataset.FlexDataset.executions`
        and `realised_window`. The package no longer writes the table either, so its rows stop
        at the upgrade. It warns, and is removed in 3.0.

        `start`/`end` are compared with the row's ISO timestamp as text, so a date-only
        `end` excludes that day's fills.
        """
        _warn_legacy_trades("get_trades", "Use FlexDataset.executions.")
        self.initialize()
        query, params = self._apply_filters("SELECT * FROM trades WHERE 1=1", [], symbol, start, end, "time")
        query += " ORDER BY time DESC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]

    def snapshot_positions(self, positions: list[dict[str, Any]]) -> None:
        """Save a timestamped snapshot of current positions."""
        self.initialize()
        now = datetime.now(tz=UTC).isoformat()
        rows = [
            {
                "snapshot_at": now,
                "conid": p.get("conid"),
                "symbol": p.get("symbol", ""),
                "position": p.get("position", 0.0),
                "mkt_price": p.get("mktPrice", 0.0),
                "mkt_value": p.get("mktValue", 0.0),
                "unrealized_pnl": p.get("unrealizedPnl", 0.0),
            }
            for p in positions
        ]
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO position_snapshots
                    (snapshot_at, conid, symbol, position, mkt_price, mkt_value, unrealized_pnl)
                VALUES
                    (:snapshot_at, :conid, :symbol, :position, :mkt_price, :mkt_value, :unrealized_pnl)
                """,
                rows,
            )

    def record_pnl_snapshot(
        self,
        account: str,
        row_type: int | None,
        dpl: float | None,
        nl: float | None,
        upl: float | None,
        uel: float | None,
        mv: float | None,
    ) -> None:
        """Insert one P&L snapshot row. Called once per WS spl tick — append-only, no dedup."""
        self.initialize()
        now = datetime.now(tz=UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO pnl_snapshots (account, row_type, dpl, nl, upl, uel, mv, recorded_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (account, row_type, dpl, nl, upl, uel, mv, now),
            )

    def get_latest_pnl(self, account: str | None = None) -> dict[str, Any] | None:
        """Most recent P&L snapshot, optionally filtered by account. None if never recorded
        (e.g. server never started with --stream)."""
        self.initialize()
        query = "SELECT * FROM pnl_snapshots"
        params: list[Any] = []
        if account:
            query += " WHERE account = ?"
            params.append(account)
        query += " ORDER BY recorded_at DESC, id DESC LIMIT 1"
        with self._connect() as conn:
            row = conn.execute(query, params).fetchone()
        return dict(row) if row else None

    def get_position_history(
        self,
        symbol: str | None = None,
        start: str | None = None,
        end: str | None = None,
    ) -> pd.DataFrame:
        """Return rows from `position_snapshots`, newest first, as a DataFrame.

        Args:
            symbol: Restrict to one symbol. None returns every symbol.
            start: Inclusive lower bound on `snapshot_at` (ISO-8601 string).
            end: Inclusive upper bound on `snapshot_at` (ISO-8601 string).

        Returns:
            DataFrame with columns `symbol`, `conid`, `position`, `mkt_price`,
            `mkt_value`, `unrealized_pnl`, `snapshot_at`. Empty (but with those
            columns present) when nothing matches, so callers can index it either way.
        """
        self.initialize()
        query, params = self._apply_filters(
            "SELECT * FROM position_snapshots WHERE 1=1", [], symbol, start, end, "snapshot_at"
        )
        query += " ORDER BY snapshot_at"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        if not rows:
            return pd.DataFrame(
                columns=["id", "snapshot_at", "conid", "symbol", "position", "mkt_price", "mkt_value", "unrealized_pnl"]
            )
        return pd.DataFrame([dict(r) for r in rows])

    def log_signal(
        self,
        symbol: str,
        signal_type: str,
        value: float,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Record a signal (from ML model, scanner, or indicator)."""
        self.initialize()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO signals (logged_at, symbol, signal_type, value, metadata)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    datetime.now(tz=UTC).isoformat(),
                    symbol.upper(),
                    signal_type,
                    value,
                    json.dumps(metadata) if metadata else None,
                ),
            )

    def get_signals(
        self,
        symbol: str | None = None,
        start: str | None = None,
        end: str | None = None,
    ) -> pd.DataFrame:
        """Return logged signals as DataFrame, optionally filtered by symbol and date range.

        Returns an empty DataFrame with the correct schema if no rows match.
        Sorted ascending by logged_at.
        """
        self.initialize()
        query, params = self._apply_filters("SELECT * FROM signals WHERE 1=1", [], symbol, start, end, "logged_at")
        query += " ORDER BY logged_at"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        if not rows:
            return pd.DataFrame(columns=["id", "logged_at", "symbol", "signal_type", "value", "metadata"])
        return pd.DataFrame([dict(r) for r in rows])

    def save_backtest(self, result: dict[str, Any]) -> int:
        """Store a backtest result dict[str, Any]. Returns row id."""
        self.initialize()
        now = datetime.now(tz=UTC).isoformat()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO backtest_results
                    (run_at, symbol, strategy_name, total_return, sharpe, sortino,
                     max_drawdown, num_trades, win_rate, metadata)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    result.get("symbol", ""),
                    result.get("strategy_name", ""),
                    result.get("total_return"),
                    result.get("sharpe"),
                    result.get("sortino"),
                    result.get("max_drawdown"),
                    result.get("num_trades"),
                    result.get("win_rate"),
                    json.dumps(result.get("metadata")) if result.get("metadata") else None,
                ),
            )
            return cursor.lastrowid or 0

    def get_backtests(self, symbol: str | None = None, strategy: str | None = None) -> list[dict[str, Any]]:
        """Return backtest results, optionally filtered by symbol and strategy name.

        Results are sorted by run_at descending (most recent first).
        """
        self.initialize()
        query = "SELECT * FROM backtest_results WHERE 1=1"
        params: list[Any] = []
        if symbol:
            query += " AND symbol = ?"
            params.append(symbol.upper())
        if strategy:
            query += " AND strategy_name = ?"
            params.append(strategy)
        query += " ORDER BY run_at DESC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]

    def add_alert(self, conid: int, symbol: str, threshold: float, direction: str) -> int:
        """Insert a price alert. direction must be 'above' or 'below'. Returns new id."""
        if direction not in ("above", "below"):
            raise ValueError(f"direction must be 'above' or 'below', got {direction!r}")
        self.initialize()
        now = datetime.now(tz=UTC).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO price_alerts (conid, symbol, threshold, direction, created_at) VALUES (?, ?, ?, ?, ?)",
                (conid, symbol.upper(), threshold, direction, now),
            )
            return cur.lastrowid or 0

    def get_alerts(self, active_only: bool = True) -> list[dict[str, Any]]:
        """Return alerts; active_only=True excludes already-triggered alerts."""
        self.initialize()
        query = "SELECT * FROM price_alerts"
        if active_only:
            query += " WHERE triggered_at IS NULL"
        query += " ORDER BY created_at DESC"
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(query).fetchall()]

    def log_entry(self, event: str, **data: Any) -> None:
        """Append an event to the local session_log table."""
        self.initialize()
        now = datetime.now(tz=UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO session_log (ts, event, data) VALUES (?, ?, ?)",
                (now, event, json.dumps(data) if data else None),
            )

    def get_log(self, n: int = 100, event: str | None = None) -> list[dict[str, Any]]:
        """Return the last n session log entries, optionally filtered by event name."""
        self.initialize()
        query = "SELECT * FROM session_log"
        params: list[Any] = []
        if event:
            query += " WHERE event = ?"
            params.append(event)
        query += " ORDER BY id DESC LIMIT ?"
        params.append(n)
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in reversed(rows)]

    def mark_alert_triggered(self, alert_id: int) -> None:
        """Record that an alert fired by setting triggered_at to now."""
        self.initialize()
        now = datetime.now(tz=UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                "UPDATE price_alerts SET triggered_at = ? WHERE id = ?",
                (now, alert_id),
            )
