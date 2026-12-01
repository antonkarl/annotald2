"""CorpusSearch comments (/* ... */) between trees: read, and kept on save."""
import tempfile
import unittest
from pathlib import Path

from annotald2.psd import PsdError, parse
from annotald2.server import Document

SRC = """/*
Icelandic Parsed Historical Corpus (IcePaHC)
a (note) with brackets in it
*/

( (IP-MAT (NP-SBJ (PRO-N Hann-hann)) (VBDI kom-koma))
  (ID T,.1))

/* between trees */

( (IP-MAT (NP-SBJ (PRO-N Hún-hún)) (VBDI fór-fara))
  (ID T,.2))

( (IP-MAT (CONJ og-og) (NP-SBJ (PRO-N þau-það)) (VBDI sátu-sitja))
  (ID T,.3))

/* the end */
"""


class CommentTest(unittest.TestCase):
    def doc(self, text=SRC):
        p = Path(tempfile.mkdtemp()) / "c.psd"
        p.write_text(text, encoding="utf-8")
        return Document(p, None), p

    def test_parse_skips_comments(self):
        trees = parse(SRC)
        self.assertEqual(len(trees), 3)
        self.assertEqual(trees[1].children[0].children[0].children[0].text, "Hún-hún")

    def test_unclosed_comment(self):
        with self.assertRaises(PsdError):
            parse("/* no end\n( (X y))")

    def test_unchanged_save_keeps_everything(self):
        d, p = self.doc()
        d.write_trees(list(d.trees))
        self.assertEqual(p.read_text(encoding="utf-8"), SRC)

    def test_edited_tree_keeps_its_comment(self):
        d, p = self.doc()
        trees = parse(d.render(d.trees)[0])
        trees[1].children[0].children[1].label = "VBDS"   # the tree after the middle comment
        trees[0].children[0].children[1].label = "VBDS"
        d.write_trees(trees)
        out = p.read_text(encoding="utf-8")
        self.assertTrue(out.startswith("/*\nIcelandic Parsed Historical Corpus"))
        self.assertIn("/* between trees */\n\n( (IP-MAT (NP-SBJ (PRO-N Hún-hún))\n          (VBDS fór-fara))", out)
        self.assertTrue(out.endswith("/* the end */\n"))
        self.assertEqual(len(parse(out)), 3)

    def test_split_keeps_the_comment(self):
        d, p = self.doc()
        trees = parse(d.render(d.trees)[0])
        # split the CONJ off the last tree: four trees now
        conj = trees[2].children[0].children.pop(0)
        from annotald2.psd import Tree
        trees.insert(2, Tree("", [conj]))
        d.write_trees(trees)
        out = p.read_text(encoding="utf-8")
        self.assertEqual(out.count("/* between trees */"), 1)
        self.assertEqual(out.count("/*\nIcelandic"), 1)
        self.assertEqual(len(parse(out)), 4)


if __name__ == "__main__":
    unittest.main()


# as CorpusSearch writes its output, and Treebank Studio's tbs query: the
# sentence of each tree in /~* ... *~/, which may hold brackets and '/*'
SENTENCES = """/* Treebank Studio 0.4.2, query results */

/~*
Hann kom (heim) /* ekki */
*~/
/* result 1 */
( (IP-MAT (NP-SBJ (PRO-N Hann-hann)) (VBDI kom-koma))
  (ID T,.1))

/~*
Hún fór
*~/
/* result 2 */
( (IP-MAT (NP-SBJ (PRO-N Hún-hún)) (VBDI fór-fara))
  (ID T,.2))

/* FOOTER */
"""


class SentenceCommentTest(unittest.TestCase):
    doc = CommentTest.doc

    def test_parse_skips_sentence_comments(self):
        trees = parse(SENTENCES)
        self.assertEqual(len(trees), 2)
        self.assertEqual(trees[1].children[0].children[0].children[0].text, "Hún-hún")

    def test_unclosed_sentence_comment(self):
        with self.assertRaises(PsdError) as e:
            parse("/~* no end */\n( (X y))")
        self.assertIn("*~/", str(e.exception))

    def test_unchanged_save_keeps_sentences(self):
        d, p = self.doc(SENTENCES)
        d.write_trees(list(d.trees))
        self.assertEqual(p.read_text(encoding="utf-8"), SENTENCES)

    def test_edited_tree_keeps_its_sentence(self):
        d, p = self.doc(SENTENCES)
        trees = list(d.trees)
        trees[1].children[0].children[1].label = "VBDS"
        d.write_trees(trees)
        out = p.read_text(encoding="utf-8")
        self.assertIn("/~*\nHún fór\n*~/\n/* result 2 */\n( (IP-MAT", out)
        self.assertIn("(VBDS fór-fara)", out)
        self.assertTrue(out.endswith("/* FOOTER */\n"))
