"""BibTeX reader.

The file is cut into entries with a small brace-aware scanner (so one broken entry cannot swallow the rest and
the original text of each entry can be kept), and each entry is parsed on its own by ``bibtexparser`` (2.x),
which is used only to split the entry into raw field values. ``@string`` references, ``#`` concatenation and
the month abbreviations are resolved here (bibtexparser 2 does not concatenate), and LaTeX is decoded with
``pylatexenc``.
"""

from __future__ import annotations

import re

import bibtexparser
from bibtexparser.model import DuplicateFieldKeyBlock, Entry
from pylatexenc.latex2text import LatexNodes2Text, MacroTextSpec, get_default_latex_context_db

from app.schemas.metadata import Author
from app.services.importers.common import (
    ImportFormatError,
    ImportItem,
    ParseProblem,
    ParseResult,
    clean,
    extract_ids,
    make_item,
    parse_person,
    parse_year,
    split_keywords,
)

_ENTRY_START = re.compile(r"^[ \t]*@([A-Za-z]+)[ \t\r\n]*([{(])", re.MULTILINE)
_SCAN = re.compile(r"\\[\s\S]|[{}]|\n[ \t]*@[A-Za-z]+[ \t\r\n]*[{(]")
_KEY = re.compile(r"@[A-Za-z]+\s*[{(]\s*([^,\s{}]*)\s*,")
_VENUE_FIELDS = ("journal", "journaltitle", "booktitle", "container-title", "school", "institution", "howpublished")
_FILE_MIME = re.compile(r"^(?P<rest>.*?):(?:application|text|image)/[\w.+-]+$")
_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")
_AND = re.compile(r"\s+and\s+", re.IGNORECASE)
_STRING_NAME = re.compile(r"@string[ \t\r\n]*[{(][ \t\r\n]*([^\s=]+)[ \t\r\n]*=", re.IGNORECASE)
_WORD = re.compile(r"[A-Za-z_][^\s{}\"#,=()]*")
MAX_STORED_ENTRY = 100_000  # characters of the original entry kept in ``Paper.bibtex``
# The predefined month macros of BibTeX (bibtexparser 1's ``common_strings``); an @string in the file wins.
_MONTHS = {
    m[:3].lower(): m
    for m in "January February March April May June July August September October November December".split()
}
_ESCAPE_OR_PERCENT = re.compile(r"\\[\s\S]|%")


def _make_decoder() -> LatexNodes2Text:
    db = get_default_latex_context_db()
    # \url{...} as its plain text (not wrapped in <...>), like bibtexparser's own decoding middleware.
    db.add_context_category("biblioflow", prepend=True, macros=[MacroTextSpec("url", simplify_repl="%s")])
    # Braces are kept (the callers drop them after splitting names); math is left as written.
    return LatexNodes2Text(latex_context=db, keep_braced_groups=True, math_mode="verbatim", strict_latex_spaces=True)


_DECODER = _make_decoder()


def latex_to_unicode(value: str) -> str:
    """LaTeX accents and symbols -> Unicode. A bare ``%`` is literal text in a BibTeX field, not a comment."""
    if not value:
        return ""
    escaped = _ESCAPE_OR_PERCENT.sub(lambda m: "\\%" if m.group(0) == "%" else m.group(0), value)
    try:
        return _DECODER.latex_to_text(escaped)
    except Exception:  # noqa: BLE001 - malformed LaTeX: keep the text as written rather than drop the field
        return value


def _closing(value: str, i: int) -> int:
    """Index just past the ``{...}`` group that opens at ``value[i]`` (the end of the string if unclosed)."""
    depth = 0
    j = i
    while j < len(value):
        c = value[j]
        if c == "\\":
            j += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return len(value)


def _quoted_end(value: str, i: int) -> int:
    """Index just past the ``"..."`` that opens at ``value[i]``; a ``"`` inside braces does not close it."""
    depth = 0
    j = i + 1
    while j < len(value):
        c = value[j]
        if c == "\\":
            j += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        elif c == '"' and depth <= 0:
            return j + 1
        j += 1
    return len(value)


def resolve_value(value: str, strings: dict[str, str]) -> str:
    """A raw field value (``{..}``, ``".."``, a number or a macro, joined with ``#``) -> its text.

    The outer delimiters are dropped and inner braces kept, as bibtexparser 1 did. An unknown macro is kept as
    its name."""
    out: list[str] = []
    i, n = 0, len(value)
    while i < n:
        c = value[i]
        if c.isspace() or c == "#":
            i += 1
        elif c == "{":
            end = _closing(value, i)
            out.append(value[i + 1 : end - 1] if value[end - 1 : end] == "}" else value[i + 1 : end])
            i = end
        elif c == '"':
            end = _quoted_end(value, i)
            out.append(value[i + 1 : end - 1] if end - 1 > i and value[end - 1] == '"' else value[i + 1 : end])
            i = end
        else:
            j = i
            while j < n and value[j] != "#" and not value[j].isspace():
                j += 1
            word = value[i:j]
            out.append(strings.get(word.lower(), _MONTHS.get(word.lower(), word)))
            i = j
    return "".join(out)


def looks_like_bibtex(text: str) -> bool:
    return _ENTRY_START.search(text[:200_000]) is not None


def split_entries(text: str) -> tuple[list[str], list[str]]:
    """``(entries, strings)``: raw text of each entry (``@comment`` / ``@preamble`` skipped) and ``@string`` definitions."""
    entries: list[str] = []
    strings: list[str] = []
    pos = 0
    while True:
        m = _ENTRY_START.search(text, pos)
        if m is None:
            break
        kind = m.group(1).lower()
        start = m.start()
        # Skip the whitespace the (multiline) anchor may have matched before "@".
        start += len(m.group(0)) - len(m.group(0).lstrip(" \t"))
        end = _entry_end(text, m.end() - 1, m.group(2))
        raw = text[start:end].strip()
        pos = max(end, m.end())
        if kind in ("comment", "preamble"):
            continue
        (strings if kind == "string" else entries).append(raw)
    return entries, strings


def _entry_end(text: str, open_at: int, opener: str) -> int:
    """Index just past the entry that opens at ``open_at``. A line that starts a new entry ends a broken one."""
    if opener == "(":  # rare: @article(key, ...): ends where the next entry starts
        nxt = _ENTRY_START.search(text, open_at + 1)
        return nxt.start() if nxt else len(text)
    depth = 0
    for m in _SCAN.finditer(text, open_at):
        tok = m.group(0)
        if tok[0] == "\\":
            continue
        if tok == "{":
            depth += 1
        elif tok == "}":
            depth -= 1
            if depth == 0:
                return m.end()
        elif m.start() > open_at:  # "\n@type{" inside an unclosed entry
            return m.start()
    return len(text)


class _Strings:
    """``@string`` definitions, looked up per entry.

    Each entry is parsed on its own, so it needs the definitions it uses in front of it. Prepending all of them
    to every entry is quadratic (a file with thousands of ``@string`` lines and thousands of entries never
    finishes); only the ones whose name occurs in the entry, plus the ones those refer to, are used.
    """

    def __init__(self, raws: list[str]) -> None:
        self.raw: dict[str, str] = {}
        for raw in raws:
            m = _STRING_NAME.match(raw)
            if m:
                self.raw.setdefault(m.group(1).lower(), raw)
        self.order = {name: i for i, name in enumerate(self.raw)}
        self.deps = {name: self._names_in(raw) - {name} for name, raw in self.raw.items()}

    def _names_in(self, text: str) -> set[str]:
        return {w for w in (x.lower() for x in _WORD.findall(text)) if w in self.raw}

    def prefix_for(self, entry: str) -> str:
        if not self.raw:
            return ""
        needed: set[str] = set()
        stack = list(self._names_in(entry))
        while stack:
            name = stack.pop()
            if name not in needed:
                needed.add(name)
                stack.extend(self.deps[name])
        return "".join(self.raw[n] + "\n" for n in sorted(needed, key=self.order.__getitem__))


def _tex(value: str | None) -> str:
    return clean(latex_to_unicode(value or "").replace("{", "").replace("}", ""))


def _split_authors(value: str) -> list[str]:
    """Split on ``and`` at brace depth 0 (so ``{Barnes and Noble}`` stays one name)."""
    parts: list[str] = []
    depth = 0
    tokens = re.split(r"(\{|\})", value)
    buf = ""
    for tok in tokens:
        if tok == "{":
            depth += 1
        elif tok == "}":
            depth = max(0, depth - 1)
        if depth == 0 and tok not in ("{", "}"):
            pieces = _AND.split(tok)
            buf += pieces[0]
            for p in pieces[1:]:
                parts.append(buf)
                buf = p
        else:
            buf += tok
    parts.append(buf)
    return [p for p in (x.strip() for x in parts) if p]


def parse_authors(value: str | None) -> list[Author]:
    out: list[Author] = []
    for raw in _split_authors(value or ""):
        braced = raw.startswith("{") and raw.endswith("}") and raw.count("{") == 1
        name = parse_person(("{" + _tex(raw) + "}") if braced else _tex_name(raw))
        if name is not None:
            out.append(name)
    return out


def _tex_name(raw: str) -> str:
    # Decode accents but keep a comma-separated "Family, Given" intact.
    return clean(latex_to_unicode(raw).replace("{", "").replace("}", ""))


def parse_file_field(value: str | None) -> list[str]:
    """Paths from a ``file`` field: Zotero ``path:application/pdf``, JabRef ``Description:path:type``, plain paths,
    several joined with ``;``."""
    out: list[str] = []
    for part in re.split(r"(?<!\\);", value or ""):
        part = part.strip().replace("\\;", ";").replace("\\:", ":")
        if not part:
            continue
        m = _FILE_MIME.match(part)
        if m:
            part = m.group("rest")
        if part.startswith(":"):
            part = part[1:]  # JabRef's empty description: ":file:///x/a.pdf:application/pdf"
        if not _DRIVE.match(part) and ":" in part and "://" not in part:
            part = part.split(":", 1)[1]  # "Full Text:files/1/a.pdf" -> path (description dropped)
        part = part.strip()
        if part:
            out.append(part)
    return out


def _parse_entry(text: str) -> tuple[str, dict[str, str]] | None:
    """``(key, fields)`` of the single entry in ``text`` (its @string definitions first), or ``None``.

    Field names are lower-cased (``entrytype`` holds the type); for a repeated field the last value wins."""
    library = bibtexparser.parse_string(text, parse_stack=[])
    entries: list[Entry] = list(library.entries)
    if not entries:
        entries = [b.ignore_error_block for b in library.failed_blocks if isinstance(b, DuplicateFieldKeyBlock)]
    if not entries:
        return None
    strings: dict[str, str] = {}
    for s in library.strings:  # in file order, so a definition can use the ones before it
        strings[str(s.key).lower()] = resolve_value(str(s.value), strings)
    entry = entries[0]
    fields = {str(f.key).lower(): resolve_value(str(f.value), strings) for f in entry.fields}
    fields["entrytype"] = entry.entry_type.lower()
    return entry.key, fields


def _item(key: str, f: dict[str, str], raw: str, index: int, strings: str = "") -> ImportItem | ParseProblem:
    ref = key or f"entry {index}"
    venue = next((_tex(f[k]) for k in _VENUE_FIELDS if f.get(k, "").strip()), None)
    doi, arxiv = extract_ids(f.get("doi"), f.get("eprint"), f.get("url"), f.get("journal"), f.get("note"))
    year = parse_year(f.get("year")) or parse_year(f.get("date"))
    tags = split_keywords(_tex(f.get("keywords") or f.get("keyword")) + ";" + _tex(f.get("mendeley-tags")))
    notes = [_tex_block(f[k]) for k in ("note", "annote") if f.get(k, "").strip()]
    return make_item(
        ref=ref,
        title=_tex(f.get("title")),
        authors=parse_authors(f.get("author")) or parse_authors(f.get("editor")),
        year=year,
        venue=venue,
        doi=doi,
        arxiv_id=arxiv,
        abstract=_tex_block(f.get("abstract")),
        citekey=key,
        # With the @string definitions it uses in front, so the stored text stands on its own.
        bibtex=strings + raw.strip() + "\n" if len(strings) + len(raw) <= MAX_STORED_ENTRY else None,
        tags=tags,
        notes=notes,
        attachments=parse_file_field(f.get("file")),
        item_type=f.get("entrytype"),
        item_type_hint=_tex(f.get("type")) or None,
    )


def _tex_block(value: str | None) -> str:
    return latex_to_unicode(value or "").replace("{", "").replace("}", "")


def parse(text: str) -> ParseResult:
    entries, strings = split_entries(text)
    if not entries:
        raise ImportFormatError("No BibTeX entries found")
    table = _Strings(strings)
    result = ParseResult(format="bibtex")
    for i, raw in enumerate(entries, 1):
        prefix = table.prefix_for(raw)
        try:
            parsed = _parse_entry(prefix + raw)
        except Exception:  # noqa: BLE001 - malformed input must become a problem, not abort the whole file
            parsed = None
        km = _KEY.match(raw)
        label = (km.group(1) if km else "") or f"entry {i}"
        if not parsed:
            result.problems.append(ParseProblem(label, "could not parse the entry"))
            continue
        if _unbalanced(raw):
            result.problems.append(ParseProblem(label, "unbalanced braces (entry cut short)"))
            continue
        item = _item(*parsed, raw, i, prefix)
        if isinstance(item, ParseProblem):
            result.problems.append(item)
        else:
            result.items.append(item)
    return result


def _unbalanced(raw: str) -> bool:
    depth = 0
    for m in re.finditer(r"\\[\s\S]|[{}]", raw):
        tok = m.group(0)
        if tok == "{":
            depth += 1
        elif tok == "}":
            depth -= 1
    return depth != 0


__all__ = ["parse", "looks_like_bibtex", "split_entries", "parse_authors", "parse_file_field"]
