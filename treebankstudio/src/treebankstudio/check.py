"""Checks: PaCQL queries run on a handful of trees, for annotation tools.

A check is a named PaCQL query that finds something the annotation
guidelines rule out (a clause with two subjects, a CP without C, ...).
Annotald sends the trees being edited, unsaved, after every edit; this
module indexes them in a temporary index (a file of a few hundred trees
takes 0.1-0.4 s) and runs every check on it (about 10 ms each), so a check
means exactly what the same query means in a search.

One query on a whole corpus (Annotald's query mode) comes here too. Then
prefilter.py first leaves out the trees that cannot match, and only the rest
is indexed: for most queries a few hundred trees instead of all of them. The
hits are the same.

A hit is reported as the tree's position among the trees given (0-based)
and the path to the anchor node (the query's node 1) in that tree as
written, wrapper included: child indices from the outermost bracket, as in
``( (IP-MAT (NP-SBJ ...)) (ID ...))`` where [0, 0] is the NP-SBJ. ID nodes
count as children, as they are in the text.

Hints: a search judges the query's patterns by the corpus, and stops at
some ("'IP*' matches no label ...: write 'IP.*'") or adds notes ("'NP-SBJ*'
is a regular expression ..."). Checks on a few trees leave that out, since a
label missing from these trees is no mistake in the check. Some are about
the query alone and hold whatever the trees (engine.check_form, a trace
written as a node, is always an error; engine.form_notes: CorpusSearch's
'*', relation names); others say what the trees hold ("'CP-QUE.*' matches
no label"). ``hints``:

- True (Annotald's query mode, where the trees are a whole folder): both
  kinds, judged by all the trees given, the stopping ones as errors, the
  rest as notes per check;
- "form": only those about the query alone, without trees or an index.

``content`` (for ``tbs check`` on many files): the notes about patterns
that match nothing in these trees, per check, to combine over files.

Used by ``tbs check`` (files, from the command line) and ``tbs
check-server`` (JSON lines on stdin/stdout, for Annotald).
"""

from __future__ import annotations

import json
import re
import sys
import time
from dataclasses import replace
from pathlib import Path

from . import cleanup
from .engine import Corpus, check_form, form_notes, query_notes, tree_id_notes, unmatched_notes
from .errors import UserError, read_text
from .files import file_order
from .indexer import _text_stats, build_index
from .manifest import Manifest
from .pacql import DEFAULT, PacqlError, local_definitions, parse
from .prefilter import Filter, NoFilter
from .psd import marker_in, parse_trees

# the filter is used for at most this many queries on a text of at least this
# many characters (about 1,000 trees): a filter takes about as long per query
# as indexing 5% of the trees, so it does not pay for a folder of checks, and
# a small text is indexed at once
FILTER_QUERIES = 3
FILTER_FROM = 500_000
# trees that are always indexed with those the filter keeps: so that there is
# something to run the query on, and words and lemmas of the usual kind
SAMPLE = 50


def load_checks(folder: str | Path) -> list[tuple[str, str, str]]:
    """The checks in a folder: one ``.pacql`` file each, name = file name
    without the extension, description = its first ``# `` comment line
    (else the name). In `file_order`."""
    out = []
    for p in sorted(Path(folder).glob("*.pacql"), key=file_order):
        text = read_text(p)
        desc = next((line[1:].strip() for line in text.splitlines() if line.startswith("#")), p.stem)
        out.append((p.stem, desc, text))
    return out


def _format_manifest(base: Manifest | None, folder: Path) -> Manifest:
    """A manifest for the temporary index: the project's format settings
    (punctuation, code and ignored labels, lemmas, split words) if given."""
    m = Manifest(path=folder / "check.toml", id="check", name="check", version="",
                 license="", files_glob=str(folder / "trees.psd"))
    if base is not None:
        m = replace(base, path=folder / "check.toml", id="check", name="check",
                    files_glob=str(folder / "trees.psd"), files_exclude=[], trees_only=False,
                    # every tree, so that positions match what was sent
                    skip_root_labels=[], filename_pattern=None, text_key=None, license_file="",
                    raw={k: v for k, v in base.raw.items() if k != "metadata"})
    return m


def _raw_path(raw: list, pos: str, id_label: str) -> list[int]:
    """Map an index position (psd.normalize: ID taken out, a wrapper with
    one child unwrapped) to child indices in the tree as written."""
    steps = [int(x) for x in pos.split(".")] if pos else []
    if raw[0] != "":
        return steps
    kept = [i for i, c in enumerate(raw[1:]) if not (isinstance(c, list) and c[0] == id_label)]
    if len(kept) == 1 and isinstance(raw[1 + kept[0]], list):
        return [kept[0]] + steps          # unwrapped: the index's root is this child
    if not steps:
        return []
    return [kept[steps[0]]] + steps[1:]


def _folder(check: tuple, base) -> str | Path:
    """Where 'define: FILE' in a check is read from."""
    return check[2] if len(check) > 2 and check[2] else (base or Path.cwd())


def _filtered(psd_text: str, checks: list[tuple], manifest: Manifest | None, timeout: float, base,
              hints: bool = False, content: bool = False) -> dict | None:
    """check_text for a few queries on many trees: the same result, from an
    index of the trees that can match. None: all the trees are needed."""
    m = manifest or _format_manifest(None, Path())
    keep: dict[int, tuple[int, int]] = {}
    found, bad = None, set()
    for check in checks:
        try:
            # as the engine parses it: these trees have no text attributes
            # but the counts every index has
            q = parse(check[1], DEFAULT, list(_text_stats([])), None, local_definitions(_folder(check, base)))
        except PacqlError:
            bad.add(check[0])                # wrong in any corpus: reported by _run
            continue
        try:
            found = Filter(q, m.ignore_labels, m.lemma_separator, m.id_label).run(psd_text)
        except NoFilter:
            return None
        keep.update((n, (a, b)) for n, a, b in found.trees)
    if found is None:
        # nothing but errors in the queries: no need to index a corpus to say
        # so, but the brackets are read all the same
        try:
            found = Filter(parse("(?!) labelexists"), m.ignore_labels).run(psd_text)
        except NoFilter:
            return None
    text = found.text
    # the first trees of the text
    for n, raw in zip(range(SAMPLE), _spans(text)):
        keep.setdefault(n, raw)
    numbers = sorted(keep)
    marker = m.split_word_marker or ("@" if "@" in text and marker_in([text]) == "@" else "$")
    res = _run("\n\n".join(text[slice(*keep[n])] for n in numbers), checks, replace(m, split_word_marker=marker),
               timeout, base, more_labels=found.labels - {"", m.id_label}, hints=hints, content=content)
    if res.pop("held", []):
        # the index knows every label (more_labels) but the words of only
        # the trees kept: "matches no word", tree IDs, words with '*', and a
        # pattern that matches no label (it may match words, an error) are
        # about all the trees
        return None
    if any(n for notes in res.get("content", {}).values() for n in notes if NO_LABEL not in n):
        return None                        # a word or lemma: about all the trees
    if set(res["errors"]) - bad:
        # "this corpus has no lemmas", "no empty category '*T*'": perhaps
        # only not in these trees, so all of them have to answer
        return None
    for h in res["hits"]:
        h["tree"] = numbers[h["tree"]]
    res["trees"] = found.total
    return res


FILES = "in these files"
NO_LABEL = f"matches no label {FILES}"


def form_hints(checks: list[tuple], base=None) -> tuple[dict, dict]:
    """(errors, notes) of the checks judged by their queries alone, without
    trees: a query that cannot be read (an unknown relation, unbalanced
    parentheses, a definitions file that is not there), what check_form
    stops at, and form_notes. The errors are worded as when the check is
    run. Only a query that needs a corpus to be read, one with a text
    attribute the corpus may have, is left out: running it says whether
    it is wrong."""
    errors, notes = {}, {}
    for check in checks:
        name, query = check[:2]
        try:
            q = parse(query, DEFAULT, list(_text_stats([])), None, local_definitions(_folder(check, base)))
        except PacqlError as e:
            if "unknown text attribute" not in str(e):
                errors[name] = str(e)
            continue
        notes[name] = form_notes(q)
        try:
            check_form(q)
        except PacqlError as e:
            errors[name] = str(e)
    return errors, notes


def _spans(text: str):
    """Where each tree of a text whose brackets balance starts and ends."""
    depth = start = 0
    for x in re.finditer(r"[()]", text):
        if x.group() == "(":
            if not depth:
                start = x.start()
            depth += 1
        else:
            depth -= 1
            if not depth:
                yield start, x.end()


def check_text(psd_text: str, checks: list[tuple], manifest: Manifest | None = None,
               timeout: float = 10.0, base: str | Path | None = None, hints: bool | str = False,
               content: bool = False) -> dict:
    """Run ``checks`` ((name, query) pairs, or (name, query, folder)) on the
    trees in ``psd_text``. 'define: FILE' in a query is read relative to the
    check's folder, else ``base``, else the current folder.

    Returns {"hits": [{"check", "tree", "path"}], "errors": {name: message},
    "trees": n, "seconds": s}. With ``hints``, the patterns are judged by
    these trees as in a search: what stops a search is an error, and
    "notes": {name: [note, ...]} has the rest (a list for every check that
    was run, empty if nothing was found to say). With ``hints`` "form", the
    same keys judged by the queries alone, and no trees are read ("hits"
    empty). ``content``: "content": {name: [note, ...]}, what matches
    nothing in these trees (see the module's docstring)."""
    t0 = time.perf_counter()
    if hints == "form":
        errors, notes = form_hints(checks, base)
        return {"hits": [], "errors": errors, "notes": notes, "trees": 0,
                "seconds": round(time.perf_counter() - t0, 3)}
    hints = bool(hints)
    out = None
    if 0 < len(checks) <= FILTER_QUERIES and len(psd_text) >= FILTER_FROM:
        out = _filtered(psd_text, checks, manifest, timeout, base, hints, content)
    if out is None:
        out = _run(psd_text, checks, manifest, timeout, base, hints=hints, content=content)
        out.pop("held", None)
    out["seconds"] = round(time.perf_counter() - t0, 3)
    return out


def _run(psd_text: str, checks: list[tuple], manifest: Manifest | None, timeout: float, base,
         more_labels=(), hints: bool = False, content: bool = False) -> dict:
    """check_text with an index of all the trees given. With ``hints``, also
    "held": the notes about what the index holds (for _filtered)."""
    raws = list(parse_trees(psd_text))
    out: dict = {"hits": [], "errors": {}, "trees": len(raws)}
    if hints:
        out["notes"] = {}
    if content:
        out["content"] = {}
    if not raws or not checks:
        return out
    with cleanup.scratch_dir() as tmp:
        folder = Path(tmp)
        (folder / "trees.psd").write_text(psd_text, encoding="utf-8")
        m = _format_manifest(manifest, folder)
        build_index(m, folder / "check.duckdb", progress=False, more_labels=more_labels)
        with Corpus(folder / "check.duckdb", threads=2) as corpus:
            # a pattern that matches no label among these few trees is no
            # error here: the check just finds nothing
            corpus.HINTS = hints
            found: list[tuple[str, int, int]] = []
            for check in checks:
                name, query = check[:2]
                try:
                    defs = local_definitions(_folder(check, base))
                    if hints or content:
                        q = corpus.parse(query, DEFAULT, defs)
                        query = q
                    if content:
                        out["content"][name] = unmatched_notes(corpus, q, DEFAULT, limit=None,
                                                               where_found=FILES, stars=False)
                    if hints:
                        out["notes"][name] = query_notes(corpus, q, DEFAULT, limit=20)
                        starred: list = []
                        out.setdefault("held", []).extend(
                            unmatched_notes(corpus, q, DEFAULT, limit=None, stars=False, starred_out=starred)
                            + tree_id_notes(corpus, q)
                            + [f"'{p}' matches {what}s" for p, _, what, _ in starred if what != "label"])
                    rs = corpus.run(query, timeout=timeout, define_files=defs)
                except Exception as e:                  # a bad query: report, go on
                    out["errors"][name] = str(e)
                    continue
                r = rs.results
                found.extend((name, r.t[i], r.a[i]) for i in range(len(r)))
            if found:
                pairs = sorted({(t, a) for _, t, a in found})
                rows = corpus.con.execute(
                    "SELECT tree_id, pre, pos FROM nodes WHERE (tree_id, pre) IN "
                    "(SELECT * FROM (VALUES " + ",".join(f"({t},{a})" for t, a in pairs) + "))"
                ).fetchall()
                pos = {(t, a): p for t, a, p in rows}
                for name, t, a in found:
                    out["hits"].append({"check": name, "tree": t - 1,
                                        "path": _raw_path(raws[t - 1], pos[(t, a)], m.id_label)})
    return out


def settings_for(path: str, manifest: Manifest | None = None) -> dict:
    """{"settings_for": FILE or FOLDER}: how the trees are read, found as
    tbs check FILE or tbs check FOLDER finds it without -m
    (filesearch.reading_settings), or the server's own manifest. "folder":
    the folder the answer is for (a file's own folder), where "toml" is to
    be saved: a treebankstudio.toml with these settings (annotald2 --save),
    when they were not read from a file of the user's (kind "known",
    "header" or "guessed"); else null."""
    from . import filesearch
    p = Path(path).expanduser()
    if manifest is not None:
        settings = filesearch.of_manifest(manifest)
        found = {"settings": settings, "how": f"as {manifest.path} says", "source": str(manifest.path),
                 "kind": "manifest"}
    else:
        if not p.is_absolute():
            raise UserError(f"settings_for needs a full path, not {path!r}")
        if p.is_dir():
            if not filesearch.walk_files(p):
                raise UserError(f"no .psd files in {path} or the folders below it")
            found = filesearch.reading_settings([], [p])
        elif p.is_file():
            found = filesearch.reading_settings([p])
        else:
            raise UserError(f"no such file or folder: {path}")
        found["source"] = str(found["source"]) if found["source"] else None
    found["folder"] = str(p.resolve() if p.is_dir() else p.resolve().parent)
    found["describe"] = filesearch.describe(found["settings"])
    copy_of = Path(found["source"]).stem if found["kind"] == "known" else None
    found["toml"] = (filesearch.format_toml(found["settings"], found["how"], copy_of)
                     if found["kind"] in ("known", "header", "guessed") else None)
    return found


def _request_manifest(fmt) -> Manifest:
    """A request's "format" (settings_for's "settings") as a Manifest."""
    from . import filesearch
    if not isinstance(fmt, dict):
        raise UserError('"format" must be an object of reading settings (settings_for gives one)')
    unknown = set(fmt) - set(filesearch.FORMAT_KEYS)
    if unknown:
        raise UserError(f'unknown key(s) in "format": {", ".join(sorted(unknown))}')
    return filesearch.manifest_of(filesearch._complete(fmt))


def answer(req: dict, manifest: Manifest | None = None) -> dict:
    """One request of the check server (serve_stdio)."""
    if "settings_for" in req:
        return settings_for(req["settings_for"], manifest)
    m = manifest
    if m is None and req.get("format") is not None:
        m = _request_manifest(req["format"])
    hints = req.get("hints")
    return check_text(req.get("psd", ""), [tuple(c) for c in req["checks"]], m, base=req.get("base"),
                      hints="form" if hints == "form" else bool(hints))


def serve_stdio(manifest: Manifest | None = None) -> None:
    """Answer requests, one JSON object per line on stdin:
    {"psd": "...", "checks": [[name, query], ...]} -> check_text's result
    (plus "error" if the request failed), one JSON object per line. A check
    may be [name, query, folder], and the request may have "base": the
    folder that 'define: FILE' is read from.

    "format": {...} (settings_for's "settings"): read the trees with these
    settings, when the server was started without a manifest (with one, the
    manifest is used and "format" is not).

    {"settings_for": "/full/path/file.psd"}: how that file is read, found as
    tbs check finds it without -m (settings_for).

    "hints": "form" (when the checks are read, for a side panel): what can
    be said of each query alone, with no trees needed ("psd" may be empty):
    "errors" for a check that can never find anything as written (a trace
    written as a node), "notes" for the rest (CorpusSearch's '*').

    "hints": true (for a search of many trees, such as a whole folder):
    judge each query's patterns by all the trees sent, as a search does.
    What stops a search ("'IP*' matches no label ...") is then in "errors",
    and the answer has "notes": {name: [note, ...]} with the rest ("'NP-SBJ*'
    is a regular expression, ..."), an empty list for a check with none.
    Without it, a pattern that matches nothing in these trees just finds
    nothing, and there is no "notes"."""
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            res = answer(json.loads(line), manifest)
        except Exception as e:
            res = {"error": f"{type(e).__name__}: {e}"}
        sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
        sys.stdout.flush()
