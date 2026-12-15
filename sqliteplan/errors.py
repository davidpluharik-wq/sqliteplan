"""Exceptions raised by the sqliteplan library."""

from __future__ import annotations


class SqlitePlanError(Exception):
    """Base class for errors that should be reported without a traceback."""


class InputError(SqlitePlanError):
    """An input plan file could not be read or decoded."""


class PlanParseError(SqlitePlanError):
    """A plan text file could not be parsed."""

    def __init__(self, line: int, message: str, source: str = "<plan>") -> None:
        self.line = line
        self.message = message
        self.source = source
        super().__init__("{}:{}: {}".format(source, line, message))


class DatabaseError(SqlitePlanError):
    """A SQLite database could not be opened or queried."""


class QueryError(SqlitePlanError):
    """The supplied SQL cannot be planned by sqliteplan."""
