from unittest.mock import MagicMock, patch

import pytest
from pydantic import SecretStr

pytestmark = pytest.mark.flex


def test_sync_flex_trades_no_token(toolkit):
    text, _fig = toolkit.execute("sync_flex_trades", {})
    assert "IBKR_FLEX_TOKEN" in text


# ── _get_positions — empty and field fallback ─────────────────────────────────


def test_format_coverage_no_gaps():
    from ibkr_core_mcp.claude_tools import _format_coverage

    cov = {"oldest": "2024-01-01", "newest": "2024-12-31", "total_trades": 500, "stale": False, "gaps": []}
    text = "\n".join(_format_coverage(cov))
    assert "no periods" in text
    assert "gap(s)" not in text


def test_format_coverage_with_gaps():
    from ibkr_core_mcp.claude_tools import _format_coverage

    cov = {
        "oldest": "2024-01-01",
        "newest": "2024-12-31",
        "total_trades": 500,
        "stale": False,
        "gaps": [
            {
                "gap_start": "2024-03-01",
                "gap_end": "2024-06-01",
                "calendar_days": 92,
                "request_from": "2024-03-02",
                "request_to": "2024-05-31",
            }
        ],
    }
    text = "\n".join(_format_coverage(cov))
    assert "1 period" in text
    assert "inactivity or missing data" in text
    assert "2024-03-01" in text


def test_format_coverage_stale_flag():
    from ibkr_core_mcp.claude_tools import _format_coverage

    cov = {
        "oldest": "2024-01-01",
        "newest": "2024-06-01",
        "total_trades": 100,
        "stale": True,
        "statement_through": "2024-05-30",
        "newest_statement_day": "2024-06-14",
        "gaps": [],
    }
    text = "\n".join(_format_coverage(cov))
    assert "STALE" in text
    assert "statement through 2024-05-30" in text
    assert "the newest that can exist is through 2024-06-14" in text


# ---------------------------------------------------------------------------
# verify_flex_import
# ---------------------------------------------------------------------------

_FLEX_XML_A = b"""<?xml version="1.0"?>
<FlexQueryResponse>
  <FlexStatements>
    <FlexStatement>
      <Trades>
        <Trade tradeID="EX001" symbol="GLD" buySell="BUY" quantity="10"
               tradePrice="180.0" dateTime="20240101;120000" ibCommission="-1.0"
               accountId="U123" assetCategory="STK"/>
        <Trade tradeID="EX002" symbol="GLD" buySell="SELL" quantity="-10"
               tradePrice="185.0" dateTime="20240201;120000" ibCommission="-1.0"
               accountId="U123" assetCategory="STK"/>
      </Trades>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>"""

_FLEX_XML_B = b"""<?xml version="1.0"?>
<FlexQueryResponse>
  <FlexStatements>
    <FlexStatement>
      <Trades>
        <Trade tradeID="EX003" symbol="QQQ" buySell="BUY" quantity="5"
               tradePrice="400.0" dateTime="20240301;120000" ibCommission="-1.0"
               accountId="U123" assetCategory="STK"/>
      </Trades>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>"""


def _archived_statement(*trade_ids: int) -> bytes:
    """An archived XML statement holding `trade_ids`, built by the real fixture builders."""
    from tests.flex_fixtures import statement, trade

    rows = "".join(
        trade(tradeID=str(t), transactionID=str(t + 100), ibExecID=f"0000cccc.{t:08d}.01.01") for t in trade_ids
    )
    return statement(rows).encode()


def _seed_dataset(toolkit, *trade_ids: int) -> None:
    """Store a statement holding `trade_ids` in the toolkit's own (temporary) Flex dataset."""
    from tests.flex_fixtures import seed_flex_dataset

    seed_flex_dataset(toolkit._config, _archived_statement(*trade_ids).decode())


def test_verify_flex_import_all_present(toolkit):
    """All tradeIDs in auto-synced XML are in the Flex dataset, hash matches manifest → hash verified."""
    import hashlib

    content_a = _archived_statement(9000001, 9000002)
    sha256_a = hashlib.sha256(content_a).hexdigest()
    _seed_dataset(toolkit, 9000001, 9000002)
    toolkit._cache.download_account_files.return_value = [("flex_U123_2024-01-01_REF.xml", content_a)]
    toolkit._store.get_flex_import_entry.return_value = {
        "sha256": sha256_a,
        "imported_at": "2024-01-01T00:00:00",
        # Set, as every pull that stored its statement wrote it. NULL is what a refused pull
        # leaves, and reads "refused at pull, re-import" (review finding 1, 2026-12-11).
        "verified_at": "2024-01-01T00:00:00",
    }

    result, _ = toolkit.execute("verify_flex_import", {})
    assert "hash verified" in result
    assert "Missing from SQLite             : 0" in result


def test_verify_flex_import_missing_records(toolkit):
    """tradeID in XML but absent from the Flex dataset → flagged as missing."""
    _seed_dataset(toolkit, 9000001)  # 9000002 missing
    toolkit._cache.download_account_files.return_value = [
        ("flex_U123_2024-01-01_REF.xml", _archived_statement(9000001, 9000002))
    ]
    toolkit._store.get_flex_import_entry.return_value = None  # first encounter

    result, _ = toolkit.execute("verify_flex_import", {})
    assert "1 missing" in result
    assert "9000002" in result
    assert "re-import" in result


def test_verify_flex_import_checks_the_flex_dataset_not_the_legacy_table(toolkit):
    """Register F20: a statement the complete-capture write refused (schema drift) still
    reached the legacy `trades` table, so a check against that table verified an import the
    dataset every reader uses does not hold. The legacy answer is never asked for now."""
    toolkit._store.get_all_execution_ids.return_value = {"9000001", "9000002"}  # the legacy table's word
    toolkit._cache.download_account_files.return_value = [
        ("flex_U123_2024-01-01_REF.xml", _archived_statement(9000001, 9000002))
    ]
    toolkit._store.get_flex_import_entry.return_value = None

    result, _ = toolkit.execute("verify_flex_import", {})

    assert "2 missing" in result, "the dataset holds neither statement row"
    toolkit._store.get_all_execution_ids.assert_not_called()
    assert "0 tradeIDs in the Flex dataset" in result


def test_verify_flex_import_manual_pre_validated(toolkit):
    """A manual archive (ClaudIA_Full_Activity_*.xml) the dataset holds is reported pre-validated."""
    _seed_dataset(toolkit, 9000001, 9000002)
    toolkit._cache.download_account_files.return_value = [
        ("ClaudIA_Full_Activity_123120.xml", _archived_statement(9000001, 9000002))
    ]
    toolkit._store.get_flex_import_entry.return_value = None  # first encounter

    result, _ = toolkit.execute("verify_flex_import", {})

    assert "✓ pre-validated  ClaudIA_Full_Activity_123120.xml" in result
    assert "Missing from SQLite             : 0" in result
    assert "Result: all source tradeIDs confirmed present" in result
    toolkit._store.log_flex_import.assert_called_once()


def test_verify_flex_import_flags_a_manual_archive_the_dataset_does_not_hold(toolkit):
    """Until 2.2.0 this read "pre-validated" and "all source tradeIDs confirmed present", above
    "Missing from SQLite : 2": a manual archive was never compared with the dataset."""
    toolkit._cache.download_account_files.return_value = [
        ("ClaudIA_Full_Activity_123120.xml", _archived_statement(9000001, 9000002))
    ]
    toolkit._store.get_flex_import_entry.return_value = None

    result, _ = toolkit.execute("verify_flex_import", {})

    assert "✗ 2 missing  ClaudIA_Full_Activity_123120.xml  (2 in XML, pre-validated archive)" in result
    assert "✓ pre-validated" not in result
    assert "Action: re-import 1 file(s)" in result
    assert "Result: all source tradeIDs confirmed present" not in result
    toolkit._store.log_flex_import.assert_not_called()


def test_verify_flex_import_does_not_call_a_refused_statement_verified(toolkit):
    """A pull the Flex import refused leaves its XML on Drive and its hash in the manifest.

    Until 2.2.0 the matching hash alone made the file "hash verified", and the last line said
    all tradeIDs were present while the line above it counted the refused statement's as
    missing (measured 2026-12-10). The first file was stored; the second was refused.
    """
    import hashlib

    stored, refused = _archived_statement(9000001), _archived_statement(9000002)
    _seed_dataset(toolkit, 9000001)
    toolkit._cache.download_account_files.return_value = [
        ("flex_U123_2024-01-01_REF1.xml", stored),
        ("flex_U123_2024-01-02_REF2.xml", refused),
    ]
    entries = {
        "flex_U123_2024-01-01_REF1.xml": {
            "sha256": hashlib.sha256(stored).hexdigest(),
            "imported_at": "2024-01-01T00:00:00",
            "verified_at": "2024-01-01T00:00:00",
        },
        # verified_at set: the row a refused pull wrote before 2.2.0. A 2.2.0 pull leaves it NULL.
        "flex_U123_2024-01-02_REF2.xml": {
            "sha256": hashlib.sha256(refused).hexdigest(),
            "imported_at": "2024-01-02T00:00:00",
            "verified_at": "2024-01-02T00:00:00",
        },
    }
    toolkit._store.get_flex_import_entry.side_effect = entries.get

    result, _ = toolkit.execute("verify_flex_import", {})

    assert "✓ hash verified  flex_U123_2024-01-01_REF1.xml" in result
    assert "✗ 1 missing  flex_U123_2024-01-02_REF2.xml  (1 in XML, hash unchanged since sync)" in result
    assert "Missing from SQLite             : 1" in result
    assert "Action: re-import 1 file(s)" in result
    assert "Result: all source tradeIDs confirmed present" not in result
    toolkit._store.mark_flex_import_verified.assert_called_once()
    assert toolkit._store.mark_flex_import_verified.call_args.args[0] == "flex_U123_2024-01-01_REF1.xml"


def test_verify_flex_import_lists_a_file_refused_at_pull_and_never_marks_it_verified(toolkit):
    """A refused pull leaves `verified_at` NULL, the only writer of NULL in any version. The
    tradeID check alone read such a file "✓ hash verified" and set `verified_at` when it held no
    trade, or when its trades were all stored by other statements (review finding 1,
    reproduced 2026-12-11). Only storing the file itself ends the mark."""
    import hashlib

    _seed_dataset(toolkit, 9000001)
    files = {
        "flex_U123_2024-01-01_NONE.xml": _archived_statement(),  # no trade
        "flex_U123_2024-01-02_HELD.xml": _archived_statement(9000001),  # its trade held by another
        "flex_U123_2024-01-03_MISS.xml": _archived_statement(9000002),  # its trade missing
    }
    toolkit._cache.download_account_files.return_value = list(files.items())
    toolkit._store.get_flex_import_entry.side_effect = lambda name: {
        "sha256": hashlib.sha256(files[name]).hexdigest(),
        "imported_at": "2024-01-01T00:00:00",
        "verified_at": None,
    }

    result, _ = toolkit.execute("verify_flex_import", {})

    assert "  ✗ refused at pull, re-import  flex_U123_2024-01-01_NONE.xml  (0 tradeIDs)" in result
    assert "  ✗ refused at pull, re-import  flex_U123_2024-01-02_HELD.xml  (1 tradeIDs)" in result
    assert "✗ 1 missing  flex_U123_2024-01-03_MISS.xml  (1 in XML, refused at pull)" in result
    assert "✓" not in result
    assert "Action: re-import 3 file(s)" in result
    toolkit._store.mark_flex_import_verified.assert_not_called()
    toolkit._store.log_flex_import.assert_not_called()


def test_verify_flex_import_no_drive(toolkit):
    """No Drive configured → clear error message."""
    toolkit._cache = None
    result, _ = toolkit.execute("verify_flex_import", {})
    assert "GOOGLE_DRIVE_FOLDER_ID" in result


def test_verify_flex_import_no_xml_files(toolkit):
    """No XML files in account_data/ → actionable message."""
    toolkit._cache.download_account_files.return_value = []
    result, _ = toolkit.execute("verify_flex_import", {})
    assert "No .xml files found" in result


def test_extract_execution_ids():
    """extract_execution_ids returns (unique_ids, raw_count) from <Trade> elements."""
    from ibkr_core_mcp.flex_query import FlexQueryClient

    unique_ids, raw_count = FlexQueryClient.extract_execution_ids(_FLEX_XML_A.decode())
    assert unique_ids == {"EX001", "EX002"}
    assert raw_count == 2


def test_extract_execution_ids_skips_empty():
    """extract_execution_ids counts blank-tradeID elements in raw_count but not unique_ids."""
    from ibkr_core_mcp.flex_query import FlexQueryClient

    xml = b"""<FlexQueryResponse><FlexStatements><FlexStatement><Trades>
        <Trade tradeID="" symbol="X" buySell="BUY"/>
        <Trade tradeID="GOOD1" symbol="Y" buySell="SELL"/>
    </Trades></FlexStatement></FlexStatements></FlexQueryResponse>"""
    unique_ids, raw_count = FlexQueryClient.extract_execution_ids(xml.decode())
    assert unique_ids == {"GOOD1"}
    assert raw_count == 2  # both <Trade> elements counted, only one has a valid tradeID


def test_extract_execution_ids_within_file_duplicate():
    """raw_count > len(unique_ids) when the same tradeID appears twice in one XML."""
    from ibkr_core_mcp.flex_query import FlexQueryClient

    xml = b"""<FlexQueryResponse><FlexStatements><FlexStatement><Trades>
        <Trade tradeID="DUP1" symbol="X" buySell="BUY"/>
        <Trade tradeID="DUP1" symbol="X" buySell="BUY"/>
    </Trades></FlexStatement></FlexStatements></FlexQueryResponse>"""
    unique_ids, raw_count = FlexQueryClient.extract_execution_ids(xml.decode())
    assert unique_ids == {"DUP1"}
    assert raw_count == 2  # duplicate detected: raw(2) != unique(1)


def test_sync_flex_archive_happy_path(toolkit):
    """Returns import summary when files are found and trades imported."""
    from unittest.mock import patch

    store_cov = {"oldest": "2024-01-01", "newest": "2026-05-22", "total_trades": 150, "stale": False, "gaps": []}
    toolkit._store.get_trade_date_coverage.return_value = store_cov

    mock_flex_instance = MagicMock()
    mock_flex_instance.sync_archive_from_drive.return_value = {
        "files": 2,
        "trades": 150,
        "processed": [
            {"file": "flex_U123_2024.xml", "trades": 80, "range": "2024-01-01 → 2024-12-31"},
            {"file": "flex_U123_2025.xml", "trades": 70, "range": "2025-01-01 → 2025-12-31"},
        ],
    }

    with patch("ibkr_core_mcp.flex_query.FlexQueryClient", return_value=mock_flex_instance):
        text, fig = toolkit.execute("sync_flex_archive", {})

    assert fig is None
    assert "150 trades" in text
    assert "flex_U123_2024.xml" in text


def test_sync_flex_archive_no_files(toolkit):
    """Returns 'No XML files' message when archive is empty."""
    from unittest.mock import patch

    mock_flex_instance = MagicMock()
    mock_flex_instance.sync_archive_from_drive.return_value = {"files": 0, "trades": 0, "processed": []}

    with patch("ibkr_core_mcp.flex_query.FlexQueryClient", return_value=mock_flex_instance):
        text, fig = toolkit.execute("sync_flex_archive", {})

    assert fig is None
    assert "No XML files" in text


def test_sync_flex_archive_file_not_found(toolkit):
    """Returns FileNotFoundError message when Drive folder is missing."""
    from unittest.mock import patch

    mock_flex_instance = MagicMock()
    mock_flex_instance.sync_archive_from_drive.side_effect = FileNotFoundError("account_data/ not found")

    with patch("ibkr_core_mcp.flex_query.FlexQueryClient", return_value=mock_flex_instance):
        text, fig = toolkit.execute("sync_flex_archive", {})

    assert fig is None
    assert "account_data/" in text or "not found" in text.lower()


# ============================================================================
# _import_flex_file
# ============================================================================


def test_import_flex_file_happy_path(toolkit, tmp_path):
    """Imports trades from a file under the allowed root (~/.ibkr_core)."""
    from unittest.mock import patch

    allowed_root = tmp_path / ".ibkr_core"
    allowed_root.mkdir()
    xml_file = allowed_root / "flex_test.xml"
    xml_file.write_text("<FlexQueryResponse/>")

    store_cov = {"oldest": "2024-01-01", "newest": "2024-06-30", "total_trades": 5, "stale": False, "gaps": []}
    toolkit._store.get_trade_date_coverage.return_value = store_cov

    mock_flex_instance = MagicMock()
    mock_flex_instance.import_from_file.return_value = [
        {"time": "2024-03-01T10:00:00", "symbol": "AAPL"},
        {"time": "2024-06-30T15:00:00", "symbol": "MSFT"},
    ]

    with (
        patch("pathlib.Path.home", return_value=tmp_path),
        patch("ibkr_core_mcp.flex_query.FlexQueryClient", return_value=mock_flex_instance),
    ):
        text, fig = toolkit.execute("import_flex_file", {"path": str(xml_file)})

    assert fig is None
    assert "2 trades" in text
    assert "flex_test.xml" in text


def test_import_flex_file_blocked_path(toolkit, tmp_path):
    """Path outside ~/.ibkr_core is rejected — prevents LLM from reading arbitrary files."""
    with patch("pathlib.Path.home", return_value=tmp_path):
        text, fig = toolkit.execute("import_flex_file", {"path": "/etc/passwd"})
    assert fig is None
    assert "Blocked" in text


def test_import_flex_file_blocks_sibling_prefixed_path(toolkit, tmp_path):
    """A prefix-string check (not a path-boundary check) incorrectly admits any
    directory whose name is a superstring of '.ibkr_core', e.g. '.ibkr_core_evil'.
    See docs/audits/security-audit-2026-07-11.md M-2."""
    sibling = tmp_path / ".ibkr_core_evil"
    sibling.mkdir()
    xml_file = sibling / "archive.xml"
    xml_file.write_text("<FlexQueryResponse/>")

    with patch("pathlib.Path.home", return_value=tmp_path):
        text, fig = toolkit.execute("import_flex_file", {"path": str(xml_file)})
    assert fig is None
    assert "Blocked" in text


def test_import_flex_file_not_found(toolkit, tmp_path):
    """Returns 'File not found' for a valid-root path that does not exist."""
    with patch("pathlib.Path.home", return_value=tmp_path):
        nonexistent = tmp_path / ".ibkr_core" / "missing.xml"
        text, fig = toolkit.execute("import_flex_file", {"path": str(nonexistent)})
    assert fig is None
    assert "File not found" in text


def test_import_flex_file_no_trades(toolkit, tmp_path):
    """Returns 'No trades found' when the XML has no trade records."""
    from unittest.mock import patch

    allowed_root = tmp_path / ".ibkr_core"
    allowed_root.mkdir()
    xml_file = allowed_root / "empty.xml"
    xml_file.write_text("<FlexQueryResponse/>")

    mock_flex_instance = MagicMock()
    mock_flex_instance.import_from_file.return_value = []

    with (
        patch("pathlib.Path.home", return_value=tmp_path),
        patch("ibkr_core_mcp.flex_query.FlexQueryClient", return_value=mock_flex_instance),
    ):
        text, fig = toolkit.execute("import_flex_file", {"path": str(xml_file)})

    assert fig is None
    assert "No trades" in text


# ============================================================================
# _check_flex_coverage
# ============================================================================


def test_check_flex_coverage_happy_path(toolkit):
    """Returns coverage report when trade history exists."""
    toolkit._store.get_trade_date_coverage.return_value = {
        "oldest": "2024-01-01",
        "newest": "2026-05-22",
        "total_trades": 300,
        "stale": False,
        "gaps": [],
    }
    text, fig = toolkit.execute("check_flex_coverage", {})
    assert fig is None
    assert len(text) > 0
    # _format_coverage output should mention the date range
    assert "2024-01-01" in text


def test_check_flex_coverage_empty_store(toolkit):
    """Returns 'No trade history' when store is empty."""
    toolkit._store.get_trade_date_coverage.return_value = {
        "oldest": None,
        "newest": None,
        "total_trades": 0,
        "stale": False,
        "gaps": [],
    }
    text, fig = toolkit.execute("check_flex_coverage", {})
    assert fig is None
    assert "No trade history" in text


def test_check_flex_coverage_error(toolkit):
    """Propagates exception through _safe_error."""
    toolkit._store.get_trade_date_coverage.side_effect = RuntimeError("db error")
    text, fig = toolkit.execute("check_flex_coverage", {})
    assert fig is None
    assert "unexpected" in text.lower()


# ============================================================================
# _get_pa_periods — empty fallback path
# ============================================================================


# ── the archive refusal must reach the user, not just the log ───────────────────


def test_sync_flex_trades_warns_that_the_archive_did_not_update(toolkit, monkeypatch):
    """A schema-drift refusal used to be invisible above the logging layer."""
    from ibkr_core_mcp import claude_tools as ct
    from ibkr_core_mcp.flex_query import FlexArchiveResult

    class FakeFlex:
        def __init__(self, *a, **k):
            self.last_archive_result = FlexArchiveResult(
                ok=False,
                src_file="s.xml",
                kind="schema-drift",
                reason="<Trade> has attribute(s) the schema does not know: ['brandNewIBKRField']",
            )
            self.last_backup_result = None

        def fetch_trades(self, account_id):
            return [{"time": "2026-08-10T09:30:00"}]

    monkeypatch.setattr(ct, "FlexQueryClient", FakeFlex, raising=False)
    monkeypatch.setattr("ibkr_core_mcp.flex_query.FlexQueryClient", FakeFlex)
    toolkit._config.flex_token = SecretStr("tok")
    toolkit._config.flex_query_id = "123"
    monkeypatch.setattr(toolkit, "_first_account_id", lambda: ("U0000000", None))
    monkeypatch.setattr(
        toolkit._store,
        "get_trade_date_coverage",
        lambda **kw: {
            "oldest": "2024-01-01",
            "newest": "2026-08-10",
            "days_since_newest": 0,
            "settled_newest": None,
            "days_since_settled": None,
            "flex_dataset_empty": False,
            "stale": False,
            "total_trades": 1,
            "gaps": [],
        },
    )

    text, fig = toolkit._sync_flex_trades({"account_id": "U0000000"})

    assert "Flex statement NOT stored (schema-drift)" in text
    assert "brandNewIBKRField" in text
    assert "None of its rows were stored" in text
    assert "legacy" not in text
    assert "1 trades fetched" in text, "the count line is unchanged: ClaudIA's tests and System log use it"
    assert fig is None


def test_stale_message_names_the_statement_held_and_the_newest_that_can_exist():
    """'DATA STALE (0d old)' was self-contradictory: the 0d came from a different table. Since
    F19 the note carries the verdict's own evidence — the statement's `toDate` against the
    weekday before today — in the words claudia_ui's startup line uses."""
    from ibkr_core_mcp.claude_tools import _format_coverage

    lines = _format_coverage(
        {
            "oldest": "2024-01-01",
            "newest": "2026-09-24",
            "days_since_newest": 0,
            "settled_newest": "2026-09-22",
            "days_since_settled": 2,
            "flex_dataset_empty": False,
            "statement_through": "2026-09-22",
            "newest_statement_day": "2026-09-23",
            "stale": True,
            "total_trades": 10,
            "gaps": [],
        }
    )

    assert "statement through 2026-09-22; the newest that can exist is through 2026-09-23" in lines[0]
    assert "(0d old)" not in lines[0]
    assert "settled through" not in lines[0]


def test_empty_flex_dataset_is_reported_as_such():
    from ibkr_core_mcp.claude_tools import _format_coverage

    lines = _format_coverage(
        {
            "oldest": "2024-01-01",
            "newest": "2026-08-10",
            "days_since_newest": 0,
            "settled_newest": None,
            "days_since_settled": None,
            "flex_dataset_empty": True,
            "stale": True,
            "total_trades": 10,
            "gaps": [],
        }
    )

    assert "FLEX DATASET EMPTY" in lines[0]
    assert "legacy" not in lines[0], "the counts are live fills: nothing reads the legacy table"


# ── what a pull reports about the Drive backup and the dataset's soundness (2.2.0) ──


def _sync_with(toolkit, monkeypatch, backup, archive=None, returned=None):
    """Run `_sync_flex_trades` against a fake Flex client whose pull left `backup` behind,
    and `archive` as what became of the statement in the `flex_*` tables. The pull returns
    `returned`, one trade when it is None."""
    from ibkr_core_mcp import claude_tools as ct

    class FakeFlex:
        def __init__(self, *a, **k):
            self.last_archive_result = archive
            self.last_backup_result = backup

        def fetch_trades(self, account_id):
            return [{"time": "2026-08-10T09:30:00"}] if returned is None else returned

    monkeypatch.setattr(ct, "FlexQueryClient", FakeFlex, raising=False)
    monkeypatch.setattr("ibkr_core_mcp.flex_query.FlexQueryClient", FakeFlex)
    toolkit._config.flex_token = SecretStr("tok")
    toolkit._config.flex_query_id = "123"
    monkeypatch.setattr(
        toolkit._store,
        "get_trade_date_coverage",
        lambda **kw: {"oldest": "2024-01-01", "newest": "2026-08-10", "stale": False, "total_trades": 1, "gaps": []},
    )
    text, _ = toolkit._sync_flex_trades({"account_id": "U0000000"})
    return text


@pytest.mark.parametrize(
    ("status", "reason", "expected"),
    [
        ("uploaded", None, "store.db backed up to Drive account_data/."),
        ("unchanged", None, "store.db unchanged by this pull — Drive backup left as is."),
        ("failed", "RuntimeError: drive is down", "⚠ store.db Drive backup failed: RuntimeError: drive is down"),
    ],
)
def test_sync_flex_trades_says_what_became_of_the_drive_backup(toolkit, monkeypatch, status, reason, expected):
    from ibkr_core_mcp.flex_query import FlexBackupResult

    text = _sync_with(toolkit, monkeypatch, FlexBackupResult(status, reason))

    assert expected in text.splitlines()
    assert toolkit._store.log_entry.call_args.kwargs["backup"] == status


def test_sync_flex_trades_counts_what_ibkr_sent_when_a_refused_statement_returns_no_list(toolkit, monkeypatch):
    """Since review finding 2 a statement the Flex import cannot parse returns no list. The count
    line and the session log still say how many trades IBKR sent, as they did when a second
    parser built the list."""
    from ibkr_core_mcp.flex_query import FlexArchiveResult

    archive = FlexArchiveResult(ok=False, src_file="s.xml", kind="schema-drift", reason="new field", trade_count=3)

    text = _sync_with(toolkit, monkeypatch, None, archive=archive, returned=[])

    assert "Flex sync complete: 3 trades fetched for account U0000000." in text.splitlines()
    assert toolkit._store.log_entry.call_args.kwargs["trades_fetched"] == 3


def test_sync_flex_trades_reports_a_dataset_that_fails_validation(toolkit, monkeypatch):
    """The toolkit fixture's store file does not exist, which is an unreadable dataset —
    a failure, said in the tool's own result so every caller of the pull hears it."""
    text = _sync_with(toolkit, monkeypatch, None)

    assert "⚠ Trade dataset failed validation after the sync — dataset unreadable:" in text
    assert "unverified until this is resolved" in text
    assert toolkit._store.log_entry.call_args.kwargs["valid"] is False


def test_what_the_pull_tool_records_is_what_last_pull_reads_back(toolkit, monkeypatch):
    """The writer and the reader, joined: the row `sync_flex_trades` writes with the real
    store is the outcome `flex_sync.last_pull` returns — every field, so a renamed key on
    either side is a red test, not a consumer silently reading "unknown"."""
    from ibkr_core_mcp.flex_query import FlexArchiveResult, FlexBackupResult
    from ibkr_core_mcp.flex_sync import last_pull
    from ibkr_core_mcp.store import SQLiteStore
    from tests.flex_fixtures import annual_statement, seed_flex_dataset

    seed_flex_dataset(toolkit._config, annual_statement(2025, trade_ids=(1, 2), pnl_per_trade=-5.0))
    toolkit._store = SQLiteStore(toolkit._config)

    _sync_with(
        toolkit,
        monkeypatch,
        FlexBackupResult("failed", "RuntimeError: drive is down"),
        archive=FlexArchiveResult(
            ok=False, src_file="flex.xml", kind="schema-drift", reason="unknown attribute fooBar"
        ),
    )
    outcome = last_pull(toolkit._config.sqlite_path)

    assert outcome is not None
    assert outcome.trades_fetched == 1
    assert (outcome.archive_ok, outcome.archive_reason) == (False, "unknown attribute fooBar")
    assert (outcome.backup, outcome.valid) == ("failed", True)
    assert outcome.problems == ("archive", "backup")


def test_import_flex_file_says_when_the_statement_was_not_stored(toolkit, tmp_path):
    """Since 2.2.0 a refused statement's rows are in no table, so 'Imported N trades' would be false."""
    from unittest.mock import patch

    from ibkr_core_mcp.flex_query import FlexArchiveResult

    allowed_root = tmp_path / ".ibkr_core"
    allowed_root.mkdir()
    xml_file = allowed_root / "flex_test.xml"
    xml_file.write_text("<FlexQueryResponse/>")
    mock_flex_instance = MagicMock()
    mock_flex_instance.import_from_file.return_value = [{"time": "2024-03-01T10:00:00", "symbol": "AAPL"}]
    mock_flex_instance.last_archive_result = FlexArchiveResult(
        ok=False,
        src_file="flex_test.xml",
        kind="schema-drift",
        reason="<Trade> has attribute(s) the schema does not know: ['x']",
    )

    with (
        patch("pathlib.Path.home", return_value=tmp_path),
        patch("ibkr_core_mcp.flex_query.FlexQueryClient", return_value=mock_flex_instance),
    ):
        text, fig = toolkit.execute("import_flex_file", {"path": str(xml_file)})

    assert fig is None
    assert "flex_test.xml NOT stored (schema-drift)" in text
    assert "Imported" not in text


def test_import_flex_file_says_a_file_is_not_a_statement_with_the_fix_that_applies(toolkit, tmp_path):
    """IBKR's 1019 answer saved under ~/.ibkr_core read "NOT stored (schema-drift) … Fix: python
    scripts/audit_flex_xml.py …" (review finding 6, 2026-12-11). Driven through the real parser."""
    from unittest.mock import patch

    from ibkr_core_mcp.store import SQLiteStore
    from tests.flex_fixtures import WARN_1019_XML

    toolkit._store = SQLiteStore(toolkit._config)
    allowed_root = tmp_path / ".ibkr_core"
    allowed_root.mkdir()
    xml_file = allowed_root / "flex_1019.xml"
    xml_file.write_text(WARN_1019_XML)

    with patch("pathlib.Path.home", return_value=tmp_path):
        text, _ = toolkit.execute("import_flex_file", {"path": str(xml_file)})

    assert "flex_1019.xml NOT stored (not-a-statement)" in text, text
    assert "Fix: this file is not a Flex statement" in text, text
    assert "audit_flex_xml" not in text, text


def test_sync_flex_archive_names_a_statement_that_was_not_stored(toolkit):
    from unittest.mock import patch

    toolkit._store.get_trade_date_coverage.return_value = {
        "oldest": "2024-01-01",
        "newest": "2024-12-31",
        "total_trades": 80,
        "stale": False,
        "gaps": [],
    }
    mock_flex_instance = MagicMock()
    mock_flex_instance.sync_archive_from_drive.return_value = {
        "files": 2,
        "trades": 80,
        "processed": [
            {"file": "a.xml", "trades": 80, "range": "2024-01-01 → 2024-12-31", "stored": True, "reason": None},
            {
                "file": "b.xml",
                "trades": 70,
                "range": "2025-01-01 → 2025-12-31",
                "stored": False,
                "reason": "schema-drift: new field",
            },
        ],
    }

    with patch("ibkr_core_mcp.flex_query.FlexQueryClient", return_value=mock_flex_instance):
        text, fig = toolkit.execute("sync_flex_archive", {})

    assert fig is None
    assert "⚠ b.xml: NOT stored (schema-drift: new field)" in text
    assert "b.xml: 70 trades" not in text
    assert "a.xml: 80 trades" in text
    assert text.splitlines()[0] == "Imported 80 trades from 1 file(s):", "only what was stored; no clause"


def test_sync_flex_archive_names_the_drive_file_and_gives_the_fix(toolkit):
    """The reason named the temporary copy (`tmp….xml`), and no Fix line followed, where
    `import_flex_file` and `sync_flex_trades` give one (review findings 7 and 8, 2026-12-11).
    Driven through the real client and parser."""
    import re

    from ibkr_core_mcp.store import SQLiteStore
    from tests.flex_fixtures import statement, trade

    toolkit._store = SQLiteStore(toolkit._config)
    toolkit._store.initialize()
    drifted = statement(trade().replace("<Trade ", '<Trade brandNewIBKRField="42" '))
    toolkit._cache.download_account_files.return_value = [("flex_U0000000_2026-12-01_REF1.xml", drifted.encode())]

    text, _ = toolkit.execute("sync_flex_archive", {})

    lines = text.splitlines()
    (refused,) = [line for line in lines if "NOT stored" in line]
    name = "flex_U0000000_2026-12-01_REF1.xml"
    assert refused.startswith(f"  ⚠ {name}: NOT stored (schema-drift: {name}: "), text
    assert re.search(r"tmp\w*\.xml", text) is None, text
    assert lines[lines.index(refused) + 1] == (
        "    Fix: python scripts/audit_flex_xml.py --src ~/.ibkr_core/flex_archive, then re-sync"
    ), text
