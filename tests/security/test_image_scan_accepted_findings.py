"""The gateway image scan's accepted findings each carry a reason, and the job checks the build.

**A CI- and documentation-accuracy check, not one of the security invariants.** The invariants
are listed in SECURITY.md § Security Regression Suite; nothing here adds to that list.

Why it exists (2026-11-29). The `gateway-image-scan` job was red on every run from its first:
85 findings, every one in a library jar IBKR ships inside its Client Portal Gateway zip. IBKR has
published no build since 2023-04-24 and this package cannot patch IBKR's jars, so each finding was
read against its advisory and against the gateway's own class files and configuration, and the
accepted ones are listed, one id a line under its reason, in `security/trivy-ignores.txt`. The
job reads that list, so a finding that is *not* listed stops it, and it checks IBKR's zip against
`security/gateway-zip.sha256`, so a new build from IBKR stops it too. Neither needs a date.

That arrangement can be undone quietly in four ways, and each is held here:

* an id is listed with no reason, or twice, or with an expiry date nobody decided;
* the job stops reading the list, or stops checking the build the list was made for;
* the job stops failing a run: the scan step no longer exits 1 on a finding, or the job or one
  of its steps is `continue-on-error`. The job was that until 2026-11-29, informational on
  purpose until a green run and a red one had been seen, and in the red one (run 46343105597) the
  job failed and the run still concluded "success";
* the gateway's listener stops being TLS, or stops being started by IBKR's own script. Five of the
  accepted findings are in netty's HTTP/2 codec, one of them on CISA's list of exploited
  vulnerabilities, and they are accepted because Vert.x 3.5.0 speaks HTTP/2 on a TLS listener only
  where ALPN is switched on; on a cleartext listener it takes HTTP/2 without it, and three of the
  five would then need nothing more. Three more are in netty's DNS code, which Vert.x reaches only
  through the resolver that IBKR's launch script switches off.

Every rule has a control beside it: a list, a job or a configuration that breaks the rule on
purpose and must be reported. Without them a reader that reported nothing would pass.

Sources for the practice: OWASP's Vulnerable Dependency Management Cheat Sheet ("the ignore scope
for this dependency must only cover the CVE related to the vulnerability",
https://cheatsheetseries.owasp.org/cheatsheets/Vulnerable_Dependency_Management_Cheat_Sheet.html);
NIST SP 800-218 RV.2.1 and RV.2.2 ("Analyze each vulnerability", then a recorded risk response);
trivy's own format, a `#` line with the reason and then the id
(https://trivy.dev/docs/v0.70/guide/configuration/filtering/).
"""

import pathlib
import re

import pytest

pytestmark = pytest.mark.security

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_LIST = _ROOT / "security" / "trivy-ignores.txt"
_CHECKSUM = _ROOT / "security" / "gateway-zip.sha256"
_GATEWAY = _ROOT / "ibkr_core_mcp" / "gateway"

_ID = re.compile(r"CVE-\d{4}-\d{4,}|GHSA(?:-[0-9a-z]{4}){3}")
_RULER = re.compile(r"^#\s*-{3,}")
_ZIP_URL = re.compile(r"https://\S+/clientportal\.gw\.zip")
_LENIENT = re.compile(r"^\s*(?:-\s+)?continue-on-error:\s*(.*?)\s*$", re.M)


def _read_list(text):
    """Return the ids a list accepts, and everything that is wrong with it.

    A block is the lines between two blank lines. The scanner's documented plain format is a
    `#` line and then the id on a line of its own, so a reason is a comment line of the same
    block that says something: a ruler (`# ---- A1 ----`) names a group and is not a reason.
    """
    ids, problems = [], []
    reason_in_block = False
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            reason_in_block = False
        elif line.startswith("#"):
            if not _RULER.match(line) and len(line.lstrip("# ").split()) >= 3:
                reason_in_block = True
        elif _ID.fullmatch(line):
            if not reason_in_block:
                problems.append(f"line {number}: {line} has no reason above it")
            if line in ids:
                problems.append(f"line {number}: {line} is listed twice")
            ids.append(line)
        else:
            problems.append(f"line {number}: neither a comment nor one id on a line of its own: {line!r}")
    return ids, problems


def _without_comments(text):
    lines = [re.sub(r"\s+#.*$", "", line) for line in text.splitlines()]
    return "\n".join(line for line in lines if line.strip() and not line.strip().startswith("#"))


def _scan_job(ci):
    """The `gateway-image-scan` job of a workflow, without its comments."""
    block = re.search(r"^  gateway-image-scan:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)", ci, re.M | re.S)
    assert block, "the workflow has no `gateway-image-scan` job; update or remove this guard"
    return _without_comments(block.group(1))


def _job_problems(job, dockerfile, checksum, accepted):
    """What stops the job from holding the list to the build it was made for, or from failing a run."""
    problems = []
    if not re.search(r"^\s*exit-code:\s*[\"']?1[\"']?\s*$", job, re.M):
        problems.append("the scan step does not fail on a finding (`exit-code` is not 1), so nothing is refused")
    if any(value.strip("\"'") != "false" for value in _LENIENT.findall(job)):
        problems.append("the job or a step is `continue-on-error`, so a failing scan would not fail the run")
    if not re.search(r"^\s*trivyignores:\s*[\"']?security/trivy-ignores\.txt[\"']?\s*$", job, re.M):
        problems.append("the scan does not read security/trivy-ignores.txt, so nothing is accepted by name")
    if "sha256sum -c security/gateway-zip.sha256" not in job:
        problems.append("the job does not check IBKR's zip against the recorded checksum")
    built_from = _ZIP_URL.search(dockerfile)
    if not built_from or built_from.group(0) not in job:
        problems.append("the job does not fetch the file the image is built from")
    recorded = re.fullmatch(r"([0-9a-f]{64})  clientportal\.gw\.zip\n", checksum)
    if not recorded:
        problems.append("the checksum file is not one `sha256sum -c` line for clientportal.gw.zip")
    elif recorded.group(1) not in accepted:
        problems.append("the list does not name the build the checksum records")
    return problems


def _listener_problems(conf, launch_script):
    """What in the gateway's own settings would take the ground from under an accepted finding."""
    problems = []
    if not re.search(r"^listenSsl:\s*true\s*$", conf, re.M):
        problems.append("the listener is not TLS: on a cleartext listener Vert.x 3.5.0 takes HTTP/2")
    if "bin/run.sh" not in _without_comments(launch_script):
        problems.append("the gateway is not started through IBKR's bin/run.sh, which switches the DNS resolver off")
    return problems


# ---------------------------------------------------------------------------
# The list
# ---------------------------------------------------------------------------


def test_every_accepted_finding_is_listed_once_under_its_reason():
    ids, problems = _read_list(_LIST.read_text())

    assert ids, "the list accepts nothing — this check would be vacuous"
    assert not problems, "security/trivy-ignores.txt: " + "; ".join(problems)


@pytest.mark.parametrize(
    ("planted", "expected"),
    [
        ("CVE-2020-0001\n", "has no reason above it"),
        ("# ---- A1 a group's name ----\nCVE-2020-0001\n", "has no reason above it"),
        ("# Needs a feature that is off.\n\nCVE-2020-0001\n", "has no reason above it"),
        ("# Needs a feature that is off.\nCVE-2020-0001\nCVE-2020-0001\n", "is listed twice"),
        ("# Accept the risk for a while.\nCVE-2020-0001 exp:2027-01-01\n", "neither a comment nor one id"),
        ("# Needs a feature that is off.\nCVE-2020-0001  # and a second thought\n", "neither a comment nor one id"),
    ],
)
def test_the_reader_reports_a_list_that_breaks_a_rule(planted, expected):
    _, problems = _read_list(planted)

    assert any(expected in problem for problem in problems), f"not reported: {expected!r} in {planted!r}"


def test_the_reader_accepts_a_list_in_the_documented_form():
    ids, problems = _read_list(
        "# ---- A1 a group's name ----\n# Needs a feature that is off.\nCVE-2020-0001\nGHSA-abcd-1234-wxyz\n"
    )

    assert (ids, problems) == (["CVE-2020-0001", "GHSA-abcd-1234-wxyz"], [])


# ---------------------------------------------------------------------------
# The job that reads it
# ---------------------------------------------------------------------------

_GOOD_SHA = "ab" * 32
_GOOD_JOB = (
    "    steps:\n"
    "      - run: docker build -t image ibkr_core_mcp/gateway\n"
    "      - uses: aquasecurity/trivy-action@v0\n"
    "        with:\n"
    '          exit-code: "1"\n'
    "          trivyignores: security/trivy-ignores.txt\n"
    "      - run: |\n"
    "          curl -sSfLO https://example.invalid/portal/clientportal.gw.zip\n"
    "          sha256sum -c security/gateway-zip.sha256\n"
)
_GOOD_DOCKERFILE = "RUN curl -O https://example.invalid/portal/clientportal.gw.zip\n"
_GOOD_CHECKSUM = f"{_GOOD_SHA}  clientportal.gw.zip\n"
_GOOD_LIST = f"# Placed for the build with this sha256:\n#   {_GOOD_SHA}\n"


def test_the_scan_job_reads_the_list_and_checks_the_build_it_was_made_for():
    job = _scan_job((_ROOT / ".github" / "workflows" / "ci.yml").read_text())
    problems = _job_problems(job, (_GATEWAY / "Dockerfile").read_text(), _CHECKSUM.read_text(), _LIST.read_text())

    assert not problems, "the gateway-image-scan job: " + "; ".join(problems)


@pytest.mark.parametrize("first_line", ["", "    continue-on-error: false\n", "    # continue-on-error: true\n"])
def test_the_job_check_accepts_a_job_that_does_all_of_it(first_line):
    job = _without_comments(first_line + _GOOD_JOB)

    assert _job_problems(job, _GOOD_DOCKERFILE, _GOOD_CHECKSUM, _GOOD_LIST) == []


@pytest.mark.parametrize(
    ("job", "dockerfile", "checksum", "accepted", "expected"),
    [
        (
            _GOOD_JOB.replace("trivyignores:", "skip-dirs:"),
            _GOOD_DOCKERFILE,
            _GOOD_CHECKSUM,
            _GOOD_LIST,
            "does not read",
        ),
        (
            _GOOD_JOB.replace("trivyignores: security", "# trivyignores: security"),
            _GOOD_DOCKERFILE,
            _GOOD_CHECKSUM,
            _GOOD_LIST,
            "does not read",
        ),
        (
            _GOOD_JOB.replace("sha256sum -c", "sha256sum"),
            _GOOD_DOCKERFILE,
            _GOOD_CHECKSUM,
            _GOOD_LIST,
            "does not check",
        ),
        (_GOOD_JOB, _GOOD_DOCKERFILE.replace("portal/", "other/"), _GOOD_CHECKSUM, _GOOD_LIST, "does not fetch"),
        (_GOOD_JOB, _GOOD_DOCKERFILE, _GOOD_SHA + "\n", _GOOD_LIST, "not one `sha256sum -c` line"),
        (_GOOD_JOB, _GOOD_DOCKERFILE, _GOOD_CHECKSUM, "# Placed for some other build.\n", "does not name the build"),
        (
            _GOOD_JOB.replace('exit-code: "1"', 'exit-code: "0"'),
            _GOOD_DOCKERFILE,
            _GOOD_CHECKSUM,
            _GOOD_LIST,
            "does not fail on a finding",
        ),
        (
            _GOOD_JOB.replace('          exit-code: "1"\n', ""),
            _GOOD_DOCKERFILE,
            _GOOD_CHECKSUM,
            _GOOD_LIST,
            "does not fail on a finding",
        ),
        (
            "    continue-on-error: true\n" + _GOOD_JOB,
            _GOOD_DOCKERFILE,
            _GOOD_CHECKSUM,
            _GOOD_LIST,
            "would not fail the run",
        ),
        (
            _GOOD_JOB.replace("        with:\n", "        continue-on-error: true\n        with:\n"),
            _GOOD_DOCKERFILE,
            _GOOD_CHECKSUM,
            _GOOD_LIST,
            "would not fail the run",
        ),
        (
            "    continue-on-error: ${{ github.event_name == 'schedule' }}\n" + _GOOD_JOB,
            _GOOD_DOCKERFILE,
            _GOOD_CHECKSUM,
            _GOOD_LIST,
            "would not fail the run",
        ),
    ],
)
def test_the_job_check_reports_a_job_that_drops_a_part(job, dockerfile, checksum, accepted, expected):
    problems = _job_problems(_without_comments(job), dockerfile, checksum, accepted)

    assert any(expected in problem for problem in problems), f"not reported: {expected!r}"


# ---------------------------------------------------------------------------
# What the reasons rest on
# ---------------------------------------------------------------------------


def test_the_listener_and_the_launch_that_the_reasons_rest_on():
    problems = _listener_problems((_GATEWAY / "conf.yaml").read_text(), (_GATEWAY / "run_gateway.sh").read_text())

    assert not problems, "accepted findings in security/trivy-ignores.txt no longer hold: " + "; ".join(problems)


@pytest.mark.parametrize(
    ("conf", "launch", "expected"),
    [
        ("listenPort: 5055\nlistenSsl: false\n", "sh bin/run.sh root/conf.yaml &\n", "not TLS"),
        ("listenPort: 5055\n", "sh bin/run.sh root/conf.yaml &\n", "not TLS"),
        ("listenSsl: true\n", "java -cp x ibgroup.web.core.clientportal.gw.GatewayStart &\n", "bin/run.sh"),
        ("listenSsl: true\n", "# sh bin/run.sh root/conf.yaml &\njava -cp x Main &\n", "bin/run.sh"),
    ],
)
def test_the_settings_check_reports_what_would_undo_a_reason(conf, launch, expected):
    problems = _listener_problems(conf, launch)

    assert any(expected in problem for problem in problems), f"not reported: {expected!r}"
