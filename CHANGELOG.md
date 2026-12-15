# Changelog

## 0.1.0

First release.

- Parse SQLite `EXPLAIN QUERY PLAN` output offline: the tree text printed by the `sqlite3`
  shell (`QUERY PLAN` header optional, `|--`/`` `-- `` connectors and three-character
  prefixes) and `(id, parent, notused, detail)` rows. Recognizes scans, index and covering
  index searches, integer/primary key lookups, automatic covering indexes, temporary
  B-trees and wrapper nodes such as compound queries, subqueries and `MULTI-INDEX OR`.
- `sqliteplan show FILE [--db DB] [--json]`: print the parsed tree with node details and a
  summary of nodes, scans, searches, temp B-trees and automatic indexes; optionally
  annotate nodes with row estimates from `sqlite_stat1`.
- `sqliteplan check FILE [--db DB] [--json]`: report `full-scan`, `automatic-index` and
  `temp-btree` warnings and `missing-statistics` info findings; exit 1 on warnings or
  errors and 0 when clean or only informational findings remain.
- `sqliteplan query DB SQL [--json]`: open a database read-only, run `EXPLAIN QUERY PLAN`
  for one `SELECT`/`WITH` statement without executing it, show the annotated plan and check
  it. Mutating statements and multiple statements are rejected.
- ANALYZE estimate helpers read `sqlite_stat1` table and index statistics and estimate
  scanned/searched rows from equality-term positions.
- Deterministic synthetic example plans, `tools/make_demo.py --check`, README drift check
  and Python 3.9 compatibility guard.
- 199 unit tests; MIT licensed.
