"""Keep stored values out of logged database errors.

A ``DBAPIError``'s text quotes values even with ``hide_parameters=True``: asyncpg's "invalid input for query
argument $1: '...'" and Postgres' "DETAIL: Key (...)=(...) already exists". Those can be webhook secrets (stored in
plain text), hashes or paper text, and logs end up in bug reports. Every log record that carries such an exception
(our ``logger.exception``, uvicorn's "Exception in ASGI application", arq's job failures) is rewritten to show the
stack, the error class, the SQLSTATE and the SQL statement only.

Installed once per process with :func:`install` (the API in ``app.main``, the worker in ``app.workers.settings``).
"""

import logging
import traceback
from types import TracebackType

from sqlalchemy.exc import DBAPIError

_installed = False


def _find_db_error(exc: BaseException | None) -> DBAPIError | None:
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc, DBAPIError):
            return exc
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return None


def describe_db_error(err: DBAPIError) -> str:
    orig = err.orig
    name = type(orig).__name__ if orig is not None else type(err).__name__
    state = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None) or "?"
    return f"{name} (sqlstate {state}; message hidden: it can quote stored values)\n[SQL: {err.statement}]"


def redacted_exc_text(
    exc_type: type[BaseException], exc: BaseException, tb: TracebackType | None, err: DBAPIError
) -> str:
    stack = "".join(traceback.format_tb(tb)).rstrip()
    head = f"{exc_type.__name__} wrapping " if exc is not err else ""
    return f"Traceback (most recent call last):\n{stack}\n{head}{describe_db_error(err)}"


def install() -> None:
    global _installed
    if _installed:
        return
    base = logging.getLogRecordFactory()

    def factory(*args, **kwargs) -> logging.LogRecord:
        record = base(*args, **kwargs)
        info = record.exc_info
        if info and info[1] is not None:
            err = _find_db_error(info[1])
            if err is not None:
                record.exc_text = redacted_exc_text(info[0], info[1], info[2], err)
                record.exc_info = None
        return record

    logging.setLogRecordFactory(factory)
    _installed = True
