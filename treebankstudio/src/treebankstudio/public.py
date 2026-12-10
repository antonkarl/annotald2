"""Which corpora a public server may offer: a list of corpus ids in a file
(`tbs serve --public FILE`). One id per line; '#' starts a comment.

What may be published is a decision about a server, not a property of a
corpus: every corpus has a license, and only the people running a server
can say whether theirs allows a public website. A corpus not on the list
is not offered, so a new corpus stays private until someone lists it.
"""
from __future__ import annotations

from pathlib import Path

from .errors import UserError, read_text


def read_list(path: str | Path) -> list[str]:
    """The ids in a list file, in order, each once."""
    out: list[str] = []
    for line in read_text(path, UserError).splitlines():
        cid = line.split("#", 1)[0].strip()
        if cid and cid not in out:
            if len(cid.split()) > 1:
                raise UserError(f"{path}: one corpus id per line, got {line.strip()!r}")
            out.append(cid)
    return out
