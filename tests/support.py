"""Shared helpers for the sqliteplan test suite."""

from __future__ import annotations

import contextlib
import io
import sqlite3
from pathlib import Path
from typing import Any, List, Optional, Tuple

from sqliteplan.cli import main

ROOT = Path(__file__).resolve().parent.parent

ORDERS_PLAN_TEXT = """\
QUERY PLAN
|--SCAN orders
|--SEARCH customers USING AUTOMATIC COVERING INDEX (region=?)
|--SEARCH items USING COVERING INDEX idx_items_order (order_id=?)
`--USE TEMP B-TREE FOR ORDER BY
"""

CLEAN_PLAN_TEXT = """\
QUERY PLAN
|--SEARCH orders USING INDEX idx_orders_user (user_id=?)
|--SEARCH items USING COVERING INDEX idx_items_order (order_id=?)
`--SEARCH customers USING INTEGER PRIMARY KEY (rowid=?)
"""

NESTED_PLAN_TEXT = """\
QUERY PLAN
`--MERGE (UNION)
   |--LEFT
   |  `--SCAN orders
   `--RIGHT
      `--SCAN items
"""


def run_cli(*args: str) -> Tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args))
    except SystemExit as exc:
        value = exc.code
        code = value if isinstance(value, int) else (0 if value is None else 2)
    return code, out.getvalue(), err.getvalue()


def make_db(path: str, script: str) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.executescript(script)
        connection.commit()
    finally:
        connection.close()


ANALYZED_SCHEMA = """\
CREATE TABLE counters(id INTEGER PRIMARY KEY, n INTEGER);
CREATE TABLE orders(
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, status TEXT, total INTEGER
);
CREATE TABLE users(id INTEGER PRIMARY KEY, email TEXT, name TEXT);
CREATE TABLE kv(k TEXT PRIMARY KEY, v TEXT) WITHOUT ROWID;
CREATE INDEX idx_orders_user ON orders(user_id);
CREATE INDEX idx_orders_status ON orders(status);
INSERT INTO counters(n) VALUES (10), (20), (30);
INSERT INTO users(email, name) VALUES ('a@example.test', 'A'), ('b@example.test', 'B');
INSERT INTO orders(user_id, status, total) VALUES
    (1, 'new', 10), (2, 'old', 20), (3, 'new', 30), (1, 'new', 5);
INSERT INTO kv VALUES ('a', '1'), ('b', '2');
CREATE TABLE logs(id INTEGER PRIMARY KEY, line TEXT);
ANALYZE;
INSERT INTO logs(line) VALUES ('inserted after analyze');
"""


def row_plan() -> List[Tuple[int, int, int, str]]:
    return [
        (4, 0, 0, "SCAN orders"),
        (7, 0, 0, "USE TEMP B-TREE FOR ORDER BY"),
    ]


def optional_int(value: Any) -> Optional[int]:
    return value if isinstance(value, int) else None
