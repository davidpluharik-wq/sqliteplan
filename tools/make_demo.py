#!/usr/bin/env python3
"""Write the synthetic sqliteplan example plans deterministically.

Usage:
    python tools/make_demo.py           # write examples/
    python tools/make_demo.py --check   # fail if examples/ differs from the generator
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "examples"

ORDERS_PLAN = """\
QUERY PLAN
|--SCAN orders
|--SEARCH customers USING AUTOMATIC COVERING INDEX (region=?)
|--SEARCH items USING COVERING INDEX idx_items_order (order_id=?)
`--USE TEMP B-TREE FOR ORDER BY
"""

CLEAN_PLAN = """\
QUERY PLAN
|--SEARCH orders USING INDEX idx_orders_user (user_id=?)
|--SEARCH items USING COVERING INDEX idx_items_order (order_id=?)
`--SEARCH customers USING INTEGER PRIMARY KEY (rowid=?)
"""


def generated() -> Dict[str, bytes]:
    return {
        "orders.plan": ORDERS_PLAN.encode("utf-8"),
        "clean.plan": CLEAN_PLAN.encode("utf-8"),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="verify instead of writing")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output directory")
    args = parser.parse_args(argv)
    out = Path(args.out)
    files = generated()
    if args.check:
        differences = []
        for name, data in sorted(files.items()):
            path = out / name
            if not path.is_file() or path.read_bytes() != data:
                differences.append(name)
        if differences:
            for name in differences:
                print("out of date: {}".format(out / name), file=sys.stderr)
            return 1
        print("{} is up to date ({} files)".format(out, len(files)))
        return 0
    out.mkdir(parents=True, exist_ok=True)
    for name, data in sorted(files.items()):
        (out / name).write_bytes(data)
    print("wrote {} files to {}".format(len(files), out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
