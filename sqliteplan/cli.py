"""Command line interface for sqliteplan."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from sqliteplan import __version__
from sqliteplan.checks import check_plan
from sqliteplan.db import capture_query, load_statistics
from sqliteplan.errors import InputError, SqlitePlanError
from sqliteplan.model import Finding, Plan, finding_fails, summarize_findings
from sqliteplan.parser import parse_plan_text
from sqliteplan.render import render_findings, render_query, render_show
from sqliteplan.stats import annotate_plan


class CliParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        sys.stderr.write("sqliteplan: {}\n".format(message))
        raise SystemExit(2)


def fail(message: str) -> None:
    sys.stderr.write("sqliteplan: {}\n".format(message))
    raise SystemExit(2)


def read_plan_file(path: str) -> Plan:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise InputError("cannot read {}: {}".format(path, exc.strerror or exc)) from exc
    except UnicodeDecodeError as exc:
        raise InputError("cannot decode {} as UTF-8".format(path)) from exc
    return parse_plan_text(text, source=path)


def findings_json(findings: List[Finding]) -> Dict[str, Any]:
    return {
        "findings": [finding.to_dict() for finding in findings],
        "summary": summarize_findings(findings),
    }


def dump_json(data: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(data, indent=2) + "\n")


def build_parser() -> CliParser:
    parser = CliParser(
        prog="sqliteplan",
        description=(
            "Offline SQLite EXPLAIN QUERY PLAN interpreter: show plan trees, "
            "flag full scans and temp B-trees, and estimate rows from ANALYZE stats."
        ),
    )
    parser.add_argument("--version", action="version", version="sqliteplan {}".format(__version__))
    parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="emit JSON instead of text (accepted before or after the subcommand)",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    common = CliParser(add_help=False)
    common.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="emit JSON instead of text",
    )

    show = subparsers.add_parser(
        "show",
        parents=[common],
        help="parse and display a query plan",
        description="Parse a saved EXPLAIN QUERY PLAN tree and print it with a summary.",
    )
    show.add_argument("file", metavar="FILE", help="saved EXPLAIN QUERY PLAN output")
    show.add_argument(
        "--db",
        metavar="DB",
        help="SQLite database used for ANALYZE row estimates",
    )
    show.set_defaults(func=cmd_show)

    check = subparsers.add_parser(
        "check",
        parents=[common],
        help="flag scans, temp B-trees and automatic indexes",
        description=(
            "Check a saved plan for full scans, temporary B-trees, automatic indexes "
            "and missing statistics. Exits 1 on warnings or errors."
        ),
    )
    check.add_argument("file", metavar="FILE", help="saved EXPLAIN QUERY PLAN output")
    check.add_argument(
        "--db",
        metavar="DB",
        help="SQLite database used for ANALYZE row estimates and missing-statistics checks",
    )
    check.set_defaults(func=cmd_check)

    query = subparsers.add_parser(
        "query",
        parents=[common],
        help="plan and check one SELECT/WITH query against a database",
        description=(
            "Run EXPLAIN QUERY PLAN read-only for one SELECT/WITH query, show the plan "
            "and check it. Exits 1 on warnings or errors."
        ),
    )
    query.add_argument("db", metavar="DB", help="SQLite database file")
    query.add_argument("sql", metavar="SQL", help="SELECT or WITH query to plan (not execute)")
    query.set_defaults(func=cmd_query)

    return parser


def cmd_show(args: argparse.Namespace) -> int:
    plan = read_plan_file(args.file)
    if args.db:
        annotate_plan(plan, load_statistics(args.db))
    if args.json:
        dump_json(plan.to_dict())
    else:
        sys.stdout.write(render_show(plan))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    plan = read_plan_file(args.file)
    stats = load_statistics(args.db) if args.db else None
    findings = check_plan(plan, stats)
    if args.json:
        data = {"source": plan.source}
        data.update(findings_json(findings))
        dump_json(data)
    else:
        sys.stdout.write(render_findings(findings))
    return 1 if finding_fails(findings) else 0


def cmd_query(args: argparse.Namespace) -> int:
    plan, stats = capture_query(args.db, args.sql)
    annotate_plan(plan, stats)
    findings = check_plan(plan, stats)
    summary = summarize_findings(findings)
    if args.json:
        dump_json(
            {
                "source": plan.source,
                "sql": plan.sql,
                "plan": {
                    "roots": [root.to_dict() for root in plan.roots],
                    "summary": plan.summary(),
                },
                "findings": [finding.to_dict() for finding in findings],
                "summary": summary,
            }
        )
    else:
        sys.stdout.write(render_query(plan, findings, summary))
    return 1 if finding_fails(findings) else 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if not getattr(args, "command", None):
        parser.error("a command is required (show, check or query)")
    try:
        return int(args.func(args))
    except SqlitePlanError as exc:
        fail(str(exc))
        return 2
