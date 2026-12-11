"""The public form of a documentation page. Pages may be drafts (a page
with the meta tag "tbs-draft") and may hold notes for the author: HTML
comments and <aside class="memo"> blocks. The website leaves both out
unless it runs with --drafts."""
import re

DRAFT_PAGE = re.compile(r'<meta name="tbs-draft"')
MEMO = re.compile(r'[ \t]*<aside class="memo">.*?</aside>\n?', re.S)
# HTML comments are notes for the author too, and go first: a comment that
# mentions '<aside class="memo">' would otherwise start a memo match, which
# took the page's heading and introduction with it and left the comment open
COMMENT = re.compile(r'[ \t]*<!--.*?-->\n?', re.S)


def is_draft(text: str) -> bool:
    return bool(DRAFT_PAGE.search(text))


def public(text: str) -> str:
    """The page without its comments and memos."""
    return MEMO.sub("", COMMENT.sub("", text))


# A copy installed with Annotald is made before its own release exists, so
# its download page offers the previous release's zip (the zip's size is
# known only once it is built). A local server swaps that part, which the
# page marks with <div class="download-latest"> (local.html is written by
# hand; the part is found by the marker, not by its text). The release notes
# and the manuals are made for the coming release before it is tagged
# (tools/release_notes.py and tools/manuals.py, --upcoming), so they need
# no swap.
SITE = "https://treebankstudio.org"
DOWNLOAD = re.compile(r'<div class="download-latest">.*?</div>\n?', re.S)


def installed_versions() -> tuple[str, str | None]:
    """Treebank Studio's version, and Annotald's if it can be known: in the
    same environment, or as uv installs it (a tool of its own, in a folder
    next to Treebank Studio's)."""
    import importlib.metadata as md
    import sys
    from pathlib import Path

    from treebankstudio import __version__ as tbs
    try:
        return tbs, md.version("annotald2")
    except md.PackageNotFoundError:
        pass
    folder = Path(sys.prefix).parent / "annotald2"
    for site in [*folder.glob("lib/python3*/site-packages"), folder / "Lib" / "site-packages"]:
        for dist in md.distributions(path=[str(site)]):
            if (dist.metadata["Name"] or "").lower() == "annotald2":
                return tbs, dist.version
    return tbs, None


def for_installed(name: str, text: str, tbs: str, annotald: str | None) -> str:
    """The page as a local server serves it: on the download page, the
    installed versions in place of the download."""
    if name != "local":
        return text
    import html
    have = f"Treebank Studio {html.escape(tbs)}" + (f" and Annotald {html.escape(annotald)}" if annotald else "")
    # the installed release's own section of the release notes, when known
    notes = f"/docs/releases#v{html.escape(annotald)}" if annotald else "/docs/releases"
    note = (f'<aside class="note installed-copy">Installed on this computer: {have}; what is new in your '
            f'installed version is on your <a href="{notes}">local release notes page</a>. The newest version '
            f'is available on the <a href="{SITE}/docs/local">treebankstudio.org download page</a>; the release '
            f'notes for the latest version are in the <a href="{SITE}/docs/releases">online release notes</a>.'
            f'</aside>\n')
    return DOWNLOAD.sub(lambda m: note, text, count=1)
