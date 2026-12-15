"""Static checks over parsed SQLite query plans."""

from __future__ import annotations

from typing import List, Optional, Set

from sqliteplan.model import (
    KIND_SCAN,
    KIND_SEARCH,
    KIND_TEMP_BTREE,
    SEVERITY_INFO,
    SEVERITY_WARNING,
    Finding,
    Plan,
    PlanNode,
)
from sqliteplan.stats import Statistics, annotate_plan


def _scan_finding(node: PlanNode) -> Optional[Finding]:
    if node.constant or node.subquery or not node.table:
        return None
    if node.index:
        message = 'full scan of {} "{}" on table "{}"'.format(
            node.index_mode or "index", node.index, node.table
        )
    else:
        message = 'full table scan of "{}"'.format(node.table)
    return Finding(
        code="full-scan",
        severity=SEVERITY_WARNING,
        message=message,
        line=node.line,
        detail=node.detail,
        table=node.table,
        index=node.index,
        est_rows=node.est_rows,
    )


def _search_finding(node: PlanNode) -> Optional[Finding]:
    if node.index_mode == "automatic covering index":
        return Finding(
            code="automatic-index",
            severity=SEVERITY_WARNING,
            message='automatic covering index built for table "{}" (consider a persistent index)'.format(
                node.table or "?"
            ),
            line=node.line,
            detail=node.detail,
            table=node.table,
            index=None,
            est_rows=node.est_rows,
        )
    return None


def _temp_finding(node: PlanNode) -> Finding:
    use = node.temp_use or "sorting"
    return Finding(
        code="temp-btree",
        severity=SEVERITY_WARNING,
        message="temporary B-tree needed for {}".format(use),
        line=node.line,
        detail=node.detail,
        table=None,
        index=None,
        est_rows=None,
    )


def check_plan(plan: Plan, stats: Optional[Statistics] = None) -> List[Finding]:
    """Return findings for a plan, ordered by plan line."""

    if stats is not None:
        annotate_plan(plan, stats)
    findings: List[Finding] = []
    reported_missing: Set[str] = set()
    for node in plan.nodes():
        finding: Optional[Finding] = None
        if node.kind == KIND_SCAN:
            finding = _scan_finding(node)
        elif node.kind == KIND_SEARCH:
            finding = _search_finding(node)
        elif node.kind == KIND_TEMP_BTREE:
            finding = _temp_finding(node)
        if finding is not None:
            findings.append(finding)
        if (
            stats is not None
            and node.kind in (KIND_SCAN, KIND_SEARCH)
            and node.table
            and node.table in stats.known_tables
            and node.table not in stats.table_rows
            and node.table not in reported_missing
        ):
            reported_missing.add(node.table)
            findings.append(
                Finding(
                    code="missing-statistics",
                    severity=SEVERITY_INFO,
                    message='no ANALYZE statistics for table "{}" (run ANALYZE)'.format(node.table),
                    line=node.line,
                    detail=node.detail,
                    table=node.table,
                    index=None,
                    est_rows=node.est_rows,
                )
            )
    return findings
