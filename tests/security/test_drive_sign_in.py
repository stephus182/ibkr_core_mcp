"""Google's interactive sign-in starts only when an operator runs the command for it.

Until 2026-11-30, `GDriveCache._get_service` and `WebDocsStore._get_service` answered "no usable
token" by running `InstalledAppFlow.run_local_server` where they stood. Both are reached from
tool handlers, so a model's tool call could open a browser on the operator's machine, start a
listener on a local port and block the handler until somebody signed in; and by its source
(google-auth-oauthlib 1.5.0, `flow.py`) the flow prints its prompt to standard output, which in
the stdio transport is the protocol stream. Found by reading, on the full read of that day
(`docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`, gap 14), not by running it.

The consuming application had already refused this for its own Drive class: "popping a browser
mid-chat-session is not acceptable here". Now nothing in this package does it either. A missing,
expired or revoked token raises `DriveSignInRequiredError`, whose message names the one command
that signs in: `python -m ibkr_core_mcp.gdrive_auth`.

Held here:

- neither Drive class starts the flow, for a token that is absent or one whose refresh is refused;
- a tool call says so in a sentence, starts no flow and writes nothing to standard output;
- the command signs in, writes the token with mode 0600 and never prints it;
- by reading the source: `run_local_server` is called in one function of the package, and that
  function is called only by the command.

MCP specification, revision 2026-07-28, stdio transport: "The server **MUST NOT** write anything
to its `stdout` that is not a valid MCP message."
"""

from __future__ import annotations

import ast
import os
import stat
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from google.auth.exceptions import RefreshError
from google_auth_oauthlib.flow import InstalledAppFlow

from ibkr_core_mcp.cache import GDriveCache
from ibkr_core_mcp.web_scraper import WebDocsStore

from .structural import PACKAGE_DIR, package_sources

pytestmark = pytest.mark.security

COMMAND = "python -m ibkr_core_mcp.gdrive_auth"
PROMPT = "Please visit this URL to authorize this application: https://accounts.google.example/o/oauth2/auth"


@pytest.fixture
def flow_starts(monkeypatch) -> list[tuple[str, list[str]]]:
    """Every start of Google's interactive flow, from wherever it is imported.

    The stand-in prints its prompt to standard output, as the real one does, so a test that
    reads standard output sees what a client of the stdio transport would have been sent.
    """
    starts: list[tuple[str, list[str]]] = []
    fresh = MagicMock()
    fresh.valid = True
    fresh.to_json.return_value = '{"token": "the-new-token", "refresh_token": "the-new-refresh-token"}'

    class Flow:
        def run_local_server(self, **_kwargs: Any) -> Any:
            print(PROMPT)
            return fresh

    def from_client_secrets_file(client_secrets_file: Any, scopes: Any, **_kwargs: Any) -> Flow:
        starts.append((str(client_secrets_file), list(scopes)))
        return Flow()

    monkeypatch.setattr(InstalledAppFlow, "from_client_secrets_file", staticmethod(from_client_secrets_file))
    return starts


def _write_token(config: Any) -> None:
    config.gdrive_token_file.write_text('{"token": "stale", "refresh_token": "revoked"}')


def _revoked() -> MagicMock:
    creds = MagicMock()
    creds.valid = False
    creds.expired = True
    creds.refresh_token = "revoked"
    creds.refresh.side_effect = RefreshError("Token has been expired or revoked.")
    return creds


DRIVE_CLASSES = [pytest.param(GDriveCache, id="GDriveCache"), pytest.param(WebDocsStore, id="WebDocsStore")]


@pytest.mark.parametrize("drive_class", DRIVE_CLASSES)
def test_no_token_raises_and_starts_no_sign_in(drive_class, mock_config, flow_starts, capsys):
    from ibkr_core_mcp.exceptions import DriveSignInRequiredError

    with pytest.raises(DriveSignInRequiredError) as raised:
        drive_class(mock_config)._get_service()

    assert COMMAND in str(raised.value)
    # A host that reads its own .env (claudia_ui does) must pass it to the command, or the
    # command signs in to the token file this package's .env names instead.
    assert "--env-file" in str(raised.value)
    assert flow_starts == []
    assert capsys.readouterr().out == ""
    assert not mock_config.gdrive_token_file.exists()


@pytest.mark.parametrize("drive_class", DRIVE_CLASSES)
def test_a_refused_refresh_raises_and_starts_no_sign_in(drive_class, mock_config, flow_starts, capsys):
    """A revoked refresh token is the case that used to send the operator through the browser
    from inside a tool call (audit finding WEB-03 made both classes do it, 2026-09-16)."""
    from ibkr_core_mcp.exceptions import DriveSignInRequiredError

    _write_token(mock_config)
    with (
        patch("ibkr_core_mcp.gdrive_auth.Credentials") as creds_cls,
        pytest.raises(DriveSignInRequiredError) as raised,
    ):
        creds_cls.from_authorized_user_file.return_value = _revoked()
        drive_class(mock_config)._get_service()

    assert COMMAND in str(raised.value)
    assert flow_starts == []
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("body", [pytest.param("not json", id="not-json"), pytest.param("{}", id="no-fields")])
@pytest.mark.parametrize("drive_class", DRIVE_CLASSES)
def test_a_token_file_that_cannot_be_read_as_a_token_is_no_token(drive_class, body, mock_config, flow_starts):
    """Google's parser raises `ValueError` for a file that is not JSON or lacks the fields a
    token needs (`JSONDecodeError` is one), and it went straight through: a generic error at a
    tool, a crash of the sign-in command. Found by the independent review of 2026-11-30,
    reproduced 2026-12-01. Such a file holds no usable token, so it is answered as one."""
    from ibkr_core_mcp.exceptions import DriveSignInRequiredError

    mock_config.gdrive_token_file.write_text(body)
    with pytest.raises(DriveSignInRequiredError):
        drive_class(mock_config)._get_service()

    assert flow_starts == []


def test_the_error_is_a_cache_error_so_existing_handlers_still_catch_it():
    from ibkr_core_mcp.exceptions import CacheError, DriveSignInRequiredError

    assert issubclass(DriveSignInRequiredError, CacheError)


def test_a_tool_call_says_to_sign_in_starts_nothing_and_leaves_standard_output_empty(mock_config, flow_starts, capsys):
    """Through the tool layer, with a real cache over a token that is not there: the call the
    full read traced (`check_cache` -> `GDriveCache.check` -> `_load_manifest` -> `_get_service`)."""
    from ibkr_core_mcp.claude_tools import ClaudeToolkit

    toolkit = ClaudeToolkit(MagicMock(), GDriveCache(mock_config), MagicMock(), mock_config)

    text, _ = toolkit.execute("check_cache", {"symbol": "AAPL", "timeframe": "1D", "period": "1Y", "end": "2026-01-02"})

    assert COMMAND in text, text
    assert "--env-file" in text, text
    assert "not signed in" in text, text
    assert flow_starts == []
    assert capsys.readouterr().out == ""


def test_the_message_survives_the_package_redaction_with_its_command():
    """Some handlers show `redact_error(exc)` rather than the fixed sentence. The redactor
    scrubs `identifier: value` shapes whose identifier holds a credential word, and both
    `token` and `auth` are such words, so this is checked rather than assumed. At 300
    characters, the cap the handlers use (this test said 1000 until 2026-12-01)."""
    from ibkr_core_mcp.exceptions import DriveSignInRequiredError
    from ibkr_core_mcp.gdrive_auth import require_credentials
    from ibkr_core_mcp.redaction import redact_error

    with pytest.raises(DriveSignInRequiredError) as raised:
        require_credentials(Path("/nonexistent/for/this/test/token.json"), ["scope"])

    shown = redact_error(raised.value, limit=300)
    assert COMMAND in shown, shown
    assert "--env-file" in shown, shown
    assert not shown.endswith("…"), f"cut at the cap: {shown}"


# ── The command ────────────────────────────────────────────────────────────────


@pytest.fixture
def command_env(monkeypatch, tmp_path):
    """The two files the command reads, under tmp_path, named through the environment."""
    token = tmp_path / "drive" / "token.json"
    credentials = tmp_path / "drive" / "credentials.json"
    credentials.parent.mkdir()
    monkeypatch.setenv("GDRIVE_TOKEN_FILE", str(token))
    monkeypatch.setenv("GDRIVE_CREDENTIALS_FILE", str(credentials))
    return token, credentials


def test_the_command_signs_in_and_writes_the_token_0600_without_printing_it(command_env, flow_starts, capsys):
    from ibkr_core_mcp import gdrive_auth

    token, credentials = command_env
    credentials.write_text("{}")

    assert gdrive_auth.main([]) == 0

    assert flow_starts == [(str(credentials), list(gdrive_auth.DRIVE_SCOPES))]
    assert stat.S_IMODE(token.stat().st_mode) == 0o600
    assert "the-new-token" in token.read_text()
    out, err = capsys.readouterr()
    assert "the-new-token" not in out + err
    assert "the-new-refresh-token" not in out + err
    assert "Signed in" in out


def test_the_command_does_nothing_when_the_token_is_already_usable(command_env, flow_starts, capsys):
    from ibkr_core_mcp import gdrive_auth

    token, credentials = command_env
    credentials.write_text("{}")
    token.write_text('{"token": "tok"}')
    usable = MagicMock()
    usable.valid = True

    with patch("ibkr_core_mcp.gdrive_auth.Credentials") as creds_cls:
        creds_cls.from_authorized_user_file.return_value = usable
        assert gdrive_auth.main([]) == 0

    assert flow_starts == []
    assert token.read_text() == '{"token": "tok"}'
    assert "Already signed in" in capsys.readouterr().out


def test_the_command_signs_in_over_a_token_file_that_cannot_be_read(command_env, flow_starts):
    """The command is how an operator recovers from "no usable token", and a file that cannot be
    read as a token is that case: it crashed on it (`JSONDecodeError`) until 2026-12-01."""
    from ibkr_core_mcp import gdrive_auth

    token, credentials = command_env
    credentials.write_text("{}")
    token.write_text("not json")

    assert gdrive_auth.main([]) == 0

    assert flow_starts == [(str(credentials), list(gdrive_auth.DRIVE_SCOPES))]
    assert "the-new-token" in token.read_text()


def test_the_command_reads_its_two_settings_and_exports_nothing_else_of_the_env_file(
    monkeypatch, tmp_path, flow_starts
):
    """`--env-file` is how a host points the command at its own `.env`, and a host's `.env`
    holds the host's secrets. The command built a whole `Config`, whose loader exports every
    line of the file but this package's own secret names into the process, and so into the
    browser the command starts as a child: what feedback A9 removed from every one-setting
    read on 2026-11-27. Found by the independent review of 2026-11-30, reproduced 2026-12-01.
    It reads its two settings one by one now (`config._setting`)."""
    from ibkr_core_mcp import gdrive_auth

    token = tmp_path / "drive" / "token.json"
    credentials = tmp_path / "drive" / "credentials.json"
    credentials.parent.mkdir()
    credentials.write_text("{}")
    env_file = tmp_path / "host.env"
    env_file.write_text(
        f"GDRIVE_TOKEN_FILE={token}\nGDRIVE_CREDENTIALS_FILE={credentials}\nHOST_ONLY_SETTING=the-hosts-own\n"
    )
    env_file.chmod(0o600)
    monkeypatch.delenv("GDRIVE_TOKEN_FILE", raising=False)
    monkeypatch.delenv("GDRIVE_CREDENTIALS_FILE", raising=False)

    with patch.dict(os.environ):
        os.environ.pop("HOST_ONLY_SETTING", None)
        assert gdrive_auth.main(["--env-file", str(env_file)]) == 0
        exported = sorted(name for name in ("HOST_ONLY_SETTING", "GDRIVE_TOKEN_FILE") if name in os.environ)

    assert exported == [], f"the command exported {exported} from the .env"
    assert flow_starts == [(str(credentials), list(gdrive_auth.DRIVE_SCOPES))]
    assert token.exists()


def test_the_command_refuses_without_the_client_file_and_says_which(command_env, flow_starts, capsys):
    from ibkr_core_mcp import gdrive_auth

    token, credentials = command_env

    assert gdrive_auth.main([]) == 2

    assert flow_starts == []
    assert not token.exists()
    out, err = capsys.readouterr()
    assert out == ""
    assert "GDRIVE_CREDENTIALS_FILE" in err
    assert credentials.name in err


# ── By reading the source ──────────────────────────────────────────────────────


def _enclosing_functions(source: str, wanted: str) -> list[str]:
    """`function` or `Class.function` for every call of `wanted`, as `f()` or `x.f()`."""
    found: list[str] = []

    def visit(node: ast.AST, where: str) -> None:
        for child in ast.iter_child_nodes(node):
            here = where
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                here = f"{where}.{child.name}" if where else child.name
            if isinstance(child, ast.Call):
                callee = child.func
                name = (
                    callee.id
                    if isinstance(callee, ast.Name)
                    else callee.attr
                    if isinstance(callee, ast.Attribute)
                    else None
                )
                if name == wanted:
                    found.append(where or "<module>")
            visit(child, here)

    visit(ast.parse(source), "")
    return found


def _calls_across_the_package(wanted: str) -> dict[str, list[str]]:
    return {
        str(path.relative_to(PACKAGE_DIR)): sites
        for path, source in package_sources()
        if (sites := _enclosing_functions(source, wanted))
    }


def test_the_interactive_flow_is_started_in_one_function_of_the_package():
    assert _calls_across_the_package("run_local_server") == {"gdrive_auth.py": ["sign_in"]}


def test_that_function_is_called_only_by_the_command():
    assert _calls_across_the_package("sign_in") == {"gdrive_auth.py": ["main"]}


def test_only_one_module_imports_the_flow():
    importers = sorted(
        str(path.relative_to(PACKAGE_DIR))
        for path, source in package_sources()
        if any(
            isinstance(node, ast.ImportFrom) and any(alias.name == "InstalledAppFlow" for alias in node.names)
            for node in ast.walk(ast.parse(source))
        )
        or "google_auth_oauthlib"
        in {
            alias.name.split(".")[0]
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Import)
            for alias in node.names
        }
    )
    assert importers == ["gdrive_auth.py"]


def test_the_scope_the_command_asks_for_is_the_one_both_drive_classes_load_with():
    """One token file serves both classes. A sign-in that asked for another scope would write
    a token the readers then load under a scope it was not granted for."""
    from ibkr_core_mcp import cache, gdrive_auth

    assert list(gdrive_auth.DRIVE_SCOPES) == cache._SCOPES
    assert list(gdrive_auth.DRIVE_SCOPES) == WebDocsStore._SCOPES


# ── Guards on the guards ───────────────────────────────────────────────────────


def test_the_call_probe_names_the_function_a_call_sits_in():
    planted = (
        "def module_level():\n"
        "    flow.run_local_server(port=0)\n"
        "class Store:\n"
        "    def _get_service(self):\n"
        "        return run_local_server()\n"
        "run_local_server\n"
    )
    assert _enclosing_functions(planted, "run_local_server") == ["module_level", "Store._get_service"]
    assert _enclosing_functions(planted, "something_else") == []


def test_the_stand_in_flow_prints_and_is_recorded_when_something_does_start_it(flow_starts, capsys):
    """What every `flow_starts == []` and every empty standard output above would look like
    if the flow had been started: the control for those assertions."""
    creds = InstalledAppFlow.from_client_secrets_file("client.json", ["a-scope"]).run_local_server(port=0)

    assert flow_starts == [("client.json", ["a-scope"])]
    assert capsys.readouterr().out == PROMPT + "\n"
    assert creds.valid is True
