import json
import tempfile
import unittest
from pathlib import Path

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

    def request(self, psd, queries, base=None):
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


if __name__ == "__main__":
    unittest.main()
