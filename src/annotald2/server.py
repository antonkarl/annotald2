"""Local web server: renders a .psd file for the browser UI and saves edits."""

from __future__ import annotations

import collections
import html
import json
import http.server
import mimetypes
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse
from importlib import resources
from pathlib import Path

from . import __version__
from . import errors, ids
from .align import match_trees, place_comments
from .config import DEFAULT_FORMAT_CHECKS
from .errors import InputError
from .psd import (Layout, PsdError, Tree, canon, format_tree, id_on_last_line, lemma_separator, parse,
                  renumber_indices, split_marker, word_count)

STATIC = resources.files("annotald2") / "static"


# --------------------------------------------------------------------------
# psd <-> browser


def tree_json(t: Tree):
    """Compact JSON for the client: a leaf is [label, text], a phrase is
    [label, [children]]."""
    if t.is_leaf:
        return [t.label, t.text]
    return [t.label, [tree_json(c) for c in t.children]]


def trees_from_client(payload: str, empty: int = 0) -> list[Tree]:
    """Parse the bracketing the client posts back into a list of tokens. At
    most ``empty`` of them may be empty, ``( )``: as many as the file has."""
    roots = parse(payload)
    for r in roots:
        if r.label != "" or r.is_leaf:
            raise PsdError(f"unexpected top-level node ({r.label} ...)")
        if not r.children:
            empty -= 1
            if empty < 0:
                raise PsdError("empty tree")
    return roots


# --------------------------------------------------------------------------
# pages: the browser gets a page of trees at a time

# nodes per page: an 18,500-line IcePaHC file has 32,000, which a browser
# shows in 0.2 s; ANNOTALD_PAGE_NODES changes it (for the tests)
PAGE_NODES = int(os.environ.get("ANNOTALD_PAGE_NODES", "50000"))


def node_count(t: Tree) -> int:
    return 1 + sum(node_count(c) for c in t.children)


def page_starts(sizes: list[int], budget: int = PAGE_NODES) -> list[int]:
    """Where each page starts, given each item's number of nodes."""
    starts, acc = [0], 0
    for i, n in enumerate(sizes):
        if acc and acc + n > budget:
            starts.append(i)
            acc = 0
        acc += n
    return starts


def page_number(form: dict | None) -> int:
    try:
        return int((form or {}).get("page", ["0"])[0])
    except ValueError:
        return 0


# --------------------------------------------------------------------------
# the document being edited


def read_text(path: Path) -> str:
    """The file's text with its line endings (and a byte order mark, if it
    has one) as they are."""
    data = path.read_bytes()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise PsdError(f"the file {errors.not_utf8(data, e.start)}") from None


def write_text(path: Path, text: str) -> None:
    """Replace the file's content in one step, or leave it as it was. The
    file as it was is kept as NAME.bak."""
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if path.exists():
            shutil.copy2(path, path.with_name(path.name + ".bak"))
            shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def disk_sig(path: Path) -> tuple[int, int]:
    """Tells whether the file has changed since."""
    st = path.stat()
    return (st.st_mtime_ns, st.st_size)


_NEWLINE = re.compile(r"\r\n|\n|\r")


def main_newline(src: str) -> str:
    """The file's line ending: the most common one."""
    endings = collections.Counter(_NEWLINE.findall(src))
    return endings.most_common(1)[0][0] if endings else "\n"


def word_note(sep: str, given: str | None, marker: str) -> str | None:
    """What the user is told when Annotald finds word=lemma by itself."""
    if given is not None or sep != "=":
        return None
    split = " and words split with '@' (zu@ @m)" if marker == "@" else ""
    return (f"Detected lemmas after '=' (word=lemma){split}. If that is wrong, use --lemma-separator, "
            "or lemma_separator in annotald.toml.")


class Document:
    def __init__(self, path: Path, settings_path: Path | None, renumber: bool = True,
                 read: tuple[str, tuple] | None = None):
        """``read``: the file's text and `disk_sig`, if it has been read
        already (query mode); else it is read from disk."""
        self.path = path
        self.renumber = renumber
        self.inject_js = ""
        self.checker = None  # checks.Checker, set by the command line
        self.tipper = None  # tips.Tipper, set by the command line
        self.format_checks: list[str] = list(DEFAULT_FORMAT_CHECKS)  # what is marked red in the trees
        self.punctuation: list[str] = []  # labels the reading settings say are punctuation
        self.show_lemmas = False  # the Lemmas checkbox (config: lemmas = true)
        self.settings_path = settings_path
        self.lemma_given: str | None = None  # the separator as configured; None: as found in the file
        self.marker_given: str | None = None  # for words split in two, as configured; None: as in the file
        self.to_reload = "Reload the page to edit the new version."
        self.on_written = None  # called with the path after each write
        self.lock = threading.Lock()
        self._read(read)

    def _read(self, read: tuple[str, tuple] | None = None) -> None:
        """Read the file from disk (again), unless its text is given."""
        path = self.path
        try:
            self._load(read[0] if read else read_text(path))
            sizes = [node_count(t) for t in self.trees]
        except RecursionError:
            raise PsdError("a tree has too many levels (are closing brackets missing?)") from None
        self.sig = read[1] if read else self._disk_sig()
        self.lemma_found = lemma_separator(self.trees)
        self.marker = split_marker(self.trees)
        self.id_name = ids.text_name(self.trees, path)
        self.id_mode = ids.mode(self.trees, self.id_name)
        self.id_problems = self._id_problems(self.trees)
        # the trees as edited in the browser, page by page, not yet saved
        self.pending = list(self.trees)
        self.starts = page_starts(sizes)
        self.staged = False

    @property
    def lemma_sep(self) -> str:
        if self.lemma_given is not None:
            return self.lemma_given
        return self.lemma_found or ("-" if self.show_lemmas else "")

    @property
    def word_note(self) -> str | None:
        return word_note(self.lemma_sep, self.lemma_given, self.marker)

    def _id_problems(self, trees: list[Tree]) -> dict[int, str]:
        if self.id_mode == "positional":
            return ids.check(trees, self.id_name)
        if self.id_mode == "kept":
            return ids.check_kept(trees)
        return {}

    def _load(self, src: str) -> None:
        """Remember the trees as they are on disk.  Trees that are unchanged
        when saving are written back exactly as they were."""
        self.layout = Layout.detect(_NEWLINE.sub("\n", src))
        # the file's line ending (the most common one), for edited trees
        self.newline = main_newline(src)
        # trees without the outer bracket, (IP-MAT ...) and not ( (IP-MAT ...)),
        # get one here, where every tree has it; unchanged they are written
        # as they were, and edited without it if most of the file is so
        roots = parse(src)
        bare = [r.label != "" for r in roots]
        self.bare = sum(bare) * 2 > len(roots)
        self.trees = [self._wrap(r) if b else r for r, b in zip(roots, bare)]
        # what surrounds the trees: kept as it was
        if self.trees:
            gaps = collections.Counter(src[a.span[1]:b.span[0]] for a, b in zip(self.trees, self.trees[1:]))
            self.sep = gaps.most_common(1)[0][0] if gaps else self.newline * 2
            self.head = src[: self.trees[0].span[0]]
            self.tail = src[self.trees[-1].span[1]:]
        else:
            # nothing, or only comments
            self.sep, self.head, self.tail = self.newline * 2, src, ""
        if self.sep.strip() or not _NEWLINE.search(self.sep):
            self.sep = self.newline * 2
        # text between two trees other than white space (CorpusSearch
        # comments): kept in front of the tree that followed it
        self.gaps: dict[int, str] = {}  # tree index: the text before it
        for i in range(1, len(self.trees)):
            gap = src[self.trees[i - 1].span[1]:self.trees[i].span[0]]
            if gap.strip():
                self.gaps[i] = gap
        # each tree's content, its ID and its text
        self.disk = [(canon(t, skip_id=True), ids.id_text(t), src[t.span[0]:t.span[1]]) for t in self.trees]

    def _wrap(self, root: Tree) -> Tree:
        """The tree with the outer bracket. Its ID goes up with it, next to
        the root, or saving would give it a second one; but not in a file
        written without the bracket, where its place is in the root."""
        own = None if self.bare or root.is_leaf or len(root.children) < 2 else ids.id_leaf(root)
        if own:
            root.children.remove(own)
        return Tree("", [root, own] if own else [root], span=root.span)

    def settings_js(self) -> str:
        return settings_js(self.settings_path)

    def render(self, trees: list[Tree], had: list[str | None] | None = None,
               rewrite: frozenset[int] = frozenset()) -> tuple[str, int]:
        """The file text for `trees`, and how many trees were reformatted.
        ``had``: their IDs before they were renumbered, which tell trees with
        the same content apart. ``rewrite``: trees (as they are numbered on
        disk) that are written anew though nothing in them changed."""
        keys = [canon(t, skip_id=True) for t in trees]
        had = had if had is not None else [ids.id_text(t) for t in trees]
        same = match_trees([(None if i in rewrite else key, had_id) for i, (key, had_id, _) in enumerate(self.disk)], list(zip(keys, had)))
        # trees in another order than they were: any with the same content
        pool = collections.defaultdict(collections.deque)
        used = set(same.values())
        for i, (key, _, _) in enumerate(self.disk):
            if i not in used and i not in rewrite:
                pool[key].append(i)
        out = []
        changed = 0
        for k, t in enumerate(trees):
            new_id = ids.id_text(t)
            i = same[k] if k in same else pool[keys[k]].popleft() if pool.get(keys[k]) else None
            if i is not None:
                _, old_id, text = self.disk[i]
                if old_id == new_id:
                    out.append(text)
                    continue
                if old_id and new_id and text.count(f"(ID {old_id})") == 1:
                    out.append(text.replace(f"(ID {old_id})", f"(ID {new_id})"))
                    continue
            changed += 1
            if self.renumber:
                renumber_indices(t)
            if self.bare and len(t.children) == 1 and t.children[0].label:
                t = t.children[0]
            text = format_tree(t, self.layout.tabs, self.layout.inline)
            if self.layout.id_inline:
                text = id_on_last_line(text)
            out.append(text.replace("\n", self.newline))
        # comments between trees go back in front of the same tree; if it was
        # edited, in front of the tree now at its place: never dropped
        before: dict[int, str] = {}
        for i, j in place_comments(list(self.gaps), [x for _, x, _ in self.disk], had, same).items():
            before[j] = before.get(j, "") + self.gaps[i]
        if not out:
            return self.head + "".join(before.values()) + self.tail, changed
        text = before.get(0, "")  # its tree is the first one now
        if not self.head or self.head.endswith(("\n", "\r")):
            text = text.lstrip()
        text += out[0]
        for k in range(1, len(out)):
            text += before.get(k, self.sep) + out[k]
        extra = "".join(g for j, g in before.items() if j >= len(out))
        if not self.trees:  # trees in a file that had none (a deletion undone)
            gap = self.sep if self.head.strip() else ""
            return self.head.rstrip() + gap + text + self.newline, changed
        return self.head + text + extra + self.tail, changed

    def _disk_sig(self):
        return disk_sig(self.path)

    def write_trees(self, trees: list[Tree], rewrite: frozenset[int] = frozenset(),
                    had: list[str | None] | None = None) -> int:
        """Write `trees` as the file's new content (renumbering IDs if the
        file's scheme is reid's); unchanged trees keep their text. Returns how
        many trees were reformatted. Refuses (PsdError) if the file changed
        on disk since it was read, e.g. by a git pull: nothing is
        overwritten. Does not touch the file if nothing changed. If the file
        cannot be written, the trees keep the IDs they had. ``had``: those, if
        the trees have been given others."""
        had = had if had is not None else [ids.id_text(t) for t in trees]
        if self.id_mode == "positional":
            ids.reid(trees, self.id_name)
        try:
            return self._write(trees, had, rewrite)
        except BaseException:
            ids.assign(trees, had)
            raise

    def _write(self, trees: list[Tree], had: list[str | None], rewrite: frozenset[int] = frozenset()) -> int:
        with self.lock:
            if self.path.exists() and self._disk_sig() != self.sig:
                raise PsdError(f"{self.path.name} changed on disk since Annotald read it "
                               "(another program, or a git pull?); not saved, so as not to "
                               f"overwrite that. {self.to_reload}")
            text, changed = self.render(trees, had, rewrite)
            if self.path.exists() and read_text(self.path) == text:
                return 0
            write_text(self.path, text)
            self._load(text)
            self.sig = self._disk_sig()
            self.id_problems = self._id_problems(self.trees)
        if self.on_written:
            self.on_written(self.path)
        return changed

    def reload_if_changed(self) -> None:
        """Read the file again if it changed on disk (when the page is
        loaded again), unless there are edits held for saving."""
        if not self.staged and self._disk_sig() != self.sig:
            with self.lock:
                self._read()

    # --- pages ---

    def _range(self, k: int) -> tuple[int, int]:
        k = max(0, min(k, len(self.starts) - 1))
        lo = self.starts[k]
        hi = self.starts[k + 1] if k + 1 < len(self.starts) else len(self.pending)
        return lo, hi

    def page_info(self, k: int) -> dict:
        lo, hi = self._range(k)
        return {"index": k, "count": len(self.starts), "first": lo + 1, "last": hi,
                "total": len(self.pending)}

    def stage(self, payload: str, form: dict | None = None) -> dict:
        """Hold the edits of a page (the browser is going to another one)."""
        k = page_number(form)
        empty = sum(not t.children for t in self.trees)
        trees = trees_from_client(payload, empty) if payload.strip() else []
        with self.lock:
            lo, hi = self._range(k)
            if [canon(t) for t in trees] != [canon(t) for t in self.pending[lo:hi]]:
                self.pending[lo:hi] = trees
                delta = len(trees) - (hi - lo)
                for j in range(k + 1, len(self.starts)):
                    self.starts[j] += delta
                self.staged = True
        return {"ok": True}

    def page_data(self, k: int) -> dict:
        lo, hi = self._range(k)
        problems = {} if self.staged else {
            str(i - lo): p for i, p in self.id_problems.items() if lo <= i < hi}
        return {
            "mode": "file",
            "file": self.path.name,
            "trees": [tree_json(t) for t in self.pending[lo:hi]],
            "ids": self.id_mode,
            "idProblems": problems,
            "page": self.page_info(k),
            "unsaved": self.staged,
            "lemmaToggle": self.show_lemmas,
            "lemmaSep": self.lemma_sep,
            "formatChecks": self.format_checks,
            "punctuation": self.punctuation,
            "splitMarker": self.marker_given or self.marker or "@",
            "wordNote": self.word_note,
            "checks": self.checker is not None and self.checker.status is None,
            "tips": [c for c in self.tipper.corpora] if self.tipper else None,
            "checksStatus": self.checker.status if self.checker else None,
        }

    def save(self, payload: str, form: dict | None = None) -> dict:
        k = page_number(form)
        self.stage(payload, form)
        changed = self.write_trees(list(self.pending))
        with self.lock:
            self.pending = list(self.trees)
            self.staged = False
        lo, hi = self._range(k)
        return {
            "message": f"Saved {len(self.trees)} trees ({changed} changed) at {time.strftime('%H:%M:%S')}",
            "ids": [(ids.id_leaf(t).text if ids.id_leaf(t) else None) for t in self.trees[lo:hi]],
            "idProblems": {str(i - lo): p for i, p in self.id_problems.items() if lo <= i < hi},
        }

    def page(self, k: int = 0) -> str:
        words = word_count(self.pending)
        return render_page(self.path.name, self.settings_js(), self.page_data(k), self.inject_js,
                           f" ({words:,} word{'' if words == 1 else 's'})")


def settings_js(paths) -> str:
    """The settings: one file, or several (later ones override earlier
    ones, e.g. a project's settings and then local changes); else the
    built-in defaults."""
    if not paths:
        return (resources.files("annotald2") / "default_settings.js").read_text(encoding="utf-8")
    if isinstance(paths, (str, Path)):
        paths = [paths]
    return "\n\n".join(f"{SETTINGS_FILE}{p}\n" + errors.read_input(Path(p), "the settings file") for p in paths)


SETTINGS_FILE = "// ---- settings file: "


def settings_lines(settings: str) -> list[list]:
    """Where each settings file starts, so that the browser can say where an
    error is: [file, the line of the page before its first line]."""
    before = PAGE[:PAGE.index("{settings}")].count("\n") + 1
    return [[line[len(SETTINGS_FILE):], before + i] for i, line in enumerate(settings.split("\n"))
            if line.startswith(SETTINGS_FILE)]


def render_page(title: str, settings_js: str, data: dict, inject_js: str = "", after_name: str = "") -> str:
    data = {**data, "settingsFiles": settings_lines(settings_js)}
    # "</script>" in a settings file (a comment, a string) must not end it
    settings_js = re.sub(r"</(?=script)", r"<\\/", settings_js, flags=re.I)
    # safe inside <script>: no "</script>" or "<!--" can appear
    data_js = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    return PAGE.format(
        version=__version__,
        filename=html.escape(title),
        words=html.escape(after_name),
        settings=settings_js,
        data=data_js,
        inject=inject_js,
    )


PAGE = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>{filename} – Annotald</title>
<link rel="stylesheet" href="annotald.css">
<script src="model.js"></script>
<script src="annotald.js"></script>
<script>
{settings}
</script>
</head>
<body>
<div id="floatMenu">
<div class="brand">Annotald<small>{version}</small></div>
<div class="filename">{filename}{words}</div>
<input class="menubutton" type="button" value="Save" id="butsave" title="Ctrl-S">
<input class="menubutton" type="button" value="Undo" id="butundo">
<input class="menubutton" type="button" value="Redo" id="butredo">
<input class="menubutton" type="button" value="Search" id="butsearch" title="/">
<div id="searchnav" style="display:none">
<input class="menubutton" type="button" value="Next match" id="butnext">
<input class="menubutton" type="button" value="Clear search" id="butclear">
</div>
<label class="toggle" id="lemmatoggle" style="display:none"><input type="checkbox" id="chklemmas" checked> Lemmas</label>
<div id="querypane" style="display:none">
<div class="paneltitle" id="querytitle">Query results</div>
<div id="querysummary"></div>
<div id="querynotes"></div>
<input class="menubutton" type="button" value="Next match" id="butnextmatch">
</div>
<div id="pagepane" style="display:none">
<div class="paneltitle">Pages</div>
<div id="pageinfo"></div>
<div class="pagebuttons"><input class="menubutton" type="button" value="◀ Previous" id="butprevpage"><input class="menubutton" type="button" value="Next ▶" id="butnextpage"></div>
</div>
<div id="checkpane" style="display:none">
<label class="paneltitle toggle"><input type="checkbox" id="chkchecks" checked> <span id="checkstitle">Checks:</span> <span id="problemcount">checking…</span></label>
<div id="checkbody">
<div id="problembuttons"><input class="menubutton" type="button" value="Current" id="butcurproblem" title="Back to the problem being reviewed"><input class="menubutton" type="button" value="Next problem" id="butnextproblem"></div>
<div id="problemlist"></div>
</div>
</div>
<div id="tippane" style="display:none">
<label class="paneltitle toggle"><input type="checkbox" id="chktips" checked> Tips: <span id="tipstatus">select words</span></label>
</div>
<div id="messages"></div>
</div>
<div id="editpane"><div id="sn0"></div></div>
<div id="urtext" style="display:none"></div>
<div id="tipfloat" style="display:none"><div class="tiphead"><span id="tiptitle"></span><button type="button" id="tipclose" title="Close (until the next selection)">×</button></div><div id="tipbody"></div></div>
<div id="conMenu"></div>
<script>
annotaldInit({data});
</script>
<script>
{inject}
</script>
</body>
</html>
"""


# --------------------------------------------------------------------------
# HTTP


def make_handler(doc: Document):
    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = f"Annotald/{__version__}"

        def log_message(self, fmt, *args):  # quiet unless something fails
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._answer(self._get)

        def do_POST(self):
            self._answer(self._post)

        def _answer(self, handle) -> None:
            """Whatever goes wrong, the browser gets an answer that says so."""
            path = urllib.parse.urlsplit(self.path).path
            try:
                return handle()
            except ConnectionError:  # the browser went away
                return
            except InputError as e:
                msg = str(e)
            except Exception as e:
                msg = errors.unexpected(e, f"{self.command} {path}")
                print(f"annotald2: {msg}", file=sys.stderr, flush=True)
            if path == "/check":
                return self._send(200, json.dumps({"disabled": msg}).encode(), "application/json; charset=utf-8")
            start = {"/doSave": "NOT SAVED, or not completely. ", "/stage": "Not kept. "}.get(path, "")
            self._send(500, (start + msg).encode("utf-8", "replace"), "text/plain; charset=utf-8")

        def _get(self):
            path = urllib.parse.urlsplit(self.path).path
            if path == "/ping":  # for waiting until the server is reachable
                return self._send(200, b"ok", "text/plain")
            if path == "/page":
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                try:
                    data = doc.page_data(int(q.get("n", ["0"])[0]))
                except (ValueError, OSError) as e:
                    return self._send(400, str(e).encode(), "text/plain; charset=utf-8")
                return self._send(200, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                                  "application/json; charset=utf-8")
            if path == "/context" and hasattr(doc, "context"):  # query mode: the trees around a result
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                try:
                    data = doc.context(int(q.get("group", [""])[0]))
                except ValueError as e:
                    return self._send(400, str(e).encode(), "text/plain; charset=utf-8")
                return self._send(200, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                                  "application/json; charset=utf-8")
            if path in ("/", "/index.html"):
                try:
                    doc.reload_if_changed()
                    body = doc.page()
                except PsdError as e:
                    return self._send(500, f"Cannot read {doc.path}: {e}\n\nThe file changed since Annotald opened "
                                      "it. Correct it and reload this page.".encode(), "text/plain; charset=utf-8")
                except OSError as e:
                    return self._send(500, str(e).encode(), "text/plain; charset=utf-8")
                return self._send(200, body.encode("utf-8"), "text/html; charset=utf-8")
            rel = urllib.parse.unquote(path).lstrip("/")
            parts = rel.split("/")
            if not rel or any(p in ("", ".", "..") for p in parts):
                return self._send(404, b"not found", "text/plain")
            f = STATIC.joinpath(*parts)
            if not f.is_file():
                return self._send(404, b"not found", "text/plain")
            ctype = mimetypes.guess_type(rel)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            self._send(200, f.read_bytes(), ctype)

        def _post(self):
            path = urllib.parse.urlsplit(self.path).path
            if path not in ("/doSave", "/check", "/stage", "/tips", "/tipcontext"):
                return self._send(404, b"not found", "text/plain")
            # Only accept requests from our own page, not from other sites
            # the browser happens to have open.
            origin = self.headers.get("Origin")
            if origin and urllib.parse.urlsplit(origin).netloc != self.headers.get("Host"):
                return self._send(403, b"forbidden", "text/plain")
            length = int(self.headers.get("Content-Length") or 0)
            form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8"), keep_blank_values=True)
            payload = form.get("trees", [""])[0]
            if path == "/tipcontext":
                tipper = getattr(doc, "tipper", None)
                try:
                    result = (tipper.context(form["corpus"][0], form["file"][0], int(form["tree"][0]),
                                             [int(x) for x in json.loads(form["path"][0])])
                              if tipper else {"error": "no tips corpus"})
                except (KeyError, ValueError, TypeError, OSError) as e:
                    result = {"error": f"no context: {e}"}
                return self._send(200, json.dumps(result, ensure_ascii=False).encode("utf-8"),
                                  "application/json; charset=utf-8")
            if path == "/tips":
                tipper = getattr(doc, "tipper", None)
                if tipper is None:
                    result = {"disabled": "no tips corpus"}
                else:
                    try:
                        leaves = json.loads(form.get("leaves", ["[]"])[0])
                        where = json.loads(form.get("where", ["null"])[0])
                        node = json.loads(form.get("node", ["null"])[0])
                        result = tipper.lookup([(str(a), str(b)) for a, b in leaves],
                                               where if isinstance(where, dict) else None,
                                               node if isinstance(node, dict) else None)
                    except (ValueError, TypeError) as e:
                        result = {"error": f"bad request: {e}"}
                return self._send(200, json.dumps(result, ensure_ascii=False).encode("utf-8"),
                                  "application/json; charset=utf-8")
            if path == "/check":
                if hasattr(doc, "check_trees"):  # --format-check
                    result = doc.check_trees(payload, form)
                elif doc.checker is None or doc.checker.status:
                    result = {"disabled": doc.checker.status if doc.checker else "no checks"}
                else:
                    result = doc.checker.run(payload)
                return self._send(200, json.dumps(result, ensure_ascii=False).encode("utf-8"),
                                  "application/json; charset=utf-8")
            if path == "/stage":
                try:
                    result = doc.stage(payload, form)
                except PsdError as e:
                    return self._send(400, f"Not kept: {e}".encode(), "text/plain; charset=utf-8")
                return self._send(200, json.dumps(result).encode(), "application/json")
            try:
                result = doc.save(payload, form)
            except PsdError as e:
                return self._send(400, f"Not saved: {e}".encode(), "text/plain; charset=utf-8")
            except OSError as e:
                return self._send(500, f"Not saved: {e}".encode(), "text/plain; charset=utf-8")
            print(result["message"], flush=True)
            self._send(200, json.dumps(result, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    return Handler


class Server(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        e = sys.exc_info()[1]
        if not isinstance(e, ConnectionError):
            print(f"annotald2: {errors.unexpected(e)}", file=sys.stderr, flush=True)


def serve(doc: Document, host: str, port: int) -> Server:
    handler = make_handler(doc)
    try:
        return Server((host, port), handler)
    except OSError:
        if port == 0:
            raise
        # Port taken (another Annotald running?): let the OS pick one.
        return Server((host, 0), handler)
