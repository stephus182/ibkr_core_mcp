"""Google Drive-backed parquet cache for OHLCV market data.

Market bars are expensive to fetch (IBKR pacing limits) and identical across
machines, so they are cached as parquet files in a shared Drive folder rather than
locally. Any machine authenticated to the same folder gets the same cache, which is
what lets a laptop and a server avoid re-fetching each other's bars.

A JSON manifest tracks what is cached so a lookup does not require listing Drive.
Cache keys are (symbol, bar size, period, end date); a miss falls through to the
caller, which fetches from IBKR and writes back.

Drive REST v3 reference: https://developers.google.com/drive/api/reference/rest/v3
"""

from __future__ import annotations

import io
import json
import logging
import re
import stat
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pandas as pd
from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload

from ibkr_core_mcp.config import Config
from ibkr_core_mcp.exceptions import CacheMissError, CacheWriteError
from ibkr_core_mcp.gdrive_auth import DRIVE_SCOPES, build_drive_service, require_credentials

_SCOPES = list(DRIVE_SCOPES)
_MANIFEST_NAME = "manifest.json"
_MANIFEST_TTL = 60.0

log = logging.getLogger(__name__)

# The snapshot `upload_account_sqlite` writes beside the database it backs up. One definition
# for writing it and for sweeping the ones a dead process left (`_sweep_stranded_snapshots`).
_SNAPSHOT_PREFIX = "tmp"
_SNAPSHOT_SUFFIX = ".upload.tmp"
# Such a snapshot, or a sidecar SQLite left beside one: the prefix, `tempfile`'s random part
# (lower-case letters, digits, `_` — `tempfile._RandomNameSequence`), the suffix, then at most
# one of SQLite's own.
_SNAPSHOT_NAME = re.compile(
    rf"{re.escape(_SNAPSHOT_PREFIX)}[a-z0-9_]+{re.escape(_SNAPSHOT_SUFFIX)}(?:-journal|-wal|-shm)?"
)
# When this module was imported. Every snapshot this process writes is newer; every one an
# earlier process left is older.
_STARTED = time.time()

_SAFE_SYMBOL_RE = re.compile(r"^[A-Z0-9.\-]{1,20}$")
_SAFE_PERIOD_RE = re.compile(r"^[A-Z0-9]{1,10}$")
_SAFE_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _validate_cache_inputs(symbol: str, timeframe: str, period: str, end: str) -> None:
    from ibkr_core_mcp.exceptions import CacheError

    if not symbol or not _SAFE_SYMBOL_RE.match(symbol.upper()):
        raise CacheError(f"Invalid cache symbol {symbol!r}. Must match [A-Z0-9.-]{{1,20}}.")
    if not timeframe or not _SAFE_PERIOD_RE.match(timeframe.upper()):
        raise CacheError(f"Invalid cache timeframe {timeframe!r}.")
    if not period or not _SAFE_PERIOD_RE.match(period.upper()):
        raise CacheError(f"Invalid cache period {period!r}.")
    if not _SAFE_DATE_RE.match(end):
        raise CacheError(f"Invalid cache end date {end!r}. Expected YYYY-MM-DD.")


def _sweep_stranded_snapshots(directory: Path) -> None:
    """Remove the database snapshots an earlier process left in `directory`.

    **Never raises** — housekeeping before a backup, never a reason to fail one.

    `upload_account_sqlite` writes a full snapshot of the database beside it and removes it in
    a `finally`. A process that dies mid-upload — a kill, a crash, a closed laptop — cannot
    run that `finally`, so the snapshot stays: a private copy of the whole trade store
    (~57 MB in 2026) that nothing reads and nothing removed. claudia_ui found six of its own
    twin's on 2026-09-30, seven weeks' worth (its gap #90; register F31). Since 2.2.0 the
    upload runs inside every pull that changes the dataset, whoever started it, so the
    exposure is every such pull. SQLite opens the snapshot, so a death can strand a
    `-journal`, `-wal` or `-shm` beside one as well.

    **Only a snapshot older than this process is removed.** A host's startup pull and a
    model-initiated one can run at once, so a snapshot written since this process started may
    be another thread's upload in flight; an earlier process's predates this one. Ownership by
    process id would need a liveness check, and `os.kill(pid, 0)` terminates the process on
    Windows. Not covered: a second process on the same data directory — its upload in flight
    could predate this process — which is not a supported setup.

    Regular files only, matched by the whole name (`_SNAPSHOT_NAME`): the database's own
    `-wal` holds committed rows and is never a candidate.
    """
    try:
        candidates = [p for p in directory.iterdir() if _SNAPSHOT_NAME.fullmatch(p.name)]
    except FileNotFoundError:
        return
    except OSError as exc:
        log.warning("Could not list %s for leftover database snapshots: %s", directory, exc)
        return
    removed: list[str] = []
    for path in candidates:
        try:
            st = path.lstat()
            if not stat.S_ISREG(st.st_mode) or st.st_mtime >= _STARTED:
                continue
            path.unlink()
        except OSError as exc:
            log.warning("Could not remove %s, a leftover database snapshot: %s", path.name, exc)
            continue
        removed.append(path.name)
    if removed:
        log.warning(
            "Removed %d leftover snapshot file(s) of database uploads from %s — an earlier "
            "process stopped mid-upload: %s",
            len(removed),
            directory,
            ", ".join(sorted(removed)),
        )


class GDriveCache:
    """Google Drive Parquet cache for OHLCV market data and account-level files.

    Uses Google Drive API v3 via google-api-python-client.
    OAuth2 scope: https://www.googleapis.com/auth/drive (full read/write access).
    Token stored at GDRIVE_TOKEN_FILE (default: ~/.ibkr_core/token.json, mode 0o600).

    Two logical storage areas within the Drive folder hierarchy:
      market_data/  — OHLCV Parquet files + manifest.json (GDRIVE_CACHE_FOLDER_ID)
      account_data/ — Flex XML archives, store.db backup (GDRIVE_ACCOUNT_FOLDER_ID)
    Both subfolders are auto-created on first use if not explicitly configured.

    Manifest: in-memory cache with a 60-second TTL (_MANIFEST_TTL). Freshness check
    at access time; reloaded from Drive on expiry.

    Source: https://developers.google.com/drive/api/reference/rest/v3
    SDK: google-api-python-client, built by `gdrive_auth.build_drive_service`
    Auth: a token made by the sign-in command, `python -m ibkr_core_mcp.gdrive_auth`;
          google.oauth2.credentials.Credentials loads and refreshes it
          (`gdrive_auth.require_credentials`). This class never signs in.
    """

    def __init__(self, config: Config) -> None:
        """Prepare the cache without contacting Drive.

        The Drive service, the manifest, and both folder IDs are resolved lazily on
        first use, so constructing a `GDriveCache` never triggers OAuth or network
        I/O — important because callers build one during start-up regardless of
        whether they end up touching the cache.

        Args:
            config: Supplies folder IDs and credential/token paths.
        """
        self._config = config
        self._service: Any = None
        self._manifest: dict[str, Any] = {}
        self._manifest_loaded_at: float = 0.0
        # Resolved at runtime: GDRIVE_CACHE_FOLDER_ID, or auto-created market_data/ subfolder.
        self._resolved_cache_folder: str = ""
        # Resolved at runtime: GDRIVE_ACCOUNT_FOLDER_ID, or auto-created account_data/ subfolder.
        self._resolved_account_folder: str = ""

    def _get_service(self) -> Any:
        """Return an authenticated Drive API v3 service object.

        Delegates token loading/refresh to ibkr_core_mcp.gdrive_auth (shared with claudia_ui's
        GDriveSync). If no usable token exists this raises `DriveSignInRequiredError`, whose
        message names the command that signs in (`python -m ibkr_core_mcp.gdrive_auth`).
        Until 2026-11-30 it ran Google's interactive flow here instead, which a model's tool
        call could reach: a browser window, a local listener and a line on standard output
        from inside a server (`tests/security/test_drive_sign_in.py`).

        Raises:
            DriveSignInRequiredError: There is no usable token.
            CacheError: No Drive folder is configured.
        """
        if self._service:
            return self._service
        creds = require_credentials(self._config.gdrive_token_file, _SCOPES)
        if not self._config.gdrive_folder_id and not self._config.gdrive_cache_folder_id:
            from ibkr_core_mcp.exceptions import CacheError

            raise CacheError(
                "GOOGLE_DRIVE_FOLDER_ID (or GDRIVE_CACHE_FOLDER_ID) is required for "
                "Drive cache but is not set. Set it in .env or pass it to Config."
            )
        self._service = build_drive_service(creds)
        return self._service

    def _resolve_cache_folder(self, *, _retry: bool = True) -> str:
        """Return the Drive folder ID for Parquet files.

        Uses GDRIVE_CACHE_FOLDER_ID if set. Otherwise finds or creates a
        'market_data' subfolder inside GOOGLE_DRIVE_FOLDER_ID on first call
        and caches the result for the lifetime of this instance.
        """
        if self._config.gdrive_cache_folder_id:
            return self._config.gdrive_cache_folder_id
        if self._resolved_cache_folder:
            return self._resolved_cache_folder
        svc = self._get_service()
        parent = self._config.gdrive_folder_id
        results = (
            svc.files()
            .list(
                q=(
                    f"name='market_data' and '{parent}' in parents "
                    "and mimeType='application/vnd.google-apps.folder' and trashed=false"
                ),
                # Sort oldest-first so the canonical folder is stable across restarts.
                orderBy="createdTime asc",
                fields="files(id)",
            )
            .execute()
        )
        if files := results.get("files", []):
            if len(files) > 1:
                import logging

                logging.getLogger(__name__).warning(
                    "GDriveCache: %d 'market_data' folders found in Drive; "
                    "using oldest. Delete duplicates to avoid data split.",
                    len(files),
                )
            # Drive's answer is untyped, and `cast` gives it its type where it is stored. Stored
            # as it comes, mypy 2.5 reads the attribute back as `Any` and refuses the `return`
            # below (CI run 50193546620, 2026-12-17).
            self._resolved_cache_folder = cast("str", files[0]["id"])
        else:
            meta = {
                "name": "market_data",
                "mimeType": "application/vnd.google-apps.folder",
                "parents": [parent],
            }
            f = svc.files().create(body=meta, fields="id").execute()
            self._resolved_cache_folder = cast("str", f["id"])
        return self._resolved_cache_folder

    def _resolve_account_folder(self) -> str:
        """Return the Drive folder ID for account-level data (flex XMLs, etc.).

        Uses GDRIVE_ACCOUNT_FOLDER_ID if set. Otherwise finds or creates an
        'account_data' subfolder inside GOOGLE_DRIVE_FOLDER_ID.
        """
        if self._config.gdrive_account_folder_id:
            return self._config.gdrive_account_folder_id
        if hasattr(self, "_resolved_account_folder") and self._resolved_account_folder:
            return self._resolved_account_folder
        svc = self._get_service()
        parent = self._config.gdrive_folder_id
        results = (
            svc.files()
            .list(
                q=(
                    f"name='account_data' and '{parent}' in parents "
                    "and mimeType='application/vnd.google-apps.folder' and trashed=false"
                ),
                orderBy="createdTime asc",
                fields="files(id)",
            )
            .execute()
        )
        if files := results.get("files", []):
            self._resolved_account_folder = cast("str", files[0]["id"])
        else:
            meta = {
                "name": "account_data",
                "mimeType": "application/vnd.google-apps.folder",
                "parents": [parent],
            }
            f = svc.files().create(body=meta, fields="id").execute()
            self._resolved_account_folder = cast("str", f["id"])
        return self._resolved_account_folder

    def _reset_cache_folder(self) -> None:
        """Clear the resolved cache folder ID so the next call re-discovers it.

        Call this after a Drive 404 to recover from a deleted market_data folder.
        """
        self._resolved_cache_folder = ""

    def _cache_key(self, symbol: str, timeframe: str, period: str, end: str, outside_rth: bool = False) -> str:
        """`SYMBOL_BAR_PERIOD_END_RTH|ALL` — the hours are part of the key (2.2.0).

        A regular-hours and an all-hours series of one contract are different data: IBKR's
        daily stock bar changed on 20 of 20 days with the flag (measured 2026-10-03), so the
        two must never share an entry. Written both ways, never implied: a key without the
        suffix was written before 2.2.0 and this format cannot reach it (the operator flushed
        the cache the same day). For a future the symbol is the contract's own — ESZ6 — so a
        roll produces a new key by itself.
        """
        return f"{symbol.upper()}_{timeframe.upper()}_{period.upper()}_{end}_{'ALL' if outside_rth else 'RTH'}"

    def _filename(self, key: str) -> str:
        return f"{key}.parquet"

    def _load_manifest(self) -> dict[str, Any]:
        """Load manifest.json from Drive, with a 60-second in-memory TTL.

        The manifest maps cache_key → {symbol, timeframe, period, end, outside_rth, rows,
        cached_at, listing?}; a row without `outside_rth` was written before 2.2.0.
        On cache miss (no manifest.json in market_data/ folder), returns {}.
        Uses files.list then files.get_media for download.
        Source: https://developers.google.com/drive/api/reference/rest/v3/files/list
        """
        now = time.monotonic()
        if self._manifest_loaded_at > 0 and (now - self._manifest_loaded_at) < _MANIFEST_TTL:
            return self._manifest
        svc = self._get_service()
        folder_id = self._resolve_cache_folder()
        results = (
            svc.files()
            .list(
                q=f"name='{_MANIFEST_NAME}' and '{folder_id}' in parents and trashed=false",
                fields="files(id)",
            )
            .execute()
        )
        files = results.get("files", [])
        if not files:
            self._manifest = {}
            self._manifest_loaded_at = time.monotonic()
            return self._manifest
        buf = io.BytesIO()
        downloader = MediaIoBaseDownload(buf, svc.files().get_media(fileId=files[0]["id"]))
        done = False
        while not done:
            _, done = downloader.next_chunk()
        self._manifest = cast("dict[str, Any]", json.loads(buf.getvalue()))
        self._manifest_loaded_at = time.monotonic()
        return self._manifest

    def _save_manifest(self) -> None:
        svc = self._get_service()
        folder_id = self._resolve_cache_folder()
        data = json.dumps(self._manifest, indent=2).encode()
        buf = io.BytesIO(data)
        media = MediaIoBaseUpload(buf, mimetype="application/json")
        results = (
            svc.files()
            .list(
                q=f"name='{_MANIFEST_NAME}' and '{folder_id}' in parents and trashed=false",
                fields="files(id)",
            )
            .execute()
        )
        if files := results.get("files", []):
            svc.files().update(fileId=files[0]["id"], media_body=media).execute()
        else:
            metadata = {"name": _MANIFEST_NAME, "parents": [folder_id]}
            svc.files().create(body=metadata, media_body=media, fields="id").execute()

    def check(self, symbol: str, timeframe: str, period: str, end: str, *, outside_rth: bool = False) -> bool:
        """Return True if a fresh cached file exists for this key."""
        _validate_cache_inputs(symbol, timeframe, period, end)
        manifest = self._load_manifest()
        key = self._cache_key(symbol, timeframe, period, end, outside_rth)
        entry = manifest.get(key)
        if not entry:
            return False
        cached_end = datetime.strptime(entry["end"], "%Y-%m-%d").date()
        today = date.today()
        return cached_end >= today - timedelta(days=1) if end == str(today) else True

    def load(self, symbol: str, timeframe: str, period: str, end: str, *, outside_rth: bool = False) -> pd.DataFrame:
        """Download and return cached parquet as DataFrame.

        Raises:
            CacheMissError: if the file is not in the manifest or Drive folder is unavailable.
            CacheError: on invalid input values (via _validate_cache_inputs).
        """
        _validate_cache_inputs(symbol, timeframe, period, end)
        key = self._cache_key(symbol, timeframe, period, end, outside_rth)
        fname = self._filename(key)
        svc = self._get_service()
        try:
            folder_id = self._resolve_cache_folder()
            results = (
                svc.files()
                .list(
                    q=f"name='{fname}' and '{folder_id}' in parents and trashed=false",
                    fields="files(id)",
                )
                .execute()
            )
        except Exception as e:
            # Drive folder may have been deleted mid-session; reset and surface as miss.
            self._reset_cache_folder()
            raise CacheMissError(f"No cached file for {key} (Drive folder unavailable)") from e
        files = results.get("files", [])
        if not files:
            raise CacheMissError(f"No cached file for {key}")
        buf = io.BytesIO()
        downloader = MediaIoBaseDownload(buf, svc.files().get_media(fileId=files[0]["id"]))
        done = False
        while not done:
            _, done = downloader.next_chunk()
        buf.seek(0)
        return pd.read_parquet(buf)

    def entry(
        self, symbol: str, timeframe: str, period: str, end: str, *, outside_rth: bool = False
    ) -> dict[str, Any] | None:
        """The manifest row for one key, or None: what `save` recorded about those bars.

        The key is the ticker, and a ticker is not a listing — IGV's Mexican bars in MXN
        sat under the same key as the US ETF's. Since 2.2.0 a row carries `listing`
        (`{conid, name, exchange, currency}`) when the bars were fetched through the
        toolkit; a row saved before has none, and a reader says so rather than guessing.
        """
        _validate_cache_inputs(symbol, timeframe, period, end)
        row = self._load_manifest().get(self._cache_key(symbol, timeframe, period, end, outside_rth))
        return dict(row) if row else None

    def save(
        self,
        df: pd.DataFrame,
        symbol: str,
        timeframe: str,
        period: str,
        end: str,
        *,
        outside_rth: bool = False,
        listing: dict[str, Any] | None = None,
    ) -> None:
        """Upload DataFrame as parquet to Drive and update manifest.

        `outside_rth` is part of the key and recorded on the row (see `_cache_key`).
        `listing` names the contract the bars came from (`conid`, `name`, `exchange`,
        `currency`, and `root` for a future) and is kept on the manifest row for `entry()`;
        None records nothing.

        Raises:
            CacheWriteError: if the Drive upload fails.
            CacheError: on invalid input values (via _validate_cache_inputs).
        """
        _validate_cache_inputs(symbol, timeframe, period, end)
        key = self._cache_key(symbol, timeframe, period, end, outside_rth)
        fname = self._filename(key)
        svc = self._get_service()
        folder_id = self._resolve_cache_folder()
        buf = io.BytesIO()
        df.to_parquet(buf, index=True)
        buf.seek(0)
        media = MediaIoBaseUpload(buf, mimetype="application/octet-stream")
        results = (
            svc.files()
            .list(
                q=f"name='{fname}' and '{folder_id}' in parents and trashed=false",
                fields="files(id)",
            )
            .execute()
        )
        existing = results.get("files", [])
        try:
            if existing:
                svc.files().update(fileId=existing[0]["id"], media_body=media).execute()
            else:
                metadata = {"name": fname, "parents": [folder_id]}
                svc.files().create(body=metadata, media_body=media, fields="id").execute()
        except Exception as e:
            raise CacheWriteError(f"Failed to write {fname} to Drive: {e}") from e

        self._load_manifest()
        self._manifest[key] = {
            "symbol": symbol.upper(),
            "timeframe": timeframe.upper(),
            "period": period,
            "end": end,
            "outside_rth": outside_rth,
            "rows": len(df),
            "cached_at": datetime.now(tz=UTC).isoformat(),
        }
        if listing is not None:
            self._manifest[key]["listing"] = dict(listing)
        self._save_manifest()

    def download_account_files(self, extension: str = ".xml") -> list[tuple[str, bytes]]:
        """List and download all files with the given extension from account_data/.

        Searches **subfolders too**. account_data/ is organised as:

            account_data/                 automated Flex syncs land here (flex_U*.xml)
            account_data/Flex_Archive/    historical statements pulled by hand

        This method was non-recursive until 2026-08-04, which meant that moving the
        historical statements into a subfolder would have made them invisible to
        sync_archive_from_drive() and verify_flex_import() with no error — the whole
        pre-2026 trade history would simply have stopped being importable. Recursing
        keeps the read path independent of how the folder is arranged.

        Returns list of (filename, content_bytes), ordered by filename. Filenames are
        bare (no folder prefix); a duplicate name in two folders is returned twice.
        """
        svc = self._get_service()
        results = []
        for meta in self.list_account_files(extension):
            buf = io.BytesIO()
            downloader = MediaIoBaseDownload(buf, svc.files().get_media(fileId=meta["id"]))
            done = False
            while not done:
                _, done = downloader.next_chunk()
            results.append((meta["name"], buf.getvalue()))
        return results

    def account_folder_ids(self) -> list[str]:
        """Return account_data/'s folder id plus every folder beneath it, breadth-first.

        Anything enumerating account files must go through this rather than querying
        account_data/ directly. The historical Flex statements live in
        account_data/Flex_Archive/, so a single-level query silently returns only the
        automated syncs — which is exactly the bug this method was extracted to prevent
        recurring in a second call site.
        """
        svc = self._get_service()
        root_id = self._resolve_account_folder()
        folder_ids: list[str] = [root_id]
        pending = [root_id]
        while pending:
            parent = pending.pop()
            subfolders = (
                svc.files()
                .list(
                    q=(f"'{parent}' in parents and trashed=false and mimeType='application/vnd.google-apps.folder'"),
                    fields="files(id)",
                    pageSize=1000,
                )
                .execute()
                .get("files", [])
            )
            for folder in subfolders:
                folder_ids.append(folder["id"])
                pending.append(folder["id"])
        return folder_ids

    def list_account_files(self, extension: str = ".xml") -> list[dict[str, Any]]:
        """Metadata for every matching file under account_data/, subfolders included.

        Each entry carries id / name / size / modifiedTime. Sorted by name.
        """
        svc = self._get_service()
        entries: list[dict[str, Any]] = []
        for folder_id in self.account_folder_ids():
            for f in (
                svc.files()
                .list(
                    q=f"'{folder_id}' in parents and trashed=false",
                    fields="files(id,name,size,modifiedTime,md5Checksum)",
                    orderBy="name",
                    pageSize=1000,
                )
                .execute()
                .get("files", [])
            ):
                if f["name"].lower().endswith(extension):
                    entries.append(f)
        return sorted(entries, key=lambda f: str(f["name"]))

    def upload_account_file(self, local_path: str | Path, filename: str) -> None:
        """Upload a local file to account_data/ on Drive, replacing any existing file of the same name.

        For SQLite databases use :meth:`upload_account_sqlite` instead — a raw byte read of
        a live WAL-mode database is not a valid backup (see that method).
        """
        from pathlib import Path as _Path

        self.upload_account_file_bytes(_Path(local_path).read_bytes(), filename)

    def upload_account_sqlite(self, local_path: str | Path, filename: str) -> None:
        """Upload a consistent snapshot of a SQLite database to account_data/ on Drive.

        Reading a live SQLite file with `read_bytes()` is wrong in two ways, and store.db
        runs in WAL mode:

        1. **Stale.** Recent commits live in ``<db>-wal`` until a checkpoint. A raw read of
           the main file alone can omit them entirely — the Drive copy silently lags.
        2. **Torn.** Another connection can checkpoint mid-read, so the bytes need not
           correspond to any single point in time.

        sqlite3's online backup API copies a consistent snapshot — main file plus committed
        WAL pages — even while other connections are active. This mirrors what
        ``claudia_ui``'s GDriveSync.upload_db already does for claudia.db; store.db was
        being uploaded raw, which was survivable at 176 KB and is not at 50 MB.

        The snapshot is written beside the database and removed in the `finally` below, which
        a process that dies mid-upload cannot run. So the snapshots an earlier process left
        are swept first, even when there is nothing to upload (`_sweep_stranded_snapshots`,
        register F31).

        Raises whatever the Drive upload raises — the caller decides what a failed backup
        means (`FlexQueryClient._backup_if_changed` reports it and never fails the pull).

        Source: https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection.backup
        """
        import sqlite3
        import tempfile
        from pathlib import Path as _Path

        source = _Path(local_path)
        _sweep_stranded_snapshots(source.parent)
        if not source.exists():
            log.warning("upload_account_sqlite: %s not found — nothing to upload", source)
            return

        handle = tempfile.NamedTemporaryFile(  # noqa: SIM115
            dir=source.parent, prefix=_SNAPSHOT_PREFIX, suffix=_SNAPSHOT_SUFFIX, delete=False
        )
        handle.close()
        snapshot = _Path(handle.name)
        try:
            src = sqlite3.connect(str(source))
            try:
                dst = sqlite3.connect(str(snapshot))
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
            self.upload_account_file_bytes(snapshot.read_bytes(), filename, mimetype="application/x-sqlite3")
        finally:
            snapshot.unlink(missing_ok=True)

    def upload_account_file_bytes(self, data: bytes, filename: str, mimetype: str = "application/octet-stream") -> None:
        """Upload raw bytes to account_data/ on Drive, replacing any existing file of the same name."""
        svc = self._get_service()
        folder_id = self._resolve_account_folder()
        existing = (
            svc.files()
            .list(
                q=f"name='{filename}' and '{folder_id}' in parents and trashed=false",
                fields="files(id)",
            )
            .execute()
            .get("files", [])
        )
        buf = io.BytesIO(data)
        media = MediaIoBaseUpload(buf, mimetype=mimetype)
        if existing:
            svc.files().update(fileId=existing[0]["id"], media_body=media).execute()
        else:
            svc.files().create(
                body={"name": filename, "parents": [folder_id]},
                media_body=media,
                fields="id",
            ).execute()

    def download_files_from_subfolder(self, subfolder_name: str) -> list[tuple[str, bytes]]:
        """List and download all files from a named subfolder of account_data/.

        Returns list of (filename, content_bytes). Used for importing flex XML archives.
        """
        svc = self._get_service()
        account_folder_id = self._resolve_account_folder()
        # Find the subfolder inside account_data/
        folders = (
            svc.files()
            .list(
                q=(
                    f"name='{subfolder_name}' and '{account_folder_id}' in parents "
                    "and mimeType='application/vnd.google-apps.folder' and trashed=false"
                ),
                fields="files(id,name)",
            )
            .execute()
            .get("files", [])
        )
        if not folders:
            raise FileNotFoundError(f"Subfolder '{subfolder_name}' not found in account_data/ on Drive.")
        folder_id = folders[0]["id"]

        # List all files in that subfolder
        file_list = (
            svc.files()
            .list(
                q=f"'{folder_id}' in parents and trashed=false",
                fields="files(id,name)",
                orderBy="name",
            )
            .execute()
            .get("files", [])
        )

        results = []
        for f in file_list:
            buf = io.BytesIO()
            downloader = MediaIoBaseDownload(buf, svc.files().get_media(fileId=f["id"]))
            done = False
            while not done:
                _, done = downloader.next_chunk()
            results.append((f["name"], buf.getvalue()))
        return results

    def list_cached(self) -> list[dict[str, Any]]:
        """Return list of all manifest entries."""
        manifest = self._load_manifest()
        return [{"key": k, **v} for k, v in manifest.items()]

    def delete(self, symbol: str, timeframe: str, period: str, end: str, *, outside_rth: bool = False) -> None:
        """Remove a cached file and its manifest entry.

        Raises:
            CacheError: on invalid input values (via _validate_cache_inputs).
        """
        _validate_cache_inputs(symbol, timeframe, period, end)
        key = self._cache_key(symbol, timeframe, period, end, outside_rth)
        fname = self._filename(key)
        svc = self._get_service()
        folder_id = self._resolve_cache_folder()
        results = (
            svc.files()
            .list(
                q=f"name='{fname}' and '{folder_id}' in parents and trashed=false",
                fields="files(id)",
            )
            .execute()
        )
        for f in results.get("files", []):
            svc.files().delete(fileId=f["id"]).execute()
        self._load_manifest()
        self._manifest.pop(key, None)
        self._save_manifest()
