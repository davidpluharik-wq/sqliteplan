# sqliteplan

[![CI](https://github.com/davidpluharik-wq/sqliteplan/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/davidpluharik-wq/sqliteplan/actions/workflows/ci.yml)

Read SQLite `EXPLAIN QUERY PLAN` output offline: parse the plan tree, flag full table scans,
temporary B-trees and automatic indexes, and attach row estimates from existing `ANALYZE`
statistics. Python 3.9+, zero runtime dependencies (stdlib `sqlite3` only).

SQLite's query planner is good, but the text it prints only hints at problems. `sqliteplan`
turns a saved plan (or a read-only query against a database file) into a checked report you
can read in a terminal or fail a build on.

## What it does

- **Parse** the tree printed by the `sqlite3` shell (`QUERY PLAN` followed by `|--`/`` `-- ``
  lines) into a normalized plan.
- **Show** the plan with a summary of nodes, scans, searches, temp B-trees and automatic
  indexes, optionally annotating each node with estimated rows from `--db`.
- **Check** for warnings: full table scans (including covering-index scans), temporary
  B-trees for ORDER BY / GROUP BY / DISTINCT, and automatic covering indexes that hint at a
  missing persistent index.
- **Query** one `SELECT`/`WITH` statement against a database read-only and run the same
  checks, with table row counts from `sqlite_stat1` when `ANALYZE` has been run.

## Quick start

```console
$ sqliteplan show examples/orders.plan
QUERY PLAN
|--SCAN orders
|--SEARCH customers USING AUTOMATIC COVERING INDEX (region=?)
|--SEARCH items USING COVERING INDEX idx_items_order (order_id=?)
`--USE TEMP B-TREE FOR ORDER BY

Summary: 4 nodes, 1 scan, 2 searches, 1 temp B-tree, 1 automatic index
```

```console
$ sqliteplan check examples/orders.plan
line 2: warning [full-scan] full table scan of "orders"
line 3: warning [automatic-index] automatic covering index built for table "customers" (consider a persistent index)
line 5: warning [temp-btree] temporary B-tree needed for ORDER BY
3 findings: 0 errors, 3 warnings, 0 infos
```

`check` exits 1 when warnings exist. A plan where every lookup uses an index is silent:

```console
$ sqliteplan show examples/clean.plan
QUERY PLAN
|--SEARCH orders USING INDEX idx_orders_user (user_id=?)
|--SEARCH items USING COVERING INDEX idx_items_order (order_id=?)
`--SEARCH customers USING INTEGER PRIMARY KEY (rowid=?)

Summary: 3 nodes, 0 scans, 3 searches, 0 temp B-trees, 0 automatic indexes
```

```console
$ sqliteplan check examples/clean.plan
no findings
```

## Install

```sh
python -m pip install .
sqliteplan --version   # sqliteplan 0.1.0
```

Or run it straight from a checkout with `python -m sqliteplan`.

## Commands

### `sqliteplan show FILE [--db DB] [--json]`

Parses a saved plan file and prints the tree, the node detail copied verbatim, and a summary.
With `--db`, scans and searches are annotated with estimated row counts from `sqlite_stat1`
when statistics are available. `--json` emits the plan as nested roots with node attributes
(`kind`, `table`, `index`, `index_mode`, `terms`, `equalities`, `temp_use`, `est_rows`) and
the summary counts.

### `sqliteplan check FILE [--db DB] [--json]`

Runs the checks and prints one finding per line, ordered by plan line, then a summary.
Exit status is 1 when there is at least one warning or error; informational findings do not
fail. With `--db`, a referenced table that is present in the schema but has no `sqlite_stat1`
row produces one `missing-statistics` info finding.

### `sqliteplan query DB SQL [--json]`

Opens `DB` read-only, runs `EXPLAIN QUERY PLAN` for one `SELECT` or `WITH` query, prints the
annotated plan followed by the findings, and exits 1 when warnings exist. The query is never
executed, so it cannot change rows. A trailing semicolon is fine; extra statements are
rejected with exit code 2.

```sh
sqliteplan query app.db "SELECT * FROM orders ORDER BY created_at"
sqliteplan query app.db "SELECT * FROM orders WHERE user_id = 1" --json
```

`--json` can be placed before or after the subcommand. Example finding JSON:

```json
{
  "findings": [
    {
      "code": "full-scan",
      "severity": "warning",
      "message": "full table scan of \"orders\"",
      "line": 2,
      "detail": "SCAN orders",
      "table": "orders",
      "index": null,
      "est_rows": null
    }
  ],
  "summary": {"total": 1, "errors": 0, "warnings": 1, "infos": 0, "by_code": {"full-scan": 1}}
}
```

## Plan input formats

`show` and `check` read the tree text produced by the `sqlite3` shell when
`EXPLAIN QUERY PLAN` is run:

```text
QUERY PLAN
|--SCAN orders
|--SEARCH items USING INDEX idx_items_order (order_id=?)
`--USE TEMP B-TREE FOR ORDER BY
```

The `QUERY PLAN` header is optional; blank lines are ignored. Nested nodes use the standard
three-character tree prefixes (`|  ` and spaces) followed by `|--` or `` `-- ``. The `query`
command builds the same structure directly from the `(id, parent, notused, detail)` rows
returned by SQLite, so it does not depend on shell formatting.

Parsed node details include:

- `SCAN <table>` and `SCAN <table> USING INDEX|COVERING INDEX <index>`
- `SEARCH <table> USING INDEX|COVERING INDEX <index> (<terms>)`
- `SEARCH <table> USING INTEGER PRIMARY KEY|PRIMARY KEY (<terms>)` (a
  `WITHOUT ROWID` table reports `USING PRIMARY KEY`)
- `SEARCH <table> USING AUTOMATIC COVERING INDEX (<terms>)`
- `USE TEMP B-TREE FOR ORDER BY|GROUP BY|DISTINCT|RIGHT PART OF ORDER BY`
- wrapper nodes such as `COMPOUND QUERY`, `MERGE (UNION)`, `MATERIALIZE`, `CO-ROUTINE`,
  `MULTI-INDEX OR`, `INDEX 1`, `LIST SUBQUERY 1` and `CORRELATED SCALAR SUBQUERY 1`, which
  are kept in the tree and never flagged themselves.

`SCAN CONSTANT ROW`, `SCAN <n> CONSTANT ROWS` and `SCAN (subquery-...)` are parsed but not
reported as full scans. Terms inside `(...)` are split on ` AND `; a term counts as an
equality (for row estimation) unless it contains `<`, `>`, `!`, `<=`, `>=`, `!=`, `<>`,
`==` or `LIKE`.

## Checks and finding codes

| Code | Severity | Meaning |
| --- | --- | --- |
| `full-scan` | warning | `SCAN` of a table without an index, or a scan of a full covering index (`SCAN t USING COVERING INDEX idx`). |
| `automatic-index` | warning | `SEARCH ... USING AUTOMATIC COVERING INDEX` — SQLite built a transient index, hinting at a missing persistent index. |
| `temp-btree` | warning | `USE TEMP B-TREE FOR ...` — rows must be sorted or grouped at runtime. |
| `missing-statistics` | info | With `--db`/`query`: the table exists in the schema but has no `sqlite_stat1` row (run `ANALYZE`). |

## ANALYZE estimates

`sqlite_stat1` stores rows such as `orders|idx_orders_user|1000 25`, meaning 1000 rows in the
table and about 25 rows per `user_id`. `sqliteplan` reads that table when `--db` is passed or
when `query` opens the database, and attaches an estimate to each scan/search:

- table scan (`SCAN t`): table row count;
- index or covering-index scan: the index's first statistic (table row count);
- `SEARCH ... USING INDEX idx (a=? AND b=?)`: the statistic at position equal to the number
  of equality terms (capped at the last number); with no equality terms the full row count;
- `SEARCH ... USING INTEGER PRIMARY KEY` / `PRIMARY KEY` with an equality: 1 row;
- automatic covering indexes and unknown/alias table names: no estimate.

These are SQLite's own coarse `sqlite_stat1` heuristics, not a cost model: range terms, OR
clauses and `IN` lists use the equality-position fallback, and aliases (for example
`SCAN o` where `o` is an alias) are not resolved without the original SQL. Run `ANALYZE`
after large data changes for meaningful numbers.

## Exit codes and errors

| Command | Exit 0 | Exit 1 | Exit 2 |
| --- | --- | --- | --- |
| `show` | plan printed | — | unreadable file, bad plan syntax, invalid database |
| `check` | no findings, or only info findings | at least one warning or error | unreadable file, bad plan syntax, invalid database |
| `query` | no findings, or only info findings | at least one warning or error | invalid database, empty or non-SELECT/WITH SQL, SQL error |

Errors are printed to stderr as `sqliteplan: <message>` without a traceback, for example:

```sh
sqliteplan show missing.plan
# sqliteplan: cannot read missing.plan: No such file or directory
```

## Security note

`sqliteplan` never applies, executes or explains mutating SQL. `check --db` and `show --db`
only read `sqlite_master` and `sqlite_stat1` through a read-only connection
(`file:...?mode=ro` plus `PRAGMA query_only = ON`). `query` accepts only one `SELECT` or
`WITH` statement and runs `EXPLAIN QUERY PLAN` on it, which prepares a plan without producing
rows. It never connects to a network, never loads extensions and writes nothing to the
database. Still treat database files from untrusted sources with normal care, since SQLite
itself parses them.

## Development

```sh
python -m unittest discover -s tests -t .
python tools/make_demo.py --check
python scripts/check_readme.py
```

Linting uses `ruff` (line length 100, target Python 3.9, rules E/F/I/B, E501 ignored):

```sh
ruff check .
ruff format --check .
```

CI runs the suite on Python 3.9, 3.11, 3.13 and 3.14, checks the demo files and README
console blocks, and runs ruff.

## Limitations

- Only the tree text produced by the `sqlite3` shell is accepted for plan files; driver row
  output must go through the library's `parse_plan_rows` or the `query` command.
- Row estimates come from `sqlite_stat1` arithmetic only; there is no SQLite cost-model
  simulation and no suggestion of specific `CREATE INDEX` statements beyond the
  `automatic-index` warning.
- Table aliases in saved plan text (`SCAN o`) are not resolved to real table names, so those
  nodes get no row estimate and no missing-statistics info; the raw plan line is still shown.
- `query` plans a single `SELECT`/`WITH` statement; `EXPLAIN ANALYZE`, `EXPLAIN` bytecode and
  mutating statements are rejected.
- Plan text differs across SQLite versions, and `sqlite_stat1` is only as fresh as the last
  `ANALYZE`. The tool reports what SQLite printed; it does not verify it against a specific
  SQLite version.
- Views and subqueries are reported from the plan as SQLite expanded them; temporary tables
  and virtual-table details are passed through without special analysis.

## License

MIT — Copyright (c) 2026 David Pluhařík. See [LICENSE](LICENSE).
