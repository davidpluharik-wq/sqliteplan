"""Data structures for parsed SQLite query plans."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

KIND_SCAN = "scan"
KIND_SEARCH = "search"
KIND_TEMP_BTREE = "temp-btree"
KIND_OTHER = "other"

SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"
SEVERITY_INFO = "info"

SEVERITY_ORDER = {SEVERITY_ERROR: 0, SEVERITY_WARNING: 1, SEVERITY_INFO: 2}


@dataclass
class PlanNode:
    """One line of an EXPLAIN QUERY PLAN tree."""

    detail: str
    depth: int = 0
    line: int = 0
    children: List["PlanNode"] = field(default_factory=list)

    kind: str = KIND_OTHER
    table: Optional[str] = None
    index: Optional[str] = None
    index_mode: Optional[str] = None
    terms: List[str] = field(default_factory=list)
    equalities: int = 0
    temp_use: Optional[str] = None
    constant: bool = False
    subquery: bool = False
    est_rows: Optional[int] = None

    def add_child(self, child: "PlanNode") -> None:
        self.children.append(child)

    def walk(self) -> List["PlanNode"]:
        """Depth-first pre-order traversal including this node."""

        result: List[PlanNode] = [self]
        for child in self.children:
            result.extend(child.walk())
        return result

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "detail": self.detail,
            "line": self.line,
            "depth": self.depth,
            "kind": self.kind,
            "table": self.table,
            "index": self.index,
            "index_mode": self.index_mode,
            "terms": list(self.terms),
            "equalities": self.equalities,
            "temp_use": self.temp_use,
            "constant": self.constant,
            "subquery": self.subquery,
            "est_rows": self.est_rows,
            "children": [child.to_dict() for child in self.children],
        }
        return data


@dataclass
class Plan:
    """A forest of query-plan nodes plus the raw text it came from."""

    roots: List[PlanNode] = field(default_factory=list)
    source: str = "<plan>"
    sql: Optional[str] = None

    def nodes(self) -> List[PlanNode]:
        """Return every node in depth-first pre-order."""

        result: List[PlanNode] = []
        for root in self.roots:
            result.extend(root.walk())
        return result

    def summary(self) -> Dict[str, Any]:
        nodes = self.nodes()
        counts = {
            "nodes": len(nodes),
            "scans": sum(1 for node in nodes if node.kind == KIND_SCAN),
            "searches": sum(1 for node in nodes if node.kind == KIND_SEARCH),
            "temp_btrees": sum(1 for node in nodes if node.kind == KIND_TEMP_BTREE),
            "automatic_indexes": sum(
                1 for node in nodes if node.index_mode == "automatic covering index"
            ),
            "max_depth": max((node.depth for node in nodes), default=0),
        }
        return counts

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "source": self.source,
            "sql": self.sql,
            "roots": [root.to_dict() for root in self.roots],
            "summary": self.summary(),
        }
        return data


@dataclass
class Finding:
    """A single diagnostic produced by the checker."""

    code: str
    severity: str
    message: str
    line: int
    detail: str
    table: Optional[str] = None
    index: Optional[str] = None
    est_rows: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "line": self.line,
            "detail": self.detail,
            "table": self.table,
            "index": self.index,
            "est_rows": self.est_rows,
        }


def summarize_findings(findings: List[Finding]) -> Dict[str, Any]:
    counts = {SEVERITY_ERROR: 0, SEVERITY_WARNING: 0, SEVERITY_INFO: 0}
    by_code: Dict[str, int] = {}
    for finding in findings:
        counts[finding.severity] = counts.get(finding.severity, 0) + 1
        by_code[finding.code] = by_code.get(finding.code, 0) + 1
    return {
        "total": len(findings),
        "errors": counts[SEVERITY_ERROR],
        "warnings": counts[SEVERITY_WARNING],
        "infos": counts[SEVERITY_INFO],
        "by_code": dict(sorted(by_code.items())),
    }


def finding_fails(findings: List[Finding]) -> bool:
    """Warnings and errors fail; info findings are advisory."""

    return any(finding.severity in (SEVERITY_ERROR, SEVERITY_WARNING) for finding in findings)
