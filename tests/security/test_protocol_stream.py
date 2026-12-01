"""In the stdio transport, standard output carries protocol messages and nothing else; and what
the package logs reaches standard error instead of being thrown away.

MCP specification, revision 2026-07-28, stdio transport: "The server **MUST NOT** write anything
to its `stdout` that is not a valid MCP message." And: "The server **MAY** write UTF-8 strings to
`stderr` for any logging purposes including informational, debug, and error messages."

Two things were found by reading on 2026-11-30
(`docs/audits/owasp-mcp-cheat-sheet-and-mcp-spec-read-2026-11-30.md`, gaps 14 and 18):

- nothing held the first sentence. One path of the package's own broke it (Google's sign-in
  prompt, `test_drive_sign_in.py`), and the libraries the server loads print as they please: by
  its own docstring (Crawl4AI 0.9.2, `async_logger.py`) the browser library's logger defaults to
  standard error "so that log output does not pollute stdout-based transports such as MCP stdio",
  the default before that being standard output. This package accepts Crawl4AI from 0.5.0; which
  release made the move was not looked up;
- the package puts a `NullHandler` on its logger and the server configured no other, so the
  stock server discarded the package's records, a failed write of the audit record among them.
  The server's own lines (a fired price alert, the line that says where the HTTP transport's
  token was written) were printed instead, unscrubbed, by Python's last-resort handler: run as
  `python -m`, the server's logger was `__main__`, outside the package. The first text here
  said all of them were discarded; the independent review of 2026-11-30 found otherwise.

So the server does two things at its start, and these tests hold them:

- `_stdout_reserved_for_the_protocol` keeps the real standard output for the transport and
  points file descriptor 1 and `sys.stdout` at standard error for as long as the transport
  runs. A stray `print`, a library's banner and a child process that inherits descriptor 1 all
  land on standard error. This does not depend on which version of a library is installed;
- `_send_package_logs_to_stderr` puts one handler on the package's logger: warnings and
  errors, one line each, through the package's redaction, with no traceback.
"""

from __future__ import annotations

import ast
import contextlib
import logging
import os
import runpy
import warnings
from collections.abc import AsyncIterator, Iterator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from ibkr_core_mcp import mcp_server

from .structural import PACKAGE_DIR, callee_name, function_named

pytestmark = pytest.mark.security

MESSAGE = '{"jsonrpc":"2.0","id":1,"result":{}}\n'


# ── Standard output is the transport's ─────────────────────────────────────────


def test_a_stray_write_lands_on_standard_error_and_the_protocol_keeps_standard_output(capfd):
    with mcp_server._stdout_reserved_for_the_protocol() as protocol:
        print("a stray print")
        os.write(1, b"a stray write to descriptor 1\n")
        protocol.write(MESSAGE)
        protocol.flush()

    out, err = capfd.readouterr()
    assert out == MESSAGE
    assert "a stray print" in err
    assert "a stray write to descriptor 1" in err


def test_standard_output_is_given_back_when_the_transport_ends(capfd):
    with mcp_server._stdout_reserved_for_the_protocol():
        pass
    print("after the transport")
    os.write(1, b"descriptor 1 after the transport\n")

    out, err = capfd.readouterr()
    assert "after the transport" in out
    assert "descriptor 1 after the transport" in out
    assert err == ""


async def test_the_stdio_transport_is_run_on_the_reserved_stream(capfd):
    """`_run_stdio` hands the SDK the reserved stream. Left to its default the SDK wraps
    `sys.stdout`, which by then points at standard error, and no client would be answered."""
    handed: dict[str, Any] = {}

    @contextlib.asynccontextmanager
    async def fake_stdio_server(stdin: Any = None, stdout: Any = None) -> AsyncIterator[tuple[str, str]]:
        handed["stdout"] = stdout
        print("a library prints while the transport runs")
        if stdout is not None:
            await stdout.write(MESSAGE)
            await stdout.flush()
        yield "read-stream", "write-stream"

    server = mcp_server.build_server(MagicMock(), MagicMock())
    ran: list[tuple[Any, Any]] = []

    async def run(read_stream: Any, write_stream: Any, _options: Any) -> None:
        ran.append((read_stream, write_stream))

    with patch("mcp.server.stdio.stdio_server", fake_stdio_server), patch.object(server, "run", run):
        await mcp_server._run_stdio(server)

    out, err = capfd.readouterr()
    assert handed["stdout"] is not None, "the SDK was left to wrap sys.stdout itself"
    assert ran == [("read-stream", "write-stream")]
    assert out == MESSAGE
    assert "a library prints while the transport runs" in err


# ── What the package logs reaches standard error ───────────────────────────────


@pytest.fixture
def package_logs() -> Iterator[logging.Logger]:
    """The package logger with the server's handler on it, taken off again afterwards."""
    logger = logging.getLogger("ibkr_core_mcp")
    before = list(logger.handlers)
    mcp_server._send_package_logs_to_stderr()
    yield logger
    for handler in list(logger.handlers):
        if handler not in before:
            logger.removeHandler(handler)


def test_a_warning_of_the_package_is_written_to_standard_error_and_not_to_standard_output(package_logs, capsys):
    logging.getLogger("ibkr_core_mcp.mcp_server").warning("PRICE ALERT #%d: %s above %.4f", 7, "ABC", 12.5)

    out, err = capsys.readouterr()
    assert out == ""
    assert "PRICE ALERT #7: ABC above 12.5000" in err
    assert "WARNING" in err
    assert "ibkr_core_mcp.mcp_server" in err


def test_without_the_handler_the_same_warning_reaches_nobody(capsys):
    """The control for the test above: without the server's handler, nothing writes a
    package warning to standard error. Under pytest this holds whatever the package's
    `NullHandler` does, because pytest keeps handlers of its own on the root logger, so the
    last-resort handler is never reached here; that the `NullHandler` silenced it in a real
    process was measured outside the suite, in a fresh interpreter, on 2026-12-01."""
    logging.getLogger("ibkr_core_mcp.mcp_server").warning("PRICE ALERT #%d: %s above %.4f", 7, "ABC", 12.5)

    out, err = capsys.readouterr()
    assert out == ""
    assert "PRICE ALERT" not in err


def test_the_handler_is_put_on_once_however_often_the_server_asks(package_logs, capsys):
    mcp_server._send_package_logs_to_stderr()
    mcp_server._send_package_logs_to_stderr()

    logging.getLogger("ibkr_core_mcp.audit").warning("Audit record not written")

    assert capsys.readouterr().err.count("Audit record not written") == 1


def test_informational_records_stay_off(package_logs, capsys):
    """The level is a decision: warnings and errors. The package's informational lines were
    never read for what they hold, so they are not switched on by this change.

    The package logger is opened to every level first, as a host that wants the informational
    lines elsewhere would: without that, the root logger's own default level drops the record
    before any handler sees it, and this test would pass whatever level the handler had."""
    level = package_logs.level
    package_logs.setLevel(logging.DEBUG)
    try:
        logging.getLogger("ibkr_core_mcp.flex_query").info("store.db backed up to Drive account_data/")
        logging.getLogger("ibkr_core_mcp.flex_query").warning("the control: a warning is written")
    finally:
        package_logs.setLevel(level)

    err = capsys.readouterr().err
    assert "store.db backed up" not in err
    assert "the control: a warning is written" in err


def test_a_record_is_scrubbed_and_is_one_line_with_no_traceback(package_logs, capsys):
    """Modules outside the model layer log an exception as it comes, and one asks for the
    traceback. A `requests` exception carries the request's address, and the Flex token travels
    in its query string, so every line passes the package's redaction on its way out."""
    address = "https://flex.example/Statement?t=THE-FLEX-TOKEN&q=1"
    try:
        raise ConnectionError(f"HTTPSConnectionPool: Max retries exceeded with url: {address}")
    except ConnectionError as exc:
        logging.getLogger("ibkr_core_mcp.flex_query").warning("archive step failed: %s", exc, exc_info=True)

    err = capsys.readouterr().err
    assert "archive step failed" in err
    assert "THE-FLEX-TOKEN" not in err
    assert "Traceback" not in err
    assert len(err.strip().splitlines()) == 1, err


def test_the_servers_logger_is_the_packages_whatever_name_the_module_runs_under():
    """The documents start the server as `python -m ibkr_core_mcp.mcp_server`, which runs the
    module under the name `__main__`. Named by `__name__`, its logger was then `__main__`,
    outside the package, so the handler above never saw the server's own lines (a fired price
    alert, the SSE token's file, a stream error) and Python's last-resort handler printed them
    unscrubbed: found by the independent review of 2026-11-30, measured in a fresh interpreter
    on 2026-12-01. Importing the module cannot show it, since an import gives `__name__` the
    import name; so the module is run here under another name, as `-m` does (not under
    `__main__` itself, which would start `main()`)."""
    with warnings.catch_warnings():
        # runpy warns that the module it is about to run is already imported; expected here.
        warnings.filterwarnings("ignore", message=".*found in sys.modules.*", category=RuntimeWarning)
        namespace = runpy.run_module("ibkr_core_mcp.mcp_server", run_name="__run_as_a_script__")

    assert namespace["logger"].name == "ibkr_core_mcp.mcp_server"


def test_the_sse_token_line_keeps_its_place_and_its_instruction_through_the_handler(
    package_logs, capsys, monkeypatch, tmp_path
):
    """Every line the handler writes passes the package's redaction, and the line that says
    where this launch's SSE token is must survive it: where the file is and how a client sends
    it, and never the token. Worded as it was, the scrub left `clients must send '[redacted]`."""
    from ibkr_core_mcp.config import Config

    monkeypatch.setenv("HOME", str(tmp_path))
    config = Config(
        gateway_url="https://localhost:5055/v1/api",
        gdrive_folder_id="",
        sqlite_path=tmp_path / ".ibkr_core" / "store.db",
        gdrive_token_file=tmp_path / ".ibkr_core" / "token.json",
        gdrive_credentials_file=tmp_path / ".ibkr_core" / "creds.json",
    )

    token = mcp_server._issue_sse_token(config)

    err = capsys.readouterr().err
    assert "~/.ibkr_core/mcp_sse_token" in err, err
    assert "Authorization header" in err, err
    assert "Bearer" in err, err
    assert "[redacted]" not in err, err
    assert token not in err


def test_the_server_sets_its_logging_before_it_builds_anything():
    """By reading `main`: the handler goes on before the configuration is read, because
    reading it can already warn (a refused `.env`, `config.py`)."""
    source = (PACKAGE_DIR / "mcp_server.py").read_text()
    first_line: dict[str, int] = {}
    for node in ast.walk(function_named(source, "main")):
        if isinstance(node, ast.Call) and (name := callee_name(node)):
            first_line[name] = min(node.lineno, first_line.get(name, node.lineno))
    assert "_send_package_logs_to_stderr" in first_line, sorted(first_line)
    assert first_line["_send_package_logs_to_stderr"] < first_line["from_env"], first_line
