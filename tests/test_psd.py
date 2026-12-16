import unittest

from annotald2.psd import PsdError, format_tree, format_trees, parse
from annotald2.psd import index_series, renumber_indices
from annotald2.server import tree_json, trees_from_client

SAMPLE = """( (IP-MAT (NP-SBJ (D דער) (N זײגער))
          (HVP האָט)
          (IP-SUB (NP-SBJ *con*)
                  (VBPI drepur-drepa))
          (NP (CODE {COM:x})
              (N y))
          (QTP (N-N sar-sár) (, :-:))
          (PUNC @…))
  (ID 1900E-X,.4))

( (CODE {page_num:52}))
"""


class PrintTest(unittest.TestCase):
    def test_roundtrip_spaces(self):
        self.assertEqual(format_trees(parse(SAMPLE)), SAMPLE)

    def test_tabs(self):
        out = format_tree(parse(SAMPLE)[0], tabs=True)
        self.assertIn("\n\t  (HVP", out)
        self.assertIn("\n\t\t  (VBPI", out)

    def test_inline_rules(self):
        out = format_trees(parse(SAMPLE))
        self.assertIn("(NP-SBJ (D דער) (N זײגער))", out)       # plain words: one line
        self.assertIn("(IP-SUB (NP-SBJ *con*)\n", out)          # empty category: break
        self.assertIn("(NP (CODE {COM:x})\n", out)              # CODE with colon: break
        self.assertIn("(QTP (N-N sar-sár) (, :-:))", out)       # colon in a word: no break

    def test_errors(self):
        for bad in ["( (X y)", "( (X y)))", "( (X y z))", "( (X y (Z w)))", "word ( (X y))"]:
            with self.assertRaises(PsdError, msg=bad):
                parse(bad)


class WordCountTest(unittest.TestCase):
    def test_words(self):
        from annotald2.psd import word_count
        cases = [
            # split words once; punctuation, traces, comments, IDs, line breaks not
            ("( (IP (NP (N tungur$-tunga) (D $nar-hinn)) (, ,-,) (VBD sá-sjá) (LB |-|) (NP *T*-1) (CODE {COM:x})) (ID a))", 2),
            ("( (IP (RP אױס>) (VBN <געשלאָגן) (NUM דרײַצן@) (PUNC @…) (C 0) (NUM 15)))", 3),
            # nothing under a CODE phrase (IcePaHC headings)
            ("( (CODE (CODE <heading>) (NP (N-N Þjónusta-þjónusta))))", 0),
            # markup is not a split
            ("( (IP (N fjár>) (NS-N <dash/>skipti-skipti)))", 2),
            # a word in three or four parts is still one word, with lemmas or not
            ("( (IP (P á$-á) (RP $á$-á) (N-A $fjall-fjall) (VBD fór-fara)))", 2),
            ("( (IP (P zu@) (N @m@) (N @ar@) (N @kt) (VBD ging)))", 2),
            ("( (IP (P z@=ze) (D @u@=der) (N @m=der)))", 1),
        ]
        for src, want in cases:
            self.assertEqual(word_count(parse(src)), want, src)


class MessageTest(unittest.TestCase):
    T = "( (IP (N x)\n      (V y)))\n\n"

    def message(self, src):
        with self.assertRaises(PsdError) as e:
            parse(src)
        return str(e.exception)

    def test_brackets(self):
        m = self.message(self.T + self.T.replace(")))", "))") + self.T + self.T)
        self.assertTrue(m.startswith("line 4: this tree is never closed"), m)
        self.assertIn("next tree starts in line 7", m)
        self.assertNotIn("next tree", self.message(self.T + "( (IP (N x)\n"))
        m = self.message(self.T + self.T.replace(")))", "))))") + self.T)
        self.assertEqual(m, "line 5: a ')' too many, after the tree that starts in line 4")

    def test_bracket_missing_after_a_word(self):
        self.assertIn("is a ')' missing after 'x'?", self.message("( (IP (N x\n      (V y)))\n"))

    def test_comments_inside_a_tree(self):
        for c in ("/* hm */", "/*hm*/", "/~* a b *~/"):
            for src in ("( {} (IP (N x)))", "( (IP {} (N x)))", "( (IP (N x) {}))", "( (IP (N x {})))"):
                self.assertIn("comment inside a tree", self.message(src.format(c)), src.format(c))

    def test_a_word_like_a_comment(self):
        self.assertEqual(parse("( (IP (N /*) (N y)))")[0].children[0].children[0].text, "/*")

    def test_comment_marks(self):
        self.assertIn("'*/' does not close it", self.message("/~* a */\n" + self.T))
        self.assertIn("'*~/' does not close it", self.message("/* a *~/\n" + self.T))
        self.assertIn("cannot hold another", self.message("/* a /* b */ c */\n" + self.T))
        for c in ("# c", "// c", "<!-- c -->"):
            self.assertIn("written /* ... */", self.message(f"{c}\n{self.T}"))


class ClientTest(unittest.TestCase):
    def client_serialize(self, trees):
        # What model.js toBrackets() produces.
        def node(t):
            if t.is_leaf:
                return f"({t.label} {t.text})"
            inner = " ".join(node(c) for c in t.children)
            return f"( {inner})" if t.label == "" else f"({t.label} {inner})"
        return "\n\n".join(node(t) for t in trees)

    def test_roundtrip_through_client_format(self):
        trees = parse(SAMPLE)
        back = trees_from_client(self.client_serialize(trees))
        self.assertEqual(format_trees(back), SAMPLE)

    def test_json(self):
        self.assertEqual(tree_json(parse("( (NP (D a) (N b)) (ID x))")[0]),
                         ["", [["NP", [["D", "a"], ["N", "b"]]], ["ID", "x"]]])

    def test_rejects_labeled_top(self):
        with self.assertRaises(PsdError):
            trees_from_client("(IP (X y))")


class RenumberTest(unittest.TestCase):
    def test_label_order(self):
        t = parse("( (IP (NP *ICH*-1) (WNP-2 x) (NP *T*-2) (NP-PRN-1 y) (ADVP *T*-7)) (ID A,.1))")[0]
        renumber_indices(t)
        self.assertEqual(format_tree(t).replace("\n", " "),
                         format_tree(parse("( (IP (NP *ICH*-2) (WNP-1 x) (NP *T*-1) (NP-PRN-2 y) (ADVP *T*-7)) (ID A,.1))")[0]).replace("\n", " "))

    def renumbered(self, text):
        t = parse(text)[0]
        renumber_indices(t)
        return format_tree(t).replace("\n", " ")

    def same(self, before, after):
        self.assertEqual(self.renumbered(before), format_tree(parse(after)[0]).replace("\n", " "))

    def test_zero_series_on_its_own(self):
        # YCOE: IP-0 with IPX=0 beside the 1, 2, 3 of traces; 0 and 00 stay apart
        self.same("( (IP (NP-SBJ-3 x) (IP-00 (V a)) (IPX=00 (V b)) (IP-0 (NP *T*-3) (V c)) (IPX=0 (V d)) (IP-000 e)) (ID A,.1))",
                  "( (IP (NP-SBJ-1 x) (IP-0 (V a)) (IPX=0 (V b)) (IP-00 (NP *T*-1) (V c)) (IPX=00 (V d)) (IP-000 e)) (ID A,.1))")

    def test_zero_series_in_order_kept(self):
        text = "( (IP (IP-0 (V a)) (IPX=0 (V b)) (IP-00 c) (IPX=00 d) (NP-1 e) (NP *T*-1)) (ID A,.1))"
        self.assertEqual(self.renumbered(text), format_tree(parse(text)[0]).replace("\n", " "))

    def test_malformed_left_alone(self):
        self.same("( (IP (NP-SBJ-001 x) (NP *T*-001) (WNP-4 y) (NP *T*-4)) (ID A,.1))",
                  "( (IP (NP-SBJ-001 x) (NP *T*-001) (WNP-1 y) (NP *T*-1)) (ID A,.1))")

    def test_series(self):
        self.assertEqual([index_series(x) for x in ("1", "10", "0", "00", "000", "001", "07", "0" * 19)],
                         ["plain", "plain", "zeros", "zeros", "zeros", None, None, None])


if __name__ == "__main__":
    unittest.main()
