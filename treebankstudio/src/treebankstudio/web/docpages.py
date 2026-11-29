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
