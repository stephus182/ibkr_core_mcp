"""SECURITY.md's control inventory must match the code it describes.

**This is a documentation-accuracy check, not one of the twelve invariants.** The invariants
are listed in SECURITY.md § Security Regression Suite; nothing here adds to that list. It
exists because a *stale copy of a control* is its own failure mode, and this repository has
now produced that failure three times: the per-endpoint rate-limit table (API-03), the
Wilder seeding described in prose beside code that did something else, and this one.

The finding (DOCA-01, 2026-09-16): SECURITY.md printed the order-id mitigation as

    _ORDER_ID_RE = re.compile(r"^\\d+$")

while `client.py` had `r"^[0-9]+$"`. The two are not equivalent. Python's `\\d` matches any
Unicode decimal digit and `int()` accepts them, so `\\d+` admits Arabic-Indic "١٢٣" (int
reads 123) and the mixed "1٢2" (int reads **122** — a different order id than the string
appears to name). The documented mitigation was therefore weaker than the implemented one,
and a reader copying it would have reintroduced the gap that audit 2026-07-11 H-2 closed —
a gap whose fix that same file records further down.
"""

import os
import pathlib
import re
import subprocess
import sys

import pytest

pytestmark = pytest.mark.security

_RE_DEFINITION = re.compile(r"^(_\w+_RE)\s*=\s*re\.compile\((r?[\"'].*?[\"'])\)", re.M)
_ROOT = pathlib.Path(__file__).resolve().parents[2]


def _documented_identifier_regexes() -> dict[str, str]:
    """The regexes SECURITY.md presents as the current path-traversal mitigation.

    Read from the fenced block that follows the confused-deputy bullet, and deliberately
    NOT from the whole file: the audit log at the end quotes historical values on purpose,
    and rewriting a record of what happened would be worse than the drift this guards.
    """
    text = (_ROOT / "SECURITY.md").read_text()
    marker = "_ACCOUNT_ID_RE"
    assert marker in text, "SECURITY.md no longer shows the identifier regexes at all"
    block = marker + text.split(marker, 1)[1].split("```", 1)[0]
    return dict(_RE_DEFINITION.findall(block))


def _implemented_identifier_regexes() -> dict[str, str]:
    """Every `_*_RE` actually compiled in client.py."""
    return dict(_RE_DEFINITION.findall((_ROOT / "ibkr_core_mcp" / "client.py").read_text()))


def test_security_md_quotes_the_identifier_regexes_verbatim():
    """Each documented regex must be character-for-character what the code compiles."""
    documented = _documented_identifier_regexes()
    implemented = _implemented_identifier_regexes()

    assert documented, "no regexes parsed out of SECURITY.md — the check would be vacuous"

    for name, shown in documented.items():
        assert name in implemented, f"SECURITY.md documents {name}, which client.py no longer defines"
        assert shown == implemented[name], (
            f"SECURITY.md shows {name} = {shown} but client.py compiles {implemented[name]}. "
            "A documented mitigation that differs from the implemented one is a trap for "
            "whoever copies it."
        )


def test_every_implemented_identifier_regex_is_documented():
    """The other direction: a new path-interpolated identifier must not be added to the
    code and left out of the control inventory, which would make the inventory read as
    complete while it is not."""
    documented = _documented_identifier_regexes()
    implemented = _implemented_identifier_regexes()

    missing = sorted(set(implemented) - set(documented))
    assert not missing, f"client.py compiles {missing}, absent from SECURITY.md's mitigation block"


def test_the_documented_numeric_regex_rejects_unicode_digits():
    """States the property the character class exists for, rather than only comparing
    strings — so this still means something if the spelling changes.

    Read `_NUMERIC_PATH_SEGMENT_RE`, the one numeric rule: it was `_ORDER_ID_RE` until
    2026-09-17, when a byte-identical second regex under this name was found beside it
    (SEC-R7) and the two were merged under the more general name.
    """
    documented = _documented_identifier_regexes()
    numeric = re.compile(documented["_NUMERIC_PATH_SEGMENT_RE"].lstrip("r").strip("\"'"))

    assert numeric.match("123"), "ASCII digits must be accepted"
    for unicode_digits in ("١٢٣", "१२३", "1٢2"):
        assert int(unicode_digits) is not None, "int() accepts these, which is the danger"
        assert not numeric.match(unicode_digits), (
            f"the documented regex admits {unicode_digits!r}, which int() silently converts"
        )


def test_no_two_identifier_regexes_compile_the_same_pattern():
    """SEC-R7. `client.py` compiled `_ORDER_ID_RE` and `_NUMERIC_PATH_SEGMENT_RE` as the same
    `^[0-9]+$`, six lines apart, each behind its own validator with its own message — one
    rule in two places, which is how a fix reaches one copy and not the other (DOCA-01 was
    this file's own instance). A rule that exists once cannot drift from itself."""
    implemented = _implemented_identifier_regexes()
    by_pattern: dict[str, list[str]] = {}
    for name, pattern in implemented.items():
        by_pattern.setdefault(pattern, []).append(name)
    duplicates = {pattern: names for pattern, names in by_pattern.items() if len(names) > 1}

    assert len(implemented) >= 3, f"only {len(implemented)} regexes parsed — the check would be vacuous"
    assert not duplicates, f"one rule compiled under several names in client.py: {duplicates}"


def test_every_numeric_path_validator_shares_the_one_rule():
    """The other half of SEC-R7: the four validators of a numeric path segment all go
    through `_require_numeric`, so the regex and the message exist once. Asserted by name,
    so a new numeric validator with its own inline regex is reported rather than tolerated."""
    from tests.security.structural import functions_calling

    source = (_ROOT / "ibkr_core_mcp" / "client.py").read_text()
    sharing = functions_calling(source, "_require_numeric")
    expected = {"_validate_order_id", "_validate_conid", "_validate_page", "_validate_notification_id"}

    assert expected <= sharing, f"numeric validators not routed through _require_numeric: {sorted(expected - sharing)}"


def test_every_security_test_file_appears_in_the_suite_inventory():
    """SECURITY.md's suite table must list every file that runs under `-m security`.

    The table reads as the inventory of this suite, so a file missing from it makes the
    inventory look complete while it is not — the same defect as invariant 9 being listed
    in the constitution with no test behind it (SEC-04). This file was itself the missing
    one: it was added during the 2026-09-16 audit and left out of the table it exists to
    police, which is how it got written. Both of pytest's default file-name patterns are read,
    `test_*.py` and `*_test.py`: pytest collects both, so `-m security` runs both.
    """
    table = (_ROOT / "SECURITY.md").read_text().split("## Security Regression Suite")[1]
    documented = set(re.findall(r"^\| `(test_\w+\.py|\w+_test\.py)`", table, re.M))
    here = _ROOT / "tests" / "security"
    on_disk = {p.name for p in (*here.glob("test_*.py"), *here.glob("*_test.py"))}

    assert on_disk, "no security test files found — the check would be vacuous"
    assert on_disk - documented == set(), (
        f"security tests missing from SECURITY.md's suite table: {sorted(on_disk - documented)}"
    )
    assert documented - on_disk == set(), (
        f"SECURITY.md lists suite files that do not exist: {sorted(documented - on_disk)}"
    )


def test_the_documented_0600_token_write_lives_where_security_md_says():
    """`SECURITY.md` § OAuth Token File Permissions quotes the `os.open(..., 0o600)` +
    `os.chmod` sequence and names where it lives. That claim had drifted in both
    directions: `cache.GDriveCache._get_service` was still named after it had been
    refactored to delegate, and `web_scraper.WebDocsStore._get_service` was named
    correctly — because it held a third independent copy of the OAuth dance, which is
    exactly what let `b1a4efb`'s `RefreshError` fix reach two call sites out of three
    (WEB-03).

    The control is now in one place. This test fails if a second copy appears, or if the
    one copy moves without the document following it.
    """
    sequence = "os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600"
    package = _ROOT / "ibkr_core_mcp"
    holders = sorted(p.name for p in package.rglob("*.py") if sequence in p.read_text())

    # Three files, three writers, each its own control — this test found the second one itself
    # when a first version asserted a single holder and failed, and the third arrived with the
    # gateway session owner (register F45, step 2).
    #   gdrive_auth.py  the Google Drive OAuth refresh token (this section)
    #   mcp_server.py   the per-launch SSE bearer token (§ Transport Security), whose own
    #                   comment cites gdrive_auth for the same O_CREAT/chmod reasoning
    #   session.py      the gateway suspend lock (§ Session Security; condition E) — not a
    #                   secret but a flag beside the trade store, private because that
    #                   directory is; a 0700 directory is created for it when none exists
    assert holders == ["gdrive_auth.py", "mcp_server.py", "session.py"], f"the 0600 write now lives in {holders}"

    # The property that matters for the Drive token: ONE implementation, and neither of the
    # two consumers carries a copy. Both did once; the copy in web_scraper.py is what missed
    # b1a4efb's RefreshError fix. Since 2026-11-30 the two delegate through
    # `require_credentials`, which wraps `load_or_refresh_credentials` and raises where they
    # used to start a sign-in; neither calls the token write at all now, only the sign-in
    # command and a refresh do (`test_drive_sign_in.py`).
    for consumer in ("cache.py", "web_scraper.py"):
        assert sequence not in (package / consumer).read_text(), f"{consumer} has its own copy of the token write again"
        assert "require_credentials" in (package / consumer).read_text(), (
            f"{consumer} no longer delegates to gdrive_auth"
        )
        assert "persist_credentials" not in (package / consumer).read_text(), f"{consumer} writes a token again"

    security_md = (_ROOT / "SECURITY.md").read_text()
    section = security_md[security_md.index("### OAuth Token File Permissions") :][:2000]
    assert "gdrive_auth.persist_credentials" in section
    assert "the one place it exists" in section, "the document no longer claims a single holder"


def test_the_architecture_doc_states_the_real_number_of_secret_shapes():
    """A count in a document beside a table in code: it read 14 against a real 13.

    Nobody had checked it, and SEC-06 then moved the real figure to 18 — so the doc was
    wrong before the change and would have stayed wrong after it. The same shape as the
    live-suite size (DOCA-R2) and the coverage headline (DOCB-R1): a number a human must
    remember to update is a number that will be wrong.
    """
    import re

    from .test_error_redaction import SECRETS

    doc = (_ROOT / "docs" / "security-architecture.md").read_text()
    claimed = {int(n) for n in re.findall(r"(\d+) secret shapes", doc)}
    assert claimed, "the architecture doc no longer states a secret-shape count; update or remove this guard"
    assert claimed == {len(SECRETS)}, f"the doc claims {claimed} secret shapes; the table holds {len(SECRETS)}"


# Ungated writes that are POST-as-query: IBKR takes a request body for them because the
# query has parameters, and they change nothing on its servers. Exempt by name with the
# reason written down, the way `test_order_write_boundary.PRE_GATE_EXEMPT` is — an unnamed
# exemption is how an inventory comes to look complete while it is not (SEC-12, SEC-R2).
_POST_AS_QUERY = {
    "get_contract_rules": "POST /iserver/contract/rules — reads order rules for a conid",
    "get_pa_periods_raw": "POST /pa/performance — the unparsed form of get_pa_periods",
    "get_portfolio_allocation": "POST /portfolio/allocation — reads a breakdown for given accounts",
    "run_iserver_scanner": "POST /iserver/scanner/run — runs a market scan, stores nothing",
}

_GATED_ORDER_WRITES = frozenset(
    {
        "place_order",
        "place_order_and_confirm",
        "modify_order",
        "modify_order_and_confirm",
        "cancel_order",
        "reply_order",
        # A bracket write: one POST of an ARRAY of tickets, behind one Touch ID scoped to the
        # whole array and one Gate 2 showing every leg. It is listed here rather than left to
        # the inventory clause below — that clause is for UNGATED mutations, and passing by
        # being mentioned somewhere in SECURITY.md would be a weaker claim than being known
        # to be gated (claudia_ui gap #36, 2026-09-21).
        "place_bracket_and_confirm",
        # One child to a working order, through the same array endpoint (2026-10-17).
        "attach_order_and_confirm",
    }
)


def _client_write_methods() -> dict[str, list[str]]:
    """Every public `IBKRClient` method that issues a non-GET request.

    Both spellings count. There is no `_delete` helper, so `cancel_order` and
    `delete_watchlist` call `self._session.delete(...)` directly — a first version of this
    probe looked only for `_post`/`_put`/`_delete` helpers and silently missed four methods,
    including a gated one. A probe that cannot see a whole spelling is the defect this file
    exists to catch.
    """
    import ast

    source = (_ROOT / "ibkr_core_mcp" / "client.py").read_text()
    writes: dict[str, list[str]] = {}
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.FunctionDef) or node.name.startswith("_"):
            continue
        verbs = set()
        for sub in ast.walk(node):
            if not isinstance(sub, ast.Call) or not isinstance(sub.func, ast.Attribute):
                continue
            func = sub.func
            if func.attr in {"_post", "_put"}:
                verbs.add(func.attr)
            elif (
                func.attr in {"post", "put", "delete", "patch"}
                and isinstance(func.value, ast.Attribute)
                and func.value.attr == "_session"
            ):
                verbs.add(f"session.{func.attr}")
        if verbs:
            writes[node.name] = sorted(verbs)
    return writes


def test_every_client_write_is_gated_or_named_in_the_inventory():
    """SEC-R2. SECURITY.md's ungated-mutations table listed three of nine.

    None of the missing ones was reachable from the model layer — measured — so the boundary
    held and the *inventory* did not. That is exactly SEC-12's shape one level up: a control
    inventory with a gap reads as complete, and the next reader trusts it.
    """
    inventory = (_ROOT / "SECURITY.md").read_text()
    writes = _client_write_methods()
    assert len(writes) >= 20, f"the write probe found only {len(writes)} methods — it has stopped seeing a spelling"

    unlisted = [
        name
        for name in sorted(writes)
        if name not in _GATED_ORDER_WRITES and name not in _POST_AS_QUERY and f"`{name}`" not in inventory
    ]
    assert not unlisted, (
        f"these client methods write to IBKR but appear nowhere in SECURITY.md: {unlisted}. "
        "Add each to the ungated-mutations table, or to _POST_AS_QUERY with its reason."
    )


def test_the_write_probe_sees_both_spellings():
    """Vacuity guard: the probe must find the gated writes, including the session form."""
    writes = _client_write_methods()
    assert "place_order" in writes and writes["place_order"] == ["_post"]
    assert "cancel_order" in writes and writes["cancel_order"] == ["session.delete"]
    assert "mark_notification_read" in writes and writes["mark_notification_read"] == ["_put"]


_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9}


def _collapse_home_call_sites() -> dict[str, int]:
    """Every call to `collapse_home` in the package, by file."""
    import ast

    sites: dict[str, int] = {}
    for source_file in sorted((_ROOT / "ibkr_core_mcp").rglob("*.py")):
        calls = 0
        for node in ast.walk(ast.parse(source_file.read_text())):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
            if name == "collapse_home":
                calls += 1
        if calls:
            sites[source_file.name] = calls
    return sites


def test_security_md_states_the_real_number_of_collapse_home_surfaces():
    """SEC-10: `collapse_home` is an inventory of call sites, not a filter, so the inventory
    is the control — and an inventory nobody counts is how this one came to be wrong.

    The function's docstring said it covered "the model or a log"; two log lines wrote the
    absolute path anyway, and the finding named only one of them. A number a human must
    remember to update is a number that will be wrong (DOCA-R2, DOCB-R1, the secret-shape
    count) — so this reads both sides and compares them.
    """
    sites = _collapse_home_call_sites()
    assert sites, "no collapse_home calls found at all — the check would be vacuous"

    text = (_ROOT / "SECURITY.md").read_text()
    stated = re.findall(r"\*\*(\w+) surfaces call it\*\*", text)
    assert len(stated) == 1, f"SECURITY.md states the collapse_home surface count {len(stated)} times, expected once"
    claimed = _NUMBER_WORDS[stated[0].lower()]

    assert claimed == sum(sites.values()), (
        f"SECURITY.md says {stated[0]} surfaces call collapse_home; the package has "
        f"{sum(sites.values())}: {sites}. Add the new one to the inventory and give it a "
        "canary in test_error_redaction.py, or the inventory reads as complete while it is not."
    )


def test_security_md_states_the_tool_call_limit_the_code_enforces():
    """SECURITY.md § Rate Limiting and Retry Safety states how many tool calls a minute a toolkit
    admits (the operator's decision of 2026-12-01: explicit, and easy to change). The constant in
    `rate_limiter` is the one place to change it, and this reads both sides, so changing one
    without the other fails here, the same shape as the `collapse_home` count above."""
    from ibkr_core_mcp.rate_limiter import TOOL_CALL_LIMIT, TOOL_CALL_WINDOW_S

    text = (_ROOT / "SECURITY.md").read_text()
    stated = re.findall(r"\*\*(\d+) tool calls a minute\*\*", text)
    assert len(stated) == 1, f"SECURITY.md states the tool-call limit {len(stated)} times, expected once"
    assert TOOL_CALL_WINDOW_S == 60.0, "SECURITY.md says 'a minute': change its sentence with the window"
    assert int(stated[0]) == TOOL_CALL_LIMIT, (
        f"SECURITY.md says {stated[0]} tool calls a minute; rate_limiter.TOOL_CALL_LIMIT is "
        f"{TOOL_CALL_LIMIT}. Change both in one commit."
    )


def test_security_md_names_the_label_a_reused_gateway_container_is_judged_by():
    """SECURITY.md says a gateway container is reused only when it was made with today's run
    options — the loopback-only publish among them — recorded under a label (register F43).
    The label it names must be the one `start()` writes, or the documented control is a stale
    copy: the failure mode this module exists for."""
    from ibkr_core_mcp.gateway.manager import _RUN_OPTIONS_LABEL

    assert f"`{_RUN_OPTIONS_LABEL}`" in (_ROOT / "SECURITY.md").read_text()


# ── The gateway's CORS origin is its own, not IBKR's wildcard (MCP security checklist 5.4, 2026-11-09) ──

_CONF_YAML = _ROOT / "ibkr_core_mcp" / "gateway" / "conf.yaml"


def _cors_block() -> dict[str, str]:
    """The `cors:` mapping of the gateway's `conf.yaml`, read without a YAML parser: the file
    is IBKR's flat template, and PyYAML is not a dependency of this package."""
    block: dict[str, str] = {}
    inside = False
    for line in _CONF_YAML.read_text(encoding="utf-8").splitlines():
        if not inside:
            inside = line.strip() == "cors:"
            continue
        if not line.startswith((" ", "\t")):
            break
        key, _, value = line.strip().partition(":")
        block[key.strip()] = value.strip().strip('"')
    return block


def test_the_gateway_cors_origin_is_the_gateways_own_and_security_md_quotes_it():
    """IBKR ships `cors.origin.allowed: "*"` and this package kept it until 2026-11-09, mitigated
    by `allowCredentials: false` alone. Every client here is a process that sends no `Origin`,
    and the login page is served by the gateway itself — same-origin, outside CORS — so the only
    cross-origin browser requester is one this package does not want. The origin is the gateway's
    own loopback URL, credentials stay off, and `SECURITY.md`'s conf.yaml table quotes the same
    value, so the two cannot drift apart silently."""
    from ibkr_core_mcp.config import is_loopback_url

    cors = _cors_block()
    origin = cors["origin.allowed"]
    assert origin != "*", "the gateway's CORS origin is IBKR's wildcard again"
    assert origin.startswith("https://") and is_loopback_url(origin), origin
    assert cors["allowCredentials"] == "false"
    security_md = (_ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert f'| `cors.origin.allowed` | `"{origin}"` |' in security_md, (
        "SECURITY.md's conf.yaml table does not quote the origin conf.yaml carries"
    )


def test_minus_m_security_selects_every_test_under_tests_security(monkeypatch):
    """`pytest -m security` is the security regression suite (`CLAUDE.md`, `SECURITY.md` § Security
    Regression Suite): a test under `tests/security/` that it does not select runs in the unit suite
    or the live one and not in that one. `test_no_human_reached.py` was such a file from the day it was written until
    the human-gate guard's stand-ins were moved out of the conftest, and nothing noticed. Measured,
    not read: `tests/security/` is collected twice in a child pytest, whole and with
    `-m security`, and the first may hold no test the second lacks, integration tests included. A reading of each file's
    `pytestmark`, which this replaced, passed a file that set it to `[]` after the mark and refused
    one that annotated it. The child gets this process's environment without its `PYTEST_`
    variables: a `PYTEST_ADDOPTS` in a developer's shell, a `-k` say, would narrow both collections
    alike and hide the very file this looks for. The test sets one that would hide every test, so a
    child that inherited it would fail here.
    """
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k a_name_no_test_has")
    child_env = {name: value for name, value in os.environ.items() if not name.startswith("PYTEST_")}

    def collected(*selection: str) -> set[str]:
        args = ["--collect-only", "-q", "-p", "no:cacheprovider", *selection, "tests/security"]
        done = subprocess.run(
            [sys.executable, "-B", "-m", "pytest", *args],
            cwd=_ROOT,
            env=child_env,
            capture_output=True,
            text=True,
            timeout=120,  # under pytest-timeout's 300 s (pyproject.toml): this one names the command
            check=False,
        )
        assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
        return {line for line in done.stdout.splitlines() if line.startswith("tests/security/") and "::" in line}

    whole = collected()
    security = collected("-m", "security")
    assert len(whole) >= 300, f"only {len(whole)} tests collected under tests/security/: the collection is broken"
    assert sorted({node.split("::")[0] for node in whole - security}) == []
