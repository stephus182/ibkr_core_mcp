from unittest.mock import MagicMock, patch

import pytest
from pydantic import SecretStr

from ibkr_core_mcp.exceptions import FlexQueryError

SEND_REQUEST_XML_SUCCESS = b"""<?xml version="1.0" ?>
<FlexStatementResponse timestamp="20230415;091500">
  <Status>Success</Status>
  <ReferenceCode>9876543210</ReferenceCode>
  <Url>https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/GetStatement</Url>
</FlexStatementResponse>"""

SEND_REQUEST_XML_WHEN_AVAILABLE = b"""<?xml version="1.0" ?>
<FlexStatementResponse>
  <Status>WhenAvailable</Status>
  <ReferenceCode>9876543210</ReferenceCode>
  <Url>https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/GetStatement</Url>
</FlexStatementResponse>"""

SEND_REQUEST_XML_NO_URL = b"""<?xml version="1.0" ?>
<FlexStatementResponse>
  <Status>Success</Status>
  <ReferenceCode>9876543210</ReferenceCode>
</FlexStatementResponse>"""

GET_STATEMENT_XML = b"""<?xml version="1.0" ?>
<FlexQueryResponse queryName="Trades" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U1234567" fromDate="20200101" toDate="20230415">
      <Trades>
        <Trade tradeID="111222333" symbol="AAPL" buySell="BUY" quantity="100"
               tradePrice="182.50" dateTime="20230415;091530"
               ibCommission="-1.05" accountId="U1234567" />
        <Trade tradeID="444555666" symbol="MSFT" buySell="SELL" quantity="50"
               tradePrice="310.00" dateTime="20230414;143000"
               ibCommission="-0.85" accountId="U1234567" />
      </Trades>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>"""

GET_STATEMENT_XML_WHEN_AVAILABLE = b"""<?xml version="1.0" ?>
<FlexStatementResponse>
  <Status>WhenAvailable</Status>
</FlexStatementResponse>"""


# ---------------------------------------------------------------------------
# Bootstrap — exception and config
# ---------------------------------------------------------------------------


def test_config_has_flex_fields(mock_config):
    assert hasattr(mock_config, "flex_token")
    assert hasattr(mock_config, "flex_query_id")


def test_flex_query_error_is_ibkr_core_error():
    from ibkr_core_mcp.exceptions import FlexQueryError, IBKRCoreError

    err = FlexQueryError("failed")
    assert isinstance(err, IBKRCoreError)
    assert str(err) == "failed"


def test_flex_query_error_exported_from_package():
    from ibkr_core_mcp import FlexQueryError
    from ibkr_core_mcp.exceptions import FlexQueryError as _internal

    assert FlexQueryError is _internal


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def flex_client(mock_config):
    from ibkr_core_mcp.flex_query import FlexQueryClient

    mock_config.flex_token = SecretStr("tok123")
    mock_config.flex_query_id = "123456"
    store = MagicMock()
    cache = MagicMock()
    return FlexQueryClient(mock_config, store, cache)


# ---------------------------------------------------------------------------
# _send_request
# ---------------------------------------------------------------------------


def test_send_request_returns_reference_code(flex_client):
    with patch("ibkr_core_mcp.flex_query.requests.get") as mock_get:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.content = SEND_REQUEST_XML_SUCCESS
        mock_get.return_value = mock_resp
        ref_code, url = flex_client._send_request()
    assert ref_code == "9876543210"
    assert "GetStatement" in url


def test_send_request_raises_on_http_error(flex_client):
    with patch("ibkr_core_mcp.flex_query.requests.get") as mock_get:
        mock_resp = MagicMock()
        mock_resp.status_code = 500
        mock_get.return_value = mock_resp
        with pytest.raises(FlexQueryError, match="HTTP 500"):
            flex_client._send_request()


def test_send_request_raises_when_url_missing(flex_client):
    with patch("ibkr_core_mcp.flex_query.requests.get") as mock_get:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.content = SEND_REQUEST_XML_NO_URL
        mock_get.return_value = mock_resp
        with pytest.raises(FlexQueryError, match="statement URL"):
            flex_client._send_request()


# ---------------------------------------------------------------------------
# _get_statement
# ---------------------------------------------------------------------------


def test_get_statement_returns_xml_on_success(flex_client):
    with patch("ibkr_core_mcp.flex_query.requests.get") as mock_get:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.content = GET_STATEMENT_XML
        mock_get.return_value = mock_resp
        xml_text = flex_client._get_statement("https://example.com/GetStatement", "9876543210")
    assert "<Trade" in xml_text


def test_get_statement_polls_when_available(flex_client):
    responses = [
        MagicMock(status_code=200, content=GET_STATEMENT_XML_WHEN_AVAILABLE),
        MagicMock(status_code=200, content=GET_STATEMENT_XML_WHEN_AVAILABLE),
        MagicMock(status_code=200, content=GET_STATEMENT_XML),
    ]
    with (
        patch("ibkr_core_mcp.flex_query.requests.get", side_effect=responses),
        patch("ibkr_core_mcp.flex_query.time.sleep"),
    ):
        xml_text = flex_client._get_statement("https://example.com/GetStatement", "9876543210")
    assert "<Trade" in xml_text


def test_get_statement_raises_after_max_retries(flex_client):
    always_pending = MagicMock(status_code=200, content=GET_STATEMENT_XML_WHEN_AVAILABLE)
    with (
        patch("ibkr_core_mcp.flex_query.requests.get", return_value=always_pending),
        patch("ibkr_core_mcp.flex_query.time.sleep"),
        pytest.raises(FlexQueryError, match="not ready"),
    ):
        flex_client._get_statement("https://example.com/GetStatement", "9876543210")


# Byte-exact copy of the error document IBKR returned live on 2026-07-02, which
# _get_statement passed through as a "statement" (0 trades, logged as verified —
# see docs/audits/claude-tools-audit-2026-07.md, Appendix B finding 1).
GET_STATEMENT_XML_WARN_1019 = (
    b"<FlexStatementResponse timestamp='02 July, 2026 08:05 PM EDT'>\n"
    b"<Status>Warn</Status>\n"
    b"<ErrorCode>1019</ErrorCode>\n"
    b"<ErrorMessage>Statement generation in progress. Please try again shortly.</ErrorMessage>\n"
    b"</FlexStatementResponse>"
)

GET_STATEMENT_XML_WARN_1020 = b"""<?xml version="1.0" ?>
<FlexStatementResponse>
  <Status>Warn</Status>
  <ErrorCode>1020</ErrorCode>
  <ErrorMessage>Invalid request or unable to validate request.</ErrorMessage>
</FlexStatementResponse>"""

GET_STATEMENT_XML_FAIL = b"""<?xml version="1.0" ?>
<FlexStatementResponse>
  <Status>Fail</Status>
  <ErrorCode>1012</ErrorCode>
  <ErrorMessage>Token has expired.</ErrorMessage>
</FlexStatementResponse>"""

GET_STATEMENT_XML_NO_STATEMENT = b"""<?xml version="1.0" ?>
<FlexQueryResponse queryName="Trades" type="AF">
  <FlexStatements count="0"/>
</FlexQueryResponse>"""


def test_get_statement_retries_on_warn_1019_then_succeeds(flex_client):
    """Error 1019 = 'generation in progress' — transient, must retry (not return it)."""
    responses = [
        MagicMock(status_code=200, content=GET_STATEMENT_XML_WARN_1019),
        MagicMock(status_code=200, content=GET_STATEMENT_XML_WARN_1019),
        MagicMock(status_code=200, content=GET_STATEMENT_XML),
    ]
    with (
        patch("ibkr_core_mcp.flex_query.requests.get", side_effect=responses),
        patch("ibkr_core_mcp.flex_query.time.sleep"),
    ):
        xml_text = flex_client._get_statement("https://example.com/GetStatement", "9876543210")
    assert "<Trade" in xml_text


def test_get_statement_raises_when_1019_persists(flex_client):
    """1019 on every poll attempt → raise, never return the error document."""
    always_1019 = MagicMock(status_code=200, content=GET_STATEMENT_XML_WARN_1019)
    with (
        patch("ibkr_core_mcp.flex_query.requests.get", return_value=always_1019),
        patch("ibkr_core_mcp.flex_query.time.sleep"),
        pytest.raises(FlexQueryError, match="not ready"),
    ):
        flex_client._get_statement("https://example.com/GetStatement", "9876543210")


def test_get_statement_raises_immediately_on_other_warn(flex_client):
    """Non-transient Warn (e.g. 1020) → raise on first attempt with the mapped message."""
    with patch("ibkr_core_mcp.flex_query.requests.get") as mock_get:
        mock_get.return_value = MagicMock(status_code=200, content=GET_STATEMENT_XML_WARN_1020)
        with pytest.raises(FlexQueryError, match="1020"):
            flex_client._get_statement("https://example.com/GetStatement", "9876543210")
    assert mock_get.call_count == 1


def test_get_statement_raises_on_fail_status(flex_client):
    with patch("ibkr_core_mcp.flex_query.requests.get") as mock_get:
        mock_get.return_value = MagicMock(status_code=200, content=GET_STATEMENT_XML_FAIL)
        with pytest.raises(FlexQueryError, match="1012"):
            flex_client._get_statement("https://example.com/GetStatement", "9876543210")


def test_get_statement_rejects_document_without_flex_statement(flex_client):
    """Final guard: a 200 response that is not an error but contains no FlexStatement
    element is not a statement — raise instead of returning it to be parsed as 0 trades."""
    with patch("ibkr_core_mcp.flex_query.requests.get") as mock_get:
        mock_get.return_value = MagicMock(status_code=200, content=GET_STATEMENT_XML_NO_STATEMENT)
        with pytest.raises(FlexQueryError, match="FlexStatement"):
            flex_client._get_statement("https://example.com/GetStatement", "9876543210")


# ---------------------------------------------------------------------------
# fetch_trades
# ---------------------------------------------------------------------------


def test_fetch_trades_archives_xml_and_writes_no_legacy_row(flex_client):
    """Since 2.2.0 a statement goes into the Flex dataset only; the legacy table is not written."""
    with (
        patch.object(flex_client, "_send_request", return_value=("REF123", "https://example.com/Get")),
        patch.object(flex_client, "_get_statement", return_value=GET_STATEMENT_XML.decode()),
    ):
        result = flex_client.fetch_trades("U1234567")
    flex_client._store.upsert_trades.assert_not_called()
    # XML archived to account_data/, not parquet to market_data/
    flex_client._cache.upload_account_file_bytes.assert_called_once()
    flex_client._cache.save.assert_not_called()
    assert [t["execution_id"] for t in result] == ["111222333", "444555666"]


def test_fetch_trades_returns_empty_list_on_no_trades(flex_client):
    with (
        patch.object(flex_client, "_send_request", return_value=("REF123", "https://example.com/Get")),
        patch.object(
            flex_client,
            "_get_statement",
            return_value="<FlexQueryResponse><FlexStatements><FlexStatement><Trades/></FlexStatement></FlexStatements></FlexQueryResponse>",
        ),
    ):
        result = flex_client.fetch_trades("U1234567")
    assert result == []
    flex_client._store.upsert_trades.assert_not_called()
    flex_client._cache.save.assert_not_called()


# ---------------------------------------------------------------------------
# _send_request — IBKR error codes (regression guard for 1001/1025 incident)
# ---------------------------------------------------------------------------


def _mock_get(content: bytes):
    """Return a requests.get mock that responds with HTTP 200 and given content."""
    resp = MagicMock(status_code=200, content=content)
    return patch("ibkr_core_mcp.flex_query.requests.get", return_value=resp)


_FAIL_1001 = b"""<?xml version="1.0" ?>
<FlexStatementResponse>
  <Status>Fail</Status>
  <ErrorCode>1001</ErrorCode>
  <ErrorMessage>Too many requests</ErrorMessage>
</FlexStatementResponse>"""

_WARN_1025 = b"""<?xml version="1.0" ?>
<FlexStatementResponse>
  <Status>Warn</Status>
  <ErrorCode>1025</ErrorCode>
  <ErrorMessage>Query locked due to too many failed attempts</ErrorMessage>
</FlexStatementResponse>"""

_FAIL_UNKNOWN = b"""<?xml version="1.0" ?>
<FlexStatementResponse>
  <Status>Fail</Status>
  <ErrorCode>9999</ErrorCode>
  <ErrorMessage>Unrecognised condition</ErrorMessage>
</FlexStatementResponse>"""

_WARN_UNKNOWN = b"""<?xml version="1.0" ?>
<FlexStatementResponse>
  <Status>Warn</Status>
  <ErrorCode>8888</ErrorCode>
  <ErrorMessage>Some transient warning</ErrorMessage>
</FlexStatementResponse>"""

_BAD_URL = b"""<?xml version="1.0" ?>
<FlexStatementResponse>
  <Status>Success</Status>
  <ReferenceCode>1234567890</ReferenceCode>
  <Url>https://evil.example.com/steal?t=TOKEN</Url>
</FlexStatementResponse>"""


def test_send_request_error_1001_auth_failure(flex_client):
    """Error 1001 must raise with auth-failure diagnosis, not a raw IBKR error."""
    with _mock_get(_FAIL_1001), pytest.raises(FlexQueryError, match="1001"):
        flex_client._send_request()


def test_send_request_error_1001_message_mentions_retry(flex_client):
    """The 1001 message must say it is transient and suggest a retry."""
    with _mock_get(_FAIL_1001), pytest.raises(FlexQueryError, match="Transient"):
        flex_client._send_request()


def test_send_request_warn_1025_lockout(flex_client):
    """Error 1025 (Warn status) must raise with token regeneration instructions."""
    with _mock_get(_WARN_1025), pytest.raises(FlexQueryError, match="1025"):
        flex_client._send_request()


def test_send_request_warn_1025_mentions_regenerate(flex_client):
    """The 1025 message must tell the user to regenerate the Flex token."""
    with _mock_get(_WARN_1025), pytest.raises(FlexQueryError, match="regenerate"):
        flex_client._send_request()


def test_send_request_fail_unknown_error_code(flex_client):
    """Unknown Fail codes must still raise (not silently succeed)."""
    with _mock_get(_FAIL_UNKNOWN), pytest.raises(FlexQueryError, match="9999"):
        flex_client._send_request()


def test_send_request_warn_unknown_error_code(flex_client):
    """Unknown Warn codes must still raise (not silently succeed)."""
    with _mock_get(_WARN_UNKNOWN), pytest.raises(FlexQueryError, match="8888"):
        flex_client._send_request()


def test_send_request_rejects_non_ibkr_url(flex_client):
    """URL allowlist must reject any URL not on the known IBKR Flex subdomains."""
    with _mock_get(_BAD_URL), pytest.raises(FlexQueryError, match="unexpected URL"):
        flex_client._send_request()


_GDCDYN_URL = b"""<?xml version="1.0" ?>
<FlexStatementResponse>
  <Status>Success</Status>
  <ReferenceCode>1234567890</ReferenceCode>
  <Url>https://gdcdyn.interactivebrokers.com/AccountManagement/FlexWebService/GetStatement</Url>
</FlexStatementResponse>"""


def test_send_request_accepts_gdcdyn_url(flex_client):
    """gdcdyn.interactivebrokers.com must be accepted — IBKR live API returns this subdomain
    for GetStatement even though official docs show ndcdyn.
    Observed 2026-06-26: SendRequest response contained gdcdyn URL, rejected by old allowlist.
    """
    with _mock_get(_GDCDYN_URL):
        _ref, url = flex_client._send_request()
    from urllib.parse import urlparse

    assert urlparse(url).hostname == "gdcdyn.interactivebrokers.com"


def test_send_request_includes_fd_td_when_provided(flex_client):
    """fd and td params are passed to IBKR when start_date / end_date are set.

    Source: https://www.ibkrguides.com/clientportal/performanceandstatements/flex3.htm
    """
    with patch("ibkr_core_mcp.flex_query.requests.get") as mock_get:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.content = SEND_REQUEST_XML_SUCCESS
        mock_get.return_value = mock_resp
        flex_client._send_request(start_date="20260101", end_date="20260625")
    call_params = mock_get.call_args.kwargs["params"]
    assert call_params["fd"] == "20260101"
    assert call_params["td"] == "20260625"
    assert call_params["t"] == "tok123"  # the token is unwrapped from its SecretStr at the request (F48)


def test_send_request_omits_fd_td_when_none(flex_client):
    """fd and td params must NOT be sent when start_date / end_date are None."""
    with patch("ibkr_core_mcp.flex_query.requests.get") as mock_get:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.content = SEND_REQUEST_XML_SUCCESS
        mock_get.return_value = mock_resp
        flex_client._send_request()
    call_params = mock_get.call_args.kwargs["params"]
    assert "fd" not in call_params
    assert "td" not in call_params


def test_invalid_date_format_raises(flex_client):
    """fetch_trades must raise ValueError for non-YYYYMMDD date strings."""
    with pytest.raises(ValueError, match="YYYYMMDD"):
        flex_client.fetch_trades("U1234567", start_date="2026-01-01")  # dashes not allowed


# ---------------------------------------------------------------------------
# _validate_flex_date — end_date path
# ---------------------------------------------------------------------------


def test_invalid_end_date_format_raises(flex_client):
    """fetch_trades must raise ValueError for non-YYYYMMDD end_date strings."""
    with pytest.raises(ValueError, match="YYYYMMDD"):
        flex_client.fetch_trades("U1234567", end_date="2026/06/25")


# ── the archive refusal must be visible, not merely non-fatal ────────────────────
#
# `_store_full_statement` returned a bare `{}` for both "IBKR added a field, refusing to
# import" and "this statement had no rows". Both callers discarded it. A single new
# attribute in <Trade> therefore stopped the entire flex_* dataset while every surface
# went on reporting a successful sync.


@pytest.fixture
def archive_client(mock_config):
    """A client backed by a real SQLite store, so flex_* writes actually happen."""
    from ibkr_core_mcp.flex_query import FlexQueryClient
    from ibkr_core_mcp.store import SQLiteStore

    store = SQLiteStore(mock_config)
    store.initialize()
    return FlexQueryClient(mock_config, store, MagicMock())


def _drifted_statement():
    """A statement carrying an attribute the generated schema does not know."""
    from tests.flex_fixtures import statement, trade

    return statement(trade().replace("<Trade ", '<Trade brandNewIBKRField="42" '))


def test_store_full_statement_reports_schema_drift_instead_of_an_empty_dict(archive_client):
    result = archive_client._store_full_statement(_drifted_statement(), "drifted.xml")

    assert result.ok is False
    assert result.kind == "schema-drift"
    assert "brandNewIBKRField" in result.reason


@pytest.mark.parametrize("payload", ["WARN_1019_XML", "TRUNCATED_XML"])
def test_a_file_that_is_not_a_statement_is_reported_as_such_with_its_own_fix(archive_client, payload):
    """It was reported as schema drift, whose fix, regenerating the schema, cannot help
    (review finding 6, 2026-12-11)."""
    from tests import flex_fixtures

    result = archive_client._store_full_statement(getattr(flex_fixtures, payload), "x.xml")

    assert (result.ok, result.kind) == (False, "not-a-statement")
    assert "audit_flex_xml" not in result.remedy
    assert "download the statement again" in result.remedy


def test_store_full_statement_distinguishes_a_zero_row_statement_from_a_refusal(archive_client):
    """An empty statement is a success; both used to produce an identical `{}`."""
    from tests.flex_fixtures import statement

    result = archive_client._store_full_statement(statement(""), "empty.xml")

    assert result.ok is True
    assert result.rows == {}


def test_store_full_statement_reports_the_flex_store_drift_valueerror(archive_client, monkeypatch):
    """flex_store's own drift guard was swallowed by the broad `except Exception`."""
    from tests.flex_fixtures import statement, trade

    monkeypatch.setattr(
        archive_client._store,
        "upsert_flex_statement",
        lambda parsed: (_ for _ in ()).throw(ValueError("schema drift")),
    )

    result = archive_client._store_full_statement(statement(trade()), "s.xml")

    assert result.ok is False
    assert result.kind == "parser-drift"


def test_a_database_refusal_logs_the_traceback_its_fix_line_points_to(archive_client, monkeypatch, caplog):
    """The `database` remedy says "check the ibkr_core_mcp logs for the full traceback"; the
    log line used to carry the message only (review finding 10, 2026-12-11)."""
    import logging
    import sqlite3

    from tests.flex_fixtures import statement, trade

    monkeypatch.setattr(
        archive_client._store,
        "upsert_flex_statement",
        lambda parsed: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked")),
    )

    with caplog.at_level(logging.ERROR, logger="ibkr_core_mcp.flex_query"):
        result = archive_client._store_full_statement(statement(trade()), "s.xml")

    (record,) = [r for r in caplog.records if "database failure" in r.getMessage()]
    assert (result.kind, "traceback" in result.remedy) == ("database", True)
    assert record.exc_info is not None and record.exc_info[0] is sqlite3.OperationalError


def test_store_full_statement_records_its_result_on_the_client(archive_client, tmp_path):
    """Both call sites discarded the return value; the client now retains it."""
    path = tmp_path / "drifted.xml"
    path.write_text(_drifted_statement(), encoding="utf-8")

    archive_client.import_from_file(str(path))

    assert archive_client.last_archive_result is not None
    assert archive_client.last_archive_result.ok is False
    assert archive_client.last_archive_result.kind == "schema-drift"


# ── the store.db Drive backup belongs to the pull, whoever started it (2.2.0) ──────────
#
# Until 2.2.0 the host application made this backup after its own startup sync, so a pull
# started by the model, the MCP server or a script left Drive a version behind (found live in
# claudia_ui, 2026-08-05). These drive `fetch_trades` against a real store with only the two
# network steps replaced.


def _pull(client, xml):
    with (
        patch.object(client, "_send_request", return_value=("REF123", "https://example.com/Get")),
        patch.object(client, "_get_statement", return_value=xml),
    ):
        return client.fetch_trades("U0000000")


def test_a_pull_that_changes_the_dataset_backs_the_store_up(archive_client, mock_config):
    from ibkr_core_mcp.flex_query import FlexBackupResult
    from tests.flex_fixtures import statement, trade

    trades = _pull(archive_client, statement(trade()))

    assert len(trades) == 1
    archive_client._cache.upload_account_sqlite.assert_called_once_with(mock_config.sqlite_path, "store.db")
    # upload_account_sqlite, not upload_account_file: store.db runs in WAL mode, so a raw byte
    # read would miss commits still in store.db-wal and could tear mid-checkpoint.
    archive_client._cache.upload_account_file.assert_not_called()
    assert archive_client.last_backup_result == FlexBackupResult("uploaded")


def test_a_pull_that_brings_nothing_new_leaves_the_backup_alone(archive_client):
    """Flex is T+1: a repeat pull returns the same statement. ~55 MB is not re-sent for it."""
    from ibkr_core_mcp.flex_query import FlexBackupResult
    from tests.flex_fixtures import statement, trade

    xml = statement(trade())
    _pull(archive_client, xml)
    archive_client._cache.upload_account_sqlite.reset_mock()

    _pull(archive_client, xml)

    archive_client._cache.upload_account_sqlite.assert_not_called()
    assert archive_client.last_backup_result == FlexBackupResult("unchanged")


def test_a_statement_that_lands_on_a_live_placeholder_is_a_change(archive_client):
    """The 2026-08-05 case: the row COUNT does not move when a statement merges onto a fill
    captured live, and the backup is still due — the settled figures just arrived."""
    from ibkr_core_mcp.flex_query import FlexBackupResult
    from tests.flex_fixtures import statement, trade

    archive_client._store.upsert_flex_trades_from_live(
        [
            {
                "execution_id": "0000aaaa.60000001.01.01",
                "symbol": "TEST",
                "side": "B",
                "size": 10,
                "price": 100.5,
                "time": "20260601-13:30:01",
                "commission": 1.25,
                "account": "U0000000",
            }
        ]
    )

    _pull(archive_client, statement(trade()))

    archive_client._cache.upload_account_sqlite.assert_called_once()
    assert archive_client.last_backup_result == FlexBackupResult("uploaded")


def test_an_unknown_fingerprint_backs_up_rather_than_skipping(archive_client):
    """Unknown is not "unchanged"."""
    from tests.flex_fixtures import statement, trade

    xml = statement(trade())
    _pull(archive_client, xml)
    archive_client._cache.upload_account_sqlite.reset_mock()

    with patch("ibkr_core_mcp.flex_query.dataset_fingerprint", return_value=None):
        _pull(archive_client, xml)

    archive_client._cache.upload_account_sqlite.assert_called_once()


def test_a_failed_backup_does_not_fail_the_pull_and_says_why(archive_client):
    from tests.flex_fixtures import statement, trade

    archive_client._cache.upload_account_sqlite.side_effect = RuntimeError("drive is down token=abc123secret")

    trades = _pull(archive_client, statement(trade()))

    assert len(trades) == 1, "the statement is in the store; the pull succeeded"
    result = archive_client.last_backup_result
    assert result is not None and result.status == "failed"
    assert "RuntimeError" in (result.reason or "")
    assert "abc123secret" not in (result.reason or ""), "the reason goes to a tool result — it is redacted"


def test_without_a_drive_folder_there_is_no_backup_and_drive_is_not_asked(mock_config):
    """No folder configured: nothing to back up, and asking Drive anyway would start the
    interactive OAuth flow on a machine without a token, then fail — every pull."""
    from dataclasses import replace

    from ibkr_core_mcp.flex_query import FlexBackupResult, FlexQueryClient
    from ibkr_core_mcp.store import SQLiteStore
    from tests.flex_fixtures import statement, trade

    config = replace(mock_config, gdrive_folder_id="", gdrive_account_folder_id="")
    store = SQLiteStore(config)
    store.initialize()
    cache = MagicMock()
    client = FlexQueryClient(config, store, cache)

    _pull(client, statement(trade()))

    cache.upload_account_sqlite.assert_not_called()
    assert client.last_backup_result == FlexBackupResult("not-configured")


# ── the legacy `trades` table is not written (2.2.0) ─────────────────────────────────
#
# The four writes into it ran before the write every reader uses. On scratch stores, a
# legacy write made to fail (a patched "database is locked") left the statement out of
# flex_trade (2026-12-09, claudia_ui/docs/plans/probes/2026-12-09-trades-table-legacy-note/).


def _rows(client):
    """Rows in the legacy table, and settled rows in flex_trade, on the client's store."""
    with client._store._connect() as conn:
        legacy = conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0]
        settled = conn.execute("SELECT COUNT(*) FROM flex_trade WHERE source = 'flex'").fetchone()[0]
    return legacy, settled


def test_import_from_file_stores_the_statement_and_writes_no_legacy_row(archive_client, tmp_path):
    from tests.flex_fixtures import statement, trade

    path = tmp_path / "s.xml"
    path.write_text(statement(trade()), encoding="utf-8")

    returned = archive_client.import_from_file(str(path))

    assert archive_client.last_archive_result.ok
    assert (len(returned), *_rows(archive_client)) == (1, 0, 1)


def test_a_pull_stores_the_statement_and_writes_no_legacy_row(archive_client):
    from tests.flex_fixtures import statement, trade

    returned = _pull(archive_client, statement(trade()))

    assert archive_client.last_archive_result.ok
    assert (len(returned), *_rows(archive_client)) == (1, 0, 1)


def test_a_statement_is_stored_whatever_the_legacy_writer_would_do(archive_client, tmp_path):
    import sqlite3

    from ibkr_core_mcp.store import SQLiteStore
    from tests.flex_fixtures import statement, trade

    path = tmp_path / "s.xml"
    path.write_text(statement(trade()), encoding="utf-8")

    with patch.object(SQLiteStore, "upsert_trades", side_effect=sqlite3.OperationalError("database is locked")):
        archive_client.import_from_file(str(path))

    assert archive_client.last_archive_result.ok
    assert _rows(archive_client)[1] == 1


def test_a_store_that_cannot_be_opened_is_reported_and_the_pull_still_returns(archive_client):
    """Until 2.2.0 this raised out of `fetch_trades`, through the legacy write, and the XML was
    never archived. The failure is now kept on `last_archive_result`, the list is returned,
    and the XML still goes to Drive, so the statement can be imported once the store is back."""
    import sqlite3

    from ibkr_core_mcp.store import SQLiteStore
    from tests.flex_fixtures import statement, trade

    cannot_open = sqlite3.OperationalError("unable to open database file")
    with patch.object(SQLiteStore, "_connect", side_effect=cannot_open):
        returned = _pull(archive_client, statement(trade()))

    result = archive_client.last_archive_result
    assert (len(returned), result.ok, result.kind) == (1, False, "database")
    archive_client._cache.upload_account_file_bytes.assert_called_once()


def test_sync_archive_from_drive_marks_a_statement_that_was_not_stored(archive_client):
    from tests.flex_fixtures import statement, trade

    archive_client._cache.download_account_files.return_value = [
        ("good.xml", statement(trade()).encode()),
        ("drift.xml", _drifted_statement().encode()),
    ]

    result = archive_client.sync_archive_from_drive()

    by_file = {p["file"]: p for p in result["processed"]}
    assert by_file["good.xml"]["stored"] is True
    assert by_file["drift.xml"]["stored"] is False
    assert "schema-drift" in by_file["drift.xml"]["reason"]
    assert result["trades"] == 1, "a refused statement's trades are not counted as imported"


def test_sync_archive_from_drive_stores_and_reports_under_the_drive_name(archive_client):
    """Each file went through a temporary copy, so the reason named `tmp….xml`, and so did the
    `src_file` of the rows it stored; and the entry carried no remedy (review findings 7 and 8,
    2026-12-11)."""
    from ibkr_core_mcp.flex_query import FlexArchiveResult
    from tests.flex_fixtures import statement, trade

    archive_client._cache.download_account_files.return_value = [
        ("flex_U0000000_2026-12-01_GOOD.xml", statement(trade()).encode()),
        ("flex_U0000000_2026-12-02_DRIFT.xml", _drifted_statement().encode()),
    ]

    good, drift = archive_client.sync_archive_from_drive()["processed"]

    with archive_client._store._connect() as conn:
        src_files = {row[0] for row in conn.execute("SELECT src_file FROM flex_trade")}
    assert src_files == {"flex_U0000000_2026-12-01_GOOD.xml"}
    assert drift["reason"].startswith("schema-drift: flex_U0000000_2026-12-02_DRIFT.xml: "), drift["reason"]
    assert (good["remedy"], drift["remedy"]) == (None, FlexArchiveResult(False, "", kind="schema-drift").remedy)


def test_a_refused_pull_is_not_marked_verified_in_the_manifest(archive_client, monkeypatch):
    """`verified_at` was set on every pull ("import is verified by definition"), a refused one
    included. It is NULL for a statement that was not stored, and set once one is.

    The archive name carries the pull's local date (`_archive_and_log`), so the date is
    frozen: two pulls on either side of midnight write two rows, and the second assertion
    then read the first one (review finding 11, reproduced 2026-12-11)."""
    from datetime import date

    import ibkr_core_mcp.flex_query as flex_query
    from tests.flex_fixtures import statement, trade

    class _OneDay(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 11)

    monkeypatch.setattr(flex_query, "date", _OneDay)

    _pull(archive_client, _drifted_statement())
    refused = archive_client._store.get_flex_import_log()

    _pull(archive_client, statement(trade()))  # same day, same reference: the same manifest row
    stored = archive_client._store.get_flex_import_log()

    assert [(len(rows), rows[0]["verified_at"] is None) for rows in (refused, stored)] == [(1, True), (1, False)]


# ── a file refused at pull is marked verified once the file itself is stored ─────────
#
# `verify_flex_import` lists a manifest row the pull left NULL "refused at pull, re-import"
# and never marks it verified by tradeID (review finding 1, 2026-12-11). Importing that file
# again, once it can be stored, is what ends the mark.


def test_sync_archive_from_drive_marks_a_file_refused_at_pull_verified_once_it_is_stored(archive_client):
    from tests.flex_fixtures import statement, trade

    _pull(archive_client, _drifted_statement())
    (row,) = archive_client._store.get_flex_import_log()
    earlier = "2026-01-01T00:00:00+00:00"
    archive_client._store.log_flex_import(
        filename="verified.xml",
        sha256="0" * 64,
        trade_id_count=1,
        raw_trade_count=1,
        source="auto",
        imported_at=earlier,
        verified_at=earlier,
    )
    archive_client._cache.download_account_files.return_value = [
        (row["filename"], statement(trade()).encode()),  # the schema knows the field now
        ("verified.xml", statement(trade()).encode()),
    ]

    archive_client.sync_archive_from_drive()

    after = {r["filename"]: r["verified_at"] for r in archive_client._store.get_flex_import_log()}
    assert (row["verified_at"], after[row["filename"]] is not None) == (None, True)
    assert after["verified.xml"] == earlier, "a row already verified keeps its time"


def test_import_from_file_marks_a_file_refused_at_pull_verified_only_once_it_is_stored(archive_client, tmp_path):
    from tests.flex_fixtures import statement, trade

    _pull(archive_client, _drifted_statement())
    (row,) = archive_client._store.get_flex_import_log()
    path = tmp_path / row["filename"]  # the archive's own name, as fetch_flex_archive.py saves it

    path.write_text(_drifted_statement(), encoding="utf-8")
    archive_client.import_from_file(str(path))  # refused again
    still = archive_client._store.get_flex_import_entry(row["filename"])["verified_at"]
    path.write_text(statement(trade()), encoding="utf-8")
    archive_client.import_from_file(str(path))  # stored
    now = archive_client._store.get_flex_import_entry(row["filename"])["verified_at"]

    assert (still, now is not None) == (None, True)


# ── the returned list comes from the one Flex parse (review finding 2, 2026-12-11) ───
#
# A second parser built the list `fetch_trades` and `import_from_file` return, before the
# statement was stored. It left out a trade missing tradeID, symbol or buySell and raised when
# more than a fifth were left out, which blocked a statement the Flex import accepts; and it
# raised on a file that is not XML, which ended `sync_archive_from_drive` at that file. The
# list is now built from the rows the Flex import parsed.


def test_the_returned_list_carries_the_ten_fields_of_each_trade(archive_client, tmp_path):
    from tests.flex_fixtures import statement, trade

    second = trade(tradeID="700000002", ibExecID="0000aaaa.60000002.01.01", dateTime="20260602", fifoPnlRealized="")
    path = tmp_path / "s.xml"
    path.write_text(statement(trade(symbol=" test ", fifoPnlRealized="-12.5") + second), encoding="utf-8")

    first, date_only = archive_client.import_from_file(str(path))

    assert first == {
        "execution_id": "700000001",
        "symbol": "TEST",
        "side": "BUY",
        "size": 10.0,
        "price": 100.5,
        "time": "2026-06-01T09:30:01",
        "commission": 1.25,
        "account": "U0000000",
        "asset_class": "STK",
        "realized_pnl": -12.5,
    }
    assert (date_only["time"], date_only["realized_pnl"]) == ("2026-06-02T00:00:00", None)


def test_a_trade_the_old_parser_left_out_is_stored_and_listed(archive_client, tmp_path):
    """One of two trades has no buySell. The Flex import stores both; the old parser, finding
    half the trades invalid, raised "Data integrity failure" before either was stored."""
    from tests.flex_fixtures import statement, trade

    second = trade(tradeID="700000002", ibExecID="0000aaaa.60000002.01.01", buySell="")
    path = tmp_path / "s.xml"
    path.write_text(statement(trade() + second), encoding="utf-8")

    returned = archive_client.import_from_file(str(path))

    assert archive_client.last_archive_result.ok
    assert ([t["side"] for t in returned], _rows(archive_client)[1]) == (["BUY", ""], 2)


def test_a_trade_with_no_dateTime_is_stored_and_left_out_of_the_list_with_a_warning(archive_client, tmp_path, caplog):
    """The list is dated, and the tools read each entry's date; the row itself is stored."""
    import logging

    from tests.flex_fixtures import statement, trade

    second = trade(tradeID="700000002", ibExecID="0000aaaa.60000002.01.01", dateTime="")
    path = tmp_path / "s.xml"
    path.write_text(statement(trade() + second), encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="ibkr_core_mcp.flex_query"):
        returned = archive_client.import_from_file(str(path))

    assert ([t["execution_id"] for t in returned], _rows(archive_client)[1]) == (["700000001"], 2)
    assert any("no dateTime" in r.getMessage() and "s.xml" in r.getMessage() for r in caplog.records)


def test_sync_archive_from_drive_reports_a_broken_file_and_carries_on(archive_client):
    """The old parser raised on the cut-off file and the sync ended there, the files after it unread."""
    from tests.flex_fixtures import TRUNCATED_XML, statement, trade

    archive_client._cache.download_account_files.return_value = [
        ("cut.xml", TRUNCATED_XML.encode()),
        ("good.xml", statement(trade()).encode()),
    ]

    result = archive_client.sync_archive_from_drive()

    cut, good = result["processed"]
    assert (cut["stored"], cut["reason"].split(":")[0], good["stored"], result["trades"]) == (
        False,
        "not-a-statement",
        True,
        1,
    )


@pytest.mark.parametrize(
    "refused",
    [{"brandNewField": "x"}, {"dateTime": "BADFORMAT"}, {"quantity": "N/A"}],
    ids=["new-attribute", "bad-dateTime", "non-numeric-quantity"],
)
def test_a_statement_the_flex_import_refuses_lists_nothing_and_keeps_its_trade_count(archive_client, tmp_path, refused):
    """The old parser listed such a statement's trades while none were stored, or raised on the
    bad dateTime. Nothing is listed now; `trade_count` keeps how many trades IBKR sent, for the
    sync line."""
    from tests.flex_fixtures import statement, trade

    second = trade(tradeID="700000002", ibExecID="0000aaaa.60000002.01.01")
    path = tmp_path / "s.xml"
    path.write_text(statement(trade(**refused) + second), encoding="utf-8")

    returned = archive_client.import_from_file(str(path))

    result = archive_client.last_archive_result
    assert (returned, result.ok, result.kind, result.trade_count) == ([], False, "schema-drift", 2)


@pytest.mark.parametrize("payload", ["WARN_1019_XML", "TRUNCATED_XML"])
def test_a_payload_that_is_not_a_statement_has_no_trade_count(archive_client, payload):
    from tests import flex_fixtures

    result = archive_client._store_full_statement(getattr(flex_fixtures, payload), "x.xml")

    assert (result.kind, result.trade_count) == ("not-a-statement", None)


def test_a_statement_read_but_not_stored_keeps_its_list_and_its_count(archive_client):
    """A locked or unopenable store refuses the write after the parse; the list is the statement's."""
    import sqlite3

    from ibkr_core_mcp.store import SQLiteStore
    from tests.flex_fixtures import statement, trade

    with patch.object(SQLiteStore, "_connect", side_effect=sqlite3.OperationalError("unable to open database file")):
        returned = _pull(archive_client, statement(trade()))

    result = archive_client.last_archive_result
    assert (len(returned), result.kind, result.trade_count) == (1, "database", 1)
