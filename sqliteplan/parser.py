"""Parse SQLite EXPLAIN QUERY PLAN output.

Two input shapes are supported:

* the tree text printed by the ``sqlite3`` shell (``QUERY PLAN`` followed by
  ``|--``/`` `-- `` lines), and
* the ``(id, parent, notused, detail)`` rows returned by a driver.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqliteplan.errors import PlanParseError
from sqliteplan.model import (
    KIND_OTHER,
    KIND_SCAN,
    KIND_SEARCH,
    KIND_TEMP_BTREE,
    Plan,
    PlanNode,
)

TEMP_PREFIX = "USE TEMP B-TREE FOR "
AUTOMATIC_PREFIX = "AUTOMATIC COVERING INDEX"
TREE_BRANCH = "|--"
TREE_LAST = "`--"
TREE_PAD = "   "
TREE_PIPE = "|  "


def _split_terms(raw: str) -> List[str]:
    text = raw.strip()
    if not text:
        return []
    parts = text.split(" AND ")
    return [part.strip() for part in parts if part.strip()]


def _is_equality(term: str) -> bool:
    if "=" not in term:
        return False
    for operator in (">=", "<=", "!=", "<>", "=="):
        if operator in term:
            return False
    if ">" in term or "<" in term:
        return False
    if " LIKE " in term.upper():
        return False
    return True


def _parse_using(node: PlanNode, using_part: str) -> None:
    text = using_part.strip()
    terms: List[str] = []
    prefix = text
    if text.endswith(")") and " (" in text:
        prefix, raw_terms = text.rsplit(" (", 1)
        prefix = prefix.strip()
        terms = _split_terms(raw_terms[:-1])
    upper = prefix.upper()
    mode: Optional[str] = None
    index: Optional[str] = None
    if upper in ("INTEGER PRIMARY KEY", "PRIMARY KEY"):
        mode = upper.lower()
    elif upper.startswith(AUTOMATIC_PREFIX) or (
        upper.startswith("AUTOMATIC ") and "COVERING INDEX" in upper
    ):
        mode = "automatic covering index"
    elif upper.startswith("COVERING INDEX "):
        mode = "covering index"
        index = prefix[len("COVERING INDEX ") :].strip()
    elif upper.startswith("INDEX "):
        mode = "index"
        index = prefix[len("INDEX ") :].strip()
    else:
        mode = prefix.lower() if prefix else None
    node.index_mode = mode
    node.index = index if index else None
    node.terms = terms
    node.equalities = sum(1 for term in terms if _is_equality(term))


def parse_detail(detail: str) -> PlanNode:
    """Create a node from one EXPLAIN QUERY PLAN detail string."""

    text = detail.strip()
    node = PlanNode(detail=text)
    upper = text.upper()
    if text.startswith("SCAN "):
        rest = text[len("SCAN ") :].strip()
        if rest.upper() in ("CONSTANT ROW",) or re.match(r"^\d+ CONSTANT ROWS?$", rest):
            node.kind = KIND_SCAN
            node.constant = True
            return node
        if rest.startswith("("):
            node.kind = KIND_SCAN
            node.subquery = True
            return node
        node.kind = KIND_SCAN
        if " USING " in rest:
            target, using_part = rest.split(" USING ", 1)
            node.table = target.strip() or None
            _parse_using(node, using_part)
        else:
            node.table = rest or None
        return node
    if text.startswith("SEARCH "):
        rest = text[len("SEARCH ") :].strip()
        if " USING " in rest:
            target, using_part = rest.split(" USING ", 1)
            node.kind = KIND_SEARCH
            node.table = target.strip() or None
            _parse_using(node, using_part)
        else:
            node.kind = KIND_OTHER
            node.table = rest or None
        return node
    if upper.startswith(TEMP_PREFIX.upper()):
        node.kind = KIND_TEMP_BTREE
        node.temp_use = text[len(TEMP_PREFIX) :].strip()
        return node
    node.kind = KIND_OTHER
    return node


def _tree_depth(line: str, line_no: int, source: str) -> Tuple[int, str]:
    depth = 0
    rest = line
    while rest.startswith(TREE_PIPE) or rest.startswith(TREE_PAD):
        depth += 1
        rest = rest[3:]
    if rest.startswith(TREE_BRANCH) or rest.startswith(TREE_LAST):
        return depth, rest[3:].strip()
    raise PlanParseError(
        line_no,
        "expected a tree connector ('|--' or '`--')",
        source,
    )


def parse_plan_text(text: str, source: str = "<plan>") -> Plan:
    """Parse the tree text printed by the sqlite3 shell."""

    roots: List[PlanNode] = []
    stack: List[PlanNode] = []
    saw_node = False
    for line_no, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip("\r\n")
        stripped = line.strip()
        if not stripped:
            continue
        if not saw_node and stripped.upper().startswith("QUERY PLAN"):
            continue
        depth, detail = _tree_depth(line.rstrip(), line_no, source)
        if not detail:
            raise PlanParseError(line_no, "missing plan detail after tree connector", source)
        if depth > 0 and not stack:
            raise PlanParseError(line_no, "child node has no parent", source)
        if depth > len(stack):
            raise PlanParseError(line_no, "node is indented deeper than its parent", source)
        node = parse_detail(detail)
        node.depth = depth
        node.line = line_no
        if depth == 0:
            roots.append(node)
            stack = [node]
        else:
            stack = stack[:depth]
            stack[-1].add_child(node)
            stack.append(node)
        saw_node = True
    if not roots:
        raise PlanParseError(1, "no query plan nodes found", source)
    return Plan(roots=roots, source=source)


def parse_plan_rows(
    rows: Iterable[Sequence[Any]],
    source: str = "<database>",
    sql: Optional[str] = None,
) -> Plan:
    """Build a plan from ``(id, parent, notused, detail)`` rows."""

    entries: List[Tuple[PlanNode, int, int]] = []
    by_id: Dict[int, PlanNode] = {}
    order = 0
    for row in rows:
        order += 1
        if len(row) < 4:
            raise PlanParseError(order, "plan row must have four columns", source)
        row_id, parent, _unused, detail = row[0], row[1], row[2], row[3]
        if not isinstance(row_id, int) or not isinstance(parent, int):
            raise PlanParseError(order, "plan row id and parent must be integers", source)
        if row_id in by_id:
            raise PlanParseError(order, "duplicate plan row id {}".format(row_id), source)
        node = parse_detail(str(detail))
        node.line = order
        by_id[row_id] = node
        entries.append((node, parent, row_id))

    roots: List[PlanNode] = []
    for node, parent, row_id in entries:
        if parent == 0 or parent == row_id or parent not in by_id:
            roots.append(node)
        else:
            by_id[parent].add_child(node)

    def assign_depth(node: PlanNode, depth: int) -> None:
        node.depth = depth
        for child in node.children:
            assign_depth(child, depth + 1)

    for root in roots:
        assign_depth(root, 0)
    if not roots:
        raise PlanParseError(1, "no query plan rows returned", source)
    return Plan(roots=roots, source=source, sql=sql)
