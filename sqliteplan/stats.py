"""Read SQLite ANALYZE statistics (``sqlite_stat1``) and estimate node rows."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from sqliteplan.errors import DatabaseError
from sqliteplan.model import KIND_SCAN, KIND_SEARCH, Plan, PlanNode


@dataclass
class Statistics:
    """Schema names and parsed ``sqlite_stat1`` rows for one database."""

    known_tables: Set[str] = field(default_factory=set)
    table_rows: Dict[str, int] = field(default_factory=dict)
    index_stats: Dict[Tuple[str, str], List[int]] = field(default_factory=dict)
    has_stat1: bool = False

    def estimate_scan(self, node: PlanNode) -> Optional[int]:
        if node.table is None:
            return None
        if node.index and (node.table, node.index) in self.index_stats:
            numbers = self.index_stats[(node.table, node.index)]
            if numbers:
                return numbers[0]
        return self.table_rows.get(node.table)

    def estimate_search(self, node: PlanNode) -> Optional[int]:
        if node.index_mode in ("integer primary key", "primary key"):
            return 1 if node.equalities >= 1 else None
        if node.index_mode == "automatic covering index":
            return None
        if node.table is not None and node.index:
            numbers = self.index_stats.get((node.table, node.index))
            if numbers:
                if node.equalities <= 0:
                    return numbers[0]
                position = min(node.equalities, len(numbers) - 1)
                return numbers[position]
        return None

    def estimate(self, node: PlanNode) -> Optional[int]:
        if node.kind == KIND_SCAN:
            return self.estimate_scan(node)
        if node.kind == KIND_SEARCH:
            return self.estimate_search(node)
        return None


def read_statistics(connection: sqlite3.Connection) -> Statistics:
    """Read table names and sqlite_stat1 from an open connection."""

    stats = Statistics()
    try:
        rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        for row in rows:
            stats.known_tables.add(str(row[0]))
    except sqlite3.Error as exc:
        raise DatabaseError("cannot read database schema: {}".format(exc)) from exc

    try:
        rows = connection.execute("SELECT tbl, idx, stat FROM sqlite_stat1").fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            return stats
        raise DatabaseError("cannot read sqlite_stat1: {}".format(exc)) from exc
    except sqlite3.Error as exc:
        raise DatabaseError("cannot read sqlite_stat1: {}".format(exc)) from exc

    stats.has_stat1 = True
    for tbl, idx, stat in rows:
        table = str(tbl)
        numbers: List[int] = []
        for token in str(stat or "").split():
            try:
                numbers.append(int(token))
            except ValueError:
                continue
        if not numbers:
            continue
        if idx is None:
            stats.table_rows[table] = numbers[0]
        else:
            index = str(idx)
            stats.index_stats[(table, index)] = numbers
            if table not in stats.table_rows:
                stats.table_rows[table] = numbers[0]
    return stats


def annotate_plan(plan: Plan, stats: Optional[Statistics]) -> None:
    """Attach estimated row counts to every scan and search node."""

    if stats is None:
        return
    for node in plan.nodes():
        node.est_rows = stats.estimate(node)
