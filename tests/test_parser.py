"""Tests for plan detail parsing, tree text parsing and row parsing."""

from __future__ import annotations

import unittest

from sqliteplan.errors import PlanParseError
from sqliteplan.model import (
    KIND_OTHER,
    KIND_SCAN,
    KIND_SEARCH,
    KIND_TEMP_BTREE,
    PlanNode,
    summarize_findings,
)
from sqliteplan.parser import parse_detail, parse_plan_rows, parse_plan_text
from tests.support import CLEAN_PLAN_TEXT, NESTED_PLAN_TEXT, ORDERS_PLAN_TEXT


class DetailTests(unittest.TestCase):
    def test_scan_plain_table(self):
        node = parse_detail("SCAN orders")
        self.assertEqual(node.kind, KIND_SCAN)
        self.assertEqual(node.table, "orders")
        self.assertIsNone(node.index)
        self.assertIsNone(node.index_mode)
        self.assertFalse(node.constant)
        self.assertFalse(node.subquery)

    def test_scan_alias_kept_as_target(self):
        node = parse_detail("SCAN o")
        self.assertEqual(node.kind, KIND_SCAN)
        self.assertEqual(node.table, "o")

    def test_scan_uses_extra_spaces(self):
        node = parse_detail("  SCAN   orders  ")
        self.assertEqual(node.detail, "SCAN   orders")
        self.assertEqual(node.kind, KIND_SCAN)
        self.assertEqual(node.table, "orders")

    def test_scan_using_covering_index(self):
        node = parse_detail("SCAN orders USING COVERING INDEX idx_orders_user")
        self.assertEqual(node.kind, KIND_SCAN)
        self.assertEqual(node.table, "orders")
        self.assertEqual(node.index_mode, "covering index")
        self.assertEqual(node.index, "idx_orders_user")
        self.assertEqual(node.terms, [])
        self.assertEqual(node.equalities, 0)

    def test_scan_using_index(self):
        node = parse_detail("SCAN orders USING INDEX idx_orders_user")
        self.assertEqual(node.kind, KIND_SCAN)
        self.assertEqual(node.table, "orders")
        self.assertEqual(node.index_mode, "index")
        self.assertEqual(node.index, "idx_orders_user")

    def test_scan_constant_row(self):
        node = parse_detail("SCAN CONSTANT ROW")
        self.assertEqual(node.kind, KIND_SCAN)
        self.assertTrue(node.constant)
        self.assertIsNone(node.table)

    def test_scan_numeric_constant_rows(self):
        node = parse_detail("SCAN 2 CONSTANT ROWS")
        self.assertEqual(node.kind, KIND_SCAN)
        self.assertTrue(node.constant)
        self.assertIsNone(node.table)

    def test_scan_subquery(self):
        node = parse_detail("SCAN (subquery-1)")
        self.assertEqual(node.kind, KIND_SCAN)
        self.assertTrue(node.subquery)
        self.assertIsNone(node.table)

    def test_search_using_index_single_term(self):
        node = parse_detail("SEARCH orders USING INDEX idx_orders_user (user_id=?)")
        self.assertEqual(node.kind, KIND_SEARCH)
        self.assertEqual(node.table, "orders")
        self.assertEqual(node.index_mode, "index")
        self.assertEqual(node.index, "idx_orders_user")
        self.assertEqual(node.terms, ["user_id=?"])
        self.assertEqual(node.equalities, 1)

    def test_search_using_covering_index_composite_terms(self):
        node = parse_detail("SEARCH items USING COVERING INDEX idx_ab (a=? AND b=?)")
        self.assertEqual(node.kind, KIND_SEARCH)
        self.assertEqual(node.index_mode, "covering index")
        self.assertEqual(node.index, "idx_ab")
        self.assertEqual(node.terms, ["a=?", "b=?"])
        self.assertEqual(node.equalities, 2)

    def test_search_mixed_equality_and_range_terms(self):
        node = parse_detail("SEARCH orders USING INDEX idx (a=? AND b>? AND c<?)")
        self.assertEqual(node.terms, ["a=?", "b>?", "c<?"])
        self.assertEqual(node.equalities, 1)

    def test_search_range_operators_are_not_equalities(self):
        for detail in (
            "SEARCH t USING INDEX idx (a>?)",
            "SEARCH t USING INDEX idx (a<?)",
            "SEARCH t USING INDEX idx (a>=?)",
            "SEARCH t USING INDEX idx (a<=?)",
            "SEARCH t USING INDEX idx (a!=?)",
            "SEARCH t USING INDEX idx (a<>?)",
            "SEARCH t USING INDEX idx (a==?)",
            "SEARCH t USING INDEX idx (a LIKE ?)",
        ):
            with self.subTest(detail=detail):
                node = parse_detail(detail)
                self.assertEqual(node.equalities, 0, detail)
                self.assertEqual(node.terms, [detail.split("(", 1)[1][:-1]])

    def test_search_using_integer_primary_key(self):
        node = parse_detail("SEARCH orders USING INTEGER PRIMARY KEY (rowid=?)")
        self.assertEqual(node.kind, KIND_SEARCH)
        self.assertEqual(node.index_mode, "integer primary key")
        self.assertIsNone(node.index)
        self.assertEqual(node.terms, ["rowid=?"])
        self.assertEqual(node.equalities, 1)

    def test_search_using_primary_key_without_rowid(self):
        node = parse_detail("SEARCH kv USING PRIMARY KEY (k=?)")
        self.assertEqual(node.kind, KIND_SEARCH)
        self.assertEqual(node.index_mode, "primary key")
        self.assertIsNone(node.index)
        self.assertEqual(node.terms, ["k=?"])

    def test_search_using_automatic_covering_index(self):
        node = parse_detail("SEARCH customers USING AUTOMATIC COVERING INDEX (region=?)")
        self.assertEqual(node.kind, KIND_SEARCH)
        self.assertEqual(node.table, "customers")
        self.assertEqual(node.index_mode, "automatic covering index")
        self.assertIsNone(node.index)
        self.assertEqual(node.terms, ["region=?"])
        self.assertEqual(node.equalities, 1)

    def test_search_using_automatic_partial_variant(self):
        node = parse_detail("SEARCH t USING AUTOMATIC PARTIAL COVERING INDEX (a=?)")
        self.assertEqual(node.kind, KIND_SEARCH)
        self.assertEqual(node.index_mode, "automatic covering index")
        self.assertIsNone(node.index)

    def test_search_without_using_is_other(self):
        node = parse_detail("SEARCH t")
        self.assertEqual(node.kind, KIND_OTHER)
        self.assertEqual(node.table, "t")
        self.assertIsNone(node.index_mode)

    def test_temp_btree_order_by(self):
        node = parse_detail("USE TEMP B-TREE FOR ORDER BY")
        self.assertEqual(node.kind, KIND_TEMP_BTREE)
        self.assertEqual(node.temp_use, "ORDER BY")

    def test_temp_btree_group_by(self):
        node = parse_detail("USE TEMP B-TREE FOR GROUP BY")
        self.assertEqual(node.kind, KIND_TEMP_BTREE)
        self.assertEqual(node.temp_use, "GROUP BY")

    def test_temp_btree_distinct(self):
        node = parse_detail("USE TEMP B-TREE FOR DISTINCT")
        self.assertEqual(node.kind, KIND_TEMP_BTREE)
        self.assertEqual(node.temp_use, "DISTINCT")

    def test_temp_btree_right_part_of_order_by(self):
        node = parse_detail("USE TEMP B-TREE FOR RIGHT PART OF ORDER BY")
        self.assertEqual(node.kind, KIND_TEMP_BTREE)
        self.assertEqual(node.temp_use, "RIGHT PART OF ORDER BY")

    def test_wrapper_merge(self):
        node = parse_detail("MERGE (UNION)")
        self.assertEqual(node.kind, KIND_OTHER)
        self.assertIsNone(node.table)
        self.assertIsNone(node.index_mode)

    def test_wrapper_multi_index_or(self):
        node = parse_detail("MULTI-INDEX OR")
        self.assertEqual(node.kind, KIND_OTHER)

    def test_wrapper_materialize(self):
        node = parse_detail("MATERIALIZE sub")
        self.assertEqual(node.kind, KIND_OTHER)

    def test_wrapper_index_branch(self):
        node = parse_detail("INDEX 1")
        self.assertEqual(node.kind, KIND_OTHER)

    def test_quoted_index_name_preserved(self):
        node = parse_detail('SEARCH t USING INDEX "my idx" (a=?)')
        self.assertEqual(node.index, '"my idx"')
        self.assertEqual(node.index_mode, "index")
        self.assertEqual(node.terms, ["a=?"])


class TextPlanTests(unittest.TestCase):
    def test_orders_plan_shape(self):
        plan = parse_plan_text(ORDERS_PLAN_TEXT, source="orders.plan")
        self.assertEqual(len(plan.roots), 4)
        self.assertEqual([root.line for root in plan.roots], [2, 3, 4, 5])
        self.assertEqual([root.depth for root in plan.roots], [0, 0, 0, 0])
        self.assertEqual(
            [root.kind for root in plan.roots],
            [KIND_SCAN, KIND_SEARCH, KIND_SEARCH, KIND_TEMP_BTREE],
        )
        self.assertEqual(plan.source, "orders.plan")

    def test_clean_plan_shape(self):
        plan = parse_plan_text(CLEAN_PLAN_TEXT, source="clean.plan")
        self.assertEqual(len(plan.roots), 3)
        self.assertTrue(all(root.kind == KIND_SEARCH for root in plan.roots))
        self.assertEqual(plan.roots[2].index_mode, "integer primary key")

    def test_header_is_optional(self):
        plan = parse_plan_text("|--SCAN t\n", source="x")
        self.assertEqual(len(plan.roots), 1)
        self.assertEqual(plan.roots[0].line, 1)

    def test_blank_lines_ignored_and_line_numbers_kept(self):
        text = "\nQUERY PLAN\n\n|--SCAN a\n\n`--SCAN b\n"
        plan = parse_plan_text(text, source="x")
        self.assertEqual([root.line for root in plan.roots], [4, 6])

    def test_nested_merge_tree(self):
        plan = parse_plan_text(NESTED_PLAN_TEXT, source="nested.plan")
        self.assertEqual(len(plan.roots), 1)
        merge = plan.roots[0]
        self.assertEqual(merge.detail, "MERGE (UNION)")
        self.assertEqual(merge.depth, 0)
        self.assertEqual([child.detail for child in merge.children], ["LEFT", "RIGHT"])
        left, right = merge.children
        self.assertEqual(left.depth, 1)
        self.assertEqual(right.depth, 1)
        self.assertEqual([child.detail for child in left.children], ["SCAN orders"])
        self.assertEqual(left.children[0].depth, 2)
        self.assertEqual(left.children[0].line, 4)
        self.assertEqual([child.detail for child in right.children], ["SCAN items"])

    def test_pipe_continuation_prefix(self):
        text = (
            "QUERY PLAN\n"
            "|--MULTI-INDEX OR\n"
            "|  |--INDEX 1\n"
            "|  |  `--SEARCH t USING INDEX ia (a=?)\n"
            "|  `--INDEX 2\n"
            "|     `--SEARCH t USING INDEX ib (b=?)\n"
            "`--SCAN u\n"
        )
        plan = parse_plan_text(text, source="multi.plan")
        self.assertEqual(len(plan.roots), 2)
        multi = plan.roots[0]
        self.assertEqual(multi.detail, "MULTI-INDEX OR")
        self.assertEqual([child.detail for child in multi.children], ["INDEX 1", "INDEX 2"])
        self.assertEqual(multi.children[0].children[0].depth, 2)
        self.assertEqual(
            multi.children[0].children[0].detail,
            "SEARCH t USING INDEX ia (a=?)",
        )
        self.assertEqual(plan.roots[1].detail, "SCAN u")

    def test_nested_children_of_non_last_root_use_pipe(self):
        text = "QUERY PLAN\n|--LIST SUBQUERY 1\n|  `--SCAN users\n`--SCAN orders\n"
        plan = parse_plan_text(text, source="sub.plan")
        self.assertEqual([root.detail for root in plan.roots], ["LIST SUBQUERY 1", "SCAN orders"])
        self.assertEqual(plan.roots[0].children[0].detail, "SCAN users")

    def test_sibling_after_nested_child(self):
        text = "QUERY PLAN\n|--LIST SUBQUERY 1\n|  |--SCAN a\n|  `--SCAN b\n`--SCAN c\n"
        plan = parse_plan_text(text, source="sib.plan")
        self.assertEqual(len(plan.roots), 2)
        self.assertEqual([node.detail for node in plan.roots[0].children], ["SCAN a", "SCAN b"])
        self.assertEqual(plan.roots[1].detail, "SCAN c")

    def test_error_missing_connector(self):
        with self.assertRaises(PlanParseError) as ctx:
            parse_plan_text("QUERY PLAN\nSCAN orders\n", source="bad.plan")
        self.assertEqual(ctx.exception.line, 2)
        self.assertIn("tree connector", ctx.exception.message)
        self.assertIn("bad.plan:2:", str(ctx.exception))

    def test_error_missing_detail(self):
        with self.assertRaises(PlanParseError) as ctx:
            parse_plan_text("QUERY PLAN\n|--\n", source="bad.plan")
        self.assertEqual(ctx.exception.line, 2)
        self.assertIn("missing plan detail", ctx.exception.message)

    def test_error_child_without_parent(self):
        with self.assertRaises(PlanParseError) as ctx:
            parse_plan_text("   |--SCAN orders\n", source="bad.plan")
        self.assertEqual(ctx.exception.line, 1)
        self.assertIn("no parent", ctx.exception.message)

    def test_error_deeper_than_parent(self):
        with self.assertRaises(PlanParseError) as ctx:
            parse_plan_text("|--SCAN a\n      `--SCAN b\n", source="bad.plan")
        self.assertEqual(ctx.exception.line, 2)
        self.assertIn("indented deeper", ctx.exception.message)

    def test_error_empty_plan(self):
        with self.assertRaises(PlanParseError) as ctx:
            parse_plan_text("", source="empty.plan")
        self.assertEqual(ctx.exception.line, 1)
        self.assertIn("no query plan nodes", ctx.exception.message)

    def test_error_header_only(self):
        with self.assertRaises(PlanParseError) as ctx:
            parse_plan_text("QUERY PLAN\n\n", source="header.plan")
        self.assertIn("no query plan nodes", ctx.exception.message)

    def test_leading_whitespace_before_connector_rejected(self):
        # Indentation is only valid as full three-character tree prefixes.
        with self.assertRaises(PlanParseError) as ctx:
            parse_plan_text("QUERY PLAN\n |--SCAN t\n", source="bad.plan")
        self.assertEqual(ctx.exception.line, 2)

    def test_trailing_carriage_return_ignored(self):
        plan = parse_plan_text("QUERY PLAN\r\n|--SCAN t\r\n", source="crlf.plan")
        self.assertEqual(plan.roots[0].detail, "SCAN t")


class RowsPlanTests(unittest.TestCase):
    def test_simple_rows_build_tree(self):
        rows = [
            (3, 0, 0, "SEARCH orders USING INDEX idx_orders_user (user_id=?)"),
            (7, 0, 0, "USE TEMP B-TREE FOR ORDER BY"),
        ]
        plan = parse_plan_rows(rows, source="db", sql="SELECT 1")
        self.assertEqual(len(plan.roots), 2)
        self.assertEqual(plan.roots[0].kind, KIND_SEARCH)
        self.assertEqual(plan.roots[1].kind, KIND_TEMP_BTREE)
        self.assertEqual(plan.sql, "SELECT 1")
        self.assertEqual([root.line for root in plan.roots], [1, 2])

    def test_nested_rows_build_children(self):
        rows = [
            (4, 0, 0, "MULTI-INDEX OR"),
            (5, 4, 0, "INDEX 1"),
            (11, 5, 61, "SEARCH t USING INDEX ia (a=?)"),
            (16, 4, 0, "INDEX 2"),
            (22, 16, 62, "SEARCH t USING INDEX ib (b=?)"),
        ]
        plan = parse_plan_rows(rows, source="db")
        self.assertEqual(len(plan.roots), 1)
        root = plan.roots[0]
        self.assertEqual(root.detail, "MULTI-INDEX OR")
        self.assertEqual([child.detail for child in root.children], ["INDEX 1", "INDEX 2"])
        self.assertEqual(root.children[0].children[0].table, "t")
        self.assertEqual(root.children[1].children[0].index, "ib")
        self.assertEqual(root.children[0].children[0].depth, 2)

    def test_rows_child_before_parent_order_does_not_matter(self):
        rows = [
            (5, 4, 0, "INDEX 1"),
            (4, 0, 0, "MULTI-INDEX OR"),
        ]
        plan = parse_plan_rows(rows, source="db")
        self.assertEqual(len(plan.roots), 1)
        self.assertEqual(plan.roots[0].children[0].detail, "INDEX 1")

    def test_missing_parent_becomes_root(self):
        rows = [(5, 999, 0, "SCAN t")]
        plan = parse_plan_rows(rows, source="db")
        self.assertEqual(len(plan.roots), 1)
        self.assertEqual(plan.roots[0].detail, "SCAN t")

    def test_self_parent_becomes_root(self):
        rows = [(5, 5, 0, "SCAN t")]
        plan = parse_plan_rows(rows, source="db")
        self.assertEqual(len(plan.roots), 1)

    def test_duplicate_id_rejected(self):
        with self.assertRaises(PlanParseError) as ctx:
            parse_plan_rows([(1, 0, 0, "SCAN a"), (1, 0, 0, "SCAN b")], source="db")
        self.assertIn("duplicate plan row id", ctx.exception.message)
        self.assertEqual(ctx.exception.line, 2)

    def test_short_row_rejected(self):
        with self.assertRaises(PlanParseError) as ctx:
            parse_plan_rows([(1, 0, "SCAN a")], source="db")
        self.assertIn("four columns", ctx.exception.message)

    def test_non_integer_id_rejected(self):
        with self.assertRaises(PlanParseError) as ctx:
            parse_plan_rows([("1", 0, 0, "SCAN a")], source="db")
        self.assertIn("must be integers", ctx.exception.message)

    def test_empty_rows_rejected(self):
        with self.assertRaises(PlanParseError) as ctx:
            parse_plan_rows([], source="db")
        self.assertIn("no query plan rows", ctx.exception.message)

    def test_detail_whitespace_stripped(self):
        plan = parse_plan_rows([(1, 0, 0, "  SCAN orders  ")], source="db")
        self.assertEqual(plan.roots[0].detail, "SCAN orders")


class ModelTests(unittest.TestCase):
    def test_walk_is_preorder(self):
        root = PlanNode(detail="root")
        child = PlanNode(detail="child")
        grandchild = PlanNode(detail="grandchild")
        sibling = PlanNode(detail="sibling")
        child.add_child(grandchild)
        root.add_child(child)
        root.add_child(sibling)
        self.assertEqual(
            [node.detail for node in root.walk()], ["root", "child", "grandchild", "sibling"]
        )

    def test_plan_nodes_flattens_forest(self):
        plan = parse_plan_text(NESTED_PLAN_TEXT, source="x")
        self.assertEqual(len(plan.nodes()), 5)

    def test_summary_counts(self):
        plan = parse_plan_text(ORDERS_PLAN_TEXT, source="x")
        summary = plan.summary()
        self.assertEqual(summary["nodes"], 4)
        self.assertEqual(summary["scans"], 1)
        self.assertEqual(summary["searches"], 2)
        self.assertEqual(summary["temp_btrees"], 1)
        self.assertEqual(summary["automatic_indexes"], 1)
        self.assertEqual(summary["max_depth"], 0)

    def test_summary_max_depth(self):
        plan = parse_plan_text(NESTED_PLAN_TEXT, source="x")
        self.assertEqual(plan.summary()["max_depth"], 2)

    def test_to_dict_shape(self):
        plan = parse_plan_text(ORDERS_PLAN_TEXT, source="demo.plan")
        data = plan.to_dict()
        self.assertEqual(data["source"], "demo.plan")
        self.assertIsNone(data["sql"])
        self.assertEqual(len(data["roots"]), 4)
        self.assertEqual(data["roots"][0]["kind"], "scan")
        self.assertEqual(data["roots"][0]["children"], [])
        self.assertEqual(data["summary"]["nodes"], 4)

    def test_finding_summary(self):
        from sqliteplan.model import SEVERITY_INFO, SEVERITY_WARNING, Finding

        findings = [
            Finding("full-scan", SEVERITY_WARNING, "a", 1, "SCAN a"),
            Finding("temp-btree", SEVERITY_WARNING, "b", 2, "USE TEMP B-TREE FOR ORDER BY"),
            Finding("missing-statistics", SEVERITY_INFO, "c", 1, "SCAN a"),
        ]
        summary = summarize_findings(findings)
        self.assertEqual(summary["total"], 3)
        self.assertEqual(summary["warnings"], 2)
        self.assertEqual(summary["infos"], 1)
        self.assertEqual(summary["errors"], 0)
        self.assertEqual(
            summary["by_code"], {"full-scan": 1, "missing-statistics": 1, "temp-btree": 1}
        )

    def test_empty_finding_summary(self):
        self.assertEqual(
            summarize_findings([]),
            {"total": 0, "errors": 0, "warnings": 0, "infos": 0, "by_code": {}},
        )


if __name__ == "__main__":
    unittest.main()
