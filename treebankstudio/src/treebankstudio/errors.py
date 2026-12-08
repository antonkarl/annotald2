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
