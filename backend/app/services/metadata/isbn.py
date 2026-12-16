"""ISBN-10 / ISBN-13 validation and normalization (no network)."""

from __future__ import annotations

import re

_PREFIX = re.compile(r"^\s*isbn(?:-1[03])?\s*:?\s*", re.IGNORECASE)
_SEPARATORS = re.compile(r"[\s\-‐-―−]")


def _isbn13_check(first12: str) -> str:
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(first12))
    return str((10 - total % 10) % 10)


def _isbn10_check(first9: str) -> str:
    total = sum(int(d) * (10 - i) for i, d in enumerate(first9))
    check = (11 - total % 11) % 11
    return "X" if check == 10 else str(check)


def normalize_isbn(value: str | None) -> str | None:
    """``"978-4-00-310101-8"`` / ``"4-00-310101-X"`` / ``"ISBN 0262033844"`` -> the ISBN-13 digits, or None when
    the value is not a valid ISBN (wrong length, bad check digit, stray characters)."""
    if not value or len(value) > 64:
        return None
    s = _SEPARATORS.sub("", _PREFIX.sub("", value)).upper()
    if not s.isascii():  # str.isdigit() also accepts full-width / Arabic-Indic / superscript digits
        return None
    if len(s) == 13 and s.isdigit() and s[:3] in ("978", "979"):
        return s if _isbn13_check(s[:12]) == s[12] else None
    if len(s) == 10 and s[:9].isdigit() and (s[9].isdigit() or s[9] == "X"):
        if _isbn10_check(s[:9]) != s[9]:
            return None
        body = "978" + s[:9]
        return body + _isbn13_check(body)
    return None


def isbn10_of(isbn13: str) -> str | None:
    """The ISBN-10 form of a 978 ISBN-13 (979 ISBNs have none)."""
    if len(isbn13) != 13 or not isbn13.startswith("978"):
        return None
    return isbn13[3:12] + _isbn10_check(isbn13[3:12])
