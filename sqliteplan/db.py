"""Read-only database access for schema checks and query plan capture."""

from __future__ import annotations

import os
import re
import sqlite3
from typing import Tuple
from urllib.parse import quote

from sqliteplan.errors import DatabaseError, QueryError
from sqliteplan.model import Plan
from sqliteplan.parser import parse_plan_rows
from sqliteplan.stats import Statistics, read_statistics

ALLOWED_KEYWORDS = ("SELECT", "WITH")
FIRST_WORD = re.compile(r"[A-Za-z_]+")


def _open_readonly(path: str) -> sqlite3.Connection:
    if not os.path.exists(path):
        raise DatabaseError("cannot open database {!r}: no such file".format(path))
    if not os.path.isfile(path):
        raise DatabaseError("cannot open database {!r}: not a file".format(path))
    uri = "file:{}?mode=ro".format(quote(os.path.abspath(path), safe="/"))
    try:
        connection = sqlite3.connect(uri, uri=True)
        connection.execute("PRAGMA query_only = ON")
    except sqlite3.Error as exc:
        raise DatabaseError("cannot open database {!r}: {}".format(path, exc)) from exc
    return connection


def load_statistics(path: str) -> Statistics:
    """Open a database read-only and read its schema and ANALYZE statistics."""

    connection = _open_readonly(path)
    try:
        return read_statistics(connection)
    finally:
        connection.close()


def strip_leading_comments(sql: str) -> str:
    """Remove leading whitespace and SQL comments before the first keyword."""

    text = sql
    while True:
        text = text.lstrip()
        if text.startswith("--"):
            newline = text.find("\n")
            if newline == -1:
                return ""
            text = text[newline + 1 :]
            continue
        if text.startswith("/*"):
            end = text.find("*/", 2)
            if end == -1:
                return ""
            text = text[end + 2 :]
            continue
        return text


def first_keyword(sql: str) -> str:
    match = FIRST_WORD.match(strip_leading_comments(sql))
    return match.group(0).upper() if match else ""


def capture_query(db_path: str, sql: str) -> Tuple[Plan, Statistics]:
    """Run EXPLAIN QUERY PLAN on a read-only database for one SELECT/WITH query."""

    keyword = first_keyword(sql)
    if not keyword:
        raise QueryError("empty SQL query")
    if keyword not in ALLOWED_KEYWORDS:
        raise QueryError("only SELECT and WITH queries can be planned (got {!r})".format(keyword))
    connection = _open_readonly(db_path)
    try:
        try:
            rows = connection.execute("EXPLAIN QUERY PLAN " + sql).fetchall()
        except sqlite3.Warning as exc:
            if "one statement" in str(exc).lower():
                raise QueryError(
                    "only a single SELECT/WITH statement is supported: {}".format(exc)
                ) from exc
            raise QueryError("SQL error: {}".format(exc)) from exc
        except sqlite3.ProgrammingError as exc:
            raise QueryError(
                "only a single SELECT/WITH statement is supported: {}".format(exc)
            ) from exc
        except sqlite3.Error as exc:
            raise QueryError("SQL error: {}".format(exc)) from exc
        stats = read_statistics(connection)
        plan: Plan = parse_plan_rows(rows, source=db_path, sql=sql)
    finally:
        connection.close()
    return plan, stats
