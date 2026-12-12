"""FlexQueryClient — historical trade sync via the IBKR Flex Web Service.

The Client Portal API only exposes a short trailing window of executions. The Flex
Web Service is the supported route to unlimited trade history, at the cost of a
T+1 delay: a Flex statement covers completed activity, so today's fills appear
tomorrow. Use `client.py` for live orders and this module for the archive.

Two-step protocol: request a report reference, then poll for the generated XML.
Error 1001 is a *transient generation failure* — retry it. It is not a rate limit,
despite reading like one; assuming otherwise caused a real misdiagnosis in this
codebase (see the API-Docs-First table in `CLAUDE.md`). XML is parsed with
defusedxml, since the payload is externally supplied.

Base URL is `ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/`
(not `gdcdyn…`, the other historical wrong assumption). Setup and constraints:
`docs/flex-query-reference.md`
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from dataclasses import dataclass, field, replace
from datetime import date
from typing import TYPE_CHECKING, Any

import defusedxml.ElementTree as ET
import requests

from ibkr_core_mcp.config import Config
from ibkr_core_mcp.exceptions import FlexQueryError
from ibkr_core_mcp.flex_sync import dataset_fingerprint
from ibkr_core_mcp.redaction import redact_error, redact_text

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class FlexArchiveResult:
    """Outcome of writing one statement into the generated ``flex_*`` tables.

    Exists because the previous return value — a plain ``dict`` of per-element row
    counts — could not express "refused". An empty dict meant both "IBKR added a field,
    so nothing was imported" and "this statement legitimately had no rows", and the
    callers discarded it either way.

    ``kind`` is one of ``not-a-statement`` (download the statement again), ``schema-drift``
    (regenerate the schema), ``parser-drift``, ``database``, or ``unexpected``; ``None`` when
    :attr:`ok`. ``not-a-statement`` was reported as ``schema-drift`` until 2.2.0 (review
    finding 6, 2026-12-11).

    ``reason`` is the exception's text through `redact_text`: one line, secret shapes
    scrubbed, at most 300 characters. The Flex tools show it to the model and the session
    log keeps it, so it is redacted here, where it is built, and not by each tool that
    prints it (2.2.0). The whole text stays in the log line written beside it.

    ``trade_count`` is the number of ``<Trade>`` elements the statement holds, refused or not;
    ``None`` when the payload is not a statement. A statement the Flex import cannot parse returns
    no trade list, and this is how `sync_flex_trades` still says how many trades IBKR sent
    (review finding 2, 2026-12-11).
    """

    ok: bool
    src_file: str
    rows: dict[str, int] = field(default_factory=dict)
    kind: str | None = None
    reason: str | None = None
    trade_count: int | None = None

    @property
    def remedy(self) -> str:
        """The one action that resolves this failure, phrased for a tool response."""
        if self.kind == "not-a-statement":
            return "this file is not a Flex statement: download the statement again and import that in its place"
        if self.kind == "schema-drift":
            return "python scripts/audit_flex_xml.py --src ~/.ibkr_core/flex_archive, then re-sync"
        if self.kind == "parser-drift":
            return "regenerate the schema and re-run; the parser and schema disagree"
        return "check the ibkr_core_mcp logs for the full traceback"


@dataclass(frozen=True)
class FlexBackupResult:
    """What became of the `store.db` Drive backup after one pull.

    ``status`` is one of:

    * ``uploaded`` — the dataset moved, or could not be fingerprinted, and the snapshot
      reached Drive;
    * ``unchanged`` — the pull brought nothing new, so the backup was left as it is;
    * ``failed`` — the upload raised; ``reason`` says why, redacted. It never fails the pull:
      the statement is already in the store;
    * ``not-configured`` — no Drive folder is configured, so there is no backup to make and
      Drive was not asked (see `FlexQueryClient._drive_configured`).
    """

    status: str
    reason: str | None = None


if TYPE_CHECKING:
    from ibkr_core_mcp.cache import GDriveCache
    from ibkr_core_mcp.store import SQLiteStore

# Official IBKR Flex Web Service endpoints.
# Source: https://www.ibkrguides.com/clientportal/performanceandstatements/flex3.htm
_BASE_URL = "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/SendRequest"

# IBKR Flex GetStatement URL allowlist (SSRF guard).
# Official docs show ndcdyn for both steps, but live API returns gdcdyn for GetStatement.
# Both are legitimate IBKR Flex subdomains — allowlist covers both.
# Observed 2026-06-26: SendRequest → ndcdyn; GetStatement URL returned by IBKR → gdcdyn.
_ALLOWED_URL_PREFIXES = (
    "https://ndcdyn.interactivebrokers.com/",
    "https://gdcdyn.interactivebrokers.com/",
)

# Required by IBKR for programmatic access (documented requirement).
_REQUEST_HEADERS = {"User-Agent": "Python/3"}
_MAX_POLL_RETRIES = 5
_POLL_SLEEP = 3

# Official IBKR Flex Web Service Version 3 error codes.
# Source: https://www.ibkrguides.com/clientportal/performanceandstatements/flex3error.htm
# Page last updated 2025-08-18 (re-verified live 2026-07-10; supersedes a stale 2025-10-03
# note from the original 2026-06-30 Firecrawl scrape). All 21 codes present.
# Format: code → (short_description, action)
_FLEX_ERROR_CODES: dict[str, tuple[str, str]] = {
    "1001": (
        "Statement could not be generated at this time.",
        "Transient — retry in a few minutes. If consistently failing, verify the Flex query "
        "is saved and enabled in IBKR (Reports → Flex Queries).",
    ),
    "1003": (
        "Statement is not available.",
        "The report for this date range does not exist or has not been generated.",
    ),
    "1004": (
        "Statement is incomplete at this time.",
        "Transient — data is still being assembled, retry shortly.",
    ),
    "1005": ("Settlement data is not ready.", "Transient — retry shortly."),
    "1006": ("FIFO P/L data is not ready.", "Transient — retry shortly."),
    "1007": ("MTM P/L data is not ready.", "Transient — retry shortly."),
    "1008": ("MTM and FIFO P/L data are not ready.", "Transient — retry shortly."),
    "1009": (
        "Server overload preventing statement generation.",
        "Transient — IBKR servers busy, retry later.",
    ),
    "1010": (
        "Legacy Flex Queries are no longer supported.",
        "Action required: convert your query to Activity Flex in IBKR Account Management.",
    ),
    "1011": (
        "Service account is inactive.",
        "Contact IBKR — the account linked to this query is inactive.",
    ),
    "1012": (
        "Token has expired.",
        "Regenerate token: IBKR → Reports → Flex Web Service → regenerate token, update IBKR_FLEX_TOKEN in .env.",
    ),
    "1013": (
        "IP restriction.",
        "Your IP address is not whitelisted for this token. Check the token's IP filter settings in IBKR.",
    ),
    "1014": (
        "Query is invalid.",
        "IBKR_FLEX_QUERY_ID in .env does not match a saved Flex query. "
        "Check: IBKR → Reports → Flex Queries → note the Query ID.",
    ),
    "1015": (
        "Token is invalid.",
        "IBKR_FLEX_TOKEN in .env is wrong or has been regenerated. "
        "Get the current token: IBKR → Reports → Flex Web Service.",
    ),
    "1016": (
        "Account is invalid.",
        "The account associated with this Flex query is invalid or inaccessible.",
    ),
    "1017": (
        "Reference code is invalid.",
        "Internal polling error — retry the sync. If persistent, the statement URL may have expired.",
    ),
    "1018": (
        "Too many requests from this token.",
        "Rate limit: max 1 request/second, 10 requests/minute per token. Wait 1 minute and retry.",
    ),
    "1019": (
        "Statement generation in progress.",
        "Transient — IBKR is generating the report, retry in 30 seconds.",
    ),
    "1020": (
        "Invalid request or unable to validate request.",
        "Check that IBKR_FLEX_TOKEN and IBKR_FLEX_QUERY_ID are correctly formatted in .env.",
    ),
    "1021": (
        "Statement could not be retrieved at this time.",
        "Transient — retry shortly.",
    ),
    # 1025 is not in the official table but has been observed in practice.
    # IBKR returns it as a Warn when a token has been locked after repeated failures.
    "1025": (
        "Query locked due to too many failed attempts.",
        "Regenerate your Flex token: IBKR → Reports → Flex Web Service → regenerate token, "
        "update IBKR_FLEX_TOKEN in .env, then restart ClaudIA.",
    ),
}


class FlexQueryClient:
    """Fetches historical trade data from the IBKR Flex Web Service.

    ## What Flex covers
    Activity Statements are account-level reports, not per-platform logs — they cover
    everything that happened in the account (positions, cash, fees, corporate actions,
    interest, dividends, trades, transactions), regardless of which client placed each
    trade (CP API, mobile app, TWS, web portal). The specific enumeration of origins is
    empirically confirmed for live CP-API trades by get_trades()'s "Origin coverage —
    verified live 2026-07-06" note in client.py; no single official page enumerates all
    four origins explicitly for Flex specifically.
    Source: https://www.interactivebrokers.com/campus/glossary-terms/activity-statements/

    ## Availability timing (T+1)
    Flex data is generated by IBKR's end-of-day processing. Today's trades are NEVER
    present in Flex on the same calendar day they execute. IBKR publishes what a day's
    statement *includes*, not when it can be retrieved: "The statement cutoff time for
    commodities is generally 5:15 PM EST, and the statement cutoff time for securities is
    generally 8:20 PM EST. Any trades executed for those asset classes before the cutoff
    times will be reflected in your statement for the day" (Client Portal statements guide,
    https://www.ibkrguides.com/clientportal/performanceandstatements/statements.htm, read
    2026-09-25 and re-read 2026-09-29); no page states an availability time. Measured on
    the statements' own `toDate` — 29 pulls, 2026-06-26 → 09-28, 08:17 to 22:09 ET — every
    pull came back through the weekday before its own ET date, never the same day, and
    weekdays rather than exchange days (the Monday 07-06 pull: through Friday 07-03, a US
    holiday). `store.newest_statement_day` is that rule; `get_trade_date_coverage`'s `stale`
    flag applies it (claudia_ui #72, register F19).

    ## Date range
    Via the Flex Web Service API, the `fd` (from date) and `td` (to date) parameters
    accept YYYYMMDD format with a maximum range of 365 days per request. A `p=`
    period-override parameter (also capped at 365 days) exists as an alternative to
    fd/td; this client does not use it. The portal UI covers up to the 4 previous
    calendar years plus the current year.
    Source: https://www.ibkrguides.com/clientportal/performanceandstatements/flex3.htm
    (re-verified against the official page, scraped 2026-07-02)

    ## What Flex does NOT cover
    - Today's intraday trades. For same-day fills the CP API `/iserver/account/trades`
      is the only source (7-day window, `?days=` max 7). Origin coverage verified
      live 2026-07-06: all origins appear, mobile included, once the endpoint's
      two-call subscription warmup is handled — `IBKRClient.get_trades()` retries an
      empty first response automatically. Flex remains the authoritative record for
      anything beyond 7 days (T+1, unlimited history). Sources: CP API reference
      "Trades" section (scraped 2026-07-02); docs/audits/claude-tools-audit-2026-07.md
      Appendix B finding 2.
    - Real-time prices or positions
    """

    def __init__(self, config: Config, store: SQLiteStore, cache: GDriveCache) -> None:
        """Wire the Flex client to its persistence collaborators.

        Args:
            config: Supplies the Flex token and query IDs.
            store: SQLite store — parsed trades and import manifests land here.
            cache: Drive cache, used to archive raw statement XML. Trades
                themselves are never written to the parquet cache; that holds
                OHLCV market data only.
        """
        self._config = config
        self._store = store
        self._cache = cache
        #: Outcome of the most recent flex_* archive write, or None if none has run.
        #: `fetch_trades` and `import_from_file` return the statement's trade list whenever the
        #: statement could be read, stored or not, so this is how a caller learns that it was not.
        self.last_archive_result: FlexArchiveResult | None = None
        #: Outcome of the `store.db` Drive backup after the most recent `fetch_trades`, or
        #: None if no pull has run on this client.
        self.last_backup_result: FlexBackupResult | None = None

    def import_from_file(self, xml_path: str) -> list[dict[str, Any]]:
        """Parse a locally downloaded Flex XML file → store it in the Flex dataset → return its trades.

        Use for historical backfill; importing a file twice changes nothing. The statement goes into
        the generated `flex_*` tables (`_store_statement`), and whether it was stored is kept on
        :attr:`last_archive_result`. The returned list is the statement's `<Trade>` rows in the
        ten-key shape this method has always returned (`_trade_list`); it is empty when the Flex
        import cannot read the statement. Since 2.2.0 nothing else is written: the legacy
        `trades` table is not.
        """
        from pathlib import Path

        xml_text = Path(xml_path).read_text(encoding="utf-8", errors="replace")
        return self._import_text(xml_text, Path(xml_path).name)

    def _import_text(self, xml_text: str, src_file: str) -> list[dict[str, Any]]:
        """Store one statement under the name it is known by, and return its trades.

        `src_file` is that name: the file's for `import_from_file`, Drive's for
        `sync_archive_from_drive`. It is what a refusal's reason, the log line and the stored
        rows' `src_file` name. The Drive sync used to write each file to a temporary copy and
        import that, so all three named `tmp….xml` (review finding 7, 2026-12-11).

        Once stored, a manifest row of that name that a refused pull left unverified is marked
        verified: `verify_flex_import` lists such a row "refused at pull, re-import" until then
        (review finding 1). Non-fatal: the statement is already stored.
        """
        from datetime import UTC, datetime

        archive, trades = self._store_statement(xml_text, src_file)
        if archive.ok:
            try:
                if self._store.mark_refused_flex_import_stored(src_file, datetime.now(UTC).isoformat()):
                    log.info("flex archive: %s, refused at pull, is now stored and marked verified", src_file)
            except sqlite3.Error as exc:
                log.warning("flex archive: %s is stored but its manifest row was not updated: %s", src_file, exc)
        return trades

    def _store_full_statement(self, xml_text: str, src_file: str) -> FlexArchiveResult:
        """Store the statement and return the outcome alone; `_store_statement` says how."""
        return self._store_statement(xml_text, src_file)[0]

    def _store_statement(self, xml_text: str, src_file: str) -> tuple[FlexArchiveResult, list[dict[str, Any]]]:
        """Store every element of the statement into the generated flex_* tables, and return the outcome
        with the statement's trade list.

        **One parse.** The list `fetch_trades` and `import_from_file` return is built from the
        rows this write parsed (`_trade_list`). A second parser used to build it, first: it left
        out a trade missing tradeID, symbol, buySell or a readable dateTime and raised when more
        than a fifth were left out, which blocked a statement this write accepts, and it raised on
        a file that is not XML, which ended `sync_archive_from_drive` at that file (review
        finding 2, 2026-12-11).
        The list is empty when the statement cannot be parsed; it is the statement's whether or
        not the write then succeeds.

        The one write of a statement since 2.2.0. The legacy `trades` table used to be written
        first, and a failure there left the statement out of the `flex_*` tables entirely
        (measured on scratch stores with that write made to fail, 2026-12-09); it is no longer
        written. Every reader in this package reads the Flex dataset (register F20).

        Deliberately non-fatal: a refusal (IBKR adding an attribute) is returned, kept on
        :attr:`last_archive_result`, and surfaced by the tools. On a pull (`fetch_trades`) the
        raw XML is still archived to Drive, so the statement can be imported again once the
        schema is regenerated.

        **The tolerance is right; the silence was not.** This used to return a bare
        ``{}`` on failure — which is also exactly what a statement containing zero rows
        returns — and both callers discarded it. One new attribute in ``<Trade>`` could
        therefore stop the entire ``flex_*`` dataset while every surface went on
        reporting a successful sync. The result is now a typed value the caller can
        surface, and it is retained on :attr:`last_archive_result`.
        """
        from .flex_import import FlexImportError, FlexNotAStatementError, ParsedStatement, parse_statement

        parsed: ParsedStatement | None = None
        try:
            parsed = parse_statement(xml_text, src_file)
            written = self._store.upsert_flex_statement(parsed)
            log.info(
                "flex archive: stored %d rows across %d element types from %s",
                sum(written.values()),
                len(written),
                src_file,
            )
            result = FlexArchiveResult(ok=True, src_file=src_file, rows=written)
        except FlexNotAStatementError as exc:  # before its parent: the fix differs
            log.error("flex archive: %s is not a Flex statement: %s", src_file, exc)
            result = FlexArchiveResult(False, src_file, {}, "not-a-statement", redact_text(str(exc)))
        except FlexImportError as exc:
            log.error("flex archive: %s not stored in flex_* tables: %s", src_file, exc)
            result = FlexArchiveResult(False, src_file, {}, "schema-drift", redact_text(str(exc)))
        except ValueError as exc:
            # flex_store's own drift guard ("parser produced no value for ..."). It was
            # previously caught by the blanket handler below and reported identically to
            # a transient failure, losing the one detail that says what to do about it.
            log.error("flex archive: parser drift storing %s: %s", src_file, exc)
            result = FlexArchiveResult(False, src_file, {}, "parser-drift", redact_text(str(exc)))
        except sqlite3.Error as exc:
            # With the traceback: this kind's remedy sends the reader to the log for it.
            log.error("flex archive: database failure storing %s: %s", src_file, exc, exc_info=True)
            result = FlexArchiveResult(False, src_file, {}, "database", redact_text(str(exc)))
        except Exception as exc:  # never fail a completed trade sync
            log.error("flex archive: unexpected failure storing %s: %s", src_file, exc, exc_info=True)
            result = FlexArchiveResult(False, src_file, {}, "unexpected", redact_text(str(exc)))

        trade_rows = parsed.rows.get("Trade", []) if parsed is not None else None
        if trade_rows is not None:
            trade_count: int | None = len(trade_rows)
        elif result.kind == "not-a-statement":
            trade_count = None
        else:  # refused by the parse: count the elements without it
            trade_count = _trade_element_count(xml_text)
        result = replace(result, trade_count=trade_count)
        self.last_archive_result = result
        return result, _trade_list(trade_rows or [], src_file)

    def sync_archive_from_drive(self) -> dict[str, Any]:
        """Download all XML files from account_data/ on Drive and import them into SQLite.

        Returns a summary: files processed, the trades of the statements that were stored, and
        coverage stats. Each processed entry says whether its statement was stored (`stored`,
        with `reason` and `remedy` when not): since 2.2.0 none of a refused statement's rows are
        stored. Each file is imported under its Drive name.
        """
        files = self._cache.download_account_files(extension=".xml")
        if not files:
            return {"files": 0, "trades": 0, "coverage": None}

        total_trades = 0
        processed = []
        for filename, content in files:
            trades = self._import_text(content.decode("utf-8", errors="replace"), filename)
            archive = self.last_archive_result
            stored = archive is not None and archive.ok
            if stored:
                total_trades += len(trades)
            dates = sorted(t["time"][:10] for t in trades) if trades else []
            refused = archive if archive is not None and not stored else None
            processed.append(
                {
                    "file": filename,
                    "trades": len(trades),
                    "range": f"{dates[0]} → {dates[-1]}" if dates else "no trades",
                    "stored": stored,
                    "reason": f"{refused.kind}: {refused.reason}" if refused else None,
                    "remedy": refused.remedy if refused else None,
                }
            )

        coverage = self._store.get_trade_date_coverage()
        return {"files": len(processed), "trades": total_trades, "processed": processed, "coverage": coverage}

    def fetch_trades(
        self,
        account_id: str,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[dict[str, Any]]:
        """Full workflow: fetch → parse → store in the Flex dataset → archive XML to Drive + log manifest
        → back up `store.db` to Drive if the pull changed the dataset.

        **The backup belongs to the pull, whoever started it** (2.2.0). It used to be made by
        the host application after its own startup sync, so a pull started any other way —
        the model calling `sync_flex_trades` mid-session, the MCP server, a script — updated
        the store and left Drive's `account_data/store.db` a version behind, silently (found
        live in claudia_ui, 2026-08-05). It is conditional on the dataset having moved
        (`flex_sync.dataset_fingerprint` before and after): Flex is T+1, a repeat pull returns
        the same statement, and re-sending ~55 MB that did not change cost 21 measured
        seconds for nothing. A fingerprint that cannot be taken uploads — unknown is not
        "unchanged". The outcome is kept on `last_backup_result`.

        Whether or not the statement was stored, _archive_and_log uploads the raw XML to
        Drive account_data/ and writes a row to flex_import_log with SHA-256,
        trade_id_count and raw_trade_count. verified_at is set to now when the statement
        was stored and left NULL when it was refused, so the manifest never calls a
        refused statement verified until its file is stored (`_archive_and_log`). The archive
        and manifest steps are non-fatal: a
        Drive failure does not abort the sync.

        start_date / end_date override the date range configured in the Flex query.
        Format: YYYYMMDD (e.g. "20260101"). Max range: 365 days.
        Source: https://www.ibkrguides.com/clientportal/performanceandstatements/flex3.htm
        (fd / td optional URL parameters)
        """
        if start_date is not None:
            _validate_flex_date(start_date, "start_date (fd)")
        if end_date is not None:
            _validate_flex_date(end_date, "end_date (td)")
        before = dataset_fingerprint(self._config.sqlite_path)
        ref_code, url = self._send_request(start_date=start_date, end_date=end_date)
        xml_text = self._get_statement(url, ref_code)
        archive, trades = self._store_statement(xml_text, f"flex_{account_id}_{ref_code}.xml")
        try:
            self._archive_and_log(xml_text, account_id, ref_code, stored=archive.ok)
        except Exception as exc:
            # Drive archive and manifest log are supplementary.
            # A Drive auth failure must not abort the sync.
            log.warning("flex_query: archive/manifest step failed: %s", exc, exc_info=True)
        self.last_backup_result = self._backup_if_changed(before)
        return trades

    def _backup_if_changed(self, before: tuple[int, int, str | None] | None) -> FlexBackupResult:
        """Back `store.db` up to Drive unless the pull provably changed nothing. Never raises.

        `upload_account_sqlite`, not a raw byte upload: the store runs in WAL mode, so a raw
        read would miss commits still in `store.db-wal` and could tear mid-checkpoint.

        Args:
            before: `dataset_fingerprint` taken before the pull; None when it could not be.
        """
        if not self._drive_configured():
            return FlexBackupResult("not-configured")
        after = dataset_fingerprint(self._config.sqlite_path)
        if before is not None and after is not None and before == after:
            log.info("store.db unchanged by this pull — Drive backup left as is")
            return FlexBackupResult("unchanged")
        try:
            self._cache.upload_account_sqlite(self._config.sqlite_path, "store.db")
        except Exception as exc:  # a Drive failure must not abort a successful pull
            reason = redact_error(exc)
            log.warning("store.db Drive backup failed: %s", reason)
            return FlexBackupResult("failed", reason)
        log.info("store.db backed up to Drive account_data/")
        return FlexBackupResult("uploaded")

    def _drive_configured(self) -> bool:
        """Whether a Drive folder for account data is configured at all.

        Without one there is no backup to make, and asking Drive anyway is worse than
        useless: `GDriveCache._get_service` looks for a token before it checks that a folder
        is set, so every pull would end in a warning about a feature nobody set up. (Until
        2026-11-30 it was worse: without a token that method ran the interactive OAuth flow,
        a browser window on every pull. It now raises `DriveSignInRequiredError` instead.)
        The two settings that name the account folder are the ones
        `GDriveCache._resolve_account_folder` reads.
        """
        cfg = self._config
        return self._cache is not None and bool(cfg.gdrive_account_folder_id or cfg.gdrive_folder_id)

    def _archive_and_log(self, xml_text: str, account_id: str, ref_code: str, *, stored: bool) -> None:
        """Archive raw Flex XML to Drive account_data/ and record it in the import manifest.

        Filename: flex_{account_id}_{date}_{ref_code}.xml  (auto-synced naming convention)
        - Uploads to account_data/ on Drive (not market_data/ — this is account data).
        - Computes SHA-256 of the XML bytes for future hash-based integrity checks.
        - Extracts unique tradeID count and raw <Trade> element count for the manifest.
        - raw_trade_count != trade_id_count would indicate within-file duplicate tradeIDs
          (should never occur from IBKR, flagged transparently if it does).
        - Sets verified_at = import timestamp when `stored` is true: the statement's rows
          were just written to the Flex dataset. When the statement was refused
          (`stored` false) verified_at stays NULL, and `verify_flex_import` lists the file
          "refused at pull, re-import" until the file itself is stored, by `sync_flex_archive`
          or `import_flex_file` (`_import_text`), which sets it. A tradeID check never does:
          the trades of a refused statement can all be held by other statements (review
          finding 1, 2026-12-11).
        """
        import hashlib
        from datetime import UTC, datetime

        filename = f"flex_{account_id}_{date.today().isoformat()}_{ref_code}.xml"
        xml_bytes = xml_text.encode("utf-8")

        self._cache.upload_account_file_bytes(xml_bytes, filename, mimetype="application/xml")

        sha256 = hashlib.sha256(xml_bytes).hexdigest()
        unique_ids, raw_count = FlexQueryClient.extract_execution_ids(xml_text)
        now = datetime.now(UTC).isoformat()
        self._store.log_flex_import(
            filename=filename,
            sha256=sha256,
            trade_id_count=len(unique_ids),
            raw_trade_count=raw_count,
            source="auto",
            imported_at=now,
            verified_at=now if stored else None,  # NULL: a refused statement is not verified
        )

    def _send_request(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> tuple[str, str]:
        """Step 1: Send flex query request, return (reference_code, statement_url).

        start_date maps to fd (from date); end_date maps to td (to date).
        Both are YYYYMMDD strings, pre-validated by fetch_trades().
        The v=3 parameter selects Flex Web Service Version 3; the official docs note
        v is optional and defaults to 2, but v=3 is required for the current error-code
        set and XML schema.

        Source: https://www.ibkrguides.com/clientportal/performanceandstatements/flex3.htm
        """
        params: dict[str, str] = {
            "t": self._config.flex_token.get_secret_value(),
            "q": self._config.flex_query_id,
            "v": "3",
        }
        if start_date is not None:
            params["fd"] = start_date
        if end_date is not None:
            params["td"] = end_date
        resp = requests.get(
            _BASE_URL,
            params=params,
            headers=_REQUEST_HEADERS,
            timeout=30,
        )
        if resp.status_code != 200:
            raise FlexQueryError(f"Flex SendRequest HTTP {resp.status_code}")

        root = ET.fromstring(resp.content)
        status = root.findtext("Status") or ""
        ref_code = root.findtext("ReferenceCode") or ""
        url = root.findtext("Url") or ""

        if status in ("Fail", "Warn"):
            error_code = (root.findtext("ErrorCode") or "?").strip()
            error_msg = (root.findtext("ErrorMessage") or "").strip()
            desc, action = _FLEX_ERROR_CODES.get(error_code, ("Unknown error.", "Check IBKR Flex configuration."))
            raise FlexQueryError(
                f"Flex error {error_code}: {desc} {action}" + (f" (IBKR message: {error_msg})" if error_msg else "")
            )
        if status not in ("Success", "WhenAvailable") or not ref_code:
            raise FlexQueryError(f"Flex SendRequest unexpected response: status={status!r}")
        if not url:
            raise FlexQueryError("Flex SendRequest did not return a statement URL")
        if not any(url.startswith(p) for p in _ALLOWED_URL_PREFIXES):
            raise FlexQueryError(f"Flex SendRequest returned unexpected URL: {url!r}")

        return ref_code, url

    def _get_statement(self, url: str, reference_code: str) -> str:
        """Step 2: Poll until statement is ready, return XML string.

        URL allowlist enforcement is the responsibility of _send_request, which
        validates every URL returned by the IBKR API before passing it here.
        fetch_trades() is the only public entry point and always calls
        _send_request first, so the invariant is maintained at the call-graph
        level rather than repeated here.

        IBKR can answer this stage either with `Status=WhenAvailable` or with a
        `FlexStatementResponse` carrying `Status=Warn` / `ErrorCode=1019`
        ("Statement generation in progress" — observed live 2026-07-02); both mean
        "not ready yet" and are retried. Any other Warn/Fail is a real error and
        raises via _FLEX_ERROR_CODES. A final guard rejects any 200 response with
        no FlexStatement element, so an unexpected non-statement document can never
        again be parsed as a legitimate 0-trade import (root cause of the
        2026-07-02 silent empty sync; docs/audits/claude-tools-audit-2026-07.md,
        Appendix B finding 1).
        """
        for attempt in range(_MAX_POLL_RETRIES):
            resp = requests.get(
                url,
                params={"t": self._config.flex_token.get_secret_value(), "q": reference_code, "v": "3"},
                headers=_REQUEST_HEADERS,
                timeout=60,
            )
            if resp.status_code != 200:
                raise FlexQueryError(f"Flex GetStatement HTTP {resp.status_code}")

            root = ET.fromstring(resp.content)
            status = root.findtext("Status")
            error_code = (root.findtext("ErrorCode") or "").strip()

            still_generating = status == "WhenAvailable" or (status == "Warn" and error_code == "1019")
            if still_generating:
                if attempt < _MAX_POLL_RETRIES - 1:
                    time.sleep(_POLL_SLEEP)
                    continue
                raise FlexQueryError(
                    f"Flex statement not ready after {_MAX_POLL_RETRIES} attempts"
                    + (f" (last response: Warn {error_code})" if error_code else "")
                )

            if status in ("Fail", "Warn"):
                error_msg = (root.findtext("ErrorMessage") or "").strip()
                desc, action = _FLEX_ERROR_CODES.get(
                    error_code or "?", ("Unknown error.", "Check IBKR Flex configuration.")
                )
                raise FlexQueryError(
                    f"Flex GetStatement error {error_code or '?'}: {desc} {action}"
                    + (f" (IBKR message: {error_msg})" if error_msg else "")
                )

            if root.tag != "FlexStatement" and root.find(".//FlexStatement") is None:
                raise FlexQueryError(
                    "Flex GetStatement returned a document with no FlexStatement "
                    "element — not a statement; refusing to import it as 0 trades"
                )

            return resp.content.decode("utf-8", errors="replace")

        raise FlexQueryError(f"Flex statement not ready after {_MAX_POLL_RETRIES} attempts")

    @staticmethod
    def extract_execution_ids(xml_text: str) -> tuple[set[str], int]:
        """Extract tradeID values from a Flex XML document.

        Lightweight — reads only the tradeID attribute, does not parse full records.
        Used by verify_flex_import to cross-check source XMLs against SQLite without
        re-importing or modifying any data.

        Returns:
            unique_ids  — set of non-empty tradeID strings (deduplicated).
            raw_count   — total number of <Trade> elements in the XML, including any
                          with missing or duplicate tradeIDs. If raw_count != len(unique_ids),
                          the XML contains within-file duplicate or blank tradeIDs, which
                          should never occur from IBKR but is flagged for transparency.
        """
        root = ET.fromstring(xml_text)
        unique_ids: set[str] = set()
        raw_count = 0
        for trade_el in root.iter("Trade"):
            raw_count += 1
            eid = (trade_el.get("tradeID") or "").strip()
            if eid:
                unique_ids.add(eid)
        return unique_ids, raw_count


def _trade_list(trade_rows: list[dict[str, Any]], src_file: str) -> list[dict[str, Any]]:
    """The ten-key dicts `fetch_trades` and `import_from_file` return, one per parsed `<Trade>` row.

    The keys and their values are those the legacy `trades` table's rows had, read from each
    row's `raw_attrs` (the attributes as IBKR wrote them) and its `date_time_iso`; nothing writes
    them to that table since 2.2.0. A row with no dateTime has no time to list and is left out,
    with a warning; it is stored all the same. Nothing else is left out: since review finding 2
    the list mirrors the statement, and a trade missing tradeID, symbol or buySell is listed
    with that key empty.
    """
    trades: list[dict[str, Any]] = []
    undated = 0
    for row in trade_rows:
        if not row.get("date_time_iso"):
            undated += 1
            continue
        attrs = json.loads(row["raw_attrs"])
        # fifoPnlRealized is IBKR's realised P&L for this execution, already net of
        # the wash-sale adjustment — verified against IBKR's own SymbolSummary totals
        # in 20 of 20 archived statements and against its annual statements 6/6 years.
        #
        # `tradePnl` was read here first for months. It does not exist in the XML at
        # all (all 85 <Trade> attributes are enumerated in docs/audits/flex-xml-structure-audit.md),
        # so the lookup always fell through to fifoPnlRealized — dead code with a
        # comment that asserted the wrong field was authoritative. Removed 2026-08-04.
        #
        # NB for consumers: realised P&L is the sum over ALL trades, with no
        # openCloseIndicator filter — some opening trades legitimately realise.
        # See docs/flex-query-reference.md § How to compute realised P&L.
        # assetCategory: STK, FUT, OPT, BOND, CASH, etc.
        raw_pnl = attrs.get("fifoPnlRealized")
        trades.append(
            {
                "execution_id": (attrs.get("tradeID") or "").strip(),
                "symbol": (attrs.get("symbol") or "").upper().strip(),
                "side": (attrs.get("buySell") or "").strip(),
                "size": _safe_float(attrs.get("quantity")),
                "price": _safe_float(attrs.get("tradePrice")),
                "time": row["date_time_iso"],
                "commission": abs(_safe_float(attrs.get("ibCommission"))),
                "account": attrs.get("accountId", ""),
                "asset_class": (attrs.get("assetCategory") or "").strip().upper(),
                "realized_pnl": _safe_float(raw_pnl) if raw_pnl else None,
            }
        )
    if undated:
        log.warning(
            "flex archive: %s: %d <Trade> row(s) with no dateTime left out of the trade list", src_file, undated
        )
    return trades


def _trade_element_count(xml_text: str) -> int | None:
    """`<Trade>` elements in a statement the Flex import could not parse; None if it cannot be read as XML."""
    try:
        return FlexQueryClient.extract_execution_ids(xml_text)[1]
    except (ET.ParseError, ValueError):  # defusedxml's refusals are ValueErrors
        return None


def _validate_flex_date(value: str, name: str) -> None:
    """Raise ValueError if value is not a valid YYYYMMDD date string."""
    if not (len(value) == 8 and value.isdigit()):
        raise ValueError(
            f"Flex {name} must be in YYYYMMDD format (8 digits), got {value!r}. "
            f"Source: https://www.ibkrguides.com/clientportal/performanceandstatements/flex3.htm"
        )


def _safe_float(val: str | None) -> float:
    try:
        return float(val or 0)
    except (ValueError, TypeError):
        return 0.0
