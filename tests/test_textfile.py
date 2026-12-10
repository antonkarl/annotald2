"""Files read as text (query mode) against the same files read in full."""
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from annotald2 import textfile
from annotald2.psd import PsdError, canon, parse
from annotald2.query import QuerySession
from annotald2.server import Document
from annotald2.textfile import Words, read_trees

# CorpusSearch layout, IDs by position on the last line, page codes, word-lemma
POSITIONAL = """( (CODE <P_7>))

( (IP-MAT (NP-SBJ (PRO-N Ég-ég))
\t  (VBDI sá-sjá)
\t  (NP-OB1 (N-A mál$-mál) (D-A $ið-hinn))
\t  (CP-REL (WNP-1 0)
\t\t  (C sem-sem)
\t\t  (IP-SUB (NP-SBJ *T*-1)
\t\t\t  (VBDI kom-koma)))
\t  (. .-.)) (ID 1150.A.B,7.2))

( (IP-MAT (CODE <P_8>)
\t  (CONJ og-og)
\t  (NP-SBJ *con*)
\t  (MDDI vildi-vilja)
\t  (VB fara-fara)) (ID 1150.A.B,8.3))


( (IP-MAT (NP-SBJ (PRO-N hann-hann)) (MDPI má-mega) (VB sjá-sjá)) (ID 1150.A.B,8.4))

( (CODE {COM:end}))
"""
# IDs of another kind on their own line, spaces, a comment first
KEPT = """/* from
   a parser (v. 1) */

( (IP-MAT (NP-SBJ (PRO he))
          (MDP must)
          (VB leave))
  (ID TEXT,5.1))

( (IP-MAT (NP-SBJ (NPR Ann-Marie)) (VBD left))
  (ID TEXT,5.2))
( (X (NP-SBJ (PRO she)) (MDP can) (VB stay))
  (ID TEXT,6.1))
"""
# no outer bracket, no IDs, word=lemma, split words
BARE = """(IP-MAT (PP (P zu@=zu) (NP (D @m=der) (N hus=haus)))
        (MD mac=mögen)
        (NP-SBJ (PRO er=er)))

(IP-MAT (NP-SBJ (PRO ich=ich))
        (VB sag=sagen))
(N wort=wort)
"""
SAMPLES = [POSITIONAL, KEPT, BARE, POSITIONAL.replace("\n", "\r\n"), "﻿" + KEPT.replace("\n", "\r\n"),
           BARE.replace("\n\n", "\n")]


def as_text(src: str, path: Path):
    """What is known about a file from its text, or None."""
    trees = read_trees(src)
    if trees is None:
        return None
    text, words = "\n".join(trees), Words()
    return trees, words.lemma_separator(text), words.split_marker(text), textfile.id_mode(trees, path)


def in_full(src: str, path: Path):
    """The same from all its trees, or None if it cannot be read."""
    try:
        d = Document(path, None, read=(src, (0, 0)))
    except PsdError:
        return None
    return [canon(t) for t in d.trees], d.lemma_found, d.marker, d.id_mode


PIECES = ["(", ")", "()", "( )", "(X)", "(X y)", " word ", "\n", "\n(", "/*", "*/", "/* c */", "/~* c *~/", "﻿",
          "\t", "\r\n", "\r", "\x0b", "\x1c", " ", " ", "((", "))", ") (", "(ID A,.1)", "(ID (X y))", "<P_3>",
          "<P_", ">", "$", "@", "=", "-", "(CODE <P_9>)", " ( ", "( a (b c))", "\n\n(IP (N x))\n", "(N a$) (N $b)"]


def damage(src: str, rnd: random.Random) -> str:
    for _ in range(rnd.choice((1, 1, 1, 2, 3))):
        places = [k for k, c in enumerate(src) if c in "()\n"] or [0]
        i = rnd.randrange(len(src) + 1) if rnd.random() < .5 else rnd.choice(places)
        r = rnd.random()
        if r < .6:
            src = src[:i] + rnd.choice(PIECES) + src[i:]
        elif r < .85:
            src = src[:i] + src[i + rnd.choice((1, 1, 2, 5)):]
        else:
            j = rnd.randrange(len(src) + 1)
            src = src[:i] + src[j:j + rnd.randrange(80)] + src[i:]
    return src


class ReadTreesTest(unittest.TestCase):
    path = Path("1150.a.b.c.psd")

    def test_ordinary_files(self):
        for src in SAMPLES:
            got = as_text(src, self.path)
            self.assertIsNotNone(got)
            self.assertEqual(got, in_full(src, self.path))
        self.assertEqual([as_text(s, self.path)[1:] for s in SAMPLES[:3]],
                         [("-", "$", "positional"), ("", "", "kept"), ("=", "@", None)])

    def test_ids_and_split_words_in_odd_places(self):
        ids = "( (IP (N x)) (ID T,.1) (CODE y))\n\n( (IP (N x) (ID T,.2)))\n\n( (IP (N z)) (ID T,.3) (CODE y))\n"
        apart = "( (IP (N mál$)))\n\n( (IP (D $ið)))\n"  # two trees: not a word split in two
        between = "( (IP (N mál$) (CODE {x}) (NP *pro*) (D $ið)))\n"
        for src, found in ((ids, ("", "", "positional")), (apart, ("", "", None)), (between, ("", "$", None))):
            self.assertEqual(as_text(src, self.path)[1:], found)
            self.assertEqual(as_text(src, self.path), in_full(src, self.path))

    def test_left_to_the_full_reader(self):
        for src in ("", " \n", "word", "( (A b)", "( (A b)))", "( (A b)) ( (A c))", "(A b) ( (A c))", "(A b)(A c)",
                    "( (A b c))", "( (A (B c) d))", "( (A b (C d)))", "( (A))", "( )", "()", "( word)",
                    "( (A b))\n/* c */\n( (A c))", "( (A b))\nword\n( (A c))", "( (A b))\r( (A c))",
                    "( (A\n(B c)))", " x\n( (A b))", "( (A b))\n)\n(\n",
                    "( " + "(A " * 300 + "(N x)" + ")" * 301):
            self.assertIsNone(read_trees(src), src[:60])

    def test_damaged_files(self):
        """Read as text, a file is as it is when read in full; a broken one
        is never accepted."""
        rnd = random.Random(1)
        as_usual = 0
        for _ in range(6000):
            src = damage(rnd.choice(SAMPLES), rnd)
            got = as_text(src, self.path)
            if got is not None:
                as_usual += 1
                self.assertEqual(got, in_full(src, self.path), repr(src))
        self.assertGreater(as_usual, 1000)


class Finds:
    """Finds the trees with a modal (MD...)."""

    def request(self, psd, queries, base=None, hints=False):
        self.psd = psd
        return {"hits": [{"tree": i, "path": [0]} for i, t in enumerate(parse(psd)) if "(MD" in canon(t)], "errors": {}}


def edit(trees: list[str], groups: list[int], rnd: random.Random) -> tuple[list[str], list[int]]:
    """Edits such as the browser sends: labels, splits, deletions, merges of
    trees that were split."""
    trees, groups = list(trees), list(groups)
    for _ in range(rnd.choice((0, 1, 1, 2, 3))):
        if not trees:
            break
        k = rnd.randrange(len(trees))
        t = parse(trees[k])[0]
        what = rnd.choice(("label", "label", "split", "merge", "delete", "index"))
        top = t.children[0]
        if what == "label":
            top.label = rnd.choice(("IP-MAT", "IP-MAT-SPE", "CP-QUE"))
        elif what == "index" and not top.is_leaf:
            top.children[0].label += "-7"
        elif what == "split" and not top.is_leaf and len(top.children) > 1:
            rest = parse(f"( (IP-MAT {canon(top.children.pop())}))")[0]
            trees.insert(k + 1, canon(rest))
            groups.insert(k + 1, groups[k])
        elif what == "merge" and k + 1 < len(trees) and groups[k] == groups[k + 1] and not top.is_leaf:
            top.children.extend(c for c in parse(trees.pop(k + 1))[0].children if c.label != "ID")
            groups.pop(k + 1)
        elif what == "delete" and rnd.random() < .3:
            del trees[k], groups[k]
            continue
        trees[k] = canon(t)
    return trees, groups


class SessionTest(unittest.TestCase):
    def corpus(self) -> Path:
        d = Path(tempfile.mkdtemp())
        for i, src in enumerate(SAMPLES):
            (d / f"1150.a.b{i}.c.psd").write_text(src, encoding="utf-8", newline="")
        return d

    def session(self, d: Path) -> QuerySession:
        return QuerySession("q", "x", [d], None, Finds(), progress=lambda text: None)

    def run_edits(self, seed: int) -> list:
        """Everything a session of edits and saves shows and writes."""
        rnd = random.Random(seed)
        d = self.corpus()
        s = self.session(d)
        out = [s.worker.psd]
        for _ in range(4):
            data = s.page_data(0)
            out.append(data)
            if rnd.random() < .5 and s.groups:
                out.append(s.context(rnd.randrange(len(s.groups))))
            trees, groups = edit([canon(t) for _, t in s._tokens(0)], data["groups"], rnd)
            form = {"groups": [json.dumps(groups)]}
            if rnd.random() < .3:
                s.stage("\n\n".join(trees), form)
                out.append(s.page_data(0)["unsaved"])
            with mock.patch("annotald2.query.time.strftime", return_value="now"):
                out.append(s.save("\n\n".join(trees), form))
            out.append({p.name: p.read_bytes() for p in sorted(d.iterdir())})
        return out

    def test_saves_the_same(self):
        """The same edits, with the files as text and with all the files
        read in full: the pages, context, messages and files are the same."""
        for seed in range(150):
            got = self.run_edits(seed)
            with mock.patch("annotald2.textfile.read_trees", return_value=None):
                self.assertEqual(got, self.run_edits(seed), f"seed {seed}")

    def test_files_stay_text(self):
        with mock.patch("annotald2.textfile.Document", side_effect=Document) as made:
            s = self.session(self.corpus())
            s.page_data(0)
            self.assertFalse(s.staged)
            self.assertEqual(made.call_count, 0)
            toks = s._tokens(0)
            trees = [canon(t) for _, t in toks]
            trees[0] = trees[0].replace("IP-MAT", "IP-X")
            s.save("\n\n".join(trees), {"groups": [json.dumps([g for g, _ in toks])]})
            self.assertEqual(made.call_count, 1)  # only the file that was edited

    def test_changed_after_the_search(self):
        d = self.corpus()
        s = self.session(d)
        path = s.groups[0].doc.path
        path.write_text("( (IP-MAT (N other)))\n", encoding="utf-8")
        toks = s._tokens(0)
        trees = [canon(t) for _, t in toks]
        trees[0] = trees[0].replace("IP-MAT", "IP-X")
        # the context is that of the search
        self.assertIn("P_7", "".join(t["text"] for t in s.context(0)["before"]))
        with self.assertRaisesRegex(PsdError, "changed on disk"):
            s.save("\n\n".join(trees), {"groups": [json.dumps([g for g, _ in toks])]})
        self.assertEqual(path.read_text(encoding="utf-8"), "( (IP-MAT (N other)))\n")


if __name__ == "__main__":
    unittest.main()
