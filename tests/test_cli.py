"""Tests for the sqliteplan command line interface."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.support import (
    ANALYZED_SCHEMA,
    ROOT,
    make_db,
    run_cli,
)


class CliTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sqliteplan-cli-")
        self.root = Path(self.tmp.name)
        self.db = str(self.root / "app.db")
        make_db(self.db, ANALYZED_SCHEMA)
        self.plain_db = str(self.root / "plain.db")
        make_db(self.plain_db, "CREATE TABLE t(a INTEGER); INSERT INTO t VALUES (1);")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name: str, text: str) -> str:
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return str(path)


class CliBasicsTests(CliTestCase):
    def test_version(self):
        code, out, err = run_cli("--version")
        self.assertEqual((code, out, err), (0, "sqliteplan 0.1.0\n", ""))

    def test_help_lists_commands(self):
        code, out, err = run_cli("--help")
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        for word in ("show", "check", "query", "EXPLAIN QUERY PLAN"):
            self.assertIn(word, out)

    def test_no_command_is_usage_error(self):
        code, out, err = run_cli()
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("sqliteplan: a command is required"))

    def test_unknown_command_is_usage_error(self):
        code, out, err = run_cli("frobnicate")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("sqliteplan: "))

    def test_module_invocation(self):
        proc = subprocess.run(
            [sys.executable, "-m", "sqliteplan", "--version"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "sqliteplan 0.1.0\n")
        self.assertEqual(proc.stderr, "")


class ShowCommandTests(CliTestCase):
    def test_show_orders_text(self):
        code, out, err = run_cli("show", str(ROOT / "examples" / "orders.plan"))
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        lines = out.splitlines()
        self.assertEqual(lines[0], "QUERY PLAN")
        self.assertEqual(lines[1], "|--SCAN orders")
        self.assertEqual(lines[4], "`--USE TEMP B-TREE FOR ORDER BY")
        self.assertEqual(
            lines[-1],
            "Summary: 4 nodes, 1 scan, 2 searches, 1 temp B-tree, 1 automatic index",
        )

    def test_show_clean_text(self):
        code, out, err = run_cli("show", str(ROOT / "examples" / "clean.plan"))
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn(
            "Summary: 3 nodes, 0 scans, 3 searches, 0 temp B-trees, 0 automatic indexes", out
        )

    def test_show_json_after_subcommand(self):
        code, out, err = run_cli("show", str(ROOT / "examples" / "orders.plan"), "--json")
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        data = json.loads(out)
        self.assertEqual(data["source"], str(ROOT / "examples" / "orders.plan"))
        self.assertEqual(len(data["roots"]), 4)
        self.assertEqual(data["roots"][0]["detail"], "SCAN orders")
        self.assertEqual(data["summary"]["nodes"], 4)
        self.assertEqual(data["summary"]["automatic_indexes"], 1)

    def test_show_json_before_subcommand(self):
        code, out, err = run_cli("--json", "show", str(ROOT / "examples" / "clean.plan"))
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        data = json.loads(out)
        self.assertEqual(data["summary"]["searches"], 3)
        self.assertEqual(data["roots"][2]["index_mode"], "integer primary key")

    def test_show_with_db_annotates_estimates(self):
        plan = self.write("one.plan", "QUERY PLAN\n|--SCAN orders\n")
        code, out, err = run_cli("show", plan, "--db", self.db)
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("`--SCAN orders (estimated 4 rows)", out)

    def test_show_with_db_json_estimate_field(self):
        plan = self.write("one.plan", "QUERY PLAN\n|--SCAN orders\n")
        code, out, err = run_cli("show", plan, "--db", self.db, "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["roots"][0]["est_rows"], 4)

    def test_show_missing_file(self):
        missing = str(self.root / "missing.plan")
        code, out, err = run_cli("show", missing)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertEqual(
            err, "sqliteplan: cannot read {}: No such file or directory\n".format(missing)
        )

    def test_show_directory_fails_cleanly(self):
        code, out, err = run_cli("show", str(self.root))
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("cannot read", err)
        self.assertIn("Is a directory", err)

    def test_show_invalid_utf8_fails_cleanly(self):
        path = self.root / "binary.plan"
        path.write_bytes(b"\xff\xfe\x00QUERY PLAN\n")
        code, out, err = run_cli("show", str(path))
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("cannot decode", err)
        self.assertIn("UTF-8", err)

    def test_show_parse_error_reports_line(self):
        plan = self.write("bad.plan", "QUERY PLAN\nSCAN orders\n")
        code, out, err = run_cli("show", plan)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertEqual(
            err,
            "sqliteplan: {}:2: expected a tree connector ('|--' or '`--')\n".format(plan),
        )

    def test_show_missing_db(self):
        plan = self.write("one.plan", "QUERY PLAN\n|--SCAN orders\n")
        code, out, err = run_cli("show", plan, "--db", str(self.root / "nope.db"))
        self.assertEqual(code, 2)
        self.assertIn("cannot open database", err)
        self.assertIn("no such file", err)

    def test_show_non_database_file(self):
        plan = self.write("one.plan", "QUERY PLAN\n|--SCAN orders\n")
        bogus = self.root / "bogus.db"
        bogus.write_text("not sqlite\n", encoding="utf-8")
        code, out, err = run_cli("check", plan, "--db", str(bogus))
        self.assertEqual(code, 2)
        self.assertIn("sqliteplan: ", err)


class CheckCommandTests(CliTestCase):
    def test_check_orders_text_exit_one(self):
        code, out, err = run_cli("check", str(ROOT / "examples" / "orders.plan"))
        self.assertEqual(code, 1)
        self.assertEqual(err, "")
        self.assertEqual(
            out.splitlines(),
            [
                'line 2: warning [full-scan] full table scan of "orders"',
                'line 3: warning [automatic-index] automatic covering index built for table "customers" (consider a persistent index)',
                "line 5: warning [temp-btree] temporary B-tree needed for ORDER BY",
                "3 findings: 0 errors, 3 warnings, 0 infos",
            ],
        )

    def test_check_clean_text_exit_zero(self):
        code, out, err = run_cli("check", str(ROOT / "examples" / "clean.plan"))
        self.assertEqual(code, 0)
        self.assertEqual(out, "no findings\n")
        self.assertEqual(err, "")

    def test_check_orders_json(self):
        code, out, err = run_cli("check", str(ROOT / "examples" / "orders.plan"), "--json")
        self.assertEqual(code, 1)
        self.assertEqual(err, "")
        data = json.loads(out)
        self.assertEqual(len(data["findings"]), 3)
        self.assertEqual(
            [f["code"] for f in data["findings"]],
            ["full-scan", "automatic-index", "temp-btree"],
        )
        self.assertEqual(data["summary"]["warnings"], 3)
        self.assertEqual(data["findings"][0]["line"], 2)

    def test_check_json_before_subcommand(self):
        code, out, err = run_cli("--json", "check", str(ROOT / "examples" / "clean.plan"))
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["findings"], [])
        self.assertEqual(data["summary"]["total"], 0)

    def test_check_missing_file(self):
        code, out, err = run_cli("check", str(self.root / "missing.plan"))
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("cannot read", err)

    def test_check_parse_error(self):
        plan = self.write("bad.plan", "not a plan\n")
        code, out, err = run_cli("check", plan)
        self.assertEqual(code, 2)
        self.assertIn("tree connector", err)

    def test_check_with_db_warning_has_estimate(self):
        plan = self.write("one.plan", "QUERY PLAN\n|--SCAN orders\n")
        code, out, err = run_cli("check", plan, "--db", self.db)
        self.assertEqual(code, 1)
        self.assertEqual(
            out,
            'line 2: warning [full-scan] full table scan of "orders" (estimated 4 rows)\n'
            "1 finding: 0 errors, 1 warning, 0 infos\n",
        )

    def test_check_with_db_info_only_exits_zero(self):
        plan = self.write("logs.plan", "QUERY PLAN\n|--SEARCH logs USING INDEX idx_logs (id=?)\n")
        code, out, err = run_cli("check", plan, "--db", self.db)
        self.assertEqual(code, 0)
        self.assertIn(
            'line 2: info [missing-statistics] no ANALYZE statistics for table "logs"', out
        )
        self.assertIn("1 finding: 0 errors, 0 warnings, 1 info\n", out)

    def test_check_with_db_warning_and_info_exits_one(self):
        plan = self.write("logs-scan.plan", "QUERY PLAN\n|--SCAN logs\n")
        code, out, err = run_cli("check", plan, "--db", self.db)
        self.assertEqual(code, 1)
        self.assertIn("[full-scan]", out)
        self.assertIn("[missing-statistics]", out)
        self.assertIn("0 errors, 1 warning, 1 info", out)

    def test_check_with_unanalyzed_db_adds_info(self):
        plan = self.write("t.plan", "QUERY PLAN\n|--SCAN t\n")
        code, out, err = run_cli("check", plan, "--db", self.plain_db)
        self.assertEqual(code, 1)
        self.assertIn('full table scan of "t"', out)
        self.assertIn('no ANALYZE statistics for table "t"', out)


class QueryCommandTests(CliTestCase):
    def test_query_indexed_lookup_exits_zero(self):
        code, out, err = run_cli(
            "query",
            self.db,
            "SELECT * FROM orders INDEXED BY idx_orders_user WHERE user_id = 1",
        )
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("QUERY PLAN", out)
        self.assertIn("SEARCH orders USING INDEX idx_orders_user (user_id=?)", out)
        self.assertIn("no findings", out)

    def test_query_scan_exits_one(self):
        code, out, err = run_cli("query", self.db, "SELECT * FROM orders")
        self.assertEqual(code, 1)
        self.assertEqual(err, "")
        self.assertIn('warning [full-scan] full table scan of "orders"', out)
        self.assertIn("1 finding: 0 errors, 1 warning, 0 infos", out)

    def test_query_order_by_reports_temp_btree(self):
        code, out, err = run_cli("query", self.db, "SELECT * FROM orders ORDER BY total", "--json")
        self.assertEqual(code, 1)
        data = json.loads(out)
        codes = [finding["code"] for finding in data["findings"]]
        self.assertIn("full-scan", codes)
        self.assertIn("temp-btree", codes)
        self.assertEqual(data["sql"], "SELECT * FROM orders ORDER BY total")

    def test_query_json_shape(self):
        code, out, err = run_cli(
            "--json",
            "query",
            self.db,
            "SELECT * FROM orders INDEXED BY idx_orders_user WHERE user_id = 1",
        )
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        data = json.loads(out)
        self.assertEqual(set(data), {"source", "sql", "plan", "findings", "summary"})
        self.assertEqual(data["source"], self.db)
        self.assertEqual(data["summary"]["total"], 0)
        self.assertEqual(data["plan"]["summary"]["searches"], 1)
        self.assertIsInstance(data["plan"]["roots"][0]["est_rows"], int)

    def test_query_without_analyze_adds_info(self):
        code, out, err = run_cli("query", self.plain_db, "SELECT * FROM t", "--json")
        self.assertEqual(code, 1)
        data = json.loads(out)
        codes = [(f["code"], f["severity"]) for f in data["findings"]]
        self.assertEqual(
            codes,
            [("full-scan", "warning"), ("missing-statistics", "info")],
        )
        self.assertIsNone(data["plan"]["roots"][0]["est_rows"])

    def test_query_with_cte(self):
        code, out, err = run_cli(
            "query",
            self.db,
            "WITH x AS (SELECT * FROM orders INDEXED BY idx_orders_user "
            "WHERE user_id = 1) SELECT * FROM x",
        )
        self.assertEqual(code, 0, out + err)
        self.assertIn("no findings", out)

    def test_query_rejects_delete(self):
        code, out, err = run_cli("query", self.db, "DELETE FROM orders")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("only SELECT and WITH", err)

    def test_query_rejects_multiple_statements(self):
        code, out, err = run_cli("query", self.db, "SELECT 1; SELECT 2")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("sqliteplan: ", err)

    def test_query_syntax_error(self):
        code, out, err = run_cli("query", self.db, "SELECT FROM WHERE")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("SQL error", err)

    def test_query_unknown_table(self):
        code, out, err = run_cli("query", self.db, "SELECT * FROM ghost_table")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("ghost_table", err)

    def test_query_missing_db(self):
        code, out, err = run_cli("query", str(self.root / "missing.db"), "SELECT 1")
        self.assertEqual(code, 2)
        self.assertIn("cannot open database", err)
        self.assertIn("no such file", err)

    def test_query_empty_sql(self):
        code, out, err = run_cli("query", self.db, "   ")
        self.assertEqual(code, 2)
        self.assertIn("empty SQL query", err)

    def test_query_help_documents_sql_argument(self):
        code, out, err = run_cli("query", "--help")
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("DB", out)
        self.assertIn("SQL", out)
        self.assertIn("SELECT or WITH", out)

    def test_query_does_not_modify_database(self):
        connection = sqlite3.connect(self.db)
        before = connection.execute("SELECT count(*) FROM orders").fetchone()[0]
        connection.close()
        code, _out, _err = run_cli("query", self.db, "SELECT * FROM orders")
        self.assertEqual(code, 1)
        connection = sqlite3.connect(self.db)
        try:
            after = connection.execute("SELECT count(*) FROM orders").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
