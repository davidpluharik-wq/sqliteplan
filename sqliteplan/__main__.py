"""Allow running the CLI as ``python -m sqliteplan``."""

import sys

from sqliteplan.cli import main

if __name__ == "__main__":
    sys.exit(main())
