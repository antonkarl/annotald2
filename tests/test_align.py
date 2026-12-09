"""Trees with the same content, and the comments between trees, after editing."""
import random
import re
import tempfile
import unittest
from pathlib import Path

from annotald2.align import match, match_trees, place_comments
from annotald2.psd import canon, parse
from annotald2.server import Document


class MatchTest(unittest.TestCase):
    def test_pairs_are_equal_and_in_order(self):
        rnd = random.Random(3)
        for _ in range(2000):
            old = [rnd.choice("aaabcdefghijklmnop") for _ in range(rnd.randrange(14))]
            new = list(old)
            for _ in range(rnd.randrange(5)):
                i = rnd.randrange(len(new) + 1)
                new[i:i + rnd.randrange(3)] = rnd.sample("abXYZ", rnd.randrange(3))
            pairs = match(old, new)
            self.assertTrue(all(old[i] == new[j] for i, j in pairs))
            self.assertTrue(all(a < c and b < d for (a, b), (c, d) in zip(pairs, pairs[1:])), (old, new, pairs))
            if old == new:
                self.assertEqual(len(pairs), len(old))

    def test_long_files(self):
        old = [str(i % 7000) for i in range(20000)]
        new = [x if i % 9 else x + "!" for i, x in enumerate(old)]
        self.assertGreater(len(match(old, new)), 17000)

    def test_the_id_tells_twins_apart(self):
        old = [("yes", "A.1"), ("yes", "A.2"), ("yes", "A.3")]
        self.assertEqual(match_trees(old, [("no", "A.1"), ("yes", "A.2"), ("yes", "A.3")]), {1: 1, 2: 2})
        self.assertEqual(match_trees(old, [("yes", "A.1"), ("yes", "A.3")]), {0: 0, 1: 2})

    def test_comments_of_edited_trees(self):
        ids = ["A.1", "A.2", "A.3"]
        # the second tree edited: after the first
        self.assertEqual(place_comments([1], ids, ids, {0: 0, 2: 2}), {1: 1})
        # all edited, and something split off in front of the second: before that
        self.assertEqual(place_comments([1, 2], ids, ["A.1", None, "A.2", "A.3"], {}), {1: 1, 2: 3})
        # the last tree is gone (merged): after the trees
        self.assertEqual(place_comments([2], ids, ["A.1", "A.2"], {0: 0, 1: 1}), {2: 2})


def tree(word: str, n: int, wide: bool = False) -> str:
    return (f"( (IP-MAT (NP-SBJ (PRO he)) (VBD {word}))\n  (ID K.{n}))" if wide else
            f"( (IP-MAT (NP-SBJ (PRO he))\n          (VBD {word}))\n  (ID K.{n}))")


class TwinsTest(unittest.TestCase):
    """A file with the same tree several times, in two layouts, with comments."""

    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "k.psd"
        parts = []
        for n in range(1, 13):
            note = f"/* note {n} */\n" if n in (1, 4, 5, 9, 12) else ""
            parts.append(note + tree("went" if n % 3 else "ran", n, wide=n % 2 == 0))
        self.src = "\n\n".join(parts) + "\n\n/* the end */\n"
        self.path.write_text(self.src, encoding="utf-8")
        self.doc = Document(self.path, None)

    def save(self, trees: list[str]) -> str:
        self.doc.save("\n\n".join(trees))
        return self.path.read_text(encoding="utf-8")

    def test_one_edit_changes_one_tree(self):
        for k in range(12):
            with self.subTest(tree=k + 1):
                self.setUp()
                trees = [canon(t) for t in self.doc.trees]
                trees[k] = trees[k].replace("VBD", "VBDI")
                want = self.src.replace(tree("went" if (k + 1) % 3 else "ran", k + 1, wide=k % 2 == 1),
                                        tree("went" if (k + 1) % 3 else "ran", k + 1).replace("VBD", "VBDI"))
                self.assertEqual(self.save(trees), want)

    def test_delete_one(self):
        for k in range(12):
            with self.subTest(tree=k + 1):
                self.setUp()
                trees = [canon(t) for t in self.doc.trees]
                del trees[k]
                out = self.save(trees)
                notes = re.findall(r"/\*.*?\*/", out)
                self.assertEqual(notes, re.findall(r"/\*.*?\*/", self.src))
                for n in range(1, 13):
                    if n != k + 1:
                        self.assertIn(tree("went" if n % 3 else "ran", n, wide=n % 2 == 0), out)
                        if n in (1, 4, 5, 9, 12):
                            self.assertRegex(out, rf"/\* note {n} \*/(\s*/\* note \d+ \*/)*\s*\( [^/]*?\(ID K\.{n}\)")

    def test_a_split_stays_after_its_comment(self):
        trees = [canon(t) for t in self.doc.trees]
        trees[3:4] = ["( (NP-SBJ (PRO he)))", "( (IP-MAT (VBD went)) (ID K.4))"]
        self.assertIn("/* note 4 */\n( (NP-SBJ (PRO he)))\n\n( (IP-MAT (VBD went))\n  (ID K.4))\n\n/* note 5 */\n", self.save(trees))


if __name__ == "__main__":
    unittest.main()
