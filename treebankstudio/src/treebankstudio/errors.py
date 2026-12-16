"""Errors that are for the user, not for the programmer: a file that is not
there, an index of an older version. The command line prints their text and
no traceback (cli.main); any other exception is a fault in the program and
is reported as one, with the traceback in a log file."""
from __future__ import annotations

from pathlib import Path


class UserError(Exception):
    """The text says what is wrong and, where possible, what to do."""


class IndexProblem(UserError, RuntimeError):
    """An index that cannot be searched. ``kind``: "old", "newer" (built by
    an older or newer version), "damaged", "missing", "unreadable" (no
    permission) or "busy" (another program has it open for writing).
    ``what``: the problem alone, without the advice. ``corpus_id``: set if it is
    the index of a corpus the user added, which `corpus reindex` rebuilds."""

    def __init__(self, kind: str, what: str, advice: str = "", corpus_id: str | None = None):
        super().__init__(what + (f"; {advice}" if advice else ""))
        self.kind, self.what, self.corpus_id = kind, what, corpus_id

    @property
    def rebuildable(self) -> bool:
        return self.corpus_id is not None and self.kind in ("old", "damaged")


def os_message(e: OSError) -> str:
    """'No such file or directory: x.psd', without the error number."""
    text = e.strerror or str(e) or type(e).__name__
    return f"{text}: {e.filename}" if e.filename is not None else text


def whole_number(text: str) -> int | None:
    """The number that ``text`` is, or None. Not str.isdigit(), which is also
    true of raised and circled digits (¹, ①) that int() refuses; and a number
    of more than 18 digits does not fit in the index (64 bits)."""
    return int(text) if text.isdecimal() and len(text) <= 18 else None


def index_value(text: str) -> int | None:
    """The value of a coindex as written after '-' or '=', for comparing:
    two nodes are coindexed when their values are equal. Two series exist,
    sometimes in one tree: 1, 2, 3, ... (no leading zero) are 1, 2, 3; and
    0, 00, 000, ... (k zeros) are 0, -100, -1000, ... (-10**k for k >= 2),
    so that 0 and 00 stay apart, as CorpusSearch compares them as strings.
    Anything else with a leading zero ('001', '07') is malformed: None, as
    is anything that is not a whole number (whole_number), up to 18 digits.
    Digits of other scripts count as the same digits."""
    if whole_number(text) is None:
        return None
    digits = "".join(str(int(c)) for c in text)
    if digits[0] != "0":
        return int(digits)
    if digits.strip("0"):
        return None
    return 0 if len(digits) == 1 else -10 ** len(digits)


def index_text(value: int) -> str:
    """The index as written, from index_value: 1 -> '1', 0 -> '0', -100 -> '00'."""
    if value >= 0:
        return str(value)
    return "0" * (len(str(-value)) - 1)


def malformed_index(text: str) -> bool:
    """A whole number written with a leading zero that is not all zeros
    ('001', '07'): neither series of index_value."""
    return whole_number(text) is not None and index_value(text) is None


BOM = "\ufeff"         # the byte order mark some Windows programs put first in a UTF-8 file


def read_text(path: str | Path, error: type[UserError] = UserError, encoding: str = "utf-8") -> str:
    """The text of a file, without a byte order mark; if it cannot be read or is not in the encoding, an
    ``error`` that names the file (and the line)."""
    try:
        return Path(path).read_text(encoding=encoding).removeprefix(BOM)
    except OSError as e:
        raise error(os_message(e)) from None
    except UnicodeDecodeError as e:
        line = e.object[:e.start].count(b"\n") + 1
        raise error(f"{path} is not in {encoding.upper()} (line {line}): save it as {encoding.upper()} "
                    "and try again") from None
