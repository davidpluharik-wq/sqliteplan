"""Tests for ANALYZE statistics, read-only query capture and plan checks."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqliteplan.checks import check_plan
from sqliteplan.db import (
    _open_readonly,
    capture_query,
    first_keyword,
    load_statistics,
    strip_leading_comments,
)
from sqliteplan.errors import DatabaseError, QueryError
from sqliteplan.model import (
    SEVERITY_ERROR,
    SEVERITY_INFO,
    SEVERITY_WARNING,
    Finding,
    finding_fails,
    summarize_findings,
)
from sqliteplan.parser import parse_detail, parse_plan_rows, parse_plan_text
from sqliteplan.render import format_rows, plural
from sqliteplan.stats import Statistics, annotate_plan, read_statistics
from tests.support import ANALYZED_SCHEMA, CLEAN_PLAN_TEXT, ORDERS_PLAN_TEXT


def stats_for(
    tables,
    table_rows=None,
    index_stats=None,
):
    return Statistics(
        known_tables=set(tables),
        table_rows=dict(table_rows or {}),
        index_stats=dict(index_stats or {}),
    )


class StatisticsArithmeticTests(unittest.TestCase):
    def test_scan_without_table_has_no_estimate(self):
        stats = stats_for(["t"], {"t": 10})
        self.assertIsNone(stats.estimate_scan(parse_detail("SCAN (subquery-1)")))

    def test_scan_table_row_count(self):
        stats = stats_for(["orders"], {"orders": 500})
        self.assertEqual(stats.estimate_scan(parse_detail("SCAN orders")), 500)

    def test_scan_covering_index_uses_index_first_stat(self):
        stats = stats_for(
            ["orders"],
            {"orders": 500},
            {("orders", "idx_orders_user"): [420, 4]},
        )
        node = parse_detail("SCAN orders USING COVERING INDEX idx_orders_user")
        self.assertEqual(stats.estimate_scan(node), 420)

    def test_scan_index_falls_back_to_table_rows(self):
        stats = stats_for(["orders"], {"orders": 500})
        node = parse_detail("SCAN orders USING INDEX missing_idx")
        self.assertEqual(stats.estimate_scan(node), 500)

    def test_integer_primary_key_equality_is_one_row(self):
        stats = stats_for(["orders"], {"orders": 500})
        node = parse_detail("SEARCH orders USING INTEGER PRIMARY KEY (rowid=?)")
        self.assertEqual(stats.estimate_search(node), 1)

    def test_integer_primary_key_range_has_no_estimate(self):
        stats = stats_for(["orders"], {"orders": 500})
        node = parse_detail("SEARCH orders USING INTEGER PRIMARY KEY (rowid>?)")
        self.assertIsNone(stats.estimate_search(node))

    def test_without_rowid_primary_key_equality_is_one_row(self):
        stats = stats_for(["kv"], {"kv": 20})
        node = parse_detail("SEARCH kv USING PRIMARY KEY (k=?)")
        self.assertEqual(stats.estimate_search(node), 1)

    def test_index_search_without_equalities_uses_full_rows(self):
        stats = stats_for(["orders"], {"orders": 500}, {("orders", "idx"): [500, 25]})
        node = parse_detail("SEARCH orders USING INDEX idx (a>?)")
        self.assertEqual(stats.estimate_search(node), 500)

    def test_index_search_one_equality_uses_second_stat(self):
        stats = stats_for(["orders"], {"orders": 500}, {("orders", "idx"): [500, 25]})
        node = parse_detail("SEARCH orders USING INDEX idx (a=?)")
        self.assertEqual(stats.estimate_search(node), 25)

    def test_index_search_two_equalities_uses_third_stat(self):
        stats = stats_for(
            ["orders"],
            {"orders": 500},
            {("orders", "idx"): [500, 25, 2]},
        )
        node = parse_detail("SEARCH orders USING INDEX idx (a=? AND b=?)")
        self.assertEqual(stats.estimate_search(node), 2)

    def test_index_search_equalities_capped_at_last_stat(self):
        stats = stats_for(
            ["orders"],
            {"orders": 500},
            {("orders", "idx"): [500, 25, 2]},
        )
        node = parse_detail("SEARCH orders USING INDEX idx (a=? AND b=? AND c=?)")
        self.assertEqual(stats.estimate_search(node), 2)

    def test_automatic_index_has_no_estimate(self):
        stats = stats_for(["orders"], {"orders": 500})
        node = parse_detail("SEARCH orders USING AUTOMATIC COVERING INDEX (a=?)")
        self.assertIsNone(stats.estimate_search(node))

    def test_unknown_index_has_no_estimate(self):
        stats = stats_for(["orders"], {"orders": 500})
        node = parse_detail("SEARCH orders USING INDEX other (a=?)")
        self.assertIsNone(stats.estimate_search(node))

    def test_search_without_index_name_has_no_estimate(self):
        stats = stats_for(["orders"], {"orders": 500})
        node = parse_detail("SEARCH orders USING SOME ODD MODE (a=?)")
        self.assertIsNone(stats.estimate_search(node))

    def test_temp_btree_has_no_estimate(self):
        stats = stats_for(["orders"], {"orders": 500})
        self.assertIsNone(stats.estimate(parse_detail("USE TEMP B-TREE FOR ORDER BY")))

    def test_annotate_plan_sets_estimates(self):
        plan = parse_plan_text(ORDERS_PLAN_TEXT, source="orders.plan")
        stats = stats_for(
            ["orders", "customers", "items"],
            {"orders": 1000, "items": 5000},
            {("items", "idx_items_order"): [5000, 3]},
        )
        annotate_plan(plan, stats)
        nodes = plan.nodes()
        self.assertEqual(nodes[0].est_rows, 1000)
        self.assertIsNone(nodes[1].est_rows)
        self.assertEqual(nodes[2].est_rows, 3)
        self.assertIsNone(nodes[3].est_rows)

    def test_annotate_plan_none_is_noop(self):
        plan = parse_plan_text(ORDERS_PLAN_TEXT, source="orders.plan")
        annotate_plan(plan, None)
        self.assertTrue(all(node.est_rows is None for node in plan.nodes()))


class RealStatisticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="sqliteplan-stats-")
        cls.root = Path(cls.tmp.name)
        cls.db = str(cls.root / "analyzed.db")
        connection = sqlite3.connect(cls.db)
        try:
            connection.executescript(ANALYZED_SCHEMA)
            connection.commit()
        finally:
            connection.close()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_known_tables_excludes_internal_tables(self):
        stats = load_statistics(self.db)
        self.assertEqual(stats.known_tables, {"counters", "orders", "users", "kv", "logs"})

    def test_has_stat1_flag(self):
        stats = load_statistics(self.db)
        self.assertTrue(stats.has_stat1)

    def test_idx_null_row_sets_table_rows(self):
        stats = load_statistics(self.db)
        self.assertEqual(stats.table_rows["counters"], 3)
        self.assertEqual(stats.table_rows["users"], 2)

    def test_index_rows_supply_table_rows_too(self):
        stats = load_statistics(self.db)
        self.assertEqual(stats.table_rows["orders"], 4)

    def test_index_stat_numbers_parsed(self):
        stats = load_statistics(self.db)
        self.assertEqual(stats.index_stats[("orders", "idx_orders_user")], [4, 2])
        self.assertEqual(stats.index_stats[("orders", "idx_orders_status")], [4, 2])

    def test_table_created_after_analyze_lacks_stats(self):
        stats = load_statistics(self.db)
        self.assertIn("logs", stats.known_tables)
        self.assertNotIn("logs", stats.table_rows)

    def test_missing_database_file(self):
        with self.assertRaises(DatabaseError) as ctx:
            load_statistics(str(self.root / "missing.db"))
        self.assertIn("no such file", str(ctx.exception))

    def test_directory_is_not_a_database_file(self):
        with self.assertRaises(DatabaseError) as ctx:
            load_statistics(str(self.root))
        self.assertIn("not a file", str(ctx.exception))

    def test_non_sqlite_file_is_rejected(self):
        bogus = self.root / "not-a-db.txt"
        bogus.write_text("this is not sqlite\n", encoding="utf-8")
        with self.assertRaises(DatabaseError) as ctx:
            load_statistics(str(bogus))
        self.assertIn("cannot read database schema", str(ctx.exception))

    def test_database_without_analyze_has_no_stats(self):
        path = str(self.root / "plain.db")
        connection = sqlite3.connect(path)
        try:
            connection.execute("CREATE TABLE t(a INTEGER)")
            connection.execute("INSERT INTO t VALUES (1)")
            connection.commit()
        finally:
            connection.close()
        stats = load_statistics(path)
        self.assertFalse(stats.has_stat1)
        self.assertEqual(stats.known_tables, {"t"})
        self.assertEqual(stats.table_rows, {})
        self.assertEqual(stats.index_stats, {})

    def test_read_statistics_from_memory_connection(self):
        connection = sqlite3.connect(":memory:")
        try:
            connection.execute("CREATE TABLE t(a INTEGER PRIMARY KEY, b TEXT)")
            connection.execute("CREATE INDEX idx_b ON t(b)")
            connection.execute("INSERT INTO t VALUES (1, 'x')")
            connection.execute("ANALYZE")
            stats = read_statistics(connection)
        finally:
            connection.close()
        self.assertIn("t", stats.known_tables)
        self.assertEqual(stats.table_rows["t"], 1)
        self.assertEqual(stats.index_stats[("t", "idx_b")], [1, 1])


class QueryCaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="sqliteplan-db-")
        cls.root = Path(cls.tmp.name)
        cls.db = str(cls.root / "app.db")
        connection = sqlite3.connect(cls.db)
        try:
            connection.executescript(ANALYZED_SCHEMA)
            connection.commit()
        finally:
            connection.close()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_first_keyword_variants(self):
        self.assertEqual(first_keyword("SELECT * FROM t"), "SELECT")
        self.assertEqual(first_keyword("  select 1"), "SELECT")
        self.assertEqual(first_keyword("-- note\nSELECT 1"), "SELECT")
        self.assertEqual(first_keyword("/* a */ WITH x AS (SELECT 1) SELECT * FROM x"), "WITH")
        self.assertEqual(first_keyword("   "), "")
        self.assertEqual(first_keyword("-- only a comment"), "")
        self.assertEqual(first_keyword("/* unclosed"), "")
        self.assertEqual(first_keyword("/* closed */"), "")

    def test_strip_leading_comments(self):
        self.assertEqual(strip_leading_comments("  -- a\n-- b\nSELECT 1"), "SELECT 1")
        self.assertEqual(strip_leading_comments("/* x */ /* y */ SELECT 1"), "SELECT 1")
        self.assertEqual(strip_leading_comments("SELECT 1"), "SELECT 1")

    def test_capture_indexed_lookup(self):
        # INDEXED BY keeps the planner choice stable on tiny tables across SQLite versions.
        sql = "SELECT * FROM orders INDEXED BY idx_orders_user WHERE user_id = 1"
        plan, stats = capture_query(self.db, sql)
        self.assertEqual(len(plan.roots), 1)
        node = plan.roots[0]
        self.assertEqual(node.kind, "search")
        self.assertEqual(node.table, "orders")
        self.assertEqual(node.index, "idx_orders_user")
        self.assertEqual(node.equalities, 1)
        self.assertEqual(plan.sql, sql)
        self.assertEqual(plan.source, self.db)
        self.assertTrue(stats.has_stat1)

    def test_capture_scan_and_temp_btree(self):
        plan, _stats = capture_query(self.db, "SELECT * FROM orders ORDER BY total")
        kinds = [node.kind for node in plan.nodes()]
        self.assertIn("scan", kinds)
        self.assertIn("temp-btree", kinds)
        temp = [node for node in plan.nodes() if node.kind == "temp-btree"][0]
        self.assertEqual(temp.temp_use, "ORDER BY")

    def test_capture_with_leading_comment(self):
        plan, _stats = capture_query(
            self.db,
            "-- report\nSELECT * FROM orders INDEXED BY idx_orders_user WHERE user_id = 1",
        )
        self.assertEqual(plan.roots[0].index, "idx_orders_user")

    def test_capture_with_block_comment(self):
        plan, _stats = capture_query(
            self.db,
            "/* report */ SELECT * FROM orders INDEXED BY idx_orders_user WHERE user_id = 1",
        )
        self.assertEqual(plan.roots[0].kind, "search")

    def test_capture_with_cte(self):
        plan, _stats = capture_query(
            self.db,
            "WITH recent AS (SELECT * FROM orders INDEXED BY idx_orders_user "
            "WHERE user_id = 1) SELECT * FROM recent",
        )
        self.assertGreaterEqual(len(plan.roots), 1)
        self.assertIn("search", [node.kind for node in plan.nodes()])

    def test_capture_without_rowid_primary_key(self):
        plan, _stats = capture_query(self.db, "SELECT * FROM kv WHERE k = 'a'")
        node = plan.roots[0]
        self.assertEqual(node.kind, "search")
        self.assertEqual(node.index_mode, "primary key")
        self.assertEqual(node.equalities, 1)

    def test_capture_trailing_semicolon_allowed(self):
        plan, _stats = capture_query(
            self.db, "SELECT * FROM orders INDEXED BY idx_orders_user WHERE user_id = 1;"
        )
        self.assertEqual(plan.roots[0].index, "idx_orders_user")

    def test_capture_rejects_mutating_statements(self):
        for sql in (
            "INSERT INTO orders(user_id, status, total) VALUES (9, 'x', 1)",
            "UPDATE orders SET total = 0",
            "DELETE FROM orders",
            "CREATE TABLE evil(x)",
            "DROP TABLE orders",
            "PRAGMA user_version = 3",
            "EXPLAIN SELECT 1",
            "ATTACH DATABASE ':memory:' AS other",
        ):
            with self.subTest(sql=sql):
                with self.assertRaises(QueryError) as ctx:
                    capture_query(self.db, sql)
                self.assertIn("only SELECT and WITH", str(ctx.exception))

    def test_capture_rejects_empty_sql(self):
        for sql in ("", "   ", "-- nothing", "/* nothing */"):
            with self.subTest(sql=sql):
                with self.assertRaises(QueryError) as ctx:
                    capture_query(self.db, sql)
                self.assertIn("empty SQL query", str(ctx.exception))

    def test_capture_syntax_error(self):
        with self.assertRaises(QueryError) as ctx:
            capture_query(self.db, "SELECT FROM WHERE")
        self.assertIn("SQL error", str(ctx.exception))

    def test_capture_unknown_table(self):
        with self.assertRaises(QueryError) as ctx:
            capture_query(self.db, "SELECT * FROM does_not_exist")
        self.assertIn("does_not_exist", str(ctx.exception))

    def test_capture_rejects_multiple_statements(self):
        with self.assertRaises(QueryError) as ctx:
            capture_query(self.db, "SELECT 1; SELECT 2")
        self.assertIn("single", str(ctx.exception))

    def test_capture_missing_database(self):
        with self.assertRaises(DatabaseError) as ctx:
            capture_query(str(self.root / "missing.db"), "SELECT 1")
        self.assertIn("no such file", str(ctx.exception))

    def test_capture_does_not_change_rows(self):
        connection = sqlite3.connect(self.db)
        try:
            before = connection.execute("SELECT count(*) FROM orders").fetchone()[0]
        finally:
            connection.close()
        capture_query(self.db, "SELECT * FROM orders")
        capture_query(self.db, "SELECT * FROM orders WHERE user_id = 1")
        connection = sqlite3.connect(self.db)
        try:
            after = connection.execute("SELECT count(*) FROM orders").fetchone()[0]
            logs = connection.execute("SELECT count(*) FROM logs").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(before, after)
        self.assertEqual(logs, 1)

    def test_readonly_connection_rejects_writes(self):
        connection = _open_readonly(self.db)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute("INSERT INTO orders(user_id, status, total) VALUES (9, 'x', 1)")
        finally:
            connection.close()

    def test_capture_without_analyze_reports_no_stat1(self):
        path = str(self.root / "plain.db")
        connection = sqlite3.connect(path)
        try:
            connection.execute("CREATE TABLE t(a INTEGER)")
            connection.execute("INSERT INTO t VALUES (1)")
            connection.commit()
        finally:
            connection.close()
        plan, stats = capture_query(path, "SELECT * FROM t")
        self.assertFalse(stats.has_stat1)
        self.assertEqual(plan.roots[0].kind, "scan")


class CheckPlanTests(unittest.TestCase):
    def test_orders_demo_findings(self):
        plan = parse_plan_text(ORDERS_PLAN_TEXT, source="orders.plan")
        findings = check_plan(plan)
        self.assertEqual(
            [(f.line, f.severity, f.code) for f in findings],
            [
                (2, SEVERITY_WARNING, "full-scan"),
                (3, SEVERITY_WARNING, "automatic-index"),
                (5, SEVERITY_WARNING, "temp-btree"),
            ],
        )
        self.assertEqual(findings[0].message, 'full table scan of "orders"')
        self.assertEqual(findings[0].table, "orders")
        self.assertIsNone(findings[0].index)
        self.assertEqual(findings[0].detail, "SCAN orders")
        self.assertIn('table "customers"', findings[1].message)
        self.assertEqual(findings[2].message, "temporary B-tree needed for ORDER BY")

    def test_clean_demo_has_no_findings(self):
        plan = parse_plan_text(CLEAN_PLAN_TEXT, source="clean.plan")
        self.assertEqual(check_plan(plan), [])

    def test_covering_index_scan_flagged(self):
        plan = parse_plan_text("QUERY PLAN\n|--SCAN orders USING COVERING INDEX idx_o\n")
        finding = check_plan(plan)[0]
        self.assertEqual(finding.code, "full-scan")
        self.assertEqual(finding.message, 'full scan of covering index "idx_o" on table "orders"')
        self.assertEqual(finding.index, "idx_o")
        self.assertEqual(finding.table, "orders")

    def test_plain_index_scan_flagged(self):
        plan = parse_plan_text("QUERY PLAN\n|--SCAN orders USING INDEX idx_o\n")
        finding = check_plan(plan)[0]
        self.assertEqual(finding.code, "full-scan")
        self.assertEqual(finding.message, 'full scan of index "idx_o" on table "orders"')

    def test_constant_scan_ignored(self):
        plan = parse_plan_text("QUERY PLAN\n|--SCAN CONSTANT ROW\n")
        self.assertEqual(check_plan(plan), [])

    def test_subquery_scan_ignored(self):
        plan = parse_plan_text("QUERY PLAN\n|--SCAN (subquery-1)\n")
        self.assertEqual(check_plan(plan), [])

    def test_search_using_index_not_flagged(self):
        plan = parse_plan_text(
            "QUERY PLAN\n|--SEARCH orders USING INDEX idx_orders_user (user_id=?)\n"
        )
        self.assertEqual(check_plan(plan), [])

    def test_primary_key_lookup_not_flagged(self):
        plan = parse_plan_text("QUERY PLAN\n|--SEARCH orders USING INTEGER PRIMARY KEY (rowid=?)\n")
        self.assertEqual(check_plan(plan), [])

    def test_automatic_index_flagged(self):
        plan = parse_plan_text(
            "QUERY PLAN\n`--SEARCH customers USING AUTOMATIC COVERING INDEX (region=?)\n"
        )
        findings = check_plan(plan)
        self.assertEqual(len(findings), 1)
        finding = findings[0]
        self.assertEqual(finding.code, "automatic-index")
        self.assertEqual(finding.severity, SEVERITY_WARNING)
        self.assertEqual(finding.table, "customers")
        self.assertIsNone(finding.index)
        self.assertEqual(
            finding.detail, "SEARCH customers USING AUTOMATIC COVERING INDEX (region=?)"
        )
        self.assertIn("persistent index", finding.message)

    def test_temp_btree_fallback_when_use_missing(self):
        from sqliteplan.model import KIND_TEMP_BTREE, Plan, PlanNode

        node = PlanNode(detail="USE TEMP B-TREE", kind=KIND_TEMP_BTREE, line=3)
        findings = check_plan(Plan(roots=[node], source="manual"))
        self.assertEqual(findings[0].message, "temporary B-tree needed for sorting")
        self.assertEqual(findings[0].line, 3)

    def test_findings_carry_estimates_from_stats(self):
        plan = parse_plan_text("QUERY PLAN\n|--SCAN orders\n")
        stats = stats_for(["orders"], {"orders": 500})
        findings = check_plan(plan, stats)
        self.assertEqual(findings[0].est_rows, 500)
        self.assertEqual(plan.roots[0].est_rows, 500)

    def test_missing_statistics_info_for_unanalyzed_known_table(self):
        plan = parse_plan_text("QUERY PLAN\n|--SCAN logs\n")
        stats = stats_for(["logs"], {})
        findings = check_plan(plan, stats)
        self.assertEqual(
            [(f.code, f.severity) for f in findings],
            [("full-scan", SEVERITY_WARNING), ("missing-statistics", SEVERITY_INFO)],
        )
        self.assertIn("no ANALYZE statistics", findings[1].message)
        self.assertIsNone(findings[1].est_rows)

    def test_no_missing_statistics_when_table_has_rows(self):
        plan = parse_plan_text("QUERY PLAN\n|--SCAN orders\n")
        stats = stats_for(["orders"], {"orders": 500})
        findings = check_plan(plan, stats)
        self.assertEqual([f.code for f in findings], ["full-scan"])

    def test_alias_does_not_produce_missing_statistics(self):
        plan = parse_plan_text("QUERY PLAN\n|--SCAN o\n")
        stats = stats_for(["orders"], {"orders": 500})
        findings = check_plan(plan, stats)
        self.assertEqual([f.code for f in findings], ["full-scan"])

    def test_missing_statistics_deduplicated_per_table(self):
        plan = parse_plan_text("QUERY PLAN\n|--SCAN logs\n`--SCAN logs\n")
        stats = stats_for(["logs"], {})
        findings = check_plan(plan, stats)
        self.assertEqual(
            [f.code for f in findings],
            ["full-scan", "missing-statistics", "full-scan"],
        )

    def test_search_can_report_missing_statistics_alone(self):
        plan = parse_plan_text("QUERY PLAN\n|--SEARCH logs USING INDEX idx_logs (id=?)\n")
        stats = stats_for(["logs"], {})
        findings = check_plan(plan, stats)
        self.assertEqual([f.code for f in findings], ["missing-statistics"])
        self.assertFalse(finding_fails(findings))

    def test_no_statistics_findings_without_stats(self):
        plan = parse_plan_text("QUERY PLAN\n|--SEARCH logs USING INDEX idx_logs (id=?)\n")
        self.assertEqual(check_plan(plan, None), [])

    def test_real_database_statistics_flow(self):
        tmp = tempfile.TemporaryDirectory(prefix="sqliteplan-check-")
        try:
            path = str(Path(tmp.name) / "app.db")
            connection = sqlite3.connect(path)
            try:
                connection.executescript(ANALYZED_SCHEMA)
                connection.commit()
            finally:
                connection.close()
            stats = load_statistics(path)
            plan = parse_plan_text("QUERY PLAN\n|--SCAN orders\n")
            findings = check_plan(plan, stats)
            self.assertEqual([f.code for f in findings], ["full-scan"])
            self.assertEqual(findings[0].est_rows, 4)
            logs_plan = parse_plan_text("QUERY PLAN\n|--SCAN logs\n")
            log_findings = check_plan(logs_plan, stats)
            self.assertEqual([f.code for f in log_findings], ["full-scan", "missing-statistics"])
        finally:
            tmp.cleanup()

    def test_nested_rows_plan_findings(self):
        rows = [
            (4, 0, 0, "MULTI-INDEX OR"),
            (5, 4, 0, "INDEX 1"),
            (11, 5, 61, "SCAN orders"),
            (16, 4, 0, "INDEX 2"),
            (22, 16, 62, "SEARCH orders USING INDEX idx_orders_status (status=?)"),
        ]
        plan = parse_plan_rows(rows, source="db")
        findings = check_plan(plan)
        self.assertEqual(
            [(f.line, f.code, f.table) for f in findings], [(3, "full-scan", "orders")]
        )

    def test_finding_fails_severity_rules(self):
        warning = Finding("full-scan", SEVERITY_WARNING, "x", 1, "SCAN t")
        error = Finding("full-scan", SEVERITY_ERROR, "x", 1, "SCAN t")
        info = Finding("missing-statistics", SEVERITY_INFO, "x", 1, "SCAN t")
        self.assertTrue(finding_fails([warning]))
        self.assertTrue(finding_fails([error]))
        self.assertFalse(finding_fails([info]))
        self.assertFalse(finding_fails([]))

    def test_finding_to_dict(self):
        finding = Finding(
            "full-scan",
            SEVERITY_WARNING,
            'full table scan of "orders"',
            2,
            "SCAN orders",
            table="orders",
            index=None,
            est_rows=500,
        )
        self.assertEqual(
            finding.to_dict(),
            {
                "code": "full-scan",
                "severity": "warning",
                "message": 'full table scan of "orders"',
                "line": 2,
                "detail": "SCAN orders",
                "table": "orders",
                "index": None,
                "est_rows": 500,
            },
        )

    def test_summary_after_check(self):
        plan = parse_plan_text(ORDERS_PLAN_TEXT, source="orders.plan")
        summary = summarize_findings(check_plan(plan))
        self.assertEqual(summary["total"], 3)
        self.assertEqual(summary["warnings"], 3)
        self.assertEqual(
            summary["by_code"],
            {"automatic-index": 1, "full-scan": 1, "temp-btree": 1},
        )


class RenderHelperTests(unittest.TestCase):
    def test_plural(self):
        self.assertEqual(plural(1, "scan"), "1 scan")
        self.assertEqual(plural(0, "scan"), "0 scans")
        self.assertEqual(plural(2, "search", "searches"), "2 searches")
        self.assertEqual(plural(1, "finding"), "1 finding")

    def test_format_rows(self):
        self.assertEqual(format_rows(None), "")
        self.assertEqual(format_rows(0), " (estimated 0 rows)")
        self.assertEqual(format_rows(1), " (estimated 1 row)")
        self.assertEqual(format_rows(25), " (estimated 25 rows)")


if __name__ == "__main__":
    unittest.main()
