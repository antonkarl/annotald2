"""What the user is told when something goes wrong.

`InputError` is for input that cannot be used: its message is shown as it
is. Anything else that goes wrong is an *unexpected error*: the user sees one
line, and the Python traceback goes to a log file on their computer (with
--debug it is also printed).
"""

from __future__ import annotations

import difflib
import platform
import sys
import tempfile
import time
import traceback
from pathlib import Path

from . import __version__

ISSUES = "https://github.com/antonkarl/annotald2/issues"
LOG_SIZE = 200_000  # characters; the oldest part goes first

debug = False  # --debug


class InputError(Exception):
    pass


def reason(e: OSError) -> str:
    """'Permission denied', without the number and the file name."""
    return e.strerror or str(e)


def not_utf8(data: bytes, pos: int) -> str:
    """What is wrong with a file that is not UTF-8 at byte `pos`, and what to
    do about it. Its encoding is not guessed: a wrong guess would change the
    words."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return "is in UTF-16, not in UTF-8: save it as UTF-8 in your editor"
    if b"\0" in data[:4096] or data[:4] == b"PK\x03\x04":
        return "is not a text file"
    line = data.count(b"\n", 0, pos) + 1
    return (f"is not in UTF-8 (line {line}); it may be in an older encoding such as "
            "Latin-1 or Windows-1252: save it as UTF-8 in your editor")


def similar(path: Path, suffixes: tuple[str, ...]) -> str:
    """For a file that is not there: "; did you mean 'x.psd'?", or ""."""
    if not path.parent.is_dir():
        return f" (there is no folder {path.parent})"
    try:
        names = [p.name for p in path.parent.iterdir() if p.suffix.lower() in suffixes and p.is_file()]
    except OSError:
        return ""
    near = difflib.get_close_matches(path.name, names, 1)
    return f"; did you mean '{near[0]}'?" if near else ""


def read_input(path: Path, what: str) -> str:
    """The text of a file the user gave, e.g. a query (``what``: "the query
    file"). A byte order mark, which some Windows editors write, is not part
    of it. InputError if it cannot be read."""
    try:
        data = path.read_bytes()
    except OSError as e:
        raise InputError(f"cannot read {what} {path}: {reason(e)}") from None
    try:
        return data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError as e:
        raise InputError(f"{what} {path} {not_utf8(data, e.start)}") from None


def log_path() -> Path:
    from .config import user_config_path
    return user_config_path().parent / "error.log"


def _write_log(entry: str) -> Path | None:
    for path in (log_path(), Path(tempfile.gettempdir()) / "annotald2-error.log"):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            old = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
            path.write_text((old + entry)[-LOG_SIZE:], encoding="utf-8", errors="replace")
            return path
        except OSError:
            continue
    return None


def unexpected(e: BaseException, doing: str = "") -> str:
    """Log an unexpected error; what to tell the user about it."""
    trace = "".join(traceback.format_exception(type(e), e, e.__traceback__))
    if len(trace) > LOG_SIZE // 4:
        trace = trace[:LOG_SIZE // 8] + "\n[...]\n" + trace[-LOG_SIZE // 8:]
    if debug:
        print(trace, file=sys.stderr, flush=True)
    path = _write_log(f"---- {time.strftime('%Y-%m-%d %H:%M:%S')}  annotald2 {__version__}, "
                      f"Python {platform.python_version()}, {platform.platform()}\n"
                      f"command: {sys.argv}\n" + (f"while: {doing}\n" if doing else "") + trace + "\n")
    text = str(e).strip()
    short = type(e).__name__ + (": " + text.splitlines()[0][:200] if text else "")
    where = (f"The details are in {path}\n" if path else "The details could not be saved; --debug shows them.\n")
    return (f"Unexpected error: {short}\n{where}"
            f"Please report it at {ISSUES}\n"
            "(look through the details first: they name your files and may quote your trees)")
