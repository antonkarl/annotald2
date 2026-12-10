import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from annotald2.psd import PsdError, canon, parse
from annotald2.query import QuerySession

A = """( (IP-MAT (NP-SBJ (PRO I))
          (MDP can)
          (VB go))
  (ID A,.1))

( (CODE {page_num:1}))

( (IP-MAT (NP-SBJ (PRO you))
          (VBP see))
  (ID A,.3))

( (IP-MAT (CONJ and)
          (NP-SBJ (PRO we))
          (MDP will)
          (VB stay))
  (ID A,.4))
"""

B = """( (IP-MAT (NP-SBJ (PRO he))
          (MDP must)
          (VB leave))
  (ID B,.1))

( (IP-MAT (NP-SBJ (PRO she)) (VBD left))
  (ID B,.2))
"""


class FakeWorker:
    """Finds the MDP under the first node of every tree (path [0, k])."""

    def request(self, psd, queries, base=None, hints=False):
        hits = []
        for i, t in enumerate(parse(psd)):
            top = t.children[0]
            for k, c in enumerate(top.children):
                if c.label == "MDP":
                    hits.append({"check": queries[0][0], "tree": i, "path": [0, k]})
        return {"hits": hits, "errors": {}, "trees": i + 1}


class QueryTest(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.a, self.b = d / "a.psd", d / "b.psd"
        self.a.write_text(A, encoding="utf-8")
        self.b.write_text(B, encoding="utf-8")
        self.s = QuerySession("modals", "IP-MAT idoms @MDP", [d], None, FakeWorker(), progress=lambda *_: None)

    def payload(self, trees=None, groups=None):
        toks = self.s._tokens(0)
        trees = trees if trees is not None else [canon(t) for _, t in toks]
        groups = groups if groups is not None else [g for g, _ in toks]
        return "\n\n".join(trees), {"groups": [json.dumps(groups)]}

    def test_finds_trees_in_both_files(self):
        self.assertEqual([(g.doc.path.name, g.first_position, g.matches) for g in self.s.groups],
                         [("a.psd", 1, [[0, 1]]), ("a.psd", 4, [[0, 2]]), ("b.psd", 1, [[0, 1]])])
        page = self.s.page()
        self.assertIn('"summary": "3 trees in 2 of 2 files', page)
        self.assertIn('"matches": [[[0, 1]], [[0, 2]], [[0, 1]]]', page)

    def test_unchanged_save_writes_nothing(self):
        before = (self.a.stat().st_mtime_ns, self.b.stat().st_mtime_ns)
        res = self.s.save(*self.payload())
        self.assertEqual(res["message"], "Nothing to save")
        self.assertEqual((self.a.stat().st_mtime_ns, self.b.stat().st_mtime_ns), before)

    def test_edit_goes_to_its_file_only(self):
        trees, groups = [canon(t) for _, t in self.s._tokens(0)], [0, 1, 2]
        trees[2] = trees[2].replace("(VB leave)", "(VB stay)")
        before_a = self.a.read_text(encoding="utf-8")
        res = self.s.save("\n\n".join(trees), {"groups": [json.dumps(groups)]})
        self.assertIn("Saved 1 file", res["message"])
        self.assertEqual(self.a.read_text(encoding="utf-8"), before_a)
        out_b = self.b.read_text(encoding="utf-8")
        self.assertIn("(VB stay)", out_b)
        self.assertTrue(out_b.endswith("( (IP-MAT (NP-SBJ (PRO she)) (VBD left))\n  (ID B,.2))\n"))

    def test_split_stays_in_place_and_ids_follow(self):
        # split "and" off the 4th tree of a.psd (group 1): it becomes two trees
        toks = [canon(t) for _, t in self.s._tokens(0)]
        t1 = toks[1].replace("(CONJ and) ", "")
        trees = [toks[0], "( (CONJ and))", t1, toks[2]]
        res = self.s.save("\n\n".join(trees), {"groups": [json.dumps([0, 1, 1, 2])]})
        out = parse(self.a.read_text(encoding="utf-8"))
        self.assertEqual(len(out), 5)
        self.assertEqual(canon(out[3]), "( (CONJ and))")
        self.assertIn("(ID A,.5)", canon(out[4]))  # renumbered: it is now the 5th tree
        self.assertEqual(res["ids"], ["A,.1", None, "A,.5", "B,.1"])
        self.assertEqual((self.s.groups[1].start, self.s.groups[1].count), (3, 2))
        # and a second save of the same state writes nothing
        self.assertEqual(self.s.save(*self.payload())["message"], "Nothing to save")

    def test_deleting_a_result_tree(self):
        trees = [canon(t) for _, t in self.s._tokens(0)]
        self.s.save("\n\n".join([trees[0], trees[2]]), {"groups": [json.dumps([0, 2])]})
        self.assertEqual(len(parse(self.a.read_text(encoding="utf-8"))), 3)
        self.assertEqual(self.s.groups[1].count, 0)

    def test_refuses_when_file_changed_on_disk(self):
        self.b.write_text(B.replace("she", "they"), encoding="utf-8")
        trees, groups = [canon(t) for _, t in self.s._tokens(0)], [0, 1, 2]
        trees[2] = trees[2].replace("(VB leave)", "(VB stay)")
        with self.assertRaises(PsdError) as e:
            self.s.save("\n\n".join(trees), {"groups": [json.dumps(groups)]})
        self.assertIn("changed on disk", str(e.exception))
        self.assertIn("they", self.b.read_text(encoding="utf-8"))

    def test_refuses_trees_out_of_order(self):
        trees = [canon(t) for _, t in self.s._tokens(0)]
        with self.assertRaises(PsdError):
            self.s.save("\n\n".join(trees), {"groups": [json.dumps([0, 2, 1])]})

    def test_context_is_the_trees_around_a_result(self):
        c = self.s.context(1)  # the 4th tree of a.psd, the last
        self.assertEqual([(t["tree"], t["result"]) for t in c["before"]], [(1, True), (2, False), (3, False)])
        self.assertEqual((c["after"], c["start"], c["end"]), ([], True, True))
        # the whole annotation, laid out as in the file
        self.assertEqual(c["before"][2]["text"], canon_layout(A, 2))
        c = self.s.context(2)  # the first tree of b.psd: nothing from a.psd
        self.assertEqual((c["before"], [t["tree"] for t in c["after"]]), ([], [2]))

    def test_context_counts_trees_with_words(self):
        # tree 2 is only a page number: shown, but not one of the two
        c = self.s.context(1, n=2)
        self.assertEqual([t["tree"] for t in c["before"]], [1, 2, 3])
        c = self.s.context(1, n=1)
        self.assertEqual(([t["tree"] for t in c["before"]], c["start"]), ([3], False))

    def test_context_after_a_split_and_an_edit(self):
        toks = [canon(t) for _, t in self.s._tokens(0)]
        first = toks[0].replace("(VB go)", "(VB come)")
        # unsaved edits are not in the context
        form = {"groups": [json.dumps([0, 0, 1, 2])]}
        payload = "\n\n".join(["( (INTJ oh))", first, toks[1], toks[2]])
        self.s.stage(payload, form)
        self.assertIn("(VB go)", self.s.context(1)["before"][0]["text"])
        self.s.save(payload, form)
        c = self.s.context(1)
        # numbered as the headings are, from when the query ran
        self.assertEqual([(t["tree"], t["split"]) for t in c["before"]], [(1, False), (1, True), (2, False), (3, False)])
        self.assertIn("(VB come)", c["before"][1]["text"])
        # around both parts of the split result
        self.assertEqual([t["tree"] for t in self.s.context(0)["after"]], [2, 3, 4])
        self.assertEqual(self.s.context(0)["before"], [])

    def test_context_changes_nothing(self):
        before = self.a.read_bytes()
        self.s.context(0)
        self.assertFalse(self.s.staged)
        self.assertEqual(self.s.save(*self.payload())["message"], "Nothing to save")
        self.assertEqual(self.a.read_bytes(), before)

    def test_no_such_result(self):
        for gi in (-1, 3):
            with self.assertRaises(ValueError):
                self.s.context(gi)


def canon_layout(src, i):
    t = parse(src)[i]
    return src[t.span[0]:t.span[1]]


class SavingSeveralFilesTest(unittest.TestCase):
    """One file that cannot be saved does not hold up the others."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        for n in "abc":
            (self.dir / f"{n}.psd").write_text(A.replace("(ID A,", f"(ID {n.upper()},"), encoding="utf-8")
        self.s = QuerySession("q", "x", [self.dir], None, FakeWorker(), progress=lambda *_: None)
        self.old = self.files()

    def files(self):
        return {n: (self.dir / f"{n}.psd").read_text(encoding="utf-8") for n in "abc"}

    def save(self, split=True):
        """Split every result after its subject, as the browser sends it."""
        trees, groups = [], []
        for gi, g in enumerate(self.s.groups):
            t = g.doc.saved(g.start, g.count)[0] if not split else g.pending[0]
            top = t.children[0]
            if split and len(g.pending) == 1:
                trees.append("( (IP-MAT " + " ".join(canon(c) for c in top.children[:-1]) + f") {canon(t.children[1])})")
                trees.append(f"( (IP-SUB {canon(top.children[-1])}))")
                groups += [gi, gi]
            else:
                trees += [canon(x) for x in g.pending]
                groups += [gi] * len(g.pending)
        return self.s.save("\n\n".join(trees), {"groups": [json.dumps(groups)]})

    def test_one_changed_on_disk(self):
        (self.dir / "b.psd").write_text(B, encoding="utf-8")
        r = self.save()
        self.assertTrue(r["message"].startswith("Saved 2 files"), r["message"])
        self.assertEqual(len(r["notSaved"]), 1)
        self.assertIn("b.psd changed on disk", r["notSaved"][0])
        self.assertNotIn("Reload the page", r["notSaved"][0])  # that does not read it again here
        new = self.files()
        self.assertEqual(new["b"], B)
        for n in "ac":
            self.assertEqual(len(parse(new[n])), 6)
        self.assertTrue(self.s.staged)
        # nothing else to save: the same reason again
        with self.assertRaisesRegex(PsdError, "b.psd changed on disk"):
            self.save()
        self.assertEqual(self.files(), new)

    def test_one_cannot_be_written_for_a_while(self):
        replace = os.replace

        def locked(a, b):
            if Path(b).name == "b.psd":
                raise PermissionError(13, "Permission denied")
            return replace(a, b)

        with mock.patch("annotald2.server.os.replace", locked):
            r = self.save()
        self.assertIn("b.psd cannot be written: Permission denied", r["notSaved"][0])
        self.assertEqual(self.files()["b"], self.old["b"])
        # its trees still have the IDs that are in the file
        self.assertEqual([x for x in r["ids"][4:8]], ["B,.1", None, "B,.4", None])
        r = self.save()
        self.assertEqual((r["message"][:12], r["notSaved"]), ("Saved 1 file", []))
        self.assertEqual(self.files()["b"].replace("(ID B,", "(ID A,"), self.files()["a"])
        self.assertFalse(self.s.staged)
        self.assertEqual(sorted(p.suffix for p in self.dir.iterdir()), [".bak"] * 3 + [".psd"] * 3)


if __name__ == "__main__":
    unittest.main()
