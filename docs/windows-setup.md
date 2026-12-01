# Windows Setup Guide

This guide covers installing and running `ibkr_core_mcp` on Windows. All read-only features work without modification. Order execution requires an additional step (see [Touch ID gate](#touch-id-gate-blocker)).

---

## Prerequisites

### 1. WSL2 (Windows Subsystem for Linux 2)

Required for Docker Desktop and recommended for a zsh terminal.

```powershell
# Run in PowerShell as Administrator
wsl --install
```

Reboot after installation. WSL2 installs Ubuntu by default.

To add zsh inside WSL2:
```bash
sudo apt update && sudo apt install -y zsh
chsh -s $(which zsh)
```

### 2. Docker Desktop

Download from [docker.com](https://www.docker.com/products/docker-desktop/). During installation, ensure **Use WSL2 instead of Hyper-V** is selected.

Verify:
```bash
docker --version
docker compose version
```

### 3. Python 3.11 – 3.13

Download the installer from [python.org](https://www.python.org/downloads/). During installation:
- Check **Add python.exe to PATH**
- Check **Install pip**

Verify in PowerShell or WSL2:
```bash
python --version   # must be 3.11, 3.12, or 3.13 — 3.14 is rejected by requires-python
```

### 4. Chrome

Required for `BrowserCookieAuth` to read the IBKR gateway session cookie automatically. Install from [google.com/chrome](https://www.google.com/chrome/).

`browser_cookie3` also supports Edge and Firefox — pass `browser="edge"` or `browser="firefox"` to `BrowserCookieAuth()` if preferred.

---

## Install

```bash
# Editable dev install (run in PowerShell or WSL2 terminal)
pip install -e ".[dev,server]"

# Or from PyPI
pip install "ibkr-core-mcp[server]"
```

---

## Environment Variables

Create `.env` in your consuming project (same as macOS):

```
IBKR_GATEWAY_URL=https://localhost:5055/v1/api
GOOGLE_DRIVE_FOLDER_ID=1abc...xyz
IBKR_SQLITE_PATH=~/.ibkr_core/store.db
GDRIVE_TOKEN_FILE=~/.ibkr_core/token_core_dedicated.json
GDRIVE_CREDENTIALS_FILE=~/.ibkr_core/credentials_core_dedicated.json
```

Python expands `~` correctly on Windows.

Secrets (`IBKR_FLEX_TOKEN`, `FIRECRAWL_API_KEY`) can live in the Windows Credential Locker instead
of the file: `python -m ibkr_core_mcp.secret_store set IBKR_FLEX_TOKEN` stores one (typed, never
echoed), and `Config.from_env` reads the Locker before `.env` (`keyring`'s Windows backend, since
2026-11-09). `python -m ibkr_core_mcp.secret_store list` shows where each is held, never a value.

---

## IBKR Gateway

Same Docker workflow as macOS:

```python
from ibkr_core_mcp.gateway import GatewayManager

GatewayManager().startup()   # builds the image on first run, starts the container, opens the login page
```

(This section pointed at a `docker compose up` in an "IB_MCP repo" until 2026-09-17 — a repo
that is not this one. `GatewayManager` is the only supported way to run the gateway here.)

Open `https://localhost:5055` in Chrome, log in with IBKR credentials + 2FA. The package reads the session cookie automatically once authenticated.

`startup()` is the session owner's sequence (register F45, step 2): it polls the login to
completion — no Enter prompt — and `python -m ibkr_core_mcp.gateway up --env-file .env` is the
same sequence from a script. Two Windows notes: the suspend lock's liveness check uses
`OpenProcess`, because `os.kill(pid, 0)` would terminate the lock's owner on Windows; and there
is no `caffeinate`, so `python -m ibkr_core_mcp.gateway keepalive` runs without the sleep
assertion (said once at DEBUG) — use `powercfg` or a scheduled task if the machine must stay
awake for the gateway.

---

## Google Drive — Portability Architecture

ClaudIA is designed to restore itself automatically on any machine. All persistent state lives under one Drive root folder (`GOOGLE_DRIVE_FOLDER_ID`):

```
<GOOGLE_DRIVE_FOLDER_ID>/
  context.md                 ← ClaudIA persona (cloud-authoritative)
  principles.md              ← trading rules (cloud-authoritative)
  db/
    claudia.db               ← conversation history (download at start, upload at end)
  market_data/
    *.parquet                ← OHLCV cache (shared across machines)
  account_data/
    flex_U*_*.xml            ← Flex XML archives (re-importable to SQLite)
    store.db                 ← trade store backup
```

**Minimum credentials for a new machine** (nothing else needed):

| Env var | What it unlocks |
|---|---|
| `GOOGLE_DRIVE_FOLDER_ID` | Root folder — all subfolders auto-created on first use |
| `GDRIVE_TOKEN_FILE` | OAuth2 token |
| `GDRIVE_CREDENTIALS_FILE` | OAuth2 credentials |
| `IBKR_FLEX_TOKEN` + `IBKR_FLEX_QUERY_ID` | Re-sync full trade history from IBKR |

`claudia.db` (conversation history) is downloaded automatically at session start. `store.db` rebuilds from the Flex XML archives in `account_data/` via `sync_flex_archive`.

**OAuth2 sign-in** is browser-based. Run `python -m ibkr_core_mcp.gdrive_auth` once with the application's own `GDRIVE_TOKEN_FILE` and `GDRIVE_CREDENTIALS_FILE` (set in that terminal, or in a `.env` named with `--env-file <path>`): a browser window opens for Google sign-in and the token is saved to `GDRIVE_TOKEN_FILE`. In this package a Drive call without a usable token opens nothing: `GDriveCache` and `WebDocsStore` raise `DriveSignInRequiredError`, naming that command.

---

## Touch ID Gate (Blocker)

`ibkr_core_mcp` requires **fingerprint authentication** before any order reaches IBKR (`place_order`, `modify_order`, `cancel_order`, `reply_order`, `place_bracket_and_confirm`, `attach_order_and_confirm`). On macOS this uses Apple's `LocalAuthentication` framework.

On Windows, `LocalAuthentication` is unavailable. Calling any order write method raises:

```
HumanAuthError: Touch ID unavailable: pyobjc-framework-LocalAuthentication not installed
```

**All read-only operations are unaffected.** This includes:
- Market data, OHLCV history, snapshots
- Positions, account summary, ledger, PnL
- Live orders (read), order preview (`whatif`), trades
- Portfolio analytics, backtesting, PineScript generation
- Scanners, watchlists, alerts (read), FYI notifications
- All 46 MCP server tools (44 `TOOL_DEFINITIONS` plus the 2 MCP-only alert tools). This
  read `22` until 2026-09-16 — less than half the real number, so a Windows reader was
  told that roughly half the tool surface was unavailable to them when none of it is:
  **no tool can place an order in the first place**, because `ORDER_EXECUTION` cannot be
  declared by any tool (`SECURITY.md` § Security Regression Suite, invariant 3). The
  Touch ID blocker below applies to the `IBKRClient` methods, not to the tool layer.

### Options for order execution on Windows

| Option | Effort | Security |
|---|---|---|
| **Windows Hello biometric** | Medium — requires custom `require_windows_hello()` using Windows Hello API | Equivalent to Touch ID |
| **Credential prompt** | Low — `pywin32` `CredUIPromptForCredentials` PIN/password dialog | Weaker (no biometric) |
| **Visual confirmation only** | Zero code change — remove biometric gate, keep tkinter dialog | Gate 2 only |

The tkinter visual confirmation dialog (Gate 2) works on Windows without any changes.

A Windows Hello implementation has not been built yet. Contributions welcome — see [CLAUDE.md](../CLAUDE.md) for contributor rules on the auth gate.

---

## What Works on Windows (Summary)

| Feature | Status |
|---|---|
| Market data & OHLCV history | ✅ |
| Google Drive parquet cache | ✅ |
| SQLite store | ✅ |
| Positions, PnL, account summary | ✅ |
| Portfolio analytics | ✅ |
| Technical indicators | ✅ |
| Backtesting (RestrictedPython sandbox) | ✅ |
| PineScript generation | ✅ |
| Flex Query historical trades | ✅ |
| Scanners | ✅ |
| MCP server (stdio + SSE) | ✅ |
| Live WebSocket quotes | ✅ |
| Price alerts — local engine (`SQLiteStore.add_alert` / MCP `add_price_alert`) | ✅ |
| Price alerts — creating IBKR's native alerts | ❌ on every platform — not possible through the Client Portal Gateway as published (`docs/ibkr-api-behaviors-reference.md` § Price alerts); listing, deleting and toggling them ✅ |
| Order placement / modify / cancel | ❌ Touch ID gate (see above) |
| `browser_cookie3` (Chrome/Edge/Firefox) | ✅ |
| tkinter order confirmation dialog | ✅ (Gate 2 only) |
