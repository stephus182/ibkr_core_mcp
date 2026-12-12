# Historical Trade Data (Flex Queries) — Full Reference

The Client Portal API (`/iserver/account/trades`) returns only the **last 7 days** of trade history (current day + 6 previous). For full historical data, the package ships a complete Flex Query suite — the only manual step is the one-time Flex Query configuration on the IBKR website below. After that, `FlexQueryClient` fetches/parses statements and maintains the historical database end-to-end (upsert into `SQLiteStore` for unlimited history + raw-XML archive to Drive for audit/verification), and the toolkit exposes the full lifecycle as tools: `sync_flex_trades` (daily fetch), `sync_flex_archive` / `import_flex_file` (bulk/manual XML import), `check_flex_coverage` (history completeness), and `verify_flex_import` (SHA-256 manifest verification).

**One-time setup on IBKR website (two separate screens):**
1. Create the query: Log in → Performance & Reports → Flex Queries → Create → select "Trades"
   activity type, all fields, all dates → note the **Query ID**.
2. Enable the Flex Web Service (a distinct screen from step 1): Performance & Reports →
   Flex Queries → **Flex Web Service Configuration** (or Menu → Reporting → Flex Queries →
   Flex Web Service Configuration) → click the gear icon → toggle the service on → click
   **Generate A New Token**, choosing an expiration and (optionally) an IP restriction →
   note the **Token**.
3. Add both to `.env`:

```
IBKR_FLEX_TOKEN=your_token_here
IBKR_FLEX_QUERY_ID=your_query_id_here
```

**Usage:**
```python
from ibkr_core_mcp import FlexQueryClient, SQLiteStore, GDriveCache, Config

cfg   = Config.from_env()
store = SQLiteStore(cfg)
cache = GDriveCache(cfg)
flex  = FlexQueryClient(cfg, store, cache)

# Fetch → parse → store in the Flex dataset → archive raw XML to Drive + manifest log
trades = flex.fetch_trades("U1234567")
print(f"Loaded {len(trades)} trades")

# Optionally override the date range configured in the Flex query itself
trades = flex.fetch_trades("U1234567", start_date="20260101", end_date="20260630")

# Query historical trades from SQLite (unlimited history). Read the Flex dataset, not the
# legacy `trades` table (§ The `trades` table is legacy, below).
from datetime import date
from ibkr_core_mcp import FlexDataset

with FlexDataset.open(cfg.sqlite_path) as dataset:
    all_trades = dataset.executions(symbol="AAPL", start=date(2022, 1, 1))
```

Each fetch archives the raw Flex XML to Drive `account_data/` as
`flex_{account_id}_{YYYY-MM-DD}_{ref_code}.xml` and logs a SHA-256 manifest entry (tradeID
count, raw `<Trade>` element count, import/verified timestamps) via `SQLiteStore.log_flex_import()`
— `verify_flex_import` compares each archived file's tradeIDs with the Flex dataset, and uses
this entry to tell whether the file changed since the sync. The trade *data* itself lives only
in SQLite (unlimited history); there is no separate OHLCV-style parquet snapshot of trades on
Drive — GDrive parquet caching (`cache.check`/`.load`/`.save`) is for market data bars only.
A Drive archive/manifest failure is logged and does not abort the pull. A statement the import
refused is archived all the same, with its manifest entry left unverified, so it can be
imported once the cause is fixed: `verify_flex_import` lists it "refused at pull, re-import",
whatever its trades, until `sync_flex_archive` or `import_flex_file` stores that file. When the pull changed the trades, it then backs `store.db`
up to the same folder (§ What a pull leaves on Drive, below). Run `flex.fetch_trades()` daily
(cron or agent schedule) to keep the store current.

## What one `fetch_trades` actually does

```mermaid
flowchart TB
    classDef ok fill:#e3f5e8,stroke:#1a7f37,color:#111827
    classDef err fill:#fde3e1,stroke:#b42318,color:#111827
    classDef guard fill:#fff3d6,stroke:#b54708,color:#111827

    A["fetch_trades(account_id)"] --> S1["Step 1 · POST SendRequest<br/>ndcdyn · token + query id"]
    S1 --> URL{"Statement URL on<br/>the allowlist?"}
    URL -->|"no"| E1["FlexQueryError.<br/>The URL is data from IBKR,<br/>not a constant — IBKR<br/>answers with a gdcdyn host"]
    URL -->|"yes"| S2["Step 2 · GET GetStatement<br/>reference code · 5 attempts"]
    S2 --> ST{"Status"}
    ST -->|"WhenAvailable<br/>or Warn 1019"| W["Not ready — sleep 3 s.<br/>1019 means 'generating'"]
    W --> S2
    ST -->|"Fail, other Warn"| E2["FlexQueryError with the code's<br/>remedy. 1001 is transient —<br/>retry, not a rate limit"]
    ST -->|"ready"| G{"Contains a<br/>FlexStatement element?"}
    G -->|"no"| E3["Refused. A non-statement was once<br/>imported as a valid 0-trade sync"]
    G -->|"yes"| P["parse"]
    P --> T2["store in the flex_* tables — one table<br/>per element, one column per attribute"]
    T2 --> D{"Drive: raw XML +<br/>SHA-256 manifest"}
    D -->|"fails"| NF["Logged, not raised —<br/>the pull goes on"]
    D -->|"ok"| R["return trades"]
    NF --> R

    class R,P ok
    class E1,E2,E3 err
    class URL,ST,G,D guard
```

Three things in that path are easy to get wrong and have been:

- **It is a two-request protocol across two hosts.** `SendRequest` goes to `ndcdyn`; the
  statement URL IBKR hands back is on `gdcdyn`. That URL is *data from IBKR*, not a constant,
  so it is checked against an allowlist before it is fetched.
- **`1001` is transient, not a rate limit.** Retry it. Diagnosing it as pacing cost several
  failed syncs (`CLAUDE.md` § API Docs First). `1019` and `WhenAvailable` both mean "still
  generating" and are what the five-attempt poll is for.
- **A 200 with no `FlexStatement` element is refused.** On 2026-07-02 such a document was
  parsed as a legitimate zero-trade import, and the sync looked successful.

Two steps are non-fatal. The store write: a refusal (a field the schema does not know, or a
store that cannot be written) is kept on `last_archive_result`, the tools lead with it, and
the XML is still archived, so the statement can be imported once the cause is fixed. And
the Drive branch: an archive or manifest failure is logged, and the pull goes on.

## What a pull leaves on Drive (2026-12-04)

A pull writes to Drive `account_data/` twice, and the two grow differently:

| File | Written | On Drive |
|---|---|---|
| The raw statement, `flex_{account_id}_{YYYY-MM-DD}_{ref_code}.xml` (`_archive_and_log`) | Every pull | A new file. A file of the same name (same day, same reference code) is replaced. The package deletes none. |
| `store.db` (`_backup_if_changed`, through `GDriveCache.upload_account_sqlite`) | After the pull, when the trades changed | The same file, replaced in place (`files().update`). Drive keeps the content it replaces as an older version. |

"The trades changed" is `flex_sync.dataset_fingerprint`, taken before and after the pull: the
rows of `flex_trade`, those whose source is Flex, and the newest Flex trade date. It reads
trades only. A pull that brings no new trade still writes to the store (its `flex_import_log`
row at least) and leaves the copy on Drive as it was, until a pull that changes the trades. A
fingerprint that cannot be taken uploads.

**Older versions of `store.db`, by Google's pages** (read 2026-12-04 with Firecrawl, two
made-up control pages answering "not found"; the Drive v3 discovery document is revision
`20261123`):

- The upload sets no `keepRevisionForever`, and its default is `false` on `files.update` and
  `files.create` (the discovery document). So the version a backup replaces is not pinned:
  "Purgeable revisions are typically preserved for 30 days, but can be purged earlier if a file
  has 100 revisions that aren't designated as "Keep Forever" and a new revision is uploaded"
  ([Manage file revisions](https://developers.google.com/workspace/drive/api/guides/manage-revisions)).
- What a file counts against the account, `quotaBytesUsed`: "This includes the head revision as
  well as previous revisions with `keepForever` enabled"
  ([files resource](https://developers.google.com/workspace/drive/api/reference/rest/v3/files)).
  No page says whether a purgeable version counts. Drive Help's two pages on storage
  ([9312312](https://support.google.com/drive/answer/9312312),
  [6374270](https://support.google.com/drive/answer/6374270)) do not mention versions.
- A version marked "Keep forever", by hand in Drive's *Manage versions* or by another program,
  stays until it is deleted: "Up to 200 revisions can be set to "Keep Forever" and they count
  towards your storage limit" (the same guide). This package never sets it. Whether Drive's web
  upload sets it on a file's first version, no Google page says.
- An older store can be restored only while its version exists: about 30 days, unless it is
  marked "Keep forever".

**Seen on 2026-12-03**, the first changed pull on the dedicated Drive account: "Storage used"
read 120.6 MB for `store.db` with two versions. Both count in full: the new store (63,385,600
bytes) and the first version, uploaded through Drive's web page on 2026-12-01 (63,029,248
bytes), are 120.56 MiB together. Read against the `quotaBytesUsed` description, that points to
a first version marked "Keep forever"; *Manage versions* shows whether it is.

**Seen on 2026-12-04**, in *Manage versions*: the first version, listed as "Version 1" under the
uploaded file's own date (Nov 29, 2:12 PM), offers Download and Delete only. The dialog says to
keep a temporary version by choosing **Keep forever** from that menu, and Google's guide says
"Once a blob file revision is set to "Keep Forever", it can only be downloaded or deleted". So
the web upload of 2026-12-01 marked it, and its 60.1 MiB stay until it is deleted (⋮ →
Delete). The package's own uploads leave no such mark. Other files first uploaded through
Drive's web page and since replaced by a program may hold a first version the same way (only
`store.db` was looked at); on this account those are small (`claudia.db`, ClaudIA's, is 3.2 MiB).

**What it adds up to.** At most, if every purgeable version counted: the store's size times the
changed pulls in 30 days, and a changed pull is at most one a day with a trade (Flex is T+1).
On 2026-12-04 the store is 60.4 MiB, and no month of the last twelve held more than 20 days
with a Flex trade (median 16): about 1.2 GiB at most. By the `quotaBytesUsed` description the
lasting cost is the current version plus any pinned one. The statements add a file per pull and
are kept: 53 on 2026-12-01, median 0.95 MiB, largest 4.49 MiB. At the 47 pulls on record since
2026-06-26, about 9 a month, that is under 10 MiB a month at the median size. "Each Google
Account includes up to 15 GB of storage, which is shared across Gmail, Google Drive, and Google
Photos" ([9312312](https://support.google.com/drive/answer/9312312)).

**The package's other Drive writes** are small. The market-data cache (`GDriveCache.save`) adds
a parquet file per new key, and the key holds the end date, so a new day is a new file; a key
saved again is replaced, and `manifest.json` is replaced on every save. `WebDocsStore.save_crawl`
replaces a page of the same name and the folder's `index.json`; `save_search` adds a new file
each time. On 2026-12-01 the market data held 0.2 MiB and the core's web docs 2.7 MiB.

## When a day's statement exists (2026-09-29)

IBKR publishes the **inclusion** cutoffs of a day's statement and no **availability** time:
"The statement cutoff time for commodities is generally 5:15 PM EST, and the statement cutoff
time for securities is generally 8:20 PM EST. Any trades executed for those asset classes
before the cutoff times will be reflected in your statement for the day" — and "IB-JP clients
have a statement cutoff time of around 6:00 AM ET" (Client Portal statements guide,
https://www.ibkrguides.com/clientportal/performanceandstatements/statements.htm, scraped
2026-09-29). Every Flex page, the Campus glossary and the ibkrguides Flex pages were read for
a retrieval time on 2026-09-25 and none states one.

**Measured instead, on the statements' own `<FlexStatement toDate>`** — 29 pulls by claudia_ui,
2026-06-26 → 09-28, at hours from 08:17 to 22:09 ET:

| When the pull ran (ET) | `toDate` |
|---|---|
| Mornings, the earliest 08:17 | the weekday before the pull's date — every one |
| Afternoons and evenings, the latest 22:09 | the weekday before — never the pull's own day |
| Saturday, Sunday, Monday | the Friday — every one |
| Monday 07-06, after the 07-03 US holiday | 07-03: statement days are **weekdays**, not exchange days |

A repeat request the same day returns IBKR's **cached** statement (the same reference number
and `whenGenerated`), so an extra pull costs one request and changes nothing; a statement that
is not finished is answered with an error code (1004 incomplete, 1005–1008 not ready, 1019 in
progress) and nothing is written.

**The rule that follows needs no clock and no exchange calendar** (operator, claudia_ui
2026-09-28): the newest statement that can exist at any instant is the one for the weekday
before today (ET) — `ibkr_core_mcp.store.newest_statement_day(now)` — and a store is current
when it holds that statement, read from the archive's own `stmt_to_date` (`toDate`), never
from a trade date, because a weekday with no fills still has a statement.
`SQLiteStore.get_trade_date_coverage`'s `stale` flag applies exactly this (claudia_ui #72,
register F19); before 2026-09-29 it compared the newest settled *trade* date with the NYSE
session before the last one and called a two-trading-day-old store current.

## The `trades` table is legacy: kept, not written, not read (2.2.0)

`store.db` holds two trade tables, and since 2.2.0 the package uses one of them. The trade
record is the generated `flex_*` tables, read through `flex_dataset.FlexDataset`. The plain
`trades` table, ten fields a row, is **legacy**: it stays in every store with every row it
holds, and nothing in the package writes it or reads it.

```mermaid
flowchart TB
    classDef ok fill:#e3f5e8,stroke:#1a7f37,color:#111827
    classDef legacy fill:#f3f4f6,stroke:#6b7280,color:#111827,stroke-dasharray:5 4
    classDef none fill:#fde3e1,stroke:#b42318,color:#111827

    F["Settled executions<br/>Flex statement, T+1<br/>fetch_trades · import_from_file"]
    L["Live executions, not yet on a statement<br/>get_trades(source='live')<br/>MCP server --stream"]

    subgraph DB["store.db"]
        X[("flex_* tables<br/>the trade record")]
        T[("trades<br/>LEGACY · ten fields")]
    end

    F -->|"every element<br/>source='flex'"| X
    L -->|"placeholder<br/>source='live'"| X

    X --> R["Every reader reads here:<br/>get_trades(source='store') · verify_flex_import<br/>ibkr://trades/recent · get_trade_date_coverage<br/>and a consumer, claudia_ui included"]
    T -.-> N["No writer and no reader in the package.<br/>The deprecated SQLiteStore.get_trades,<br/>get_all_execution_ids and upsert_trades<br/>still open it, and warn"]

    class X,R ok
    class T legacy
    class N none
```

- **Settled and live executions are stored in one place.** Settled: a Flex statement
  (`fetch_trades`, `import_from_file`; the tools `sync_flex_trades`, `sync_flex_archive` and
  `import_flex_file`), as rows with `source='flex'`. Live: the fills of
  `get_trades(source='live')` and of the MCP server's `--stream` loop, as placeholders with
  `source='live'` that their T+1 statement later lands on. A statement the Flex import
  refuses is not stored, and the tools say so ("⚠ … NOT stored"); `verify_flex_import`
  lists its file "refused at pull, re-import" until the file is imported.
- **Until 2.2.0 each of those also wrote `trades`, first.** A failure of that write left a
  statement or a streamed fill out of `flex_trade` (measured on scratch stores with that write
  made to fail, 2026-12-09), and `get_trades(source='live')` showed its warning for the wrong
  write. Nothing read what it wrote.
- **Why the table was set aside.** It holds a fill captured live and its statement row under
  two ids (1,388 rows for 1,255 executions on a real store, 2026-09-30), no realised figure
  for the 822 rows imported before 2026-05-26, and ten of the 85 attributes a `<Trade>`
  carries.
- **What a consumer does.** Read `FlexDataset.executions`, `trade_ids` and
  `realised_window`. A host that reads `trades` directly sees no row added after the upgrade.
  An existing `store.db` needs no change, and nothing in it is migrated or removed.

## Complete capture (2026-08-04)

Until 2.2.0 `fetch_trades` / `import_from_file` wrote **two** representations of every
statement; since 2.2.0 only the second:

1. the legacy `trades` table — 10 fields. Not written or read since 2.2.0; its rows stay
   (§ The `trades` table is legacy);
2. the complete archive — **one table per XML element type, one column per attribute**,
   generated by `scripts/audit_flex_xml.py` into `ibkr_core_mcp/flex_schema.py`.

The second exists because the first was silently lossy: a `<Trade>` element carries **85
attributes** and the parser kept 10. `mtmPnl`, `openCloseIndicator`, `conid`, `currency`,
`multiplier`, the cost basis and IBKR's `notes` codes were all discarded, and nothing
detected it for months because no check ever compared the database to the source XML.

```python
from ibkr_core_mcp.flex_import import parse_statement
parsed = parse_statement(xml_text, "flex_U1234567_2026-08-04.xml")
parsed.counts       # {'Trade': 100, 'Lot': 62, 'Order': 100, 'ConversionRate': 1014, ...}
```

Regenerate the schema whenever IBKR changes the statement shape:

```bash
python scripts/fetch_flex_archive.py                               # refresh the archive first
python scripts/audit_flex_xml.py --src ~/.ibkr_core/flex_archive   # audit + schema
python scripts/rebuild_flex_dataset.py --db ~/.ibkr_core/store.db --dry-run   # rehearse
python scripts/rebuild_flex_dataset.py --db ~/.ibkr_core/store.db  # rebuild, then gate
python scripts/audit_flex_dataset.py --db ~/.ibkr_core/store.db    # the gate on its own
```

**These scripts refuse rather than proceed** (all four gained guards on 2026-08-10, after
an audit found that each ended in an unconditional `return 0`):

| Situation | What happens |
|---|---|
| Archive holds an unparseable file or an IBKR error payload | `rebuild` exits 2 **before** dropping anything. No override flag exists. |
| `flex_trade` holds `source='live'` rows | `rebuild` exits 2 — those Client-Portal fills are awaiting their T+1 statement and exist in no XML file. `--drop-live` discards them explicitly. |
| Any rebuild that drops tables | A `store.db.pre-rebuild-<timestamp>.bak` snapshot is taken first, via SQLite's online-backup API. `--no-backup` opts out. |
| `--src` is empty, or the regenerated schema would **lose** an element or attribute | `audit_flex_xml` exits 2 without writing `flex_schema.py`. `--allow-shrink` overrides. |
| A local archive file does not match Drive's `md5Checksum` | `fetch_flex_archive` exits 2 and writes no manifest. |
| The archive is missing a statement `flex_import_log` recorded | The gate fails check `0b`. **Refresh the archive before trusting a red gate** — a stale source of truth produces false reds as readily as a missing check produces false greens. |

`rebuild_flex_dataset.py` now runs the gate and returns its exit code, which is what its
docstring promised from the beginning. There is deliberately no `--skip-audit`.

**An unknown attribute is a hard error.** If IBKR adds a field, `parse_statement` raises
rather than discarding it — the import fails loudly and names the attribute.

### Field semantics that are easy to get wrong

| Field | Meaning |
|---|---|
| `fifoPnlRealized` on `<Trade>` | **Realised P/L. This is the authoritative figure.** Net of the wash-sale adjustment, exactly as IBKR reports it. |
| `fifoPnlRealized` on `<Lot>` | Tax-lot detail **before** the wash-sale adjustment. Summing it overstates losses. Not a substitute for the above. |
| `fifoPnlRealized` on `<WashSale>` | The disallowed loss that IBKR adds back. |
| `mtmPnl` | Mark-to-market P/L — a **different accounting methodology**, not a different view of the same number. Opening and closing transactions are not matched; commissions are not netted. |
| `tradePnl` | **Does not exist in the XML.** A parser reading it always fell through to `fifoPnlRealized`. |
| `openCloseIndicator` | `O` / `C` / `C;O` (a position flip) / empty (forex). **Do not filter realised P&L on it** — see below. |
| `notes` | Semicolon-delimited statement codes — see `flex_import.STATEMENT_CODES`. `L` = *ordered by IB (margin violation)*, `ST`/`LT` = short/long-term P/L. |

### How to compute realised P&L (settled 2026-08-04)

```sql
SELECT SUM(fifo_pnl_realized) FROM flex_trade WHERE source='flex';
```

**No open/close filter.** Verified against IBKR's own `SymbolSummary` totals in **20 of 20**
archived statements, to the cent.

Two traps, both of which this project fell into before measuring:

1. **Filtering on `openCloseIndicator LIKE '%C%'` is wrong.** Some *opening* trades carry
   realised P&L — a buy that closes a short and opens a long is flagged `O`. One 2025
   statement differs by exactly the 1,071.75 held on two such rows.
2. **`<Lot>` is not "the fuller record".** It is pre-wash-sale detail. The exact
   relationship, holding in all 20 statements and on the deduplicated database:

   ```
   Trade.fifoPnlRealized  ==  Lot.fifoPnlRealized  +  WashSale.fifoPnlRealized
   ```

   which is IBKR's documented behaviour: *"For wash sales, the Realized P/L column will
   contain the net realized amount, including loss disallowed."*
   ([trades_realizedsummary.htm](https://www.ibkrguides.com/reportingreference/reportguide/trades_realizedsummary.htm))

This also explains the symptom that started the whole rebuild — equity closes reporting
**exactly 0.00 realised P&L**. Those positions were re-bought inside 30 days, so the entire
loss was disallowed as a wash sale. Correct tax accounting, faithfully reported by IBKR;
never a parser bug.

`<Lot>` remains worth storing: it carries `openDateTime` and `holdingPeriodDateTime`, which
is where holding-period and short-vs-long-term analysis has to come from.

### Calendar-year totals vs IBKR annual statements

Per-statement agreement does not by itself prove that bucketing by **calendar year**
reproduces IBKR's annual figure: an annual statement runs *first trading day → last trading
day*, not Jan 1 → Dec 31, so a trade could in principle sit outside every annual window and
be counted by us but not by IBKR.

Checked directly against the archived annual statements (2026-08-04) — every year
reconciles, and **no trading day in six years falls outside an annual window**:

| Year | IBKR statement window | IBKR annual total | Our `substr(trade_date,1,4)` bucket |
|---|---|---:|---:|
| 2020 | 20200102 – 20201231 | 180.84 | 180.84 |
| 2021 | 20210104 – 20211231 | 1,419.25 | 1,419.25 |
| 2022 | 20220103 – 20221230 | 10,333.51 | 10,333.51 |
| 2023 | 20230102 – 20231229 | 3,806.15 | 3,806.15 |
| 2024 | 20240101 – 20241231 | 5,635.16 | 5,635.16 |
| 2025 | 20250101 – 20251231 | −11,032.50 | −11,032.50 |

2026 is year-to-date (−8,767.40 through 2026-08-04); no annual statement exists for it yet.

`scripts/audit_flex_dataset.py` re-runs this as checks **17c** and **17d**. Annual statements
are identified from their dates (same calendar year, opening in the first week, closing in
the last), not from filenames, so the check keeps working as new years are archived.

Check **17a** exists because that discovery step could previously find nothing and take
17c/17d with it: both sat inside `if annual:`, so an archive of only quarterly statements —
or a re-pull starting `20260108`, one day past the hardcoded window — removed the
reconciliation entirely while the summary went on reporting "N/N checks passed" about a set
that no longer contained it. The gate now declares its expected check ids up front and fails
any that did not run, so the denominator cannot shrink to match the checks that survived.

**On the 2026-07-02 statement.** `flex_UXXXX699_2026-07-02_2928480049.xml` was a 226-byte
`<FlexStatementResponse>` carrying `ErrorCode 1019` ("Statement generation in progress" —
[official codes](https://www.ibkrguides.com/clientportal/performanceandstatements/flex3error.htm)),
not a statement. It contributed zero rows, and `flex_query._get_statement` has retried that
condition since the incident. The local copy was deleted on 2026-08-10 and
`fetch_flex_archive.py` now refuses any payload whose root is not `<FlexQueryResponse>`,
because the Drive copy still exists and a plain local delete came straight back on the next
fetch. `flex_import_log` still holds its row (id 13, `raw_trade_count=0`), which is what
check `0b` reports.

`<Trade>`, `<Lot>`, `<Order>`, `<WashSale>`, `<SymbolSummary>` and `<AssetSummary>` are the
**same 85-attribute shape** distinguished by `levelOfDetail`, and are siblings under
`<Trades>` — `<Lot>` is *not* nested inside `<Trade>`. `Lot.transactionID` identifies the
**opening** transaction while `Lot.tradeDate` is the **closing** date, so joining lots to
trades on `transactionID` matches the open, not the close.

**Constraints:**
- Flex Token and Query ID must be configured manually on the IBKR website — they are not the same as Client Portal credentials
- Statement generation is asynchronous; `FlexQueryClient` polls up to 5 times, 3 s apart (~12 s worst case), before raising `FlexQueryError`
- **One-day availability lag:** a trade executed on day T is never in Flex on day T itself —
  it becomes available only when you query on day T+1, after IBKR's overnight batch runs.
  Querying on day T returns trades only through T-1. For same-day fills, use the Client Portal
  API (`/iserver/account/trades`, 7-day window) instead — see the note at the top of this doc.
- `fetch_trades`'s optional `start_date`/`end_date` (format `YYYYMMDD`) override the date range
  configured in the Flex query itself, capped at a 365-day range per request (an IBKR Flex Web
  Service limit, not a limitation of this client)
- Rate limit: max 1 request/second, 10 requests/minute per Flex token (IBKR error 1018 if exceeded)
