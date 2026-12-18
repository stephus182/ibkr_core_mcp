"""Unit tests for GatewayManager — all Docker/network calls mocked."""

from __future__ import annotations

import inspect
import json
import logging
import os
import platform
import re
import subprocess
from collections.abc import Callable, Iterator
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import requests

from ibkr_core_mcp.exceptions import GatewayError, RestartRefusedError
from ibkr_core_mcp.gateway import GatewayManager, LoginWindow
from ibkr_core_mcp.gateway.manager import (
    _DOCKER_DIR,
    _LOGIN_WINDOW_ENV,
    GATEWAY_LOG_DIR,
    KeepAwake,
    _find_chrome,
    read_login_events,
    restart_refusal,
)
from ibkr_core_mcp.gateway.preflight import LOGIN_PHRASES, GatewayState, LoginEvent

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _run_result(returncode: int, stdout: str = "", stderr: str = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


_IMAGE_ID = "sha256:" + "1" * 64
"""What `docker image inspect --format {{.Id}}` reports for the gateway image in these tests."""


def _fake_docker(
    container: dict[str, object] | None, restart_rc: int = 0
) -> tuple[Callable[..., SimpleNamespace], list[list[str]]]:
    """A `subprocess.run` for the docker commands `start()` issues; every argv is recorded.

    `container` is what `docker container inspect` reports (`None`: there is none — rc 1 and
    `[]`, measured 2026-11-07); the image is present, as `_IMAGE_ID`; `docker restart` answers
    `restart_rc`; every other command succeeds.
    """
    calls: list[list[str]] = []

    def run(argv: list[str], **_kwargs: object) -> SimpleNamespace:
        calls.append(argv)
        if argv[1:3] == ["container", "inspect"]:
            return _run_result(1, "[]") if container is None else _run_result(0, json.dumps([container]))
        if argv[1:3] == ["image", "inspect"]:
            return _run_result(0, _IMAGE_ID + "\n")
        if argv[1] == "inspect":  # container_exists()
            return _run_result(1 if container is None else 0)
        if argv[1] == "restart":
            return _run_result(restart_rc, stderr="Error response from daemon" if restart_rc else "")
        return _run_result(0)

    return run, calls


def _container_made_by(gm: GatewayManager) -> dict[str, object]:
    """What `docker container inspect` reports for the container `gm.start()` runs on a host that
    has none: the image's id, the label the base image brings (the live container carries
    Ubuntu's OCI labels, read 2026-11-07) and every label `start()` set, kept byte for byte
    (measured the same day)."""
    run, calls = _fake_docker(None)
    with patch("subprocess.run", side_effect=run):
        gm.start()
    argv = next(argv for argv in calls if argv[1] == "run")
    labels = {"org.opencontainers.image.title": "ubuntu"}
    for flag, value in pairwise(argv):
        if flag == "--label":
            key, _, text = value.partition("=")
            labels[key] = text
    return {"Image": _IMAGE_ID, "Config": {"Labels": labels}}


def _published_beyond_loopback(made: dict[str, object]) -> dict[str, object]:
    """`made` with one option changed alone: its recorded publish on every interface, not loopback."""
    config = made["Config"]
    assert isinstance(config, dict)
    labels = {key: text.replace("127.0.0.1:", "0.0.0.0:") for key, text in config["Labels"].items()}
    assert labels != config["Labels"], "no label records a loopback publish: this case would test nothing"
    return made | {"Config": {"Labels": labels}}


def _made_without_no_new_privileges(made: dict[str, object]) -> dict[str, object]:
    """`made` with one option taken away alone: its recorded options without `--security-opt
    no-new-privileges`, as on a container made before `start()` passed it (2026-12-12)."""

    def without(text: str) -> str:
        words = text.split(" ")
        for at, pair in enumerate(pairwise(words)):
            if pair == ("--security-opt", "no-new-privileges"):
                return " ".join(words[:at] + words[at + 2 :])
        return text

    config = made["Config"]
    assert isinstance(config, dict)
    labels = {key: without(text) for key, text in config["Labels"].items()}
    assert labels != config["Labels"], "no label records no-new-privileges: this case would test nothing"
    return made | {"Config": {"Labels": labels}}


def _verbs(calls: list[list[str]]) -> list[str]:
    """The docker sub-commands issued, in order, among those that keep or replace a container."""
    return [argv[1] for argv in calls if argv[1] in {"restart", "stop", "rm", "run"}]


@pytest.fixture(autouse=True)
def _no_gateway_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    """`start()` reads the session before touching Docker (the restart guard, register F45,
    condition F). Every test in this module that is not about the guard runs against a gateway
    that does not answer — nothing to protect — stated here rather than left to pytest-socket's
    refusal, which the guard would otherwise read as the same thing by accident. A test about
    the guard or the startup gate patches `read_state` itself, inside, and wins."""
    monkeypatch.setattr("ibkr_core_mcp.gateway.manager.read_state", lambda url, timeout=5.0: _UNREACHABLE)


# ---------------------------------------------------------------------------
# is_docker_available
# ---------------------------------------------------------------------------


class TestIsDockerAvailable:
    def test_returns_true_when_docker_info_succeeds(self) -> None:
        with patch("subprocess.run", return_value=_run_result(0)):
            assert GatewayManager().is_docker_available() is True

    def test_returns_false_when_docker_info_fails(self) -> None:
        with patch("subprocess.run", return_value=_run_result(1)):
            assert GatewayManager().is_docker_available() is False


# ---------------------------------------------------------------------------
# ensure_docker_running
# ---------------------------------------------------------------------------


class TestEnsureDockerRunning:
    def test_no_op_when_already_running(self) -> None:
        gm = GatewayManager()
        with patch.object(gm, "is_docker_available", return_value=True) as mock_check:
            gm.ensure_docker_running()
        mock_check.assert_called_once()

    @pytest.mark.skipif(platform.system() != "Darwin", reason="macOS-only launch path")
    def test_launches_docker_desktop_and_polls_on_macos(self) -> None:
        gm = GatewayManager()
        # Unavailable on first call, available on second (after launch)
        side_effects = [False, True]
        with (
            patch.object(gm, "is_docker_available", side_effect=side_effects),
            patch("subprocess.run") as mock_run,
            patch("time.sleep"),
        ):
            gm.ensure_docker_running(timeout=10)
        # open -a Docker must have been called
        calls = [c.args[0] for c in mock_run.call_args_list]
        assert ["open", "-a", "Docker"] in calls

    def test_raises_on_non_macos_when_docker_not_running(self) -> None:
        gm = GatewayManager()
        with (
            patch.object(gm, "is_docker_available", return_value=False),
            patch("platform.system", return_value="Linux"),
            pytest.raises(GatewayError, match="Docker is not running"),
        ):
            gm.ensure_docker_running()

    def test_raises_on_macos_if_docker_never_becomes_ready(self) -> None:
        gm = GatewayManager()
        with (
            patch.object(gm, "is_docker_available", return_value=False),
            patch("platform.system", return_value="Darwin"),
            patch("subprocess.run"),
            patch("time.sleep"),
            patch("time.monotonic", side_effect=[0, 999]),  # deadline passed immediately
            pytest.raises(GatewayError, match="did not become ready"),
        ):
            gm.ensure_docker_running(timeout=5)


# ---------------------------------------------------------------------------
# image_exists
# ---------------------------------------------------------------------------


class TestImageExists:
    def test_returns_true_when_inspect_succeeds(self) -> None:
        with patch("subprocess.run", return_value=_run_result(0)):
            assert GatewayManager().image_exists() is True

    def test_returns_false_when_inspect_fails(self) -> None:
        with patch("subprocess.run", return_value=_run_result(1)):
            assert GatewayManager().image_exists() is False


# ---------------------------------------------------------------------------
# build_image
# ---------------------------------------------------------------------------


class TestBuildImage:
    def test_calls_docker_build_with_correct_args(self) -> None:
        gm = GatewayManager()
        with patch("subprocess.run") as mock_run:
            gm.build_image()
        args = mock_run.call_args.args[0]
        assert args[0] == "docker"
        assert args[1] == "build"
        assert "-t" in args
        assert GatewayManager.IMAGE_NAME in args

    def test_a_build_pulls_the_base_image_and_skips_the_build_cache(self) -> None:
        """Docker's build best practices: `--pull` "forces Docker to check for and download a newer
        version of the base image, even if you have a version cached locally"; `--no-cache` "gets
        the latest available versions of dependencies from package managers like `apt-get`"; "Use
        both together to get a fresh base image and re-execute all build steps"
        (https://docs.docker.com/build/building/best-practices/). Without them a rebuild reused the
        cached base image and the cached `apt-get upgrade` layer, so an image rebuilt after an
        Ubuntu fix could keep the old package (CVE-2026-136270, 2026-12-12)."""
        gm = GatewayManager()
        with patch("subprocess.run") as mock_run:
            gm.build_image()
        args = mock_run.call_args.args[0]
        assert "--pull" in args, args
        assert "--no-cache" in args, args

    def test_build_image_wraps_called_process_error_as_gateway_error(self) -> None:
        import subprocess

        gm = GatewayManager()
        with (
            patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, "docker")),
            pytest.raises(GatewayError, match="build"),
        ):
            gm.build_image()

    def test_start_wraps_called_process_error_as_gateway_error(self) -> None:
        import subprocess

        gm = GatewayManager()
        with (
            patch.object(gm, "ensure_docker_running"),
            patch.object(gm, "_is_current", return_value=False),
            patch.object(gm, "container_exists", return_value=False),
            patch.object(gm, "image_exists", return_value=True),
            patch("subprocess.run", side_effect=subprocess.CalledProcessError(125, "docker")),
            pytest.raises(GatewayError, match="port"),
        ):
            gm.start()


# ---------------------------------------------------------------------------
# start / stop / restart
# ---------------------------------------------------------------------------


class TestStart:
    def test_a_current_container_is_restarted_in_place(self) -> None:
        """Nothing is removed or run anew, so the container's own files — the gateway's log, the
        one place a refused login shows — are kept (register F43). `docker restart`, not `docker
        start`: it gives a running container a new process too (measured 2026-11-07), and
        `start()` ends on a clean, unauthenticated session either way."""
        gm = GatewayManager()
        run, calls = _fake_docker(_container_made_by(gm))
        with patch("subprocess.run", side_effect=run):
            gm.start()
        assert ["docker", "restart", "ibkr_core_gateway"] in calls
        assert _verbs(calls) == ["restart"], calls

    @pytest.mark.parametrize(
        "made",
        [
            pytest.param(
                lambda: _container_made_by(GatewayManager()) | {"Image": "sha256:" + "0" * 64},
                id="an-older-image",
            ),
            pytest.param(lambda: _container_made_by(GatewayManager(port=5056)), id="other-run-options"),
            pytest.param(
                lambda: _published_beyond_loopback(_container_made_by(GatewayManager())),
                id="published-beyond-loopback",
            ),
            pytest.param(
                lambda: _made_without_no_new_privileges(_container_made_by(GatewayManager())),
                id="made-without-no-new-privileges",
            ),
            pytest.param(
                lambda: {"Image": _IMAGE_ID, "Config": {"Labels": {"org.opencontainers.image.title": "ubuntu"}}},
                id="not-this-label",
            ),
            pytest.param(lambda: {"Image": _IMAGE_ID, "Config": {"Labels": None}}, id="no-labels-at-all"),
        ],
    )
    def test_a_container_that_is_not_current_is_removed_and_run_anew(
        self, made: Callable[[], dict[str, object]]
    ) -> None:
        """Docker Compose's rule: recreate when "the service's configuration or image was changed
        after the container's creation" (docs.docker.com/reference/cli/docker/compose/up/). The
        image by id, so a rebuild takes effect; the run options by the label `start()` writes, so
        a changed port, binding or variable does too. A container without that label — every one
        made before 2.2.0, or one made by hand — is never taken for current."""
        gm = GatewayManager()
        run, calls = _fake_docker(made())
        with patch("subprocess.run", side_effect=run):
            gm.start()
        assert _verbs(calls) == ["stop", "rm", "run"], calls

    def test_the_label_records_every_option_the_container_is_run_with(self) -> None:
        """One list feeds `docker run` and the label, so nothing reaches the container unrecorded:
        an option added beside that list would never be compared, and a container made without it
        would be restarted in place as current."""
        run, calls = _fake_docker(None)
        with patch("subprocess.run", side_effect=run):
            GatewayManager().start()
        argv = next(argv for argv in calls if argv[1] == "run")
        label = argv[argv.index("--label") + 1]
        recorded = label.partition("=")[2]
        assert argv == [
            "docker",
            "run",
            "-d",
            "--name",
            "ibkr_core_gateway",
            "--label",
            label,
            *recorded.split(" "),
            "ibkr-core-gateway",
        ]

    def test_docker_run_forbids_new_privileges(self) -> None:
        """No process in the container may gain privileges through a setuid or setgid program.
        OWASP Docker Security Cheat Sheet, Rule #4: "Always run your docker images with
        `--security-opt=no-new-privileges`"; Docker: "commands that raise privileges such as `su`
        or `sudo` no longer work" (docs.docker.com/reference/cli/docker/container/run/). Read as a
        flag and its value, so the pair cannot be split or carry another value."""
        run, calls = _fake_docker(None)
        with patch("subprocess.run", side_effect=run):
            GatewayManager().start()
        argv = next(argv for argv in calls if argv[1] == "run")
        assert ("--security-opt", "no-new-privileges") in set(pairwise(argv)), argv

    def test_a_container_docker_will_not_restart_is_removed_and_run_anew(self) -> None:
        """So reusing a container never leaves the gateway down where recreating it would not."""
        gm = GatewayManager()
        run, calls = _fake_docker(_container_made_by(gm), restart_rc=1)
        with patch("subprocess.run", side_effect=run):
            gm.start()
        assert _verbs(calls) == ["restart", "stop", "rm", "run"], calls

    def test_builds_image_when_missing(self) -> None:
        gm = GatewayManager()
        with (
            patch.object(gm, "ensure_docker_running"),
            patch.object(gm, "_is_current", return_value=False),
            patch.object(gm, "container_exists", return_value=False),
            patch.object(gm, "image_exists", return_value=False),
            patch.object(gm, "build_image") as mock_build,
            patch("subprocess.run"),
        ):
            gm.start()
        mock_build.assert_called_once()

    def test_docker_run_includes_port_and_env_vars(self) -> None:
        gm = GatewayManager(port=5055)
        with (
            patch.object(gm, "ensure_docker_running"),
            patch.object(gm, "_is_current", return_value=False),
            patch.object(gm, "container_exists", return_value=False),
            patch.object(gm, "image_exists", return_value=True),
            patch("subprocess.run") as mock_run,
        ):
            gm.start()
        args = mock_run.call_args.args[0]
        joined = " ".join(str(a) for a in args)
        assert "GATEWAY_PORT=5055" in joined

    def test_no_tickle_env_reaches_the_container(self) -> None:
        """Nothing in the image reads a TICKLE_* variable, so nothing may pass one.

        Until 2026-08-07 `start()` passed TICKLE_BASE_URL / TICKLE_INTERVAL /
        TICKLE_ENDPOINT and this suite *asserted* one of them was there — pinning dead
        behaviour in place. `tickler.sh` was removed from the image on 2026-08-06 and
        deleted outright on 2026-08-07; renewal is the caller's, because a loop inside
        the container cannot see the host-side suspend flag that coordinates a login.

        Asserted as an absence over every argument rather than on a count, so a
        reintroduction under any of the three names fails here.
        """
        gm = GatewayManager(port=5055)
        with (
            patch.object(gm, "ensure_docker_running"),
            patch.object(gm, "_is_current", return_value=False),
            patch.object(gm, "container_exists", return_value=False),
            patch.object(gm, "image_exists", return_value=True),
            patch("subprocess.run") as mock_run,
        ):
            gm.start()
        joined = " ".join(str(a) for a in mock_run.call_args.args[0])
        assert "TICKLE" not in joined.upper(), joined

    def test_docker_run_binds_port_to_loopback_only(self) -> None:
        """The gateway holds an authenticated IBKR session with no gate enforcement
        of its own — publishing beyond loopback makes it reachable from the LAN.
        See docs/audits/security-audit-2026-07-11.md H-3."""
        gm = GatewayManager(port=5055)
        with (
            patch.object(gm, "ensure_docker_running"),
            patch.object(gm, "_is_current", return_value=False),
            patch.object(gm, "container_exists", return_value=False),
            patch.object(gm, "image_exists", return_value=True),
            patch("subprocess.run") as mock_run,
        ):
            gm.start()
        args = mock_run.call_args.args[0]
        assert "-p" in args
        p_value = args[args.index("-p") + 1]
        assert p_value == "127.0.0.1:5055:5055", f"expected loopback-only publish, got {p_value!r}"


class TestStop:
    def test_calls_docker_stop_and_rm(self) -> None:
        gm = GatewayManager()
        with patch("subprocess.run") as mock_run:
            gm.stop()
        commands = [c.args[0] for c in mock_run.call_args_list]
        assert any("stop" in cmd for cmd in commands)
        assert any("rm" in cmd for cmd in commands)

    def test_stop_is_idempotent_even_when_not_running(self) -> None:
        gm = GatewayManager()
        # capture_output=True means returncode is ignored — no exception expected
        with patch("subprocess.run", return_value=_run_result(1)):
            gm.stop()  # should not raise


class TestRestart:
    def test_restart_restarts_a_current_container_in_place(self) -> None:
        """`restart()` is `start()`: a `stop()` first would remove the container — and the log
        register F43 keeps — for nothing, since `start()` already ends on a fresh process."""
        gm = GatewayManager()
        run, calls = _fake_docker(_container_made_by(gm))
        with patch("subprocess.run", side_effect=run):
            gm.restart()
        assert _verbs(calls) == ["restart"], calls


# ---------------------------------------------------------------------------
# is_running
# ---------------------------------------------------------------------------


class TestIsRunning:
    def test_returns_true_when_container_running(self) -> None:
        with patch("subprocess.run", return_value=_run_result(0, stdout="true\n")):
            assert GatewayManager().is_running() is True

    def test_returns_false_when_container_stopped(self) -> None:
        with patch("subprocess.run", return_value=_run_result(0, stdout="false\n")):
            assert GatewayManager().is_running() is False

    def test_returns_false_when_container_not_found(self) -> None:
        with patch("subprocess.run", return_value=_run_result(1, stdout="")):
            assert GatewayManager().is_running() is False


# ---------------------------------------------------------------------------
# is_gateway_reachable / is_authenticated
# ---------------------------------------------------------------------------


class TestIsGatewayReachable:
    """The health probe must not renew the session it is asking about.

    Changed from POST to GET on 2026-08-06. `/tickle` is documented as "pings the server
    to prevent the session from ending", so a POST here was a session-affecting write
    dressed as a health check — and `wait_for_gateway` calls it in a polling loop, so
    merely asking "is it up?" renewed the keepalive timer. That is precisely the traffic
    the host-side suspend flag exists to stop during a login or a recovery.
    """

    def test_uses_get_not_post(self) -> None:
        """The regression guard: a POST here writes to the session."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        with patch("requests.get", return_value=mock_resp) as get, patch("requests.post") as post:
            assert GatewayManager().is_gateway_reachable() is True
        get.assert_called_once()
        post.assert_not_called()

    def test_returns_true_on_200(self) -> None:
        """The ordinary healthy case."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        with patch("requests.get", return_value=mock_resp):
            assert GatewayManager().is_gateway_reachable() is True

    def test_returns_true_on_401(self) -> None:
        """401 is the gateway ANSWERING, not failing.

        It means the process is alive and holds no authenticated session — the best
        moment to log in. Treating it as down told a user "start it first" about a
        gateway that was running perfectly (measured 2026-08-05).
        """
        mock_resp = MagicMock()
        mock_resp.status_code = 401
        with patch("requests.get", return_value=mock_resp):
            assert GatewayManager().is_gateway_reachable() is True

    def test_returns_false_on_connection_error(self, caplog: pytest.LogCaptureFixture) -> None:
        """A refused connection is the one real "not reachable", and is logged at DEBUG."""
        with (
            patch("requests.get", side_effect=requests.ConnectionError()),
            caplog.at_level(logging.DEBUG, logger="ibkr_core_mcp.gateway.manager"),
        ):
            assert GatewayManager().is_gateway_reachable() is False
        debug_records = [r for r in caplog.records if r.levelno == logging.DEBUG]
        warning_records = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert len(debug_records) == 1
        assert warning_records == []

    def test_returns_false_and_warns_on_unexpected_exception(self, caplog: pytest.LogCaptureFixture) -> None:
        """An unexpected exception type is worth a WARNING, unlike a refused connection."""
        with (
            patch("requests.get", side_effect=ValueError("boom")),
            caplog.at_level(logging.DEBUG, logger="ibkr_core_mcp.gateway.manager"),
        ):
            assert GatewayManager().is_gateway_reachable() is False
        warning_records = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warning_records) == 1


class TestIsAuthenticated:
    def test_returns_true_when_authenticated_flag_set(self) -> None:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"authenticated": True}
        with patch("requests.get", return_value=mock_resp):
            assert GatewayManager().is_authenticated() is True

    def test_returns_false_when_not_authenticated(self, caplog: pytest.LogCaptureFixture) -> None:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"authenticated": False}
        with (
            patch("requests.get", return_value=mock_resp),
            caplog.at_level(logging.DEBUG, logger="ibkr_core_mcp.gateway.manager"),
        ):
            assert GatewayManager().is_authenticated() is False
        assert caplog.records == []

    def test_returns_false_and_debug_logs_on_connection_error(self, caplog: pytest.LogCaptureFixture) -> None:
        with (
            patch("requests.get", side_effect=requests.ConnectionError()),
            caplog.at_level(logging.DEBUG, logger="ibkr_core_mcp.gateway.manager"),
        ):
            assert GatewayManager().is_authenticated() is False
        debug_records = [r for r in caplog.records if r.levelno == logging.DEBUG]
        warning_records = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert len(debug_records) == 1
        assert warning_records == []

    def test_returns_false_and_warns_on_unexpected_get_exception(self, caplog: pytest.LogCaptureFixture) -> None:
        with (
            patch("requests.get", side_effect=RuntimeError("boom")),
            caplog.at_level(logging.DEBUG, logger="ibkr_core_mcp.gateway.manager"),
        ):
            assert GatewayManager().is_authenticated() is False
        warning_records = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warning_records) == 1

    def test_returns_false_and_warns_on_malformed_json(self, caplog: pytest.LogCaptureFixture) -> None:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.side_effect = ValueError("bad json")
        with (
            patch("requests.get", return_value=mock_resp),
            caplog.at_level(logging.DEBUG, logger="ibkr_core_mcp.gateway.manager"),
        ):
            assert GatewayManager().is_authenticated() is False
        warning_records = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warning_records) == 1

    def test_returns_false_on_non_200_status(self, caplog: pytest.LogCaptureFixture) -> None:
        mock_resp = MagicMock()
        mock_resp.status_code = 503
        with (
            patch("requests.get", return_value=mock_resp),
            caplog.at_level(logging.DEBUG, logger="ibkr_core_mcp.gateway.manager"),
        ):
            assert GatewayManager().is_authenticated() is False
        warning_records = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warning_records) == 1


# ---------------------------------------------------------------------------
# _poll_until
# ---------------------------------------------------------------------------


class TestPollUntil:
    def test_returns_true_when_check_succeeds_immediately(self) -> None:
        gm = GatewayManager()
        result = gm._poll_until(
            check=lambda: True,
            ready_msg="ready",
            timeout_msg="timed out",
            timeout=10,
            poll_interval=1,
        )
        assert result is True

    def test_returns_false_when_check_never_succeeds(self) -> None:
        gm = GatewayManager()
        with patch("time.sleep"), patch("time.monotonic", side_effect=[0, 1, 2, 99]):
            result = gm._poll_until(
                check=lambda: False,
                ready_msg="ready",
                timeout_msg="timed out",
                timeout=5,
                poll_interval=1,
            )
        assert result is False

    def test_returns_true_on_second_check(self) -> None:
        gm = GatewayManager()
        call_count = {"n": 0}

        def flaky() -> bool:
            call_count["n"] += 1
            return call_count["n"] >= 2

        with patch("time.sleep"), patch("time.monotonic", side_effect=[0, 1, 2, 3]):
            result = gm._poll_until(
                check=flaky,
                ready_msg="ready",
                timeout_msg="timed out",
                timeout=10,
                poll_interval=1,
            )
        assert result is True
        assert call_count["n"] == 2


# ---------------------------------------------------------------------------
# wait_for_gateway / wait_for_auth  (wrapper defaults)
# ---------------------------------------------------------------------------


class TestWaitWrappers:
    def test_wait_for_gateway_delegates_to_poll_until(self) -> None:
        gm = GatewayManager()
        with patch.object(gm, "_poll_until", return_value=True) as mock_poll:
            result = gm.wait_for_gateway(timeout=90, poll_interval=2)
        assert result is True
        # _poll_until is called with positional args: check, ready_msg, timeout_msg, timeout, poll_interval
        args = mock_poll.call_args.args
        assert args[0] == gm.is_gateway_reachable  # check function
        assert args[3] == 90  # timeout
        assert args[4] == 2  # poll_interval

    def test_wait_for_auth_delegates_to_poll_until(self) -> None:
        gm = GatewayManager()
        with patch.object(gm, "_poll_until", return_value=False) as mock_poll:
            result = gm.wait_for_auth(timeout=120, poll_interval=3)
        assert result is False
        args = mock_poll.call_args.args
        assert args[0] == gm.is_authenticated  # check function
        assert args[3] == 120  # timeout
        assert args[4] == 3  # poll_interval


# ---------------------------------------------------------------------------
# The login window (register F44)
# ---------------------------------------------------------------------------


class TestFindChrome:
    """Where Chrome is: a fixed table per platform, then `PATH`; nothing found → `None`."""

    def test_the_macos_app_bundle_when_it_exists(self) -> None:
        """The install measured on 2026-10-13."""
        with (
            patch("platform.system", return_value="Darwin"),
            patch("ibkr_core_mcp.gateway.manager.Path.is_file", return_value=True),
        ):
            assert _find_chrome() == "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

    def test_a_chrome_on_path_when_no_known_install_exists(self) -> None:
        """Linux has no fixed install path; the names are looked up on `PATH`."""
        with (
            patch("platform.system", return_value="Linux"),
            patch(
                "ibkr_core_mcp.gateway.manager.shutil.which",
                side_effect=lambda name: "/usr/bin/chromium" if name == "chromium" else None,
            ),
        ):
            assert _find_chrome() == "/usr/bin/chromium"

    def test_none_when_no_chrome_is_installed(self) -> None:
        """The caller falls back to a browser tab."""
        with (
            patch("platform.system", return_value="Darwin"),
            patch("ibkr_core_mcp.gateway.manager.Path.is_file", return_value=False),
            patch("ibkr_core_mcp.gateway.manager.shutil.which", return_value=None),
        ):
            assert _find_chrome() is None


class TestLoginWindow:
    """`close()` ends the Chrome process `open_login_page()` started, and says whether it did."""

    def test_close_ends_a_running_window_and_says_so(self) -> None:
        """The normal close, at authentication."""
        process = MagicMock(spec=subprocess.Popen)
        process.poll.return_value = None
        assert LoginWindow(process).close() is True
        process.terminate.assert_called_once_with()
        process.kill.assert_not_called()

    def test_close_touches_nothing_when_the_process_had_already_exited(self) -> None:
        """Measured 2026-10-13: a launch on a profile already running exits by itself (rc 0) and
        the running instance opens the window — this handle cannot reach it. Or the operator
        quit it. Either way there is nothing of ours to end."""
        process = MagicMock(spec=subprocess.Popen)
        process.poll.return_value = 0
        assert LoginWindow(process).close() is False
        process.terminate.assert_not_called()

    def test_close_kills_a_window_that_ignores_terminate(self) -> None:
        """Never left hanging: ten seconds, then a kill."""
        process = MagicMock(spec=subprocess.Popen)
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired("chrome", 10), 0]
        assert LoginWindow(process).close() is True
        process.kill.assert_called_once_with()


class TestOpenLoginPage:
    """The login opens in a small Chrome window of its own; no Chrome → today's browser tab."""

    def test_opens_a_login_window_of_its_own(self) -> None:
        """The exact launch, list form: own profile, app mode, the measured 540×680."""
        with (
            patch("ibkr_core_mcp.gateway.manager._find_chrome", return_value="/opt/chrome"),
            patch("ibkr_core_mcp.gateway.manager.Path.home", return_value=Path("/Users/someone")),
            patch("subprocess.Popen") as popen,
            patch("webbrowser.open") as tab,
        ):
            window = GatewayManager(port=5055).open_login_page()
        assert isinstance(window, LoginWindow)
        tab.assert_not_called()
        args, kwargs = popen.call_args
        assert args[0] == [
            "/opt/chrome",
            "--user-data-dir=/Users/someone/.ibkr_core/login-chrome",
            "--no-first-run",
            "--no-default-browser-check",
            "--app=https://localhost:5055",
            "--window-size=540,680",
        ]
        assert kwargs["start_new_session"] is True
        assert "shell" not in kwargs

    def test_the_window_gets_no_secret_from_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Only named variables reach Chrome — a host's API keys stay in the host."""
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-a-key")
        monkeypatch.setenv("PATH", "/usr/bin:/bin")
        with (
            patch("ibkr_core_mcp.gateway.manager._find_chrome", return_value="/opt/chrome"),
            patch("subprocess.Popen") as popen,
            patch("webbrowser.open"),
        ):
            GatewayManager().open_login_page()
        env = popen.call_args.kwargs["env"]
        assert "ANTHROPIC_API_KEY" not in env
        assert env["PATH"] == "/usr/bin:/bin"
        assert set(env) <= set(_LOGIN_WINDOW_ENV)

    @pytest.mark.parametrize(
        ("chrome", "popen_error"),
        [(None, None), ("/opt/chrome", OSError("not executable"))],
        ids=["no-chrome", "chrome-will-not-start"],
    )
    def test_falls_back_to_a_browser_tab(self, chrome: str | None, popen_error: Exception | None) -> None:
        """Today's behaviour, and no handle: there is no window of ours to close."""
        with (
            patch("ibkr_core_mcp.gateway.manager._find_chrome", return_value=chrome),
            patch("subprocess.Popen", side_effect=popen_error),
            patch("webbrowser.open") as tab,
        ):
            assert GatewayManager(port=5055).open_login_page() is None
        tab.assert_called_once_with("https://localhost:5055")


class TestStartupClosesTheLoginWindow:
    """`startup()` closes the window it opened once the session is authenticated and connected,
    and only then — the owner's rule (register F44; held in full by the owner's own tests),
    reached through `startup()` here so the method cannot drift from it."""

    def test_a_verified_session_closes_the_window(self, tmp_path: Path) -> None:
        window = MagicMock(spec=LoginWindow)
        window.close.return_value = True
        result, _, _ = TestStartupThroughTheOwner._startup(_FREE, tmp_path=tmp_path, window=window, then=(_LIVE,))
        assert result is True
        assert window.close.call_count == 1

    def test_an_unverified_session_leaves_the_window_open_and_says_so(self, tmp_path: Path) -> None:
        """A failed login stays on screen (operator 2026-10-13: "Do not auto-close if it fails")."""
        window = MagicMock(spec=LoginWindow)
        result, _, lines = TestStartupThroughTheOwner._startup(_FREE, tmp_path=tmp_path, window=window)
        assert result is False
        assert window.close.call_count == 0
        assert any("Close the login window" in line for line in lines), lines

    def test_a_window_that_was_not_ours_to_close_is_named(self, tmp_path: Path) -> None:
        window = MagicMock(spec=LoginWindow)
        window.close.return_value = False
        _, _, lines = TestStartupThroughTheOwner._startup(_FREE, tmp_path=tmp_path, window=window, then=(_LIVE,))
        assert any("close it yourself" in line.lower() for line in lines), lines


# ---------------------------------------------------------------------------
# The gateway's own log, read in-container (register F45, condition D)
# ---------------------------------------------------------------------------
#
# Moved from the consumer that wrote the read (its `read_login_events` took the container's name
# as an argument); here the command is built from `GatewayManager.CONTAINER_NAME` and the module's
# constants only, so no caller can hand `docker exec` a name — or an option — of its own.

_PHRASE_LINE = "/app/api_gateway/logs/gw.2026-10-07.log:17:53:14.123 filler Client login succeeds\n"


class TestReadLoginEvents:
    def test_the_log_read_is_one_shell_free_bounded_command(self) -> None:
        """List form, never a shell: here not even inside the container, because grep's own
        `--include` picks the dated files (measured 2026-10-12: the same 93 lines as the shell
        glob) — and a command that ends on its own, the timeout only a backstop (stopping a
        `docker exec` client leaves its command running in the container, measured that day)."""
        with patch("subprocess.run") as run:
            run.return_value = MagicMock(returncode=0, stdout="", stderr="")
            read_login_events()

        phrases = [arg for phrase in LOGIN_PHRASES for arg in ("-e", phrase)]
        assert run.call_args.args[0] == [
            "docker",
            "exec",
            "ibkr_core_gateway",
            "grep",
            "-rHF",
            "--include=gw.[0-9]*.log",
            *phrases,
            "/app/api_gateway/logs",
        ]
        assert run.call_args.kwargs["timeout"] > 0
        assert "shell" not in run.call_args.kwargs

    def test_the_command_is_built_from_constants_and_takes_no_container_argument(self) -> None:
        """Condition D. The container is the class constant and the directory the module's; the one
        parameter is the timeout. A `container` parameter would be a value a caller — one day a
        model-derived one — could hand to `docker exec`, and a value beginning with `-` is read by
        docker as an option (OS Command Injection cheat sheet: every command injection is also an
        argument injection)."""
        assert list(inspect.signature(read_login_events).parameters) == ["timeout"]
        assert GATEWAY_LOG_DIR == "/app/api_gateway/logs"

    def test_the_docker_cli_gets_path_home_and_docker_variables_only(self) -> None:
        """The spawn recipe's explicit environment: nothing of the host's — an API key included —
        reaches the child. Measured 2026-10-12: PATH alone runs `docker exec` here; HOME holds
        the CLI's configuration, DOCKER_* choose a daemon."""
        environment = {
            "PATH": "/usr/bin",
            "HOME": "/home/operator",
            "DOCKER_HOST": "unix:///probe.sock",
            "ANTHROPIC_API_KEY": "sk-not-a-real-key",
            "IBKR_GATEWAY_URL": "https://localhost:5055/v1/api",
        }
        with patch.dict(os.environ, environment, clear=True), patch("subprocess.run") as run:
            run.return_value = MagicMock(returncode=0, stdout="", stderr="")
            read_login_events()

        assert run.call_args.kwargs["env"] == {
            "PATH": "/usr/bin",
            "HOME": "/home/operator",
            "DOCKER_HOST": "unix:///probe.sock",
        }

    @pytest.mark.parametrize(
        ("outcome", "expected"),
        [
            (
                MagicMock(returncode=0, stdout=_PHRASE_LINE, stderr=""),
                ([LoginEvent("2026-10-07 17:53:14", "login", "")], ""),
            ),
            (MagicMock(returncode=1, stdout="", stderr=""), ([], "")),
            (
                MagicMock(
                    returncode=1,
                    stdout="",
                    stderr="Error response from daemon: No such container: ibkr_core_gateway\n",
                ),
                (None, "Error response from daemon: No such container: ibkr_core_gateway"),
            ),
            (
                MagicMock(
                    returncode=2,
                    stdout=_PHRASE_LINE,
                    stderr="grep: /app/api_gateway/logs/x.log: No such file or directory\n",
                ),
                (None, "grep: /app/api_gateway/logs/x.log: No such file or directory"),
            ),
            (
                MagicMock(
                    returncode=0,
                    stdout="/app/api_gateway/logs/gw.2026-10-07.log:no time giving up\n",
                    stderr="",
                ),
                # Condition G: the format refusal passes `redact_error` too, so its type name leads.
                (None, "ValueError: gateway log format not recognised: a 'giving up' line has no leading time"),
            ),
            (
                OSError(2, "No such file or directory", "docker"),
                # Condition G: the OSError's text passes `redact_error` — its type name leads.
                (None, "docker could not be run: FileNotFoundError: [Errno 2] No such file or directory: 'docker'"),
            ),
            (subprocess.TimeoutExpired(["docker"], 15), (None, "docker did not answer within 15 s")),
        ],
        ids=[
            "read",
            "no-line-matched-is-no-login",
            "no-such-container-also-exits-1",
            "a-partial-read-is-not-parsed",
            "a-line-without-a-time",
            "no-docker-program",
            "timed-out",
        ],
    )
    def test_the_log_read_fails_open_with_its_reason(self, outcome: object, expected: object) -> None:
        """The exit rule, measured 2026-10-12 against the real container: 0 → parse; 1 with an
        empty stderr → nothing matched; anything else → unreadable, stderr's first line the reason.
        Exit 1 alone cannot tell "no line matched" from "no such container" — only stderr does —
        and a partial read prints lines AND exits 2: those lines are never used, since what the
        missing file held is exactly what would make the verdict answer about an older login."""
        effect = {"side_effect": outcome} if isinstance(outcome, BaseException) else {"return_value": outcome}
        with patch("subprocess.run", **effect):
            assert read_login_events() == expected


# ---------------------------------------------------------------------------
# startup() through the owner (register F45, step 2); the readings below serve the restart guard too
# ---------------------------------------------------------------------------

_FREE = GatewayState(reachable=True)
_LIVE = GatewayState(reachable=True, authenticated=True, connected=True)
_CONTESTED = GatewayState(reachable=True, competing=True)
_BORROWED = GatewayState(reachable=True, sso_valid=True, client_app="IBKRMOBILE_000.a-000", sso_user="ibkruser")
_UNREACHABLE = GatewayState(reachable=False, detail="ConnectionError")
_REFUSED_LOG = [
    LoginEvent("2026-10-07 18:00:00", "login", ""),
    LoginEvent("2026-10-07 18:00:01", "validate", "401"),
    LoginEvent("2026-10-07 18:00:13", "giving up", ""),
]
_VALIDATING_LOG = [LoginEvent("2026-10-07 18:00:00", "login", ""), LoginEvent("2026-10-07 18:00:01", "validate", "401")]


class TestStartupThroughTheOwner:
    """`startup()` is `get_session().establish(self, url=…, emit=…, allow_restart=False)` and
    returns whether the session is LIVE (register F45, step 2): one sequence for the CLI, a
    host's button and this method, so they cannot drift. Step 1's gate inside `startup()` is
    gone with the body it guarded; what it held is held here, by the owner's rules — a LIVE
    session is left alone, CONTESTED and BORROWED get no page, a gateway that does not answer
    gets no page, a login IBKR is still VALIDATING gets no page (the owner's one addition in the
    move, since its rule had no case for it), and a REFUSED last login is named before the page
    opens — the operator's rule of 2026-10-12, which step 1's gate had overridden."""

    @staticmethod
    def _startup(
        reading: GatewayState,
        events: object = ([], ""),
        confirmations: tuple[bool, ...] = (True,),
        *,
        tmp_path: Path,
        window: MagicMock | None = None,
        then: tuple[GatewayState, ...] = (),
    ) -> tuple[bool, MagicMock, list[str]]:
        """Run `startup()` against stand-ins: `reading` first, `then` the readings that follow
        (the last repeats), the data half answering `confirmations` in turn."""
        from ibkr_core_mcp.gateway import session as owner

        gm = GatewayManager()
        clock = {"t": 0.0}
        reads = [reading, *then]

        def monotonic() -> float:
            clock["t"] += 5.0
            return clock["t"]

        confs = list(confirmations)
        lines: list[str] = []
        real_lock = owner.SuspendLock  # captured before the patch below replaces the name
        lock_dir = tmp_path
        with (
            patch.object(gm, "ensure_docker_running"),
            patch.object(gm, "is_running", return_value=True),
            patch.object(gm, "wait_for_gateway", return_value=True),
            patch.object(gm, "open_login_page", return_value=window) as opened,
            patch(
                "ibkr_core_mcp.gateway.session.read_state",
                side_effect=lambda url, timeout=5.0: reads.pop(0) if len(reads) > 1 else reads[0],
            ),
            patch(
                "ibkr_core_mcp.gateway.session.confirm_session",
                side_effect=lambda url, timeout=10.0: (
                    (confs.pop(0) if len(confs) > 1 else confs[0]),
                    "account(s) <redacted>",
                ),
            ),
            patch("ibkr_core_mcp.gateway.session.read_login_events", return_value=events),
            patch("ibkr_core_mcp.gateway.session.SuspendLock", lambda: real_lock(path=lock_dir / "session.suspend")),
            patch("ibkr_core_mcp.gateway.session.get_session", return_value=owner.GatewaySession()),
            patch("ibkr_core_mcp.gateway.session.time.sleep", lambda _s: None),
            patch("ibkr_core_mcp.gateway.session.time.monotonic", monotonic),
            patch("builtins.print", lambda *a, **k: lines.append(" ".join(str(x) for x in a))),
        ):
            result = gm.startup()
        return result, opened, lines

    def test_a_live_session_returns_true_and_opens_no_login(self, tmp_path: Path) -> None:
        result, opened, lines = self._startup(_LIVE, tmp_path=tmp_path)
        assert result is True
        opened.assert_not_called()
        assert any("Already authenticated" in line for line in lines), lines

    def test_an_authenticated_session_whose_data_half_is_dark_is_not_live(self, tmp_path: Path) -> None:
        result, opened, _ = self._startup(_LIVE, confirmations=(False,), tmp_path=tmp_path)
        assert result is False
        opened.assert_not_called()

    @pytest.mark.parametrize(
        ("reading", "events"),
        [
            (_CONTESTED, ([], "")),
            (_BORROWED, ([], "")),
            (_FREE, (_VALIDATING_LOG, "")),
            (_UNREACHABLE, ([], "")),
        ],
        ids=["contested", "borrowed", "validating", "unreachable-after-the-wait"],
    )
    def test_a_session_that_must_not_be_logged_into_returns_false_and_opens_no_login(
        self, reading: GatewayState, events: object, tmp_path: Path
    ) -> None:
        result, opened, _ = self._startup(reading, events, tmp_path=tmp_path)
        assert result is False
        opened.assert_not_called()

    def test_a_refused_last_login_is_named_and_the_page_still_opens(self, tmp_path: Path) -> None:
        """The operator's rule (2026-10-12): the remedy is a website login THEN one gateway login,
        and withholding the page would deadlock it; the note comes first."""
        result, opened, lines = self._startup(_FREE, (_REFUSED_LOG, ""), tmp_path=tmp_path)
        assert result is False
        opened.assert_called_once()
        note = next(i for i, line in enumerate(lines) if "IBKR refused the last gateway login" in line)
        page = next(i for i, line in enumerate(lines) if "Login page opened" in line)
        assert note < page

    def test_a_free_session_opens_the_login_and_an_unfinished_one_is_not_live(self, tmp_path: Path) -> None:
        result, opened, lines = self._startup(_FREE, tmp_path=tmp_path)
        opened.assert_called_once()
        assert result is False
        assert not any("Press Enter" in line for line in lines), "the two input() prompts are gone with the body"

    def test_the_log_is_read_only_after_a_free_reading(self, tmp_path: Path) -> None:
        """The `docker exec` runs only where it can change the answer."""
        with patch("ibkr_core_mcp.gateway.session.read_login_events") as read:
            self._startup(_LIVE, tmp_path=tmp_path)
        read.assert_not_called()

    def test_startup_hands_the_owner_its_own_gateway_url_and_never_a_restart(self) -> None:
        """A manager on another port reads that port; and `startup()` never asks for a restart —
        a borrowed session is reported, not cleared, from here."""
        gm = GatewayManager(port=5056)
        session = MagicMock()
        session.establish.return_value = SimpleNamespace(phase="free")
        with patch("ibkr_core_mcp.gateway.session.get_session", return_value=session):
            gm.startup()
        kwargs = session.establish.call_args.kwargs
        assert session.establish.call_args.args == (gm,)
        assert kwargs["url"] == "https://localhost:5056/v1/api"
        assert kwargs["allow_restart"] is False
        assert callable(kwargs["emit"])


# ---------------------------------------------------------------------------
# The restart guard inside start() — register F45, step 2, condition F
# ---------------------------------------------------------------------------


class TestRestartGuard:
    """`start()` ends on a fresh Java process, which destroys whatever session the container
    holds. Before touching Docker it reads the session, and refuses — `RestartRefusedError`,
    nothing run — where a restart would destroy something or help nothing: a LIVE session (a
    needless re-login is what escalates into the IB Key challenge), a REFUSED one (a restart did
    not clear IBKR's refusal on 2026-10-08: started again 15:47:49 UTC, refused again 15:49:37),
    a VALIDATING one (a restart would cut off a login IBKR is still answering). FREE and
    BORROWED are what a restart is for; `force=True` overrides every refusal. The rule is the
    consumer's reset script's, verbatim, with its five cases as this test."""

    @staticmethod
    def _start(reading: GatewayState, events: object = ([], ""), *, force: bool = False) -> list[list[str]]:
        gm = GatewayManager()
        run, calls = _fake_docker(None)
        with (
            patch("ibkr_core_mcp.gateway.manager.read_state", return_value=reading),
            patch("ibkr_core_mcp.gateway.manager.read_login_events", return_value=events),
            patch.object(gm, "ensure_docker_running"),
            patch("subprocess.run", side_effect=run),
        ):
            gm.start(force=force)
        return calls

    @pytest.mark.parametrize(
        ("reading", "events", "code"),
        [(_LIVE, ([], ""), 0), (_FREE, (_REFUSED_LOG, ""), 5), (_FREE, (_VALIDATING_LOG, ""), 6)],
        ids=["live", "refused", "validating"],
    )
    def test_a_restart_that_would_destroy_or_help_nothing_is_refused_and_nothing_runs(
        self, reading: GatewayState, events: object, code: int
    ) -> None:
        gm = GatewayManager()
        run, calls = _fake_docker(None)
        with (
            patch("ibkr_core_mcp.gateway.manager.read_state", return_value=reading),
            patch("ibkr_core_mcp.gateway.manager.read_login_events", return_value=events),
            patch.object(gm, "ensure_docker_running") as docker_up,
            patch("subprocess.run", side_effect=run),
            pytest.raises(RestartRefusedError) as refused,
        ):
            gm.start()
        assert refused.value.code == code
        assert refused.value.reason, "a refusal names its reason"
        assert isinstance(refused.value, GatewayError)
        assert calls == [], "a refused restart ran a docker command"
        docker_up.assert_not_called()

    @pytest.mark.parametrize(
        ("reading", "events", "force"),
        [
            (_FREE, ([], ""), False),
            (_BORROWED, ([], ""), False),
            (_UNREACHABLE, ([], ""), False),
            (_FREE, (_REFUSED_LOG, ""), True),
            (_LIVE, ([], ""), True),
        ],
        ids=["free", "borrowed", "unreachable", "refused-forced", "live-forced"],
    )
    def test_a_restart_that_can_help_or_is_forced_runs(
        self, reading: GatewayState, events: object, force: bool
    ) -> None:
        """A gateway that does not answer has no session to protect — `startup()`'s own path to
        `start()` is exactly that case."""
        calls = self._start(reading, events, force=force)
        assert _verbs(calls) == ["run"], calls

    def test_the_log_is_read_only_after_a_free_reading(self) -> None:
        gm = GatewayManager()
        with (
            patch("ibkr_core_mcp.gateway.manager.read_state", return_value=_LIVE),
            patch("ibkr_core_mcp.gateway.manager.read_login_events") as log_read,
            patch.object(gm, "ensure_docker_running"),
            pytest.raises(RestartRefusedError),
        ):
            gm.start()
        log_read.assert_not_called()

    def test_restart_carries_force_through_to_start(self) -> None:
        gm = GatewayManager()
        with patch.object(gm, "start") as start:
            gm.restart(force=True)
        start.assert_called_once_with(force=True)

    @pytest.mark.parametrize(
        ("reading", "events", "expected"),
        [
            (_UNREACHABLE, ([], ""), None),
            (_FREE, ([], ""), None),
            (_FREE, (None, "no such container"), None),
            (_BORROWED, ([], ""), None),
            (_CONTESTED, ([], ""), None),
            (_LIVE, ([], ""), 0),
            (_FREE, (_REFUSED_LOG, ""), 5),
            (_FREE, (_VALIDATING_LOG, ""), 6),
        ],
        ids=["unreachable", "free", "free-log-unreadable", "borrowed", "contested", "live", "refused", "validating"],
    )
    def test_restart_refusal_is_the_reset_rule(
        self, reading: GatewayState, events: object, expected: int | None
    ) -> None:
        """The rule as a function: None where a restart may go ahead, else the verdict's code and
        its headline with the guidance — what `reset` prints as its reason."""
        with (
            patch("ibkr_core_mcp.gateway.manager.read_state", return_value=reading),
            patch("ibkr_core_mcp.gateway.manager.read_login_events", return_value=events),
        ):
            refusal = restart_refusal("https://localhost:5055/v1/api")
        if expected is None:
            assert refusal is None
            return
        assert refusal is not None
        code, reason = refusal
        assert code == expected
        assert "\n\n" in reason, "the reason is the headline, then the guidance"


# ---------------------------------------------------------------------------
# KeepAwake — the keepalive's sleep assertion (register F45, step 2, commit 11)
# ---------------------------------------------------------------------------


class TestKeepAwake:
    """`caffeinate -i`, held only while the gateway is reachable and released the moment it is not,
    so a 24/7 keepalive does not keep the Mac awake for a gateway that is not even up. A spawn
    site in the one allowed module; door 6 refuses the real command in a unit test, so every
    test here patches `subprocess.Popen` by name."""

    def test_hold_starts_one_caffeinate_with_path_alone_in_its_environment(self) -> None:
        process = MagicMock(spec=subprocess.Popen)
        process.poll.return_value = None
        with (
            patch("ibkr_core_mcp.gateway.manager.shutil.which", return_value="/usr/bin/caffeinate"),
            patch("subprocess.Popen", return_value=process) as popen,
            patch.dict(os.environ, {"PATH": "/usr/bin:/bin", "IBKR_FLEX_TOKEN": "not-for-the-child"}, clear=False),
        ):
            awake = KeepAwake()
            awake.hold()
            awake.hold()  # a live child: not spawned again
        popen.assert_called_once()
        argv = popen.call_args.args[0]
        kwargs = popen.call_args.kwargs
        assert argv == ["/usr/bin/caffeinate", "-i"]
        assert kwargs["env"] == {"PATH": "/usr/bin:/bin"}
        assert kwargs["stdin"] is subprocess.DEVNULL and kwargs["stdout"] is subprocess.DEVNULL
        assert kwargs["stderr"] is subprocess.DEVNULL

    def test_release_terminates_and_waits_so_no_zombie_is_left(self) -> None:
        process = MagicMock(spec=subprocess.Popen)
        process.poll.return_value = None
        with (
            patch("ibkr_core_mcp.gateway.manager.shutil.which", return_value="/usr/bin/caffeinate"),
            patch("subprocess.Popen", return_value=process),
        ):
            awake = KeepAwake()
            awake.hold()
            awake.release()
            awake.release()  # idempotent
        process.terminate.assert_called_once_with()
        process.wait.assert_called_once_with(timeout=10)
        process.kill.assert_not_called()

    def test_release_kills_a_child_that_ignores_terminate(self) -> None:
        process = MagicMock(spec=subprocess.Popen)
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired("caffeinate", 10), 0]
        with (
            patch("ibkr_core_mcp.gateway.manager.shutil.which", return_value="/usr/bin/caffeinate"),
            patch("subprocess.Popen", return_value=process),
        ):
            awake = KeepAwake()
            awake.hold()
            awake.release()
        process.kill.assert_called_once_with()

    def test_a_dead_child_is_replaced_on_the_next_hold(self) -> None:
        first, second = MagicMock(spec=subprocess.Popen), MagicMock(spec=subprocess.Popen)
        first.poll.return_value = 1  # exited by itself
        second.poll.return_value = None
        with (
            patch("ibkr_core_mcp.gateway.manager.shutil.which", return_value="/usr/bin/caffeinate"),
            patch("subprocess.Popen", side_effect=[first, second]) as popen,
        ):
            awake = KeepAwake()
            awake.hold()
            awake.hold()
        assert popen.call_count == 2

    def test_without_caffeinate_both_are_no_ops_that_log_once_at_debug(self, caplog: pytest.LogCaptureFixture) -> None:
        """Linux and Windows: nothing to hold; one DEBUG line, not one per tick."""
        with (
            patch("ibkr_core_mcp.gateway.manager.shutil.which", return_value=None),
            patch("subprocess.Popen") as popen,
            caplog.at_level(logging.DEBUG, logger="ibkr_core_mcp.gateway.manager"),
        ):
            awake = KeepAwake()
            awake.hold()
            awake.hold()
            awake.release()
        popen.assert_not_called()
        notes = [r for r in caplog.records if "caffeinate" in r.getMessage()]
        assert len(notes) == 1 and notes[0].levelno == logging.DEBUG

    def test_the_context_manager_releases_on_exit(self) -> None:
        process = MagicMock(spec=subprocess.Popen)
        process.poll.return_value = None
        with (
            patch("ibkr_core_mcp.gateway.manager.shutil.which", return_value="/usr/bin/caffeinate"),
            patch("subprocess.Popen", return_value=process),
            KeepAwake() as awake,
        ):
            awake.hold()
        process.terminate.assert_called_once_with()


# ---------------------------------------------------------------------------
# The image's user (the Dockerfile build_image() hands to Docker)
# ---------------------------------------------------------------------------


def _dockerfile_instructions(text: str | None = None) -> list[tuple[str, str]]:
    """The Dockerfile's instructions in order, as (KEYWORD, arguments): comment and blank lines
    dropped, a line ending in a backslash joined to the next, as Docker's parser does. `text` is
    a Dockerfile handed in by a test that plants a fault; without it, the package's own is read."""
    instructions: list[tuple[str, str]] = []
    pending = ""
    for raw in (_DOCKER_DIR / "Dockerfile").read_text().splitlines() if text is None else text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.endswith("\\"):
            pending += line[:-1] + " "
            continue
        keyword, _, arguments = (pending + line).strip().partition(" ")
        instructions.append((keyword.upper(), arguments.strip()))
        pending = ""
    return instructions


def _run_commands(instructions: list[tuple[str, str]]) -> Iterator[list[str]]:
    """Each shell command of every RUN instruction, as words, split at `&&`, `||` and `;`."""
    for keyword, arguments in instructions:
        if keyword == "RUN":
            for command in re.split(r"&&|\|\||;", arguments):
                if words := command.split():
                    yield words


def _option(words: list[str], *names: str) -> str | None:
    """The value after the first of `names` among `words`, or None."""
    return next((value for flag, value in pairwise(words) if flag in names), None)


def _the_image_user() -> str | None:
    """The account the last USER instruction names, without a group, or None when there is none."""
    users = [arguments for keyword, arguments in _dockerfile_instructions() if keyword == "USER"]
    return users[-1].partition(":")[0] if users else None


class TestTheImageUser:
    """The gateway runs as an account of its own, not as root (OWASP Docker Security Cheat Sheet,
    Rule #2: "Configuring the container to use an unprivileged user is the best way to prevent
    privilege escalation attacks"; Docker's build best practices, USER: "Consider an explicit
    UID/GID", https://docs.docker.com/build/building/best-practices/). Set in the Dockerfile, never
    by `-u` in `docker run`: a run option would reach an image built before the change too, whose
    files are root's, where the gateway could create neither its log folder nor Vert.x's file
    cache, and Vert.x 3.5.0 throws "Failed to create cache dir" when it cannot (its `FileResolver`,
    read, not run)."""

    def test_the_last_user_is_not_root_and_comes_before_the_entrypoint(self) -> None:
        instructions = _dockerfile_instructions()
        keywords = [keyword for keyword, _ in instructions]
        assert "ENTRYPOINT" in keywords, keywords
        assert "USER" in keywords, "the Dockerfile sets no USER: every process in the gateway runs as root"
        last_user = len(keywords) - 1 - keywords[::-1].index("USER")
        last_entrypoint = len(keywords) - 1 - keywords[::-1].index("ENTRYPOINT")
        assert last_user < last_entrypoint, "the last USER comes after the ENTRYPOINT"
        assert _the_image_user() not in {"root", "0", ""}, _the_image_user()

    def test_the_user_is_an_account_made_here_with_explicit_ids_neither_root_nor_1000(self) -> None:
        """Explicit, so a rebuild cannot hand the account another number (Docker's note); not 1000,
        which the base image already gives to `ubuntu` (its /etc/passwd, read 2026-12-12)."""
        user = _the_image_user()
        assert user, "the Dockerfile sets no USER"
        commands = list(_run_commands(_dockerfile_instructions()))
        made = [words for words in commands if words[0] == "useradd" and words[-1] == user]
        assert len(made) == 1, f"the account {user!r} is not made once by useradd in this Dockerfile"
        uid, group = _option(made[0], "-u", "--uid"), _option(made[0], "-g", "--gid")
        grouped = [words for words in commands if words[0] == "groupadd" and words[-1] == group]
        assert len(grouped) == 1, f"the account's group {group!r} is not made once by groupadd here"
        gid = _option(grouped[0], "-g", "--gid")
        for name, number in (("uid", uid), ("gid", gid)):
            assert number is not None and number.isdigit(), f"no explicit {name}: {made[0]}, {grouped[0]}"
            assert int(number) not in {0, 1000}, f"{name} {number}"

    def test_the_account_owns_only_the_two_folders_the_gateway_was_measured_writing(self) -> None:
        """`docker diff` on the operator's gateway, 2026-12-12, a container made 2026-11-29 that had
        served logins since: it added `logs/` (IBKR's logback) and `.vertx/` (Vert.x 3.5.0's file
        cache) under the working directory, and wrote in `/tmp`, which the base image already has
        at mode 1777. So the account is handed those two folders and nothing else.

        What this reads, in the `Dockerfile`: the one `chown` names the two folders, with no
        option; the one `chmod` is the scripts' `+x`; `chown`, `chgrp`, `chmod` and `setfacl`
        appear nowhere else in a `RUN` line, after `xargs`, `-exec` or inside `sh -c` included; no
        `RUN` command is `install`, or a `mkdir` given a mode; no `COPY` or `ADD` takes `--chown`
        or `--chmod`. What it cannot read: a script the image runs. Until 2026-12-14 it read only
        the `chown` and `chmod` that begin a command, and a `COPY --chown` passed it (review of
        that day)."""
        instructions = _dockerfile_instructions()
        commands = list(_run_commands(instructions))
        chowns = [words for words in commands if words[0] == "chown"]
        assert len(chowns) == 1, chowns
        flags = [word for word in chowns[0][1:] if word.startswith("-")]
        assert not flags, f"chown takes no option here, a recursive one least of all: {flags}"
        owner, *paths = chowns[0][1:]
        assert owner.partition(":")[0] == _the_image_user(), owner
        assert sorted(paths) == ["api_gateway/.vertx", "api_gateway/logs"], paths
        chmods = [words for words in commands if words[0] == "chmod"]
        assert chmods == [_THE_ONE_CHMOD], chmods
        named = sorted(
            program
            for keyword, arguments in instructions
            if keyword == "RUN"
            for word in arguments.split()
            if (program := word.lstrip("'\"`$(").rpartition("/")[2]) in _OWNER_AND_MODE_PROGRAMS
        )
        assert named == ["chmod", "chown"], f"only the two commands above may change an owner or a mode: {named}"
        assert not [words for words in commands if words[0] == "install"], "install sets an owner and a mode"
        moded = [
            words
            for words in commands
            if words[0] == "mkdir"
            and any(
                word == "--mode" or word.startswith("--mode=") or (word[:1] == "-" and word[1:2] != "-" and "m" in word)
                for word in words[1:]
            )
        ]
        assert not moded, f"a mkdir given a mode: {moded}"
        handed = [
            (keyword, arguments)
            for keyword, arguments in instructions
            if keyword in ("COPY", "ADD") and any(word.startswith(("--chown", "--chmod")) for word in arguments.split())
        ]
        assert not handed, f"COPY and ADD leave their files root's, at their own modes: {handed}"


_THE_ONE_CHMOD = ["chmod", "+x", "/app/run_gateway.sh", "/usr/local/bin/healthcheck.sh"]
"""The scripts' execute bit, which the Dockerfile set before it had a user; it gives no write."""

_OWNER_AND_MODE_PROGRAMS = frozenset({"chown", "chgrp", "chmod", "setfacl"})
"""Programs that change a file's owner, group, mode or access list, looked for anywhere in a `RUN`
line. `install` is not among them: `apt-get install` carries the word; it is refused as a command."""


# ---------------------------------------------------------------------------
# What the base image brings that the gateway never starts
# ---------------------------------------------------------------------------

_THE_BASE_IMAGES_SERVICE_MANAGER = ("/usr/bin/pebble", "/var/lib/pebble")
"""Canonical's Pebble and its state folder, which the Ubuntu 26.04 image carries (read from the
base image's layers, 2026-12-17: the binary is 10,584,224 bytes and no `dpkg` file list holds it)."""


def _without_comment_lines(script: str) -> str:
    """A shell script or a Dockerfile without the lines that are only a comment."""
    return "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))


def _service_manager_problems(dockerfile: str, scripts: dict[str, str]) -> list[str]:
    """What would leave the base image's unused service manager in the gateway image, stop the
    build over it, or have the image start a program its own Dockerfile removes. Only the last
    build stage is read: what an earlier `FROM` begins is not in the image."""
    instructions = _dockerfile_instructions(dockerfile)
    stages = [position for position, (keyword, _) in enumerate(instructions) if keyword == "FROM"]
    instructions = instructions[stages[-1] :] if stages else instructions
    keywords = [keyword for keyword, _ in instructions]
    last_user = len(keywords) - 1 - keywords[::-1].index("USER") if "USER" in keywords else len(keywords)
    problems: list[str] = []
    removed: set[str] = set()
    for position, (keyword, arguments) in enumerate(instructions):
        commands = list(_run_commands([(keyword, arguments)])) if keyword == "RUN" else [arguments.split()]
        for words in commands:
            gone = [word for word in words[1:] if word in _THE_BASE_IMAGES_SERVICE_MANAGER]
            if keyword != "RUN" or words[0] != "rm" or not gone:
                if any("pebble" in word for word in words):
                    problems.append(f"`{keyword} {' '.join(words)}` names pebble, which this Dockerfile removes")
                continue
            removed.update(gone)
            options = "".join(word[1:] for word in words[1:] if word.startswith("-") and not word.startswith("--"))
            if "f" not in options:
                problems.append(f"`{' '.join(words)}` has no -f: the build stops once the base image has no such file")
            if position > last_user:
                problems.append(
                    f"`{' '.join(words)}` comes after the last USER, whose account cannot remove root's file"
                )
    problems += [f"no RUN command removes {path}" for path in _THE_BASE_IMAGES_SERVICE_MANAGER if path not in removed]
    problems += [
        f"{name} names pebble, which the Dockerfile removes"
        for name, script in scripts.items()
        if "pebble" in _without_comment_lines(script)
    ]
    return problems


_AN_IMAGE_WITHOUT_IT = (
    "FROM eclipse-temurin:21\n"
    "# pebble: a comment may name it\n"
    "RUN rm -f /usr/bin/pebble && rm -rf /var/lib/pebble\n"
    "USER ibkrgw\n"
    'ENTRYPOINT ["/app/run_gateway.sh"]\n'
)
_ITS_SCRIPTS = {"run_gateway.sh": "#!/bin/sh\n# pebble: a comment may name it\nsh bin/run.sh root/conf.yaml &\nwait\n"}


class TestTheBaseImagesUnusedServiceManager:
    """The Dockerfile removes a program the base image brings and the gateway never starts.

    Ubuntu builds its 26.04 image with Rockcraft and ships Canonical's service manager in it, outside
    any system package: "it will follow our best practices and ship Pebble inside"; "For the time
    being, Pebble isn't delivered via a deb" (Canonical, https://bugs.launchpad.net/bugs/2153133). So
    `apt-get upgrade` cannot reach it, and the image scan reported it for advisories in the Go
    release it was built with: one rated HIGH on 2026-11-19, six on 2026-12-17. Nothing in the image
    starts it, so it is removed, which NIST SP 800-40 Rev. 4 § 2.1 calls avoiding the risk:
    "eliminating the attack surface, such as by uninstalling the vulnerable software". With the
    line, the scan no longer lists the file at all (CI run 50227721645, 2026-12-17: 28 rows, none
    for the file; run 50193546620, on the same base image, has 29).

    What this reads: the `Dockerfile`'s last build stage and the two scripts the image runs, by the
    two names typed below. What it cannot read: a script added to the image later, and IBKR's
    zip, which the build downloads (searched once, on 2026-12-18: no file of it holds the name, the
    4,879 class files in its 29 jars included), and whether a container made from the image starts,
    which is a look at the gateway."""

    def test_it_is_removed_as_root_and_nothing_the_image_runs_names_it(self) -> None:
        scripts = {name: (_DOCKER_DIR / name).read_text() for name in ("run_gateway.sh", "healthcheck.sh")}
        assert "bin/run.sh" in _without_comment_lines(scripts["run_gateway.sh"]), "the entry script was not read"
        assert _service_manager_problems((_DOCKER_DIR / "Dockerfile").read_text(), scripts) == []

    def test_the_check_accepts_an_image_that_removes_it(self) -> None:
        assert _service_manager_problems(_AN_IMAGE_WITHOUT_IT, _ITS_SCRIPTS) == []

    @pytest.mark.parametrize(
        ("dockerfile", "scripts", "expected"),
        [
            (
                _AN_IMAGE_WITHOUT_IT.replace("RUN rm -f /usr/bin/pebble && rm -rf /var/lib/pebble\n", ""),
                _ITS_SCRIPTS,
                "no RUN command removes /usr/bin/pebble",
            ),
            (
                _AN_IMAGE_WITHOUT_IT.replace(" && rm -rf /var/lib/pebble", ""),
                _ITS_SCRIPTS,
                "no RUN command removes /var/lib/pebble",
            ),
            (_AN_IMAGE_WITHOUT_IT.replace("rm -f /usr/bin/pebble", "rm /usr/bin/pebble"), _ITS_SCRIPTS, "has no -f"),
            (
                _AN_IMAGE_WITHOUT_IT.replace(
                    "RUN rm -f /usr/bin/pebble && rm -rf /var/lib/pebble\nUSER ibkrgw\n",
                    "USER ibkrgw\nRUN rm -f /usr/bin/pebble && rm -rf /var/lib/pebble\n",
                ),
                _ITS_SCRIPTS,
                "comes after the last USER",
            ),
            (
                _AN_IMAGE_WITHOUT_IT.replace('["/app/run_gateway.sh"]', '["/usr/bin/pebble", "run"]'),
                _ITS_SCRIPTS,
                "`ENTRYPOINT",
            ),
            (_AN_IMAGE_WITHOUT_IT + "RUN pebble version\n", _ITS_SCRIPTS, "`RUN pebble version` names pebble"),
            (
                _AN_IMAGE_WITHOUT_IT,
                {"run_gateway.sh": _ITS_SCRIPTS["run_gateway.sh"] + "pebble run &\n"},
                "run_gateway.sh names pebble",
            ),
            # The three below came from the review of 2026-12-18. A removal in an earlier build
            # stage leaves the file in the final image:
            (
                "FROM eclipse-temurin:21 AS first\nRUN rm -f /usr/bin/pebble && rm -rf /var/lib/pebble\n"
                + _AN_IMAGE_WITHOUT_IT.replace("RUN rm -f /usr/bin/pebble && rm -rf /var/lib/pebble\n", ""),
                _ITS_SCRIPTS,
                "no RUN command removes /usr/bin/pebble",
            ),
            # a command that names the two paths and is not `rm` removes nothing:
            (
                _AN_IMAGE_WITHOUT_IT.replace(
                    "RUN rm -f /usr/bin/pebble && rm -rf /var/lib/pebble\n", "RUN ls /usr/bin/pebble /var/lib/pebble\n"
                ),
                _ITS_SCRIPTS,
                "no RUN command removes /usr/bin/pebble",
            ),
            # and Ubuntu's archive holds another package of that name, which writes the same path:
            (
                _AN_IMAGE_WITHOUT_IT.replace("USER ibkrgw\n", "RUN apt-get install -y pebble\nUSER ibkrgw\n"),
                _ITS_SCRIPTS,
                "`RUN apt-get install -y pebble` names pebble",
            ),
        ],
    )
    def test_the_check_reports_what_would_undo_it(
        self, dockerfile: str, scripts: dict[str, str], expected: str
    ) -> None:
        problems = _service_manager_problems(dockerfile, scripts)
        assert any(expected in problem for problem in problems), problems
