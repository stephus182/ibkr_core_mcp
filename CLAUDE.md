# ibkr_core_mcp — Developer Guide

Standalone pip-installable Python package providing a complete IBKR Client Portal API client, Google Drive parquet cache, SQLite store, backtest sandbox, technical indicators, portfolio analytics, Claude AI tool layer, and PineScript generation utilities.

**Design spec:** `docs/plans/2026-05-22-ibkr-core-mcp-design.md` — a local working document; `docs/plans/` is gitignored, so it is not present in clones.

---

## Install

```bash
# From GitHub (any consuming project)
pip install ibkr-core-mcp

# Pinned version
pip install "ibkr-core-mcp==2.0.1"

# From an unreleased commit
pip install git+https://github.com/stephus182/ibkr_core_mcp.git@<sha>

# Local editable dev
pip install -e /path/to/ibkr_core_mcp
```

## Dev Setup

```bash
cd /path/to/ibkr_core_mcp
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,server]"
git config core.hooksPath .githooks   # the four CI gates as a pre-push hook (see Linting & Type Checking)
```

**Editable-install mode matters.** `pip install -e .` installs setuptools' *lenient* mode: the
`.pth` finder maps `ibkr_core_mcp` to the source directory and new modules are visible at once.
A *strict*-mode install (`--config-settings editable_mode=strict`) instead builds a tree of
per-file symlinks under `build/__editable__…/` and a module added afterwards is invisible to any
interpreter not started from the repo root — on 2026-09-13 that hid a new module from a probe
script until the package was reinstalled. If a script outside the repo cannot import something
that exists, check `site-packages/__editable___*_finder.py`'s `MAPPING`, reinstall, and delete
the stale `build/` tree.

**A `.venv` ages; CI's environment does not.** The base dependencies float upward on purpose and
CI resolves them fresh on every run, while a venv keeps what it had the day it was built. On
2026-11-12 the release worktree's venv differed from CI's install in **56 of 115 packages** —
pandas 3.0.6 against 3.1.1, RestrictedPython 8.5 against 9.0, and the gate tools themselves
(ruff, mypy, pytest). Four green local gates were therefore green on other versions than CI's,
and the first CI run on the branch (run 43322834049) was red twice over: a backtest test that
only the newer pandas exposed, and a suite-wide alarm that only the newer pytest tripped.
Nothing had compared the two environments.

`python scripts/check_env_drift.py` does: it asks pip for a fresh resolve of `.[dev,server]`
(`pip install --dry-run --ignore-installed --report`, installing nothing) and compares it with
this environment, package by package. Exit 0 is no drift, 1 is drift with the `pip install` line
that aligns it, and 2 is *could not check* — never read 2 as 0. It needs the network, so it is
not one of the four gates and not in the pre-push hook. Run it:

- when you start work in a venv you did not build this week;
- before you treat a local green as evidence about CI, and when a CI failure does not reproduce
  here — compare first, the comparison found that day's cause in minutes;
- before a release (§ Publishing, step 3).

Comparing with a CI log is not a substitute. CI runs on Linux and never installs the macOS-only
`pyobjc` packages behind both order gates; that evening they were a major version behind
(12.2.2 against 13.0), and only this check, run on a Mac, showed it. **After aligning a `pyobjc`
package the gates have to be seen working by a person** — a Touch ID prompt, and a click on each
button of a Gate 2 dialog — because the unit suite cannot reach either, by design. Pandas and
the rest are pip packages inside the venv; Homebrew supplies the interpreter only.

**Python:** 3.11+ required. Use Homebrew Python on macOS (`brew install python`) — invoke the
versioned binary (`python3.11 -m venv`), not bare `python3`, since Homebrew may resolve that
to a newer, unsupported interpreter.
**Package manager:** `brew install` for macOS tooling, `pip install -e ".[dev,server]"` for
Python deps. The `server` extra (`mcp`, `starlette`, `uvicorn`) is not optional for a full
local test run — `tests/test_mcp_server.py`'s 25 tests fail to collect without it, even
though `mcp_server.py` itself is a separate entry point from the rest of the package.

## Running Tests

```bash
pytest -m "not integration"                            # unit tests only, no gateway/Drive/IBKR needed
pytest                                                  # all tests, requires live IBKR gateway + .env
pytest tests/test_indicators.py -v                      # specific module

# Targeted claude_tools subsets — see tests/claude_tools/TEST_INDEX.md
pytest tests/claude_tools/                              # all claude_tools unit tests
pytest tests/claude_tools/ -m "not integration"          # same, explicit
pytest tests/claude_tools/test_flex.py                   # one domain file
pytest -m orders                                         # one domain, repo-wide
pytest tests/claude_tools/test_tool_descriptions.py      # schema/description honesty only

# Security regression suite — the sixteen properties of SECURITY.md § Security Regression Suite,
# each read from the source or driven with canaries; ~20 s. Part of the unit run and of CI.
pytest -m security

# Web tools — a LIVE run is mandatory before calling any scraper change done.
# 12 tests, ~28s. Skips cleanly without the [scraper] extra or a Firecrawl key.
pytest tests/test_web_tools_live.py -v -m integration
```

**No test of the suite is collected, and the pre-push hook runs no gate, while `PYTEST_ADDOPTS`,
`PYTEST_PLUGINS` or `PYTEST_DISABLE_PLUGIN_AUTOLOAD` is set** (2026-11-18, register F59). pytest reads all three without the command showing them: a `-k`
left in a shell made the pre-push hook print "all four gates green" after 9 tests, and
`--noconftest` there switched off every guard of the suite (`docs/security-architecture.md`
§ 6.7). `tests/__init__.py`, the root conftest and `.githooks/pre-push` refuse them and name the
variable; unset it and put the options on the command line. A `--noconftest` typed there is a
deliberate bypass, like `--no-verify`, and a run started that way is not a gate (§ 9 of that file).

**A new guard is not a guard until you have watched it fail.** This audit repeatedly found
tests that could not fail — one read its own oracle from the code under test, another asserted
a handler had been *registered* rather than that it worked. `scripts/audit/mutation_battery.py`
breaks the thing a test watches and requires the test to catch it; it refuses to report a
result when the mutation did not apply, when pytest never ran, or when the unmutated control
is not green, because each of those has already produced a wrong answer here — an earlier
ad-hoc version **fabricated 15 results**, hiding two genuinely unpinned functions. Drive it
from a throwaway script (usage is in its docstring); `tests/scripts/test_mutation_battery.py`
proves the harness itself before you trust it.

**The web scraper does not get to be "done" on a green unit suite.** Every defect in the
2026-07-30 rewrite was found by running a tool, never by a test failing — four in one
session, each behind a passing suite; and before that `create_profile` shipped with three
green tests having never been executed, then broke on its first real run for three separate
reasons. The mocks were weaker than the dependency each time (a fake seeder scores a miss
0.0; the real one scores it 0.5). Run the live suite and record the result in
`docs/web-scraper-reference.md` §11. Full procedure: §10 of that file.

## Linting & Type Checking

```bash
ruff check .              # lint — must be clean
ruff format --check .     # formatting — must be clean
# The ruff rule set (`[tool.ruff.lint]` in pyproject.toml) is identical to claudia_ui's,
# aligned 2026-09-08 — change it in both repos or in neither.
mypy                      # type check — must be clean (files= covers ibkr_core_mcp/, tests/ and scripts/)
```

**Run the whole line before pushing, in this order — CI's test job runs these four steps and
stops at the first red one; two further jobs (`dependency-audit`, `secret-scan`) run in parallel
and need the network, so they are CI-only.** Run 34082479743 (2026-09-07) failed at `ruff format --check` on four
files, and that red step hid two real mypy errors CI never reached; they surfaced only when
the formatting was fixed. A green `ruff check` says nothing about `ruff format`, and a red
`ruff format` says nothing about mypy or pytest. The same four steps, in the same order, are
claudia_ui's CI (`.github/workflows/ci.yml` in both repos, aligned 2026-09-08; the two
2026-09-13 jobs exist here only — claudia_ui's file still mirrors the four-step test job), and
they are `.githooks/pre-push` in both repos, which refuses a push that would go red — enabled once per
clone by `git config core.hooksPath .githooks` (Dev Setup); `git push --no-verify` bypasses it
on purpose. Branch protection cannot do this for a direct-push workflow: a required status
check rejects every push whose commit has not already passed CI, which a direct push never has.

**No gate command may be piped.** `$?` is the exit status of the *last* command in a pipeline
and `pipefail` is off by default, so `pytest … | tail -1` exits **0 on a red suite** — measured
here in both `zsh` and `sh`. On 2026-09-16 that exact line, joined by `&&`, carried the rest of
a commit chain through a red suite; `.githooks/pre-push` is what stopped it leaving the machine,
and the commit was amended (`0ea4a09`). The same trap reported a failed CI run as green on
2026-09-13 — see *Reading a CI run* below, which is the same rule applied to `gh run watch`.
Run each gate bare and read its status, or redirect first and read the file:
`pytest -m "not integration" -q > out.txt; ec=$?; tail -3 out.txt`. Never `gate | filter`, and
note that `&&` between gates hides this rather than catching it: a masked 0 lets the chain
continue.

**Run the four as four separate commands, each status read on its own — not an `&&` chain.**
`&&` stops at the first red, so three real errors cost three round trips to find instead of
one. Measured 2026-09-17: a single bare pass surfaced `ruff check`, `ruff format` and `mypy`
failures *together*, in code written minutes earlier; chained, it would have reported one,
then one, then one. `.githooks/pre-push` deliberately stops at the first failure (its `run()`
helper exits) — that is correct for a gate whose job is to refuse, and it is why the hook is
not a substitute for running the line yourself while you still have work to fix. The same
shape is already recorded above for CI: run 34082479743 failed at `ruff format --check` and
that red step hid two real `mypy` errors CI never reached.

**The test job also runs every week, with no push** (since 2026-11-12). `ci.yml`'s schedule ran
the dependency audit alone until then — the test job carried `if: github.event_name !=
'schedule'` — so a dependency release that broke the code was seen at the next push to `main`
and not before, and between 2026-09-22 and 2026-11-12 there was none.
`test_the_ci_test_job_runs_on_the_weekly_schedule_too` holds it. Two limits: a schedule runs on
the default branch only, so it watches `main`, not a release branch; and GitHub pauses a
schedule after 60 days without repository activity. A red weekly run with no commit behind it
means a dependency moved: read the job's `Successfully installed` line against
`scripts/check_env_drift.py` here (Dev Setup).

**Two more gates run in CI only** (they need the network): `pip-audit` over a **fresh resolve**
of `.[dev,server,scraper]` — requirements mode, `pip install --dry-run` in a throwaway venv,
installing nothing — weekly as well as per push, with ignores only from
`security/pip-audit-ignores.txt`. Auditing the *installed* tree instead reports what this
machine happens to have and is not what CI checks; that difference produced a near-miss on
2026-09-16. Reproduce CI exactly with the command in `.github/workflows/ci.yml`. And
`gitleaks` over the pushed range, configured by `.gitleaks.toml`. Neither is in the pre-push
hook. Added 2026-09-13; the reasoning is in
`docs/audits/security-architecture-audit-2026-09-13.md` § Phase 3. **Two more since 2026-11-09**
(MCP security checklist, `docs/audits/mcp-security-checklist-2026-11-09.md`): `sbom`, a CycloneDX
artifact of what a user installs, per push and per week; and `gateway-image-scan`, `trivy` over the
gateway image built as `GatewayManager` builds it. Its findings are all in the library jars IBKR
ships inside its zip, which IBKR has not rebuilt since 2023-04-24; since 2026-11-29 each accepted
one is listed with its reason in `security/trivy-ignores.txt`, and the job is red only for a
finding that is not listed or for a new build of IBKR's zip (`security/gateway-zip.sha256`). Never
add an id there without its reason, and never leave a folder out of the scan instead: SECURITY.md
§ Supply Chain — the libraries inside IBKR's zip. The job is **blocking** since 2026-11-29, once a
green run and one deliberate red run had both been seen: a CRITICAL or HIGH that has a fix and is
not listed fails the run. Never mark the job or one of its steps `continue-on-error` again: in
the red run the job failed and the run still concluded "success", and
`tests/security/test_image_scan_accepted_findings.py` refuses the setting. Neither job needs a
local step; the SBOM can be generated here with
`cyclonedx-py environment --output-format JSON --output-file sbom.cdx.json` from a venv that has
`cyclonedx-bom`.

`[tool.mypy]` runs `strict = true` against `ibkr_core_mcp/` and `scripts/`. `tests/` is also checked
(`files = ["ibkr_core_mcp", "tests", "scripts"]`) but under a narrower `tests.*` override that relaxes
only `disallow_untyped_defs`/`disallow_incomplete_defs`/`disallow_untyped_calls` — this
codebase's tests carry zero signature annotations by established convention, and demanding
them would be a large, low-value diff. Every other strict check, including body-level
`check_untyped_defs`, still runs against test code. See
`docs/audits/2026-07-22-code-quality-audit.md` for the full rationale and a worked example of
the override in practice (981 boilerplate findings configured away, 183 real ones fixed).

**Docstring coverage is enforced.** `ruff`'s `pydocstyle` rules (`D`) are enabled, so every
public module, class, method, function, and `__init__` in `ibkr_core_mcp/` must carry a
docstring or the lint fails. Enabled 2026-07-25 after a pass found 39 undocumented public
definitions — including `IBKRClient.__init__`, which is what pins the TLS-verify-off exemption
to localhost. `claudia_ui` adopted the same configuration on the same date, so both repos
enforce one rule.

Only the *coverage* (`D1xx`) rules are enforced. The formatting-opinion codes are disabled
because they conflict with this codebase's house style — multi-paragraph docstrings that
explain *why* and cite source URLs. `pyproject.toml`'s `ignore` list annotates each one; the
notable pair is `D212`/`D213`, which are mutually exclusive: this codebase opens the summary
on the **first** line (346 docstrings do, versus 36 that did not and were normalised), so
`D213` is ignored. Write new docstrings that way. `tests/*` and `scripts/audit/*` are exempt
from `D` only — test names are the documentation, and the audit scripts are evidence
artifacts committed as run, not maintained code.

## Publishing a New Version

Releases go to PyPI through `.github/workflows/publish.yml` (Trusted Publishing; no API token
anywhere). Per version:

1. `CHANGELOG.md`: move `[Unreleased]` items under `## [X.Y.Z] — YYYY-MM-DD` — the workflow refuses
   a tag without that heading. Then the link list at the foot of the file, which nothing checks:
   add `[X.Y.Z]: …/compare/v<previous>...vX.Y.Z` and repoint `[Unreleased]` to
   `…/compare/vX.Y.Z...HEAD`. 2.0.1 and 2.1.0 both shipped without their line (repaired
   2026-11-19).
2. `pyproject.toml`: `version = "X.Y.Z"` — the workflow refuses a tag that differs, and it
   compares literally, so the version must already be **PEP 440 canonical**: write `2.1.0rc1`,
   never `2.1.0-rc1`, `2.1.0.rc1`, `2.1.0-post1` or `02.1.0`. setuptools normalises when it
   builds, so a non-canonical string would ship under a spelling the tag, the CHANGELOG heading
   and the doc pins do not use. `test_pyproject_version_is_already_pep440_canonical` refuses it
   in the four gates, before a tag exists.
   Source: https://packaging.python.org/en/latest/specifications/version-specifiers/#normalization
3. `python scripts/check_env_drift.py` exits 0 (Dev Setup: gates run on a stale venv prove less
   than they say). Run the four gates bare and unpiped; commit `release: vX.Y.Z`; push; `gh run watch <id>
   --exit-status` (no pipe) green.
4. `git tag -l --sort=-v:refname | head -1` (never reuse a tag); `git tag vX.Y.Z && git push origin vX.Y.Z`.
5. Optional rehearsal (needs a separate TestPyPI account with its own pending publisher, environment `testpypi`): Actions → *Publish to PyPI* → *Run workflow* on `main` → uploads to TestPyPI only;
   verify with `pip install --index-url https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple/ "ibkr-core-mcp==X.Y.Z"` in a fresh venv.
6. `gh release create vX.Y.Z --verify-tag --generate-notes --title vX.Y.Z` — publishing the Release
   triggers the workflow: gates → build (tag/version/changelog check, `twine check`, then the wheel
   smoke test below) → **waits for your approval on the `pypi` environment** → PyPI, with
   PEP 740 attestations. TestPyPI is not in this path — `4a70f8b` made that job
   `workflow_dispatch`-only (step 5).
7. Verify: `pip install "ibkr-core-mcp==X.Y.Z"` in a fresh venv, `pip check`, the project page renders.
8. `docs/consumers.md` — rename its `### Unreleased` section to the version being released (it
   mirrors the CHANGELOG's `[Unreleased]`, and a heading left behind ships as stale text) — and
   claudia_ui's pin.

**The wheel is checked as an artifact before it can upload** (2026-09-19). `publish.yml`'s build
job runs `scripts/verify_wheel.py` after `twine check`: a fresh venv under `$RUNNER_TEMP`,
`pip install dist/*.whl`, `pip check`, then a probe under `python -I` from outside the checkout that
requires `ibkr_core_mcp.__file__` to sit in the venv, `__version__` and the installed metadata to
equal `pyproject.toml`'s version, every `__all__` name to resolve, the gateway's Dockerfile,
`conf.yaml` and shell scripts plus `py.typed` and `_order_dialog.py` to be present, and
`ibkr_core_mcp.mcp_server` to import once `[server]` is installed from the same wheel. Everything
before it runs against `pip install -e .`, which cannot see a file dropped from `package-data`, and
an import probe run from the repo root resolves to the checkout — measured 2026-09-19: the dev
venv's interpreter reported `2.0.1` from the repo root (the checkout's `ibkr_core_mcp.egg-info`,
found through the current directory on `sys.path`) and `1.2.2` from anywhere else (site-packages'
stale editable dist-info). To rehearse locally: `pip install build` in a scratch venv, run
`python -m build /path/to/repo --outdir dist` **from another directory** — from the repo root a
leftover strict-editable `build/` tree shadows the `build` module (`No module named
build.__main__`) — then `python scripts/verify_wheel.py --dist dist`. Watched failing on 2026-09-19
against a wheel with `conf.yaml` deleted and against `--expect-version 9.9.9`, and passing on the
2.0.1 wheel. The sdist gets no step of its own: `python -m build` builds the wheel *from* the sdist,
so an sdist that cannot produce the wheel already fails the build step.

PyPI files are immutable: a bad upload means a new version, never a re-upload; prefer yanking to
deleting (deleting frees the name). Consumers pin to `ibkr-core-mcp==X.Y.Z` (or `>=X.Y.Z,<X+1`);
`pip install git+…@vX.Y.Z` still works for unreleased commits.

**The README's PyPI badge can read "package or version not found" for up to 12 hours after a
release, and nothing is wrong.** The badge is `img.shields.io/pypi/v/ibkr-core-mcp`, and it was
merged before the first upload, so the first render said "not found" — and two caches in series
kept saying it after 2.0.1 was live (2026-09-19): shields serves the SVG with
`cache-control: max-age=43200, s-maxage=43200`, and GitHub then re-serves it through its Camo
image proxy with its own cache. Measured 40 minutes after the upload: shields' own JSON and SVG
already said `v2.0.1`, the owner's browser already showed the blue badge, and this machine's
Camo edge still served the red one — three answers at once, one per cache node. Check the truth
with `curl -s https://img.shields.io/pypi/v/ibkr-core-mcp.json` or the PyPI JSON API, never with
the README render. GitHub documents a purge — `curl -X PURGE <camo.githubusercontent.com URL>`,
the URL taken from the rendered README — but says to use it sparingly and only after waiting
has failed, and here it did not help: the edge re-fetched from a shields node that was itself
still stale. Waiting works; the shields `expires` header names the deadline.
Source: https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/about-anonymized-urls

**Reading a CI run.** `gh run view <id> --json conclusion,jobs`, or `gh run watch <id>
--exit-status` with **no pipe** — `… | tail` returns `tail`'s exit status and reported a failed
run as green on 2026-09-13. The two GitHub-side scanners (CodeQL default setup, Dependabot
alerts) run outside `ci.yml` and are not merge gates; what each can and cannot see is in
`docs/security-architecture.md` § 7.

---

## Environment Variables

Create `.env` in any consuming project (not in this repo):

```
IBKR_GATEWAY_URL=https://localhost:5055/v1/api
GOOGLE_DRIVE_FOLDER_ID=1abc...xyz
IBKR_SQLITE_PATH=~/.ibkr_core/store.db
GDRIVE_TOKEN_FILE=~/.ibkr_core/token_core_dedicated.json
GDRIVE_CREDENTIALS_FILE=~/.ibkr_core/credentials_core_dedicated.json
```

**A secret in `.env` never enters the process environment (register F48, 2026-10-16).**
`Config.from_env()` reads the file through `load_env_file`: settings are exported where unset,
`IBKR_FLEX_TOKEN` and `FIRECRAWL_API_KEY` reach the `Config` as `SecretStr` and nowhere else;
a file accessible to group or others has its secrets refused, with `chmod 600 <path>` in the
warning. A secret you set in your own shell is still read, and since 2026-11-09 the OS keychain
is read between the two (`secret_store`; `python -m ibkr_core_mcp.secret_store set
IBKR_FLEX_TOKEN`) — the test suite sets `keyring`'s null backend so no unit test reaches yours
(door 7). Nothing in the package or `scripts/`
may call `load_dotenv` (a structural test refuses it); the `set -a; source ./.env` line below
is for the live scraper tests in your own shell and stays a developer's choice.

**Standalone dev exception:** with no `.env` here, `firecrawl_search` correctly reports
"not configured" and never touches Drive — by design, not a bug, since
`Config.from_env()` reads empty strings. To exercise Drive caching while developing
ibkr_core_mcp in isolation (not inside a consuming project), a local `.env` **in this
repo** is fine — it's gitignored and never committed. Only 4 vars are needed (no
`GOOGLE_DRIVE_FOLDER_ID` required): `FIRECRAWL_API_KEY`, `GDRIVE_WEB_DOCS_FOLDER_ID`
(an existing `web_docs/` folder ID), `GDRIVE_TOKEN_FILE`, `GDRIVE_CREDENTIALS_FILE`
(a token made by `python -m ibkr_core_mcp.gdrive_auth`, or one already made: since 2026-11-30
nothing in the package signs in by itself, and a Drive call without a usable token raises
`DriveSignInRequiredError` naming that command). Verify with:

```bash
set -a; source ./.env; set +a
pytest tests/test_web_scraper_dev_cache_live.py tests/test_web_scraper_drive_live.py -v -m integration
```

Those four vars are enough for **every** live scraper test, `GOOGLE_DRIVE_FOLDER_ID`
included-by-omission: `WebDocsStore` accepts either root. It did not used to be — the
Drive live fixture demanded `GOOGLE_DRIVE_FOLDER_ID` specifically, so both of its tests
skipped on every default run here, silently, and a rewritten test went unverified for
hours (2026-07-30). If you add a live test, require only what the code requires.

**Web scraper env vars** (all optional; each disables a feature rather than raising):

| Var | Effect if unset |
|---|---|
| `FIRECRAWL_API_KEY` | `firecrawl_search` reports "not configured". The other three web tools are unaffected — they need no key. |
| `CRAWL4AI_PROFILES_DIR` | Defaults to `~/.ibkr_core/crawl4ai_profiles` (paywalled-site logins) |

**`IBKR_AUTH_BROWSER`** (optional, default `chrome`) selects which browser's cookie store
`BrowserCookieAuth` reads the localhost session from. It is read from `os.environ` inside
`BrowserCookieAuth.__init__` — the single point of construction — so all three paths honour
it: `IBKRClient`'s default auth, `mcp_server`'s stream path, and `claude_tools`' P&L
WebSocket. **Until 2026-09-17 only the last of the three did** (audit finding API-10): the
other two constructed the class bare and got Chrome, so an operator on Firefox had a working
P&L subscription and an unauthenticated session everywhere else, reported as "no localhost
cookies found in chrome" — a browser they had not chosen. `Config` deliberately does not
carry it, so there is nothing to thread through.

It accepts exactly five names — `chrome`, `chromium`, `firefox`, `safari`, `edge` — and
raises `ValueError` naming the offending source on anything else. **This paragraph said
"any `browser_cookie3` backend name" until 2026-09-17, and that was wrong** (API-R2):
measured, the library ships 14 backends and this allow-list admits 5, so `brave`, `arc`,
`opera`, `opera_gx`, `vivaldi`, `librewolf`, `lynx` and `w3m` are all refused. The list is
closed on purpose — the name reaches `getattr(browser_cookie3, …)`, so it is validated
before it can get there. Widening it is a deliberate decision about auth surface, not a
typo fix.

`CRAWL4AI_PROFILES_DIR` is the **only** Crawl4AI setting. A `CRAWL4AI_API_KEY` /
`CRAWL4AI_API_URL` pair configured a hosted rung that was removed on 2026-07-28 (§5.1 of
`docs/web-scraper-reference.md`); either variable is now simply ignored.

Never commit `.env`, a copy of it (`.env.*` is git-ignored, the template `.env.example` excepted: a backup stays on this machine), or any GDrive OAuth credential/token file (e.g. `credentials_core_dedicated.json`, `token_core_dedicated.json`). Never print an API key in logs, errors or test output.

---

## Package Structure

```
ibkr_core_mcp/
├── __init__.py           # Public API — import everything from here
├── auth.py               # Auth strategies: BrowserCookieAuth, TokenAuth, NoAuth
├── client.py             # The IBKR Client Portal API surface (see its module docstring for the count)
├── models.py             # Pydantic v2 schemas for all response types
├── exceptions.py         # Custom exception hierarchy (IBKRCoreError → subclasses)
├── cache.py              # Google Drive parquet cache (market data, shared cross-machine)
├── store.py              # SQLite store (trades, signals, backtest results, positions)
├── flex_query.py         # FlexQueryClient — Flex Web Service historical trade sync (T+1, unlimited history)
├── flex_schema.py        # GENERATED by scripts/audit_flex_xml.py — every attribute IBKR emits, as columns
├── flex_import.py        # Parse a Flex statement into the flex_* tables; refuses on unknown attributes
├── flex_store.py         # SQLite writer for the generated flex_* schema
├── flex_dataset.py       # FlexDataset — the typed, read-only answers every reader asks (realised, lots, settled ids)
├── flex_sync.py          # The dataset's state: validity, fingerprint, last pull, statement held, pull due
├── backtest.py           # RestrictedPython sandbox executor
├── indicators.py         # Technical indicators (RSI, MACD, BB, ATR, VWAP, OBV, ...)
├── analytics.py          # Performance metrics (Sharpe, Sortino, Calmar, drawdown, ...)
├── claude_tools.py       # Claude tool definitions + handlers (44 tools, portable; each declares `capabilities` and `review`)
├── redaction.py          # redact_error — the one path for exception text the model layer shows or logs
├── audit.py              # The audit record — one redacted JSON line per tool call and per gated order write (checklist 8.1)
├── mcp_server.py         # MCP server (stdio + SSE transports) — 46 tools, 4 resources
├── human_auth.py         # Gate 1: Touch ID / Face ID biometric authentication
├── order_confirm.py      # Gate 2: builds the confirmation dialog + side extraction
├── _order_dialog.py      # Gate 2's display subprocess — AppKit modal, colour-coded banner
├── streaming.py          # IBKRWebSocket — live quotes, execution/P&L push; AlertManager
├── web_scraper.py        # FirecrawlClient (whole-web search) + WebDocsStore — Drive snapshots
├── local_browser.py      # Crawl4AI local browser (Playwright) + SSRF guard — fetch/crawl/search a site
├── pinescript.py         # PineScript v5 generation from strategies and indicators
├── rate_limiter.py       # Proactive per-endpoint pacing (sliding window) + backoff on 429
├── config.py             # Config dataclass loaded from environment variables
├── secret_store.py       # The OS keychain behind the one loader — a secret is read env → keychain → .env (checklist 7.1)
├── gdrive_auth.py        # Shared Google OAuth token/refresh helper (used by cache + web_scraper); `python -m ibkr_core_mcp.gdrive_auth` is the one sign-in
└── gateway/
    ├── __init__.py
    ├── manager.py        # GatewayManager — Docker lifecycle; start() guarded by restart_refusal; read_login_events; KeepAwake (F45)
    ├── preflight.py      # The session's readings (/tickle, /sso/validate, /portfolio/accounts) and the verdict rule (F45)
    ├── session.py        # The session's one owner: establish / recover / the poll, SuspendLock, the two writes, keepalive_loop (F45 step 2)
    ├── __main__.py       # `python -m ibkr_core_mcp.gateway preflight|diagnose|up|reset|keepalive` — the operator's command line (F45)
    ├── Dockerfile        # eclipse-temurin:21 + IBKR Client Portal zip
    ├── conf.yaml         # Gateway config (port, SSL, CORS, IP allowlist)
    ├── run_gateway.sh    # Entrypoint: start the Java process and wait — nothing else
    └── healthcheck.sh    # curl GET readiness probe used by run_gateway.sh's wait loop
```

Basic object setup used throughout the codebase (`Config`, `IBKRClient`, `GDriveCache`,
`SQLiteStore`) and all per-module usage examples: `docs/api-usage-examples.md`

---

## Security & Fingerprint Authentication

**ALL order write operations require two sequential human validations. There is no bypass.**

**What that sentence covers (added 2026-11-30).** Order writes made through this library. The
gates are in `IBKRClient`; the gateway, IBKR's program, asks a caller for no credential. Measured
on 2026-11-29: the gateway answers a container's reachability probe that carries no cookie. By
reading, a program that sends an order request straight to the gateway's port meets neither
gate. Not closed: `SECURITY.md` § Residual risk — Docker bridge-network sibling containers, and
`docs/audits/gateway-caller-exposure-2026-11-30.md`. It changes none of the rules below, which
are about this library's own code.

Every call to `place_order`, `modify_order`, `cancel_order`, `reply_order`,
`place_bracket_and_confirm` or `attach_order_and_confirm` must pass both gates — in order —
before **any order-write request** reaches IBKR. Those six are the whole **public** set.
`GATED_OWNERS` in `tests/security/test_order_write_boundary.py` — which is what the boundary
is checked against — holds **seven** names: those six plus the private `_resolve_one_reply`, which
answers one chained precaution reply and therefore builds `/iserver/reply/{}` itself. No
other function in `client.py` may build an order-write URL. This paragraph said the five
*were* `GATED_OWNERS` until 2026-09-22. That is invisible to a caller — the sixth is private
and unreachable from outside the class — but it put this file out of step with `SECURITY.md`
§ Two-Gate System and with `CHANGELOG.md`, both of which already said six, and a count that
disagrees with itself across documents is the shape the `place_bracket_and_confirm` omission
below survived in.

`place_bracket_and_confirm` was missing from this sentence and from the table below until
2026-09-21, while it had been in `GATED_OWNERS` and in `SECURITY.md` since it shipped — so
the developer guide said the bracket path was ungated, which is the opposite of the truth
and the more dangerous direction to be wrong in. The same omission was live in four more
documents. It is now machine-checked for the whole class rather than per file:
`test_every_document_that_enumerates_the_gated_writes_enumerates_them_ALL` derives the list
from `GATED_OWNERS` and fails on any tracked document that lists most of them and omits one.

This read "before any network call reaches IBKR" until 2026-09-16 and that was wrong: on a
fresh session each of them opens with `_ensure_accounts_initialized()`, which issues
`GET /iserver/accounts` — IBKR's documented prerequisite for order operations — before
Gate 1. The ordering is deliberate (`test_place_order_initializes_accounts_before_touch_id`
requires it by name) so a dead session fails fast rather than after two human gates.
Measured with Gate 1 denying: one GET on a fresh session, zero once initialised, and
**zero order writes either way** (audit finding SEC-02).

`place_order_and_confirm` / `modify_order_and_confirm` take **one Touch ID for the whole chain** and show **a dialog for every chained reply**. The fingerprint is taken once, up front, and mints an `OrderWriteAuthorization` bound to the SHA-256 of that write's own account and body (300 s, frame-local, expiring closed; the account joined the scope on 2026-09-17, audit finding SEC-07); the write and every chained reply re-check *that* value instead of prompting again, and Gate 2 runs unskipped at each step. This is the 2026-09-11 rule — IBKR Mobile and TWS also ask once per placement — and it is stated correctly in `SECURITY.md` § Two-Gate System and `docs/security-architecture.md` § 6.1. **This file said "the same two gates again for every chained reply" until 2026-09-14**, which was wrong about Gate 1 and right about Gate 2. Full usage examples: `docs/order-management-examples.md`

| Gate | Mechanism | Behaviour |
|---|---|---|
| **Gate 1 — Touch ID** | Apple `LocalAuthentication` (`LAPolicyDeviceOwnerAuthentication`) | Touch ID/Face ID first, falls back to the device's system password on a failed/cancelled biometric scan. 60-second timeout. |
| **Gate 2 — Visual confirmation** | On macOS the core's own AppKit modal window in a subprocess — one layout at every height since 2026-11-07, an `NSAlert` before (`osascript` if that fails); a `tkinter` modal elsewhere. Full order details + live-order disclaimer | Explicit mouse click required. Enter key does not confirm. |

If either gate fails (denied, timeout, cancelled, or refused by the dialog code itself), `HumanAuthError` is raised immediately and no order is placed, modified or cancelled.

One deliberate exception, and it is not an execution path: a reply declined inside
`place_order_and_confirm` / `modify_order_and_confirm` POSTs `{"confirmed": false}` to tell IBKR
the human said no, and only then raises (`_resolve_one_reply`) — and so, since 2026-12-07
(feedback A3), does a reply whose own Touch ID is not passed, asked once the chain's 300 s
authorization has run out: the write was posted when IBKR asked. The standalone `reply_order`
contacts nothing on a decline.

**Gated endpoints:**

| Method | Gates |
|---|---|
| `place_order` | Touch ID → confirm dialog |
| `place_order_and_confirm` | One Touch ID for the whole chain, taken here — so `place_order` does not prompt a second time — then its confirm dialog, then a reply dialog per chained reply (showing the real IBKR message), until a terminal response |
| `modify_order` | Touch ID → modify dialog |
| `modify_order_and_confirm` | The same, for modify: one Touch ID for the chain, then the modify dialog, then a reply dialog per chained reply, until a terminal response |
| `cancel_order` | Touch ID → cancel dialog |
| `reply_order` | Touch ID → reply dialog |
| `place_bracket_and_confirm` | **One** Touch ID bound to the *whole ticket array* (so a child altered after the fingerprint falls outside it), then **one** Gate 2 dialog carrying the parent and every child, then a reply dialog per pending reply on *any* ticket until every chain is terminal. Two dialogs are deliberately not offered: they would permit the parent to be sent with the child declined, which is the one state a bracket exists to prevent |
| `attach_order_and_confirm` | **One** Touch ID bound to the child ticket **and the parent's order id** (scope kind `attach`), then the bracket dialog with a `Parent — At IBKR` row (and, on a futures parent, `Parent — Currently at IBKR`: IBKR's own sentence for the order, which names the contract month, plus the parent's size and notional when the caller states `_multiplier` for a child that names no other contract — the caller's statement, not checked; 2026-12-06), then a reply dialog per pending reply. One child per write — IBKR's sequential bracket form. The parent is read from IBKR and refused unless working, **before** Gate 1, so no fingerprint is spent on an order nothing can be attached to (2026-10-17) |

`place_order_and_confirm` / `modify_order_and_confirm` are the recommended entry points — a single IBKR order can require multiple chained replies before reaching a terminal state, and these methods resolve the whole chain safely. `place_order` / `modify_order` / `reply_order` stay available for callers who want manual control over each step. A **bracket** — a parent plus its held children — is one POST of a ticket array and has its own entry point, `place_bracket_and_confirm`; it is not a branch of the single-order path, which stays live-proven and unmodified. Its read-only twin is `get_bracket_preview` (ungated, like `get_order_preview`), and `pair_bracket_response` tells the caller which returned entry is which leg — IBKR's response is **not** index-aligned with the submission. An **attached order** — one child on an order already working — is `attach_order_and_confirm` (2026-10-17): IBKR's sequential bracket form, one ticket per write, the child completed from IBKR's own record of the parent; `attached_entry` finds the child in the response by the `parent_order_id` IBKR echoes.

**Explicitly ungated.** What these share is not that they read — it is that none can place,
modify, cancel or confirm an order. They are *not* all read-only.

*Read-only and simulation:*

| Method | Reason |
|---|---|
| `get_order_preview` / `get_bracket_preview` | IBKR `whatif` — simulates, never executes; both post through the single `_whatif` builder |
| `get_live_orders` / `get_order_status` / `get_orders_raw` | Read-only |

*Ungated non-order `ACCOUNT_STATE` mutations* — real writes to IBKR's servers, ungated
deliberately because a price notification is not an execution path:

| Method | What it changes |
|---|---|
| `create_alert` | `POST` — creates a price alert (given an existing alert id, modifies it) |
| `delete_alert` | `DELETE` — removes a price alert permanently |
| `activate_alert` | `POST` — enables or disables an existing alert |

The three alert writes were listed as "read-only, no execution risk" until 2026-09-14, while the
capability registry had them correctly as `ACCOUNT_STATE` all along (`SECURITY.md` § Capability
declarations). Documentation only — no gate or classification changed.

**Rules for contributors:**

- Never add a bypass flag, session cache, or library-side fallback to `require_touch_id` or any dialog function — no code path may skip or cache a prior Touch ID / dialog success.
- Never move the gates out of `IBKRClient` — enforcement must be at the innermost call site.
- The required policy is `LAPolicyDeviceOwnerAuthentication` (Touch ID/Face ID, falling back to the device's system password on a failed/cancelled biometric scan) — Apple's own recovery path for a genuinely-failed biometric read, not a bypass this library adds. The stricter biometrics-only policy was evaluated and rejected: a failed scan under it has no recovery path at all. Don't change this policy without updating both this file and `README.md`'s Security section in the same PR.
- Any PR that weakens these gates *beyond* the documented policy above — e.g. skipping `require_touch_id`/`confirm_order_dialog` entirely, caching a prior success, or adding a fallback beyond the OS's own password prompt — will be rejected.
- **Every gated write carries `@_audited_write("<its name>")`** (2026-11-09): one redacted audit record per write — sent, denied, declined, timed out, refused or in error — in `~/.ibkr_core/audit.jsonl`; `tests/security/test_order_write_boundary.py` holds it on every `GATED_OWNERS` member. **A method that asks for Touch ID before it enters a gated write is outside that decorator** (2026-12-17): `place_order_and_confirm` and `modify_order_and_confirm` left no record of a refused Touch ID until they wrapped those steps in `_audited_before_the_gated_write`. A new one needs the same block and a case in `_REFUSED_TOUCH_ID_CASES`; never the decorator, which would record every sent order twice.
- **The boundary is machine-checked** (2026-09-13): `tests/security/test_order_write_boundary.py` reads `client.py` and fails if an order-write endpoint is built anywhere but the gated methods, if a gated method reaches the network before a gate — directly or through a helper, with
  `_ensure_accounts_initialized` the one exemption, named and reasoned in the test — or if `claude_tools.py`/`mcp_server.py` name an order-write method, `_post`, `_session` or `OrderWriteAuthorization`. A new tool with side effects must declare them in its `capabilities` set, and no tool may declare `ORDER_EXECUTION` (`tests/security/test_tool_capabilities.py`). The full list of held properties: `SECURITY.md` § Security Regression Suite; the audits that produced them: `docs/audits/security-architecture-audit-2026-09-13.md` (invariants 1–10) and `docs/audits/owasp-mcp-guide-applicability-2026-09-14.md` (invariant 11, and the SSE bearer token in 10).

---

## Gateway Authentication & Session

The IBKR Client Portal Gateway must run on the **same machine** as the browser used to authenticate — no cloud deployment possible. `BrowserCookieAuth` (default) reads Chrome's cookie store for `localhost`; start it via the built-in `GatewayManager`. **Before touching the login page, `python -m ibkr_core_mcp.gateway preflight`** reads the session (read-only: two GETs, then the gateway's own log after a FREE reading) and says whether a login may start; `startup()` applies the same rule and opens no login on a live, contested, borrowed, refused or still-validating session (register F45, 2026-11-09; `diagnose` adds the login timeline). Session expires without activity — call `client.tickle()` every 60s to keep it alive. Rate limit 10 requests/second globally, with much stricter per-endpoint limits — see `docs/gateway-auth-reference.md`. Handled transparently by `rate_limiter.py`, which since 2026-09-16 **paces proactively** (`EndpointPacer`, sliding window, limits in `ENDPOINT_LIMITS`) as well as retrying 429s. Exceeding a limit costs a fifteen-minute penalty box on the IP across every endpoint, so prevention is the part that matters. **The pacer's budget is per process and IBKR's limit is per IP**: a script, a test run and the MCP server on one machine share the limit without sharing the budget (§ Rate limits of that doc). Since 2026-09-19 the README's Quick start, the `IBKRRateLimitError` message on a 429 and the tool layer's error text all say so — until then the fact lived only in the class docstring, that reference and the changelog. Full login walkthrough, `GatewayManager` code, and headless `TokenAuth` usage for batch jobs: `docs/gateway-auth-reference.md`

---

## Conventions

- **API Docs First**: never assume IBKR endpoint behavior, error codes, field names, or URL
  paths from memory or training data. Always verify against official documentation before
  writing any code, error message, or diagnosis. This rule exists because assumption-based
  development caused two confirmed incidents in this codebase:

  | Incident | Assumed | Actual | Cost |
  |---|---|---|---|
  | Flex error 1001 | "rate limit — wait 5 min" | Transient generation failure — retry | Multiple failed sync attempts, misdiagnosed |
  | Flex endpoint URL | `gdcdyn.interactivebrokers.com/Universal/servlet/...` | `ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/` | Flex API never worked from day one |

  **Protocol:** Use `WebFetch` to load the relevant doc page before writing any fix, error
  message, or new endpoint. Cite the source URL in the commit message. Full official-doc
  URL tables (Client Portal, Flex, WebSocket, Drive, LocalAuthentication, web scraping):
  `docs/external-docs-reference.md`. Verified (not assumed) IBKR API behaviors already documented:
  `docs/ibkr-api-behaviors-reference.md`

  **IBKR moved their Web API docs (discovered 2026-07-25).** The old single-page reference at
  `interactivebrokers.com/campus/ibkr-api-page/cpapi-v1/` is now a Fern-hosted site at
  **`ibkrcampus.com/docs/web-api/`**. The 2026-07-25 pass repointed 81 links but **missed 118
  more**, `client.py` alone holding 75; those were repointed 2026-08-05 against the site's own
  `llms.txt` index, and the count here is deliberately not restated as "all of them" — the last
  claim of completeness was wrong. Surviving `cpapi-v1` URLs live **only in dated audit
  artifacts** — `docs/audits/audit-evidence/scrapes/` (the captures themselves, plus their
  manifest), `docs/audits/2026-06-30-quote-access-matrix.md` and
  `docs/audits/claude-tools-audit-2026-07.md`. Those are evidence of what was retrieved on a
  given day, not citations, and rewriting them would falsify the record. No file under
  `ibkr_core_mcp/`, `tests/`, or the living docs cites one. (This paragraph previously named
  a single evidence file as "the only surviving cpapi-v1 text"; eight files contained it —
  a completeness claim that was itself wrong, in the paragraph warning about completeness
  claims.) **IBKR moved a second time, and this one changed the path, not the host (found
  2026-08-11).** The endpoint prefix `docs/web-api/web-api-v-1-0-documentation/…` is superseded
  by `docs/web-api/v1/…`, and the WebSocket segment `websockets/` is now `ws/`. 93 links were
  repointed across the living docs, `client.py`, `streaming.py`, `test_client.py` and
  `README.md`; each target was confirmed present in `llms.txt` before rewriting and then
  live-fetched (72/72 real). Surviving old-prefix strings are prose warnings and `docs/plans/`
  records, not links. **Cite the `v1/` form.**

  Four things to know before citing a source URL again:

  - **The HTML page cannot tell you whether a page exists — only the `.md` variant can.** The
    site is JavaScript-rendered, so fetching the HTML of a real page and of a URL invented on
    the spot returns **byte-identical empty output**. Appending `.md` discriminates cleanly
    (~6,400 B for a real page vs ~1,000 B `# Page Not Found`), but *only on the `v1/` prefix* —
    `.md` on the old prefix fails even for a page that genuinely exists. Always run a
    deliberately-fabricated control URL in the same batch: it is the only proof your check can
    still fail, and a check that cannot fail found "73 of 74 links broken" here on a parser bug.
  - **`llms.txt` membership proves existence but its absence proves nothing.**
    `docs/web-api/changelog` is real (11,686 B, confirmed live) yet is not in the index. When
    the index is silent, `firecrawl_search` settles it — whole-web search is the one job the
    local browser structurally cannot do.
  - The old URLs **still return HTTP 200** — they redirect to the new site's Introduction page
    and *silently drop the `#anchor`*. A link checker reports success while the reader lands
    on the wrong page. Never re-add a `cpapi-v1/#…` link; a 200 is not evidence it works.
  - **The new site also answers 200 for pages that do not exist.** A made-up path returns a
    ~290-byte body reading `# Page Not Found`, so a status check cannot tell a real page from a
    typo — a first verification pass here graded 74 URLs "resolving" on status alone and was
    worthless. Check that the URL appears in `llms.txt`, or that the body lacks
    `# Page Not Found`. Byte-size is a weak proxy: real pages can be short (`unread-bulletins`
    is 576 B).
  - The new site is AI-friendly, which makes verification cheap: append **`.md`** to any page
    URL for clean markdown, and **`https://www.interactivebrokers.com/docs/web-api/llms.txt`**
    is the complete page index (469 unique .md URLs measured 2026-08-07, **re-measured 2026-08-11: still 469**, **re-measured 2026-09-22: 483** — IBKR adds pages, so every figure here is true only as of its date and a count worth acting on is one you take yourself; it said "517-page" from an earlier, unverified count). Note the index lists its URLs on the `ibkrcampus.com` host while the docs cite `www.interactivebrokers.com` — both serve the same pages, so compare by *path*, not by full URL. There was also an MCP server at
    `https://ibkrcampus.com/docs/web-api/_mcp/server` — unavailable on 2026-10-05, when `ibkrcampus.com/docs` answered
    HTTP 403 with a Cloudflare error 1000 on every page and the same path on `www.interactivebrokers.com` answered
    "MCP is disabled for this docs site". **Cite `www.interactivebrokers.com/docs/…`**: the 189 links here that used
    the other host were repointed that day by path, each verified by `.md`, `llms.txt` and a fabricated control, and
    ten page names that had never existed were corrected (`docs/external-docs-reference.md`). Prefer `.md` and
    `llms.txt` over scraping the HTML — they
    cost no Firecrawl credits and cannot be edge-blocked. If you do scrape, the recovery ladder
    is gone: as of 2026-07-30 there are **four web tools, one job each, and no fallback
    between them**. Anything with a URL goes to the free local browser — `fetch_page` (one
    page), `crawl_site` (archive a site to Drive), `search_site` (find pages on one site,
    BM25-ranked). Firecrawl keeps exactly one job, `firecrawl_search`, because whole-web
    search is the only thing the browser cannot do (`AsyncUrlSeeder` is domain-scoped by
    construction). Full detail: `docs/web-scraper-reference.md`.

    **Why the ladder went.** It ran the paid engine first and fell back to the free one.
    Measured on the same URLs minutes apart, that was backwards: local returned 17,364 B in
    1.2 s where Firecrawl returned 14,341 B in 16.8 s, and 8,786 B in 1.3 s against 5,515 B
    in 13.2 s — bigger, ~10x faster, free. ~900 lines of arbitration went with it. Counter-case
    worth keeping: hosts with real anti-bot protection refuse the local browser outright
    (`wsj.com` -> HTTP 401 / 1 B via DataDome, and **no saved login profile changes that**).

    **With no fallback to catch a bad result, each tool must be honest about its own output**
    — and three separate live runs proved that is not automatic. A crawl reported "saved 1
    page(s)" for a 44-byte nginx 403; a site search returned ten confidently-ranked pages for
    a nonsense query because BM25 scores a non-match 0.5, not 0.0; a byte count read like a
    short page when it was an anti-bot stub. All three now refuse or flag, via the shared
    `assess_quality` signal. Each was found by running the tool, never by a passing test.

- **ClaudeToolkit is the only layer that talks to the Anthropic API** in host apps — with no
  exceptions as of 2026-07-30. There was one (`local_browser.judge_completeness_llm`, a
  cheap Haiku call arbitrating between two scraper engines) and it is deleted, not merely
  better-guarded: with one engine per job there is nothing for a model to arbitrate. A host
  app's own token accounting cannot see a call made here, which is why the bar for adding
  another is "no other design works", not "it is cheap". Detail:
  `docs/api-usage-examples.md`

---

## Adding a New IBKR Endpoint

1. **`client.py`** — add method. Return a model from `models.py` when the response has a
   shape worth naming; otherwise return the decoded response and annotate it as such. This
   step said "return typed model" while **zero of 74 methods did** (audit finding API-11,
   2026-09-16); **29 do now** (2026-09-17), and `client.py`'s module docstring lists
   them by name so the claim can be checked rather than believed — by a guard whose model
   set is derived from `models.py`, because the first version froze six hand-typed names
   and stopped noticing the day a seventh model appeared. The "otherwise" branch is a
   decision, not an omission: every endpoint in `tests/fixtures/ibkr_live_shapes.json`
   either returns a model or is listed in `_NO_MODEL_BY_DESIGN` with the reason, and
   `test_every_captured_endpoint_is_typed_or_reasoned` fails when a new capture belongs to
   neither set.

   **A typed return is not a `dict`, and every caller has to survive that.** An
   `IBKRResponse` serves the mapping protocol — `.get`, `[]`, `in`, `len`, iteration — and
   **is a `collections.abc.Mapping`** — a base class since 2026-09-17 (API-R6), because the
   ABC has no structural hook and a `register()` is invisible to mypy — but it is not a
   `dict`, never will be, and `json.dumps` does not know it. Typing a method therefore breaks
   two things silently, and both happened here on 2026-09-17: `isinstance(row, dict)`
   filters turned 21 futures rows into 0 and made `_listing_currency` answer "unknown" for
   every price, and a bare `json.dumps` turned the `get_alerts` tool and the
   `ibkr://accounts` resource into error bodies — the unit suite green throughout, because
   its mocks hand the handlers dicts. So when you type a method: grep its callers for
   `isinstance(..., dict)` and widen them to `dict | IBKRResponse` (or `Mapping`, which both
   are), and serialise only
   through `default=json_default`. Two guards hold the second one and part of the first:
   `test_every_json_dumps_in_the_tool_layer_can_serialise_a_model` reads the source of
   `claude_tools.py` and `mcp_server.py`, and `tests/claude_tools/test_typed_returns.py`
   drives the handlers with models built from the capture instead of hand-written dicts.
   **Neither guard reads a consumer.** The same two checks in claudia_ui — `isinstance(row,
   dict)` in two parsers, `isinstance(row, Mapping)` in two more — dropped every position,
   order and fill on 2026-09-17 with *that* suite green too, because its mocks are dicts, and
   its mypy gate red against Protocols declared `-> dict[str, Any]` (API-R6). A change to what a method returns is checked against the projects in
   `docs/consumers.md`, not only against this package's callers, and the migration is
   written in that file. Decode the response with `_decode(resp, path)`,
   never a bare `resp.json()`: `with_retry` has already raised on any non-2xx, but a 2xx is
   not a promise of JSON — the gateway serves an HTML page once its session lapses, and that
   left `IBKRClient` as `requests.exceptions.JSONDecodeError`, straight past the
   `except IBKRCoreError` that `exceptions.py` tells callers to write (API-15, 2026-09-17).
   `ping` is the one exemption and
   `test_every_client_request_helper_decodes_through_the_same_guard` fails if a second
   appears. A response that is an object of arrays — keyed by symbol, currency or account
   id — goes through `_flatten_buckets(data, path)`, which concatenates the arrays and
   raises `IBKRAPIError` on a 2xx `{"error": …}`; four methods spelled that four ways until
   2026-09-17 and three of them iterated the error message's characters into rows
   (API-R10).
2. **`models.py`** — add a Pydantic model for the response if it is a new shape. Derive from
   `IBKRResponse`, never from `BaseModel` directly: that base keeps the payload IBKR sent and
   serves it through the mapping protocol, so a typed return can never narrow a 51-key
   position to seven fields. Return it via `parse_one`/`parse_many`, which pass an
   unparseable record through as the dict it arrived as instead of dropping it.
   **Then add the endpoint to `tests/fixtures/ibkr_live_shapes.json`** — re-capture with
   `scripts/audit/capture_live_response_shapes.py` against a live gateway — and test the model
   against that. Every model in this package was once tested against a dict written by hand
   to match it; two of the six raised on real data and two returned empty objects, for the
   package's whole life, behind a green suite. A fixture whose shape you chose cannot tell
   you whether the shape is right.
3. **`claude_tools.py`** — add tool definition to `TOOL_DEFINITIONS` + handler method to `ClaudeToolkit`
   - Declare `"capabilities": frozenset({...})` from `CAPABILITIES` on the definition — every sink the
     handler touches (IBKR write → `ACCOUNT_STATE`, store write → `DATABASE`, Drive write →
     `GOOGLE_DRIVE`, browser/seeder → `WEB_FETCH`, remote service → `NETWORK`) must be declared or
     `tests/security/test_tool_capabilities.py` fails; `ORDER_EXECUTION` cannot be declared at all.
     If the tool mutates state, add it to that test's frozen mutating-tool list and to `SECURITY.md`'s
     capability table.
   - Declare `"review"`. `"not_required"` only for a tool the operator has decided is low-risk: its
     name joins `LOW_RISK` in `tests/security/test_tool_review.py` and its reason `SECURITY.md`
     § Capability declarations. Otherwise `"required"`, and the call runs only if the host's approver
     (`ClaudeToolkit(…, approver=)`) returns `True` for it. A definition without the key requires review.
   - Close the schema: `"additionalProperties": False` in `input_schema` (and in any object nested in
     it), and declare every argument the handler reads, including one read by a helper it hands its
     arguments to. `tests/security/test_tool_schema_strictness.py` fails on an open object and on a key
     read but not declared (2026-11-30). An undeclared argument is refused before the handler runs on
     both paths: by the MCP SDK, and since 2.2.0 by `ClaudeToolkit.execute`, which validates every call
     against the same schema (`tests/security/test_tool_input_validation.py`).
   - If the handler needs an account ID, use `self._first_account_id()` (single) or `self._all_account_ids()` (all). Do **not** inline `get_accounts()` — the helpers centralise the `"accountId"` / `"id"` key fallback.
   - If the handler needs a `conid`, use `contracts[0].get("conid") or contracts[0].get("con_id")` to match `_fetch_market_data`.
   - Register the handler in the `execute()` dispatch dict.
4. **`tests/test_client.py`** — add integration test marked `@pytest.mark.integration`
5. Update `__init__.py` if new model needs to be exported

---

## Pointers

Read these on demand when working in the relevant area — they are plain file references,
not `@import`s, so they don't load into every session's context automatically.

- Per-module usage examples (Setup, Market Data, Technical Indicators, Backtesting,
  Portfolio Analytics, Claude AI Tool Layer, PineScript Generation): `docs/api-usage-examples.md`
- Order Management full code examples (read-only, place/confirm, manual reply-chain
  control, modify/cancel, GTC quarter-end auto-cancel behavior): `docs/order-management-examples.md`
- Gateway login walkthrough, `GatewayManager`, headless `TokenAuth`: `docs/gateway-auth-reference.md`
- Historical Trade Data / Flex Queries (one-time setup, usage, constraints): `docs/flex-query-reference.md`
- MCP Server (install, stdio/SSE transports, 46 tools, 4 resources, price alerts, TradingView integration): `docs/mcp-server-reference.md`
- Known IBKR API behaviors, verified not assumed: `docs/ibkr-api-behaviors-reference.md`
- Official documentation URLs, all external APIs: `docs/external-docs-reference.md`
- Web scraper (Firecrawl + Crawl4AI, four tools with no fallback between them, paywalled-site login profiles,
  per-host quirks, troubleshooting): `docs/web-scraper-reference.md`
- Scraping *method* — approaching an unfamiliar host, the four-way matrix, reading a blocked
  page, and where we stop on the anti-bot ladder: `docs/web-scraping-methodology.md`
- Security architecture — principals, privilege tiers, the trust-boundary map, the sixteen
  invariants with their tests, subsystem designs, CI gates, the decision log, change recipes:
  `docs/security-architecture.md`; the OWASP MCP-guide applicability decision (2026-09-14, the
  principal external baseline, section by section): `docs/audits/owasp-mcp-guide-applicability-2026-09-14.md`,
  whose retrieved sources are archived under `docs/audits/audit-evidence/scrapes/`
- Consuming projects: `docs/consumers.md`
- Charting/quant/stats package landscape (what we have vs. gaps vs. duplicative-of-existing-code): `docs/python-package-landscape.md`
