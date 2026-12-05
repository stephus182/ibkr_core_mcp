"""Shared Google Drive OAuth credential loading, refresh, and persistence.

Used by both ibkr_core_mcp.cache.GDriveCache and claudia_ui's claudia.gdrive_sync.GDriveSync
so there is exactly one implementation of "how do we load/refresh a Drive token." Before
this module existed, both classes independently reimplemented the same ~15 lines of
Credentials-loading/refresh/persist logic — see
docs/plans/2026-07-10-gdrive-auth-dedup-design.md (claudia_ui repo) for why
that was extracted.

Source (google-auth credentials): https://google-auth.readthedocs.io/en/stable/reference/google.oauth2.credentials.html

**Signing in is a command, and only a command (2026-11-30).**

    python -m ibkr_core_mcp.gdrive_auth [--env-file PATH]     exit: 0 signed in, 2 no client file

It runs Google's interactive flow: a browser window, a listener on a local port, and the token
written to `GDRIVE_TOKEN_FILE` with mode 0600. `sign_in` below is the one function of the
package that starts that flow, and this module's `main` is its one caller
(`tests/security/test_drive_sign_in.py`). Until that day `GDriveCache` and `WebDocsStore`
started it themselves whenever they found no usable token, which a model's tool call could
reach; they now call `require_credentials`, which raises `DriveSignInRequiredError` naming the
command. The flow prints its prompt to standard output (google-auth-oauthlib, `flow.py`), which
is right for a command line and was wrong inside a server whose standard output is a protocol.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

import httplib2
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_httplib2 import AuthorizedHttp
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import HttpRequest

from ibkr_core_mcp.exceptions import DriveSignInRequiredError

#: The one scope this package asks Google Drive for, named once. The sign-in command asks for
#: it and both Drive classes load the token under it. Nothing compares it with the scope a
#: token file was granted for: such a token loads as usable (measured 2026-12-01; this comment
#: said the readers refuse it). What Google then answers was not measured; for `drive.file`
#: the repository's record is that it sees only files the application made, so a call may
#: come back short rather than refused.
DRIVE_SCOPES: Final[tuple[str, ...]] = ("https://www.googleapis.com/auth/drive",)

#: What an operator types to sign in. It is in every message that says a sign-in is needed.
SIGN_IN_COMMAND: Final = "python -m ibkr_core_mcp.gdrive_auth"


def load_or_refresh_credentials(token_file: Path, scopes: list[str]) -> Credentials | None:
    """Load credentials from token_file, refreshing in place if expired but refreshable.

    Returns the credentials unchanged if still valid. If expired but refreshable (has a
    refresh_token), refreshes via google.auth.transport.requests.Request, persists the
    refreshed token via persist_credentials, and returns it. Returns None when there is no
    usable token: the file doesn't exist, is empty, is not JSON, or is a JSON object missing a
    field Google's parser requires (each a `ValueError` from that parser), holds credentials
    expired with no refresh_token, or a refresh attempt is refused (e.g. the refresh token
    was revoked). Callers decide what that means for them. It does raise when a refresh
    cannot reach Google (`google.auth.exceptions.TransportError`) or the file cannot be opened
    (`OSError`): signing in again would cure neither. Other malformed files still raise
    google-auth's own `AttributeError`, measured 2026-12-01: JSON that is not an object, and
    an `expiry` that is not a string. (Until 2026-12-01 this said "never raises", and every
    file that was not a token raised through every caller.)
    """
    if not token_file.exists():
        return None
    try:
        creds = Credentials.from_authorized_user_file(str(token_file), scopes)
    except ValueError:  # `json.JSONDecodeError` is one; so is google-auth's missing-field error
        return None
    if creds.valid:
        return creds
    if creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError:
            return None
        persist_credentials(token_file, creds)
        return creds
    return None


def require_credentials(token_file: Path, scopes: list[str]) -> Credentials:
    """The usable credentials in `token_file`, or `DriveSignInRequiredError`.

    What both Drive classes call before they build a service. It never starts a sign-in: a
    token that is absent, expired with nothing to refresh it, or refused on refresh is an
    error whose message names the command to run. The message names the setting and not the
    file's path, so no path leaves the process through it.

    Raises:
        DriveSignInRequiredError: There is no usable token.

    What `load_or_refresh_credentials` raises passes through unchanged: a refresh that cannot
    reach Google, a file that cannot be opened, and the malformed files it names.
    """
    creds = load_or_refresh_credentials(token_file, scopes)
    if creds is None:
        raise DriveSignInRequiredError(
            "Google Drive is not signed in on this machine: no usable token in the file "
            f"GDRIVE_TOKEN_FILE names. Run `{SIGN_IN_COMMAND}` in a terminal with this "
            "application's GDRIVE_* settings (`--env-file <path>` reads them from a .env), then "
            "sign in in the browser."
        )
    return creds


def sign_in(credentials_file: Path, token_file: Path, scopes: Sequence[str]) -> Credentials:
    """Run Google's interactive flow and keep the token it returns, mode 0600.

    Opens a browser, listens on a local port the OS picks and prints Google's prompt to standard
    output. The only caller is `main`, the command an operator runs; nothing a tool call or a
    server can reach may call it (`tests/security/test_drive_sign_in.py`).

    Source: https://developers.google.com/drive/api/quickstart/python
    """
    flow = InstalledAppFlow.from_client_secrets_file(str(credentials_file), list(scopes))
    creds: Credentials = flow.run_local_server(port=0)
    persist_credentials(token_file, creds)
    return creds


def persist_credentials(token_file: Path, creds: Credentials) -> None:
    """Write creds.to_json() to token_file with mode 0o600.

    Two-step chmod: os.open's O_CREAT mode only applies the permission on file creation,
    not on an existing file, so os.chmod is called unconditionally afterward to enforce
    0o600 regardless of whether the file was created or truncated.
    """
    token_file.parent.mkdir(parents=True, exist_ok=True)
    token_path = str(token_file)
    fd = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(creds.to_json())
    os.chmod(token_path, 0o600)


def build_drive_service(creds: Credentials) -> Any:
    """A Drive API v3 service whose every request has its own connection.

    httplib2 is not thread-safe; Google's documented pattern is a `requestBuilder` that gives
    each request a new `AuthorizedHttp` over a fresh `httplib2.Http`. Media transfers use the
    request's own `.http`, so they are covered. The one place this package builds the service.

    Source: https://googleapis.github.io/google-api-python-client/docs/thread_safety.html
    """

    def build_request(_http: Any, *args: Any, **kwargs: Any) -> HttpRequest:
        """An `HttpRequest` on its own connection; the shared `_http` is not used."""
        return HttpRequest(AuthorizedHttp(creds, http=httplib2.Http()), *args, **kwargs)

    return build("drive", "v3", requestBuilder=build_request, http=AuthorizedHttp(creds, http=httplib2.Http()))


def main(argv: Sequence[str] | None = None) -> int:
    """`python -m ibkr_core_mcp.gdrive_auth`: sign in to Google Drive, once, by hand.

    Does nothing when the token in `GDRIVE_TOKEN_FILE` is already usable (to sign in again,
    as another account or for another scope, remove that file first). Otherwise it runs
    `sign_in` with the client file in `GDRIVE_CREDENTIALS_FILE`. The token is written to its
    file and never printed.

    Returns:
        0 when a usable token is in place; 2 when the client file is not there to sign in with.
    """
    parser = argparse.ArgumentParser(
        prog=SIGN_IN_COMMAND,
        description="Sign in to Google Drive in a browser and keep the token for this package.",
    )
    parser.add_argument("--env-file", default=None, help="the .env to read the two file settings from")
    args = parser.parse_args(argv)

    from ibkr_core_mcp.config import _setting

    # The two settings one by one, with `Config`'s own defaults. A whole `Config` would load the
    # .env, exporting its other lines (a host's own secrets among them) into this process and so
    # into the browser the flow starts as a child: what feedback A9 closed on 2026-11-27.
    token_file = Path(_setting("GDRIVE_TOKEN_FILE", args.env_file, "~/.ibkr_core/token.json")).expanduser()
    credentials_file = Path(
        _setting("GDRIVE_CREDENTIALS_FILE", args.env_file, "~/.ibkr_core/credentials.json")
    ).expanduser()
    scopes = list(DRIVE_SCOPES)
    # Paths are printed as they are: this is the operator's own terminal, not a model or a log.
    if load_or_refresh_credentials(token_file, scopes) is not None:
        print(f"Already signed in: the token at {token_file} is usable. Remove that file to sign in again.")
        return 0
    if not credentials_file.is_file():
        print(
            f"No OAuth client file at {credentials_file}. Download one from the Google Cloud "
            "console (APIs & Services, Credentials, an OAuth client of type Desktop app) and name its "
            "place in GDRIVE_CREDENTIALS_FILE.",
            file=sys.stderr,
        )
        return 2
    sign_in(credentials_file, token_file, scopes)
    print(f"Signed in. The token is at {token_file}, readable by this user only.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
