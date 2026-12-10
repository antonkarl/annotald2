"""Which files are meant, and in which order: the same on every computer.

Annotald 2 has the same two functions (its files.py), so that both list files in
the same order: change them together. Sort corpus files with `file_order`, never
as paths or strings.
"""

from __future__ import annotations

import glob
import unicodedata
from pathlib import Path, PurePath


def file_order(p: PurePath) -> tuple:
    """The sort key for files: folder by folder, then by name, character by
    character (capitals before small letters). Paths themselves sort
    differently on Windows, where case is ignored, and what a shell makes of
    *.psd depends on the language too. An accented letter may be stored as one
    character or as two (macOS); both count as one."""
    return tuple(unicodedata.normalize("NFC", x) for x in p.parts), p.parts


def expand(args: list[str]) -> list[str]:
    """File arguments with *, ? or [...] replaced by the files they match. On
    Linux and macOS the shell has done that already; on Windows it is left to
    the program. One that matches nothing stays as it is."""
    out: list[str] = []
    for arg in args:
        found = []
        if glob.has_magic(arg):
            path = Path(arg).expanduser()
            try:
                there = path.exists()  # a file with [ in its name
            except OSError:  # Windows: no file name
                there = False
            if not there:
                found = sorted(glob.glob(str(path)), key=lambda x: file_order(Path(x)))
        out += found or [arg]
    return out
