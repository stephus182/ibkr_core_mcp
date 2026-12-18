import io
import json
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest


@pytest.fixture
def cache(mock_config):
    from ibkr_core_mcp.cache import GDriveCache

    c = GDriveCache.__new__(GDriveCache)
    c._config = mock_config
    c._service = MagicMock()
    c._manifest = {}
    c._manifest_loaded_at = 0.0
    return c


# ── Drive-path fixture helpers ────────────────────────────────────────────────


def _make_parquet_bytes(df: pd.DataFrame) -> bytes:
    """Serialize a DataFrame to parquet bytes (used to fake Drive downloads)."""
    buf = io.BytesIO()
    df.to_parquet(buf, index=True)
    return buf.getvalue()


@pytest.fixture
def drive_cache(cache):
    """GDriveCache with a pre-resolved cache folder so _resolve_cache_folder()
    returns immediately without hitting Drive."""
    cache._config.gdrive_cache_folder_id = "cache-folder-id"
    cache._resolved_cache_folder = "cache-folder-id"
    # Freeze manifest so load/save/delete won't try to re-load it from Drive.
    cache._manifest_loaded_at = float("inf")
    return cache


def test_cache_key_format(cache):
    """The key names the hours the bars cover, both ways (step 2, 2026-10-03): a regular-hours
    and an all-hours series of the same contract are different data — IBKR's daily stock bar
    changed on 20 of 20 days with the flag — and must never share an entry. No suffix means a
    key written before 2.2.0, which this format cannot reach."""
    assert cache._cache_key("aapl", "1d", "1Y", "2026-05-22") == "AAPL_1D_1Y_2026-05-22_RTH"
    assert cache._cache_key("esz6", "1d", "6m", "2026-10-03", outside_rth=True) == "ESZ6_1D_6M_2026-10-03_ALL"


def test_check_returns_false_on_miss(cache):
    cache._manifest = {}
    cache._manifest_loaded_at = float("inf")  # bypass TTL
    assert cache.check("AAPL", "1D", "1Y", "2026-05-22") is False


def test_check_returns_true_on_hit(cache):
    cache._manifest = {
        "AAPL_1D_1Y_2026-05-22_RTH": {
            "end": "2026-05-22",
            "rows": 252,
        }
    }
    cache._manifest_loaded_at = float("inf")
    assert cache.check("AAPL", "1D", "1Y", "2026-05-22") is True


def test_check_stale_today_end(cache):
    two_days_ago = str(date.today() - timedelta(days=2))
    cache._manifest = {
        f"AAPL_1D_1Y_{date.today()}_RTH": {
            "end": two_days_ago,
            "rows": 252,
        }
    }
    cache._manifest_loaded_at = float("inf")
    result = cache.check("AAPL", "1D", "1Y", str(date.today()))
    assert result is False  # stale — cached_end < today - 1


def test_list_cached_returns_keys(cache):
    cache._manifest = {
        "AAPL_1D_1Y_2026-05-22_RTH": {"symbol": "AAPL", "rows": 252},
        "TSLA_1D_6M_2026-05-22_RTH": {"symbol": "TSLA", "rows": 126},
    }
    cache._manifest_loaded_at = float("inf")
    entries = cache.list_cached()
    assert len(entries) == 2


# ── CA-02: token file permissions ─────────────────────────────────────────────


def test_token_file_created_with_restricted_permissions(tmp_path):
    import os
    import stat
    from unittest.mock import MagicMock

    from ibkr_core_mcp.cache import GDriveCache

    token_file = tmp_path / "token.json"
    token_file.write_text('{"existing": "token"}')

    cfg = MagicMock()
    cfg.gdrive_folder_id = "folder123"
    cfg.gdrive_token_file = token_file
    cfg.gdrive_credentials_file = tmp_path / "creds.json"

    fake_creds = MagicMock()
    fake_creds.valid = False
    fake_creds.expired = True
    fake_creds.refresh_token = "refresh_token_value"
    fake_creds.to_json.return_value = '{"token": "refreshed"}'

    cache = GDriveCache.__new__(GDriveCache)
    cache._config = cfg
    cache._service = None
    cache._manifest = {}
    cache._manifest_loaded_at = 0.0

    with (
        patch("ibkr_core_mcp.gdrive_auth.Credentials.from_authorized_user_file", return_value=fake_creds),
        patch("ibkr_core_mcp.gdrive_auth.Request"),
        patch("ibkr_core_mcp.cache.build_drive_service") as mock_build,
    ):
        mock_build.return_value = MagicMock()
        cache._get_service()

    mode = stat.S_IMODE(os.stat(token_file).st_mode)
    assert mode == 0o600, f"Expected 0o600, got {oct(mode)}"


# ── CA-06: cache key input validation ─────────────────────────────────────────


def test_cache_key_rejects_underscore_in_symbol(cache):
    from ibkr_core_mcp.exceptions import CacheError

    with pytest.raises(CacheError, match="symbol"):
        cache.check("AAPL_1D", "1D", "1Y", "2026-01-01")


def test_cache_key_rejects_empty_symbol(cache):
    from ibkr_core_mcp.exceptions import CacheError

    with pytest.raises(CacheError, match="symbol"):
        cache.check("", "1D", "1Y", "2026-01-01")


def test_cache_key_accepts_valid_inputs(cache):
    cache._manifest_loaded_at = float("inf")
    result = cache.check("AAPL", "1D", "1Y", "2026-01-01")
    assert result is False  # cache miss is fine, no error


# ── C-02: folder_id validation ────────────────────────────────────────────────


def test_get_service_raises_on_empty_folder_id(tmp_path):
    from unittest.mock import MagicMock

    from ibkr_core_mcp.cache import GDriveCache
    from ibkr_core_mcp.exceptions import CacheError

    token_file = tmp_path / "token.json"
    token_file.write_text("{}")

    cfg = MagicMock()
    cfg.gdrive_folder_id = ""
    cfg.gdrive_cache_folder_id = ""
    cfg.gdrive_token_file = token_file
    cfg.gdrive_credentials_file = tmp_path / "creds.json"

    fake_creds = MagicMock()
    fake_creds.valid = True

    cache = GDriveCache.__new__(GDriveCache)
    cache._config = cfg
    cache._service = None
    cache._manifest = {}
    cache._manifest_loaded_at = 0.0
    cache._resolved_cache_folder = ""

    with (
        patch("ibkr_core_mcp.gdrive_auth.Credentials.from_authorized_user_file", return_value=fake_creds),
        patch("ibkr_core_mcp.cache.build_drive_service") as mock_build,
    ):
        mock_build.return_value = MagicMock()
        with pytest.raises(CacheError, match="GOOGLE_DRIVE_FOLDER_ID"):
            cache._get_service()


# ── Drive API call paths: load() ──────────────────────────────────────────────


def test_load_happy_path_returns_dataframe(drive_cache):
    """load() downloads parquet bytes via MediaIoBaseDownload and returns a DataFrame."""

    expected_df = pd.DataFrame({"close": [100.0, 101.0, 102.0]})
    parquet_bytes = _make_parquet_bytes(expected_df)

    svc = drive_cache._service
    # files().list().execute() returns one matching file
    svc.files().list().execute.return_value = {"files": [{"id": "file-abc123"}]}

    def fake_download(buf, request):
        buf.write(parquet_bytes)
        buf.seek(0)
        m = MagicMock()
        m.next_chunk.return_value = (None, True)
        return m

    with patch("ibkr_core_mcp.cache.MediaIoBaseDownload", side_effect=fake_download):
        result = drive_cache.load("AAPL", "1D", "1Y", "2026-05-22")

    assert isinstance(result, pd.DataFrame)
    assert result.shape == expected_df.shape
    assert list(result.columns) == ["close"]


def test_load_miss_raises_cache_miss_error(drive_cache):
    """load() raises CacheMissError when files().list() returns no files."""
    from ibkr_core_mcp.exceptions import CacheMissError

    drive_cache._service.files().list().execute.return_value = {"files": []}

    with pytest.raises(CacheMissError, match="No cached file for AAPL_1D_1Y_2026-05-22"):
        drive_cache.load("AAPL", "1D", "1Y", "2026-05-22")


def test_load_drive_error_raises_cache_miss_error(drive_cache):
    """load() raises CacheMissError when Drive raises an exception (folder unavailable)."""
    from ibkr_core_mcp.exceptions import CacheMissError

    drive_cache._service.files().list().execute.side_effect = Exception("Drive unavailable")

    with pytest.raises(CacheMissError, match="Drive folder unavailable"):
        drive_cache.load("AAPL", "1D", "1Y", "2026-05-22")


def test_load_drive_error_resets_cache_folder(drive_cache):
    """load() resets _resolved_cache_folder when a Drive exception occurs."""
    drive_cache._service.files().list().execute.side_effect = Exception("Drive gone")
    drive_cache._resolved_cache_folder = "old-folder-id"

    import contextlib

    with contextlib.suppress(Exception):
        drive_cache.load("AAPL", "1D", "1Y", "2026-05-22")

    assert drive_cache._resolved_cache_folder == ""


# ── Finding the two folders, and the manifest download ────────────────────────
#
# No unit test reached what `_resolve_cache_folder`, `_resolve_account_folder` and
# `_load_manifest` ask of Drive until 2026-12-17 (`coverage run` on the unit suite: no line of
# the three after their early returns was executed). No older test gets that far: those that go
# through Drive use `drive_cache` above, which hands over a folder already found and a manifest
# already loaded. Only a live Drive run reached those lines. The gap came to light when mypy 2.5
# refused them. Still run by no unit test: the early return for a configured
# `GDRIVE_ACCOUNT_FOLDER_ID`, and `_load_manifest` when Drive holds no `manifest.json`.


@pytest.fixture
def undiscovered(cache):
    """A cache that has not found its folders yet, as `__init__` leaves it: the next
    `_resolve_*_folder()` asks Drive."""
    cache._resolved_cache_folder = ""
    cache._resolved_account_folder = ""
    return cache


_FOLDERS = [
    ("market_data", "_resolve_cache_folder", "_resolved_cache_folder"),
    ("account_data", "_resolve_account_folder", "_resolved_account_folder"),
]


@pytest.mark.parametrize(("name", "resolve", "stored"), _FOLDERS, ids=["cache", "account"])
def test_a_folder_found_in_drive_is_returned_and_kept(undiscovered, name, resolve, stored):
    """The first folder Drive lists (the query sorts oldest first) is the one used, and it is
    kept on the instance: a second call asks Drive nothing."""
    files = undiscovered._service.files.return_value
    files.list.return_value.execute.return_value = {"files": [{"id": "found-id"}, {"id": "newer-id"}]}

    assert getattr(undiscovered, resolve)() == "found-id"
    assert getattr(undiscovered, stored) == "found-id"
    asked = files.list.call_args.kwargs
    assert f"name='{name}'" in asked["q"] and "'test-folder-id' in parents" in asked["q"]
    assert asked["orderBy"] == "createdTime asc"
    files.create.assert_not_called()

    assert getattr(undiscovered, resolve)() == "found-id"
    assert files.list.call_count == 1  # kept: Drive is not asked again


@pytest.mark.parametrize(("name", "resolve", "stored"), _FOLDERS, ids=["cache", "account"])
def test_a_folder_drive_does_not_list_is_created_returned_and_kept(undiscovered, name, resolve, stored):
    """With no such folder, one is created under the configured root, and its id is used and
    kept: a second call asks Drive nothing and creates nothing."""
    files = undiscovered._service.files.return_value
    files.list.return_value.execute.return_value = {"files": []}
    files.create.return_value.execute.return_value = {"id": "created-id"}

    assert getattr(undiscovered, resolve)() == "created-id"
    assert getattr(undiscovered, stored) == "created-id"
    assert files.create.call_args.kwargs["body"] == {
        "name": name,
        "mimeType": "application/vnd.google-apps.folder",
        "parents": ["test-folder-id"],
    }

    assert getattr(undiscovered, resolve)() == "created-id"
    assert (files.list.call_count, files.create.call_count) == (1, 1)  # kept: nothing is created twice


def test_the_manifest_downloaded_from_drive_is_returned_and_kept(drive_cache):
    """`_load_manifest` returns what `manifest.json` holds and keeps it on the instance for the
    TTL: a second call inside it downloads nothing."""
    drive_cache._manifest_loaded_at = 0.0  # not loaded yet; the fixture freezes it as loaded
    files = drive_cache._service.files.return_value
    files.list.return_value.execute.return_value = {"files": [{"id": "manifest-id"}]}
    held = {"AAPL_1D_1Y_2026-05-22_RTH": {"symbol": "AAPL", "rows": 3}}

    def fake_download(buf, request):
        buf.write(json.dumps(held).encode())
        m = MagicMock()
        m.next_chunk.return_value = (None, True)
        return m

    with patch("ibkr_core_mcp.cache.MediaIoBaseDownload", side_effect=fake_download) as download:
        assert drive_cache._load_manifest() == held
        assert drive_cache._manifest == held
        assert drive_cache._load_manifest() == held
    assert download.call_count == 1  # kept for the TTL: one download
    files.get_media.assert_called_once_with(fileId="manifest-id")


# ── Drive API call paths: save() ──────────────────────────────────────────────


def test_save_creates_new_file_when_none_exists(drive_cache):
    """save() calls files().create() when no existing parquet file is found."""
    svc = drive_cache._service
    # First list call: no existing parquet file
    # Second list call (inside _save_manifest): no existing manifest
    svc.files().list().execute.return_value = {"files": []}
    svc.files().create().execute.return_value = {"id": "new-file-id"}

    df = pd.DataFrame({"close": [100.0, 101.0]})
    drive_cache.save(df, "AAPL", "1D", "1Y", "2026-05-22")

    # create() must have been called (for the parquet file and/or manifest)
    svc.files().create.assert_called()
    # update() must NOT have been called at all: list() returned no files, so there is
    # nothing to update.
    #
    # This was `[c for c in update_calls if c.kwargs.get("fileId") == "existing-file-id"]`
    # followed by `assert not data_updates`. "existing-file-id" appears nowhere else in
    # this test — the sibling below uses "existing-parquet-id" — so the comprehension was
    # always [] and the assertion was `assert not []`. It would have passed with save()
    # calling update() on every file in Drive.
    svc.files().update.assert_not_called()


def test_save_updates_existing_file_when_found(drive_cache):
    """save() calls files().update() when a parquet file already exists in Drive."""
    svc = drive_cache._service
    # First list call: existing parquet file found
    # Second list call (_save_manifest): no existing manifest → create manifest
    svc.files().list().execute.side_effect = [
        {"files": [{"id": "existing-parquet-id"}]},  # parquet search
        {"files": []},  # manifest search
    ]
    svc.files().update().execute.return_value = {}
    svc.files().create().execute.return_value = {"id": "manifest-id"}

    df = pd.DataFrame({"close": [100.0, 101.0]})
    drive_cache.save(df, "AAPL", "1D", "1Y", "2026-05-22")

    # update() must have been called with the existing file id
    update_call_kwargs = [c.kwargs for c in svc.files().update.call_args_list]
    file_ids_updated = [kw.get("fileId") for kw in update_call_kwargs]
    assert "existing-parquet-id" in file_ids_updated


def test_save_raises_cache_write_error_on_drive_failure(drive_cache):
    """save() raises CacheWriteError when the Drive upload fails."""
    from ibkr_core_mcp.exceptions import CacheWriteError

    svc = drive_cache._service
    # No existing file — will try create
    svc.files().list().execute.return_value = {"files": []}
    svc.files().create().execute.side_effect = Exception("Network error")

    df = pd.DataFrame({"close": [100.0]})
    with pytest.raises(CacheWriteError, match="Failed to write"):
        drive_cache.save(df, "AAPL", "1D", "1Y", "2026-05-22")


def test_save_updates_manifest_entry(drive_cache):
    """save() writes symbol/timeframe/period/end/rows into the in-memory manifest."""
    svc = drive_cache._service
    svc.files().list().execute.return_value = {"files": []}
    svc.files().create().execute.return_value = {"id": "new-id"}

    df = pd.DataFrame({"close": [1.0, 2.0, 3.0]})
    drive_cache.save(df, "AAPL", "1D", "1Y", "2026-05-22")

    entry = drive_cache._manifest.get("AAPL_1D_1Y_2026-05-22_RTH")
    assert entry is not None
    assert entry["symbol"] == "AAPL"
    assert entry["rows"] == 3
    assert entry["end"] == "2026-05-22"


def test_save_records_which_listing_the_bars_came_from_and_entry_reads_it_back(drive_cache):
    """The key is the ticker, and a ticker is not a listing: IGV's Mexican bars in MXN were
    served under the same key as the US ETF's. From 2.2.0 `save` keeps the listing the bars
    were fetched from beside the entry, and `entry()` is the one read of it, so a hit can
    name what it serves. An entry saved before carries none, and `entry()` says so with
    the plain row rather than inventing one."""
    svc = drive_cache._service
    svc.files().list().execute.return_value = {"files": []}
    svc.files().create().execute.return_value = {"id": "new-id"}
    listing = {"conid": 12658199, "name": "ISHARES EXPANDED TECH-SOFTWA", "exchange": "BATS", "currency": "USD"}
    drive_cache._manifest["IGV_1D_6M_2026-05-21_RTH"] = {"symbol": "IGV", "rows": 126, "end": "2026-05-21"}

    drive_cache.save(pd.DataFrame({"close": [1.0]}), "IGV", "1D", "6m", "2026-05-22", listing=listing)

    assert drive_cache.entry("igv", "1d", "6M", "2026-05-22")["listing"] == listing
    assert "listing" not in drive_cache.entry("IGV", "1D", "6m", "2026-05-21")
    assert drive_cache.entry("IGV", "1D", "6m", "2026-05-20") is None


def test_the_hours_are_recorded_on_the_row_and_tell_two_series_of_one_contract_apart(drive_cache):
    """Step 2 (2026-10-03): `outside_rth` is a key part and a manifest field. Saving ESZ6's
    all-hours series writes nothing under its regular-hours key, and the row says which it is."""
    svc = drive_cache._service
    svc.files().list().execute.return_value = {"files": []}
    svc.files().create().execute.return_value = {"id": "new-id"}

    drive_cache.save(pd.DataFrame({"close": [1.0]}), "ESZ6", "1D", "6m", "2026-10-03", outside_rth=True)

    assert drive_cache.entry("ESZ6", "1D", "6m", "2026-10-03", outside_rth=True)["outside_rth"] is True
    assert drive_cache.entry("ESZ6", "1D", "6m", "2026-10-03") is None
    assert drive_cache.check("ESZ6", "1D", "6m", "2026-10-03", outside_rth=True) is True
    assert drive_cache.check("ESZ6", "1D", "6m", "2026-10-03") is False


# ── Drive API call paths: delete() ───────────────────────────────────────────


def test_delete_calls_files_delete_when_file_found(drive_cache):
    """delete() calls files().delete() when the parquet file exists in Drive."""
    svc = drive_cache._service
    # First list: parquet file found
    # Second list (_save_manifest): no manifest
    svc.files().list().execute.side_effect = [
        {"files": [{"id": "parquet-to-delete"}]},
        {"files": []},
    ]
    svc.files().create().execute.return_value = {"id": "manifest-id"}

    drive_cache.delete("AAPL", "1D", "1Y", "2026-05-22")

    delete_call_kwargs = [c.kwargs for c in svc.files().delete.call_args_list]
    deleted_ids = [kw.get("fileId") for kw in delete_call_kwargs]
    assert "parquet-to-delete" in deleted_ids


def test_delete_no_drive_call_when_file_not_found(drive_cache):
    """delete() does not call files().delete() when no parquet file exists."""
    svc = drive_cache._service
    # First list: no parquet file
    # Second list (_save_manifest): no manifest
    svc.files().list().execute.side_effect = [
        {"files": []},
        {"files": []},
    ]
    svc.files().create().execute.return_value = {"id": "manifest-id"}

    drive_cache.delete("AAPL", "1D", "1Y", "2026-05-22")

    svc.files().delete.assert_not_called()


def test_delete_removes_manifest_entry(drive_cache):
    """delete() removes the key from the in-memory manifest."""
    svc = drive_cache._service
    drive_cache._manifest["AAPL_1D_1Y_2026-05-22_RTH"] = {"symbol": "AAPL", "rows": 252, "end": "2026-05-22"}
    svc.files().list().execute.side_effect = [
        {"files": [{"id": "parquet-id"}]},
        {"files": []},
    ]
    svc.files().create().execute.return_value = {"id": "manifest-id"}

    drive_cache.delete("AAPL", "1D", "1Y", "2026-05-22")

    assert "AAPL_1D_1Y_2026-05-22_RTH" not in drive_cache._manifest


def test_delete_no_error_when_file_not_found(drive_cache):
    """delete() does not raise when the parquet file does not exist in Drive."""
    svc = drive_cache._service
    svc.files().list().execute.side_effect = [
        {"files": []},
        {"files": []},
    ]
    svc.files().create().execute.return_value = {"id": "manifest-id"}

    # Must not raise
    drive_cache.delete("TSLA", "1H", "3M", "2026-01-15")


# ── upload_account_sqlite — the store's Drive backup (register F31) ─────────────
#
# Until 2026-10-01 nothing in this suite ran the method: every caller's test replaced it
# with a mock. The first four tests pin what it already did — the snapshot holds rows still
# in the WAL, and is removed on success and on failure. The rest are the sweep: a process
# that dies mid-upload cannot run the `finally` that removes its snapshot, so the next upload
# removes the ones an earlier process left (claudia_ui gap #90 found six of its own twin's).

_LONG_AGO = 1_577_836_800.0  # 2020-01-01T00:00:00Z — before any process that runs this suite
_STRANDED = ("tmpab12cd34.upload.tmp", "tmpab12cd34.upload.tmp-journal", "tmpzz99yy88.upload.tmp-wal")


def _a_store(path):
    """A real WAL-mode database with one row still in the WAL; returns the open connection,
    which the caller closes — while it is open, the row is in `-wal`, not the main file."""
    import sqlite3

    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (v TEXT)")
    conn.execute("INSERT INTO t VALUES ('only-in-the-wal')")
    conn.commit()
    return conn


def _plant(directory, names, mtime=_LONG_AGO):
    """Write a small file per name, stamped `mtime` (default: long before this process)."""
    import os

    for name in names:
        path = directory / name
        path.write_bytes(b"private copy")
        os.utime(path, (mtime, mtime))


def test_the_store_upload_sends_a_snapshot_holding_rows_still_in_the_wal(cache, tmp_path):
    """The reason the method exists: a raw read of the main file would miss this row."""
    import sqlite3

    store = tmp_path / "store.db"
    conn = _a_store(store)
    sent: dict[str, object] = {}
    try:
        with patch.object(
            cache,
            "upload_account_file_bytes",
            side_effect=lambda data, name, mimetype=None: sent.update(data=data, name=name),
        ):
            cache.upload_account_sqlite(store, "store.db")
    finally:
        conn.close()

    copy = tmp_path / "what_drive_got.db"
    data = sent["data"]
    assert isinstance(data, bytes)
    copy.write_bytes(data)
    assert sqlite3.connect(str(copy)).execute("SELECT v FROM t").fetchall() == [("only-in-the-wal",)]
    assert sent["name"] == "store.db"


def test_the_store_upload_removes_its_snapshot_when_drive_fails(cache, tmp_path):
    """The failure is the caller's to handle (`fetch_trades` reports it); the snapshot still goes."""
    store = tmp_path / "store.db"
    conn = _a_store(store)
    try:
        with (
            patch.object(cache, "upload_account_file_bytes", side_effect=RuntimeError("drive is down")),
            pytest.raises(RuntimeError, match="drive is down"),
        ):
            cache.upload_account_sqlite(store, "store.db")
        assert not list(tmp_path.glob("*.upload.tmp"))
    finally:
        conn.close()


def test_the_store_upload_removes_the_snapshots_an_earlier_process_left(cache, tmp_path, caplog):
    """Every stranded snapshot and SQLite sidecar goes, the store stays, and the log names them."""
    import logging

    store = tmp_path / "store.db"
    conn = _a_store(store)
    _plant(tmp_path, _STRANDED)
    try:
        with (
            patch.object(cache, "upload_account_file_bytes"),
            caplog.at_level(logging.WARNING, logger="ibkr_core_mcp.cache"),
        ):
            cache.upload_account_sqlite(store, "store.db")
        assert sorted(p.name for p in tmp_path.iterdir()) == ["store.db", "store.db-shm", "store.db-wal"]
        assert conn.execute("SELECT v FROM t").fetchall() == [("only-in-the-wal",)]
    finally:
        conn.close()
    assert "Removed 3 leftover snapshot file(s)" in caplog.text
    assert all(name in caplog.text for name in _STRANDED)


def test_a_snapshot_newer_than_this_process_is_left_alone(cache, tmp_path):
    """Written since this process started, it may be another thread's upload in flight — a
    pull can be started by the host's startup and by the model at once."""
    import time

    store = tmp_path / "store.db"
    conn = _a_store(store)
    _plant(tmp_path, ["tmpinflight.upload.tmp"], mtime=time.time())
    try:
        with patch.object(cache, "upload_account_file_bytes"):
            cache.upload_account_sqlite(store, "store.db")
        assert (tmp_path / "tmpinflight.upload.tmp").exists()
    finally:
        conn.close()


def test_only_the_snapshots_this_method_writes_are_swept(cache, tmp_path, caplog):
    """The store's own live WAL above all — it holds committed rows — and every other old
    file: the validation sidecar, a download's temp, a backup, a directory, a subdirectory."""
    import logging
    import os

    store = tmp_path / "store.db"
    conn = _a_store(store)
    for own in ("store.db", "store.db-wal", "store.db-shm"):
        os.utime(tmp_path / own, (_LONG_AGO, _LONG_AGO))
    others = [
        "store.db.validation.json",
        "token.json",
        "tmp.upload.tmp",
        "tmpab12cd34.upload.tmp.bak",
        "mytmpab12cd34.upload.tmp",
        "tmpab12cd34.upload.tmp-other",
        "tmpab12cd34.db.tmp",
    ]
    _plant(tmp_path, others)
    (tmp_path / "tmpdirectory.upload.tmp").mkdir()
    os.utime(tmp_path / "tmpdirectory.upload.tmp", (_LONG_AGO, _LONG_AGO))  # old, so age alone cannot spare it
    (tmp_path / "backups").mkdir()
    _plant(tmp_path / "backups", ["tmpab12cd34.upload.tmp"])
    try:
        with (
            patch.object(cache, "upload_account_file_bytes"),
            caplog.at_level(logging.WARNING, logger="ibkr_core_mcp.cache"),
        ):
            cache.upload_account_sqlite(store, "store.db")
        assert "Could not remove" not in caplog.text, "a directory is not a snapshot to remove"
        assert {p.name for p in tmp_path.iterdir()} == {
            "store.db",
            "store.db-wal",
            "store.db-shm",
            *others,
            "tmpdirectory.upload.tmp",
            "backups",
        }
        assert (tmp_path / "backups" / "tmpab12cd34.upload.tmp").exists()
        assert conn.execute("SELECT v FROM t").fetchall() == [("only-in-the-wal",)]
    finally:
        conn.close()


def test_the_sweep_recognises_the_name_a_real_upload_writes(cache, tmp_path):
    """One definition for writing and sweeping: the name a real snapshot gets, stranded with a
    sidecar, is what the next upload removes."""
    store = tmp_path / "store.db"
    conn = _a_store(store)
    seen: list[str] = []
    try:
        with patch.object(
            cache,
            "upload_account_file_bytes",
            side_effect=lambda *a, **k: seen.extend(p.name for p in tmp_path.glob("*.upload.tmp")),
        ):
            cache.upload_account_sqlite(store, "store.db")
        assert len(seen) == 1, "the snapshot exists while Drive is being sent it"
        _plant(tmp_path, [seen[0], seen[0] + "-journal"])
        with patch.object(cache, "upload_account_file_bytes"):
            cache.upload_account_sqlite(store, "store.db")
        assert not (tmp_path / seen[0]).exists() and not (tmp_path / (seen[0] + "-journal")).exists()
    finally:
        conn.close()
