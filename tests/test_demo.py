"""Examples, README output and packaging documentation stay in sync."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sqliteplan import __version__
from sqliteplan.checks import check_plan
from sqliteplan.parser import parse_plan_text
from sqliteplan.render import render_show
from tests.support import ROOT

EXAMPLES = ROOT / "examples"
EXPECTED_FILES = ["clean.plan", "orders.plan"]
EXPECTED_UNIT_TESTS = 199

MIT_TEXT = (
    "MIT License\n"
    "\n"
    "Copyright (c) 2026 David Pluhařík\n"
    "\n"
    "Permission is hereby granted, free of charge, to any person obtaining a copy\n"
    'of this software and associated documentation files (the "Software"), to deal\n'
    "in the Software without restriction, including without limitation the rights\n"
    "to use, copy, modify, merge, publish, distribute, sublicense, and/or sell\n"
    "copies of the Software, and to permit persons to whom the Software is\n"
    "furnished to do so, subject to the following conditions:\n"
    "\n"
    "The above copyright notice and this permission notice shall be included in all\n"
    "copies or substantial portions of the Software.\n"
    "\n"
    'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR\n'
    "IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,\n"
    "FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE\n"
    "AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER\n"
    "LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,\n"
    "OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE\n"
    "SOFTWARE.\n"
)


class DemoFileTests(unittest.TestCase):
    def run_tool(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, *args],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )

    def test_make_demo_check_passes(self):
        proc = self.run_tool("tools/make_demo.py", "--check")
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertEqual(proc.stdout, "{} is up to date (2 files)\n".format(EXAMPLES))
        self.assertEqual(proc.stderr, "")

    def test_expected_demo_files_exist(self):
        files = sorted(path.name for path in EXAMPLES.iterdir())
        self.assertEqual(files, EXPECTED_FILES)
        for name in EXPECTED_FILES:
            self.assertTrue((EXAMPLES / name).is_file())

    def test_examples_are_small_text_files(self):
        for name in EXPECTED_FILES:
            path = EXAMPLES / name
            data = path.read_bytes()
            self.assertGreater(len(data), 0, name)
            self.assertLess(len(data), 5_000, name)
            self.assertNotIn(b"\x00", data, name)
            data.decode("utf-8")

    def test_example_orders_plan_shape(self):
        plan = parse_plan_text((EXAMPLES / "orders.plan").read_text(encoding="utf-8"))
        self.assertEqual(
            [root.detail for root in plan.roots],
            [
                "SCAN orders",
                "SEARCH customers USING AUTOMATIC COVERING INDEX (region=?)",
                "SEARCH items USING COVERING INDEX idx_items_order (order_id=?)",
                "USE TEMP B-TREE FOR ORDER BY",
            ],
        )
        self.assertEqual([root.line for root in plan.roots], [2, 3, 4, 5])
        summary = plan.summary()
        self.assertEqual(summary["nodes"], 4)
        self.assertEqual(summary["scans"], 1)
        self.assertEqual(summary["searches"], 2)
        self.assertEqual(summary["temp_btrees"], 1)
        self.assertEqual(summary["automatic_indexes"], 1)

    def test_example_clean_plan_shape(self):
        plan = parse_plan_text((EXAMPLES / "clean.plan").read_text(encoding="utf-8"))
        self.assertEqual(len(plan.roots), 3)
        self.assertEqual(plan.summary()["searches"], 3)
        self.assertEqual(plan.summary()["scans"], 0)
        self.assertEqual(plan.summary()["temp_btrees"], 0)
        self.assertEqual(plan.summary()["automatic_indexes"], 0)
        self.assertEqual(plan.roots[0].index, "idx_orders_user")
        self.assertEqual(plan.roots[1].index, "idx_items_order")
        self.assertEqual(plan.roots[2].index_mode, "integer primary key")

    def test_example_orders_findings(self):
        plan = parse_plan_text((EXAMPLES / "orders.plan").read_text(encoding="utf-8"))
        self.assertEqual(
            [(f.line, f.severity, f.code) for f in check_plan(plan)],
            [
                (2, "warning", "full-scan"),
                (3, "warning", "automatic-index"),
                (5, "warning", "temp-btree"),
            ],
        )

    def test_example_clean_has_no_findings(self):
        plan = parse_plan_text((EXAMPLES / "clean.plan").read_text(encoding="utf-8"))
        self.assertEqual(check_plan(plan), [])

    def test_show_output_tree_parses_back(self):
        text = (EXAMPLES / "orders.plan").read_text(encoding="utf-8")
        plan = parse_plan_text(text)
        rendered = render_show(plan)
        tree_lines = rendered.splitlines()[:5]
        reparsed = parse_plan_text("\n".join(tree_lines) + "\n")
        self.assertEqual(
            [(node.depth, node.detail) for node in plan.nodes()],
            [(node.depth, node.detail) for node in reparsed.nodes()],
        )

    def test_example_files_match_fresh_generator_run(self):
        with tempfile.TemporaryDirectory(prefix="sqliteplan-demo-test-") as tmp:
            proc = self.run_tool("tools/make_demo.py", "--out", tmp)
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            self.assertIn("wrote", proc.stdout)
            generated_dir = Path(tmp)
            names = sorted(path.name for path in generated_dir.iterdir())
            self.assertEqual(names, EXPECTED_FILES)
            for name in EXPECTED_FILES:
                self.assertEqual(
                    (generated_dir / name).read_bytes(), (EXAMPLES / name).read_bytes(), name
                )


class DocumentationTests(unittest.TestCase):
    def run_tool(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, *args],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )

    def test_check_readme_script_matches_current_output(self):
        proc = self.run_tool("scripts/check_readme.py")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout, "4 of 4 documented command blocks match real output\n")

    def test_readme_documents_commands_sections_and_codes(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        for phrase in (
            "# sqliteplan",
            "## What it does",
            "## Quick start",
            "## Install",
            "## Commands",
            "## Plan input formats",
            "## Checks and finding codes",
            "## ANALYZE estimates",
            "## Exit codes and errors",
            "## Security note",
            "## Development",
            "## Limitations",
            "## License",
            "sqliteplan show",
            "sqliteplan check",
            "sqliteplan query",
            "--db",
            "--json",
            "--version",
            "0.1.0",
            "Python 3.9",
            "MIT",
            "sqlite3",
        ):
            self.assertIn(phrase, text, phrase)
        self.assertNotIn("@" + "@", text)
        self.assertNotIn("TO" + "DO", text)

    def test_readme_documents_check_semantics_and_limits(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        for phrase in (
            "full-scan",
            "automatic-index",
            "temp-btree",
            "missing-statistics",
            "warning",
            "info",
            "Exit status",
            "no findings",
            "read-only",
            "mode=ro",
            "query_only",
            "sqlite_stat1",
            "ANALYZE",
            "SCAN",
            "SEARCH",
            "COVERING INDEX",
            "INTEGER PRIMARY KEY",
            "WITHOUT ROWID",
            "USE TEMP B-TREE FOR",
            "SELECT",
            "WITH",
            "alias",
            "EXPLAIN QUERY PLAN",
            "automatic covering index",
            "cost model",
            "Python 3.9",
            "without a traceback",
        ):
            self.assertIn(phrase, text, phrase)

    def test_readme_console_blocks_are_only_the_checked_ones(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        blocks = text.split("```console\n")[1:]
        self.assertEqual(len(blocks), 4)
        commands = [block.splitlines()[0] for block in blocks]
        self.assertEqual(
            commands,
            [
                "$ sqliteplan show examples/orders.plan",
                "$ sqliteplan check examples/orders.plan",
                "$ sqliteplan show examples/clean.plan",
                "$ sqliteplan check examples/clean.plan",
            ],
        )

    def test_readme_json_example_is_valid_json(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        parts = text.split("```json\n")
        self.assertGreaterEqual(len(parts), 2)
        block = parts[1].split("```")[0]
        data = json.loads(block)
        self.assertEqual(len(data["findings"]), 1)
        self.assertEqual(data["findings"][0]["code"], "full-scan")
        self.assertEqual(data["summary"]["warnings"], 1)

    def test_changelog_is_current(self):
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Changelog\n\n## 0.1.0\n\nFirst release.\n"))
        for phrase in (
            "show",
            "check",
            "query",
            "full-scan",
            "automatic-index",
            "temp-btree",
            "missing-statistics",
            "sqlite_stat1",
            "Python 3.9",
            "README drift check",
            "make_demo.py --check",
            "read-only",
        ):
            self.assertIn(phrase, text, phrase)
        self.assertEqual(
            text.rstrip("\n").splitlines()[-1],
            "- {} unit tests; MIT licensed.".format(EXPECTED_UNIT_TESTS),
        )

    def test_ci_workflow_shape(self):
        text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        for phrase in (
            'python-version: ["3.9", "3.11", "3.13", "3.14"]',
            "actions/checkout@v7",
            "actions/setup-python@v7",
            "python -m pip install -e .",
            "python -m unittest discover -s tests -t . -v",
            "sqliteplan --version",
            "sqliteplan show examples/orders.plan",
            "sqliteplan check examples/clean.plan",
            "sqliteplan check examples/orders.plan",
            "sqliteplan show examples/missing.plan",
            "test $? -eq 1",
            "test $? -eq 2",
            'python-version: "3.12"',
            "python tools/make_demo.py --check",
            "python scripts/check_readme.py",
            "ruff==0.17.7",
            "ruff check .",
            "ruff format --check .",
        ):
            self.assertIn(phrase, text, phrase)


class PackagingTests(unittest.TestCase):
    def pyproject(self) -> str:
        return (ROOT / "pyproject.toml").read_text(encoding="utf-8")

    def test_readme_is_shipped_as_project_readme(self):
        pyproject = self.pyproject()
        self.assertIn('readme = "README.md"', pyproject)
        self.assertIn('sqliteplan = "sqliteplan.cli:main"', pyproject)
        self.assertIn('license-files = ["LICENSE"]', pyproject)
        manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
        for phrase in (
            "include README.md",
            "include CHANGELOG.md",
            "recursive-include examples *",
            "recursive-include tests *.py",
            "recursive-include scripts *.py",
            "recursive-include tools *.py",
        ):
            self.assertIn(phrase, manifest, phrase)

    def test_pyproject_metadata(self):
        pyproject = self.pyproject()
        for phrase in (
            'name = "sqliteplan"',
            'version = "0.1.0"',
            'requires-python = ">=3.9"',
            'license = "MIT"',
            "David Pluhařík",
            "https://github.com/davidpluharik-wq/sqliteplan",
            "line-length = 100",
            'target-version = "py39"',
            'select = ["E", "F", "I", "B"]',
            'ignore = ["E501"]',
            'known-first-party = ["sqliteplan"]',
            'sqliteplan = ["py.typed"]',
            'packages = ["sqliteplan"]',
            '"sqlite"',
            '"query-plan"',
            '"explain"',
        ):
            self.assertIn(phrase, pyproject, phrase)

    def test_license_text(self):
        text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertEqual(text, MIT_TEXT)

    def test_publish_script_metadata_and_executable(self):
        path = ROOT / "publish.sh"
        self.assertTrue(path.is_file())
        self.assertTrue(path.stat().st_mode & 0o111)
        text = path.read_text(encoding="utf-8")
        for phrase in (
            'REPO="davidpluharik-wq/sqliteplan"',
            'TAG="v0.1.0"',
            "sqliteplan 0.1.0",
            "Offline SQLite EXPLAIN QUERY PLAN interpreter",
            '"sqlite"',
            '"query-plan"',
            '"explain"',
            '"database"',
            '"performance"',
            '"static-analysis"',
            '"cli"',
            '"sql"',
            "{} unit tests".format(EXPECTED_UNIT_TESTS),
            "MIT licensed",
            "badge.svg?branch=main",
            "https://github.com/davidpluharik-wq/sqliteplan/actions/workflows/ci.yml",
        ):
            self.assertIn(phrase, text, phrase)
        proc = subprocess.run(
            ["bash", "-n", str(path)], capture_output=True, text=True, check=False
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_version_matches_everywhere(self):
        self.assertEqual(__version__, "0.1.0")
        init_text = (ROOT / "sqliteplan" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn('__version__ = "0.1.0"', init_text)
        self.assertIn('version = "0.1.0"', self.pyproject())
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("## 0.1.0", changelog)
        publish = (ROOT / "publish.sh").read_text(encoding="utf-8")
        self.assertIn('TAG="v0.1.0"', publish)

    def test_expected_unit_tests_matches_suite(self):
        loader = unittest.TestLoader()
        suite = loader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
        self.assertEqual(suite.countTestCases(), EXPECTED_UNIT_TESTS)
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("{} unit tests; MIT licensed.".format(EXPECTED_UNIT_TESTS), changelog)
        publish = (ROOT / "publish.sh").read_text(encoding="utf-8")
        self.assertIn("{} unit tests".format(EXPECTED_UNIT_TESTS), publish)

    def test_package_typing_marker_and_entries(self):
        self.assertTrue((ROOT / "sqliteplan" / "py.typed").is_file())
        for name in (
            "__init__.py",
            "__main__.py",
            "checks.py",
            "cli.py",
            "db.py",
            "errors.py",
            "model.py",
            "parser.py",
            "render.py",
            "stats.py",
        ):
            self.assertTrue((ROOT / "sqliteplan" / name).is_file(), name)

    def test_gitignore_keeps_examples_and_ignores_caches(self):
        text = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("__pycache__/", text)
        self.assertIn(".ruff_cache/", text)
        self.assertIn("*.egg-info/", text)
        self.assertNotIn("examples", text)
        self.assertNotIn("*.plan", text)
        self.assertNotIn("*.db", text)

    def test_no_placeholder_markers_in_project_files(self):
        for path in sorted(ROOT.rglob("*")):
            if not path.is_file():
                continue
            if ".git" in path.parts or "__pycache__" in path.parts:
                continue
            if path.suffix not in (".py", ".md", ".toml", ".yml", ".sh", ".plan", ".in"):
                continue
            text = path.read_text(encoding="utf-8")
            for marker in ("TO" + "DO", "FIX" + "ME", "@" + "@"):
                self.assertNotIn(marker, text, "{}: {}".format(path, marker))


if __name__ == "__main__":
    unittest.main()
