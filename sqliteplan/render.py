"""Human-readable rendering for plans and findings."""

from __future__ import annotations

from typing import List, Optional

from sqliteplan.model import Finding, Plan, PlanNode, summarize_findings
from sqliteplan.parser import TREE_BRANCH, TREE_LAST, TREE_PAD, TREE_PIPE


def plural(count: int, singular: str, plural_form: Optional[str] = None) -> str:
    if count == 1:
        return "{} {}".format(count, singular)
    return "{} {}".format(count, plural_form or singular + "s")


def format_rows(count: Optional[int]) -> str:
    if count is None:
        return ""
    return " (estimated {})".format(plural(count, "row"))


def _append_tree(lines: List[str], node: PlanNode, prefix: str, last: bool) -> None:
    connector = TREE_LAST if last else TREE_BRANCH
    lines.append(prefix + connector + node.detail + format_rows(node.est_rows))
    child_prefix = prefix + (TREE_PAD if last else TREE_PIPE)
    for position, child in enumerate(node.children):
        _append_tree(lines, child, child_prefix, position == len(node.children) - 1)


def plan_tree_lines(plan: Plan) -> List[str]:
    lines: List[str] = []
    for position, root in enumerate(plan.roots):
        _append_tree(lines, root, "", position == len(plan.roots) - 1)
    return lines


def render_show(plan: Plan) -> str:
    lines = ["QUERY PLAN"]
    lines.extend(plan_tree_lines(plan))
    counts = plan.summary()
    lines.append("")
    lines.append(
        "Summary: {}, {}, {}, {}, {}".format(
            plural(counts["nodes"], "node"),
            plural(counts["scans"], "scan"),
            plural(counts["searches"], "search", "searches"),
            plural(counts["temp_btrees"], "temp B-tree"),
            plural(counts["automatic_indexes"], "automatic index", "automatic indexes"),
        )
    )
    return "\n".join(lines) + "\n"


def render_findings(findings: List[Finding], summary: Optional[dict] = None) -> str:
    if not findings:
        return "no findings\n"
    lines: List[str] = []
    for finding in findings:
        lines.append(
            "line {}: {} [{}] {}{}".format(
                finding.line,
                finding.severity,
                finding.code,
                finding.message,
                format_rows(finding.est_rows),
            )
        )
    info = summary if summary is not None else summarize_findings(findings)
    lines.append(
        "{}: {}, {}, {}".format(
            plural(info["total"], "finding"),
            plural(info["errors"], "error"),
            plural(info["warnings"], "warning"),
            plural(info["infos"], "info"),
        )
    )
    return "\n".join(lines) + "\n"


def render_query(plan: Plan, findings: List[Finding], summary: dict) -> str:
    return render_show(plan) + "\n" + render_findings(findings, summary)
