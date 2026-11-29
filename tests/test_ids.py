import shutil
import tempfile
import unittest
from pathlib import Path

from annotald2 import ids
from annotald2.psd import Layout, PsdError, canon, format_tree, parse
from annotald2.server import Document

FIXTURE = Path(__file__).parent / "fixtures" / "sample.psd"


def tmp_copy(text=None):
    d = Path(tempfile.mkdtemp())
    p = d / "sample.psd"
    if text is None:
        shutil.copy(FIXTURE, p)
    else:
        p.write_text(text, encoding="utf-8")
    return p


class ReidTest(unittest.TestCase):
    def test_positional(self):
        trees = parse(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(ids.expected_ids(trees, "TEST"), ["TEST,.1", None, "TEST,.3", "TEST,.4"])
        self.assertEqual(ids.check(trees, "TEST"), {})

    def test_pages(self):
        trees = parse("( (CODE <P_12>))\n\n( (IP (X y)))\n\n( (IP (CODE <P_13>) (X y)))\n\n( (IP (X y)))")
        self.assertEqual(ids.expected_ids(trees, "T"), [None, "T,12.2", "T,13.3", "T,13.4"])

    def test_name(self):
        self.assertEqual(ids.name_from_filename(Path("1150.firstgrammar.sci-lin.psd")), "1150.FIRSTGRAMMAR.SCI-LIN")
        self.assertEqual(ids.name_from_filename(Path("1900e-a-b.nar-fic.yid.psd")), "1900E-A-B.NAR-FIC.YID")

    def test_check_reports(self):
        trees = parse("( (IP (X a)) (ID T,.1))\n\n( (IP (X b)) (ID T,.1))\n\n( (IP (X c)))")
        probs = ids.check(trees, "T")
        self.assertIn("duplicate", probs[1])
        self.assertIn("no ID", probs[2])


class SaveTest(unittest.TestCase):
    def test_unchanged_is_identical(self):
        p = tmp_copy()
        orig = p.read_text(encoding="utf-8")
        doc = Document(p, None)
        doc.save("\n\n".join(canon(t) for t in doc.trees))
        self.assertEqual(p.read_text(encoding="utf-8"), orig)

    def test_untouched_trees_keep_their_layout(self):
        # an odd but valid layout survives a save when the tree is unchanged
        odd = "( (IP-MAT (NP-SBJ (PRO I)) (VBD ran))\n  (ID T,.1))\n\n( (IP-MAT (NP-SBJ (PRO he))\n   (VBD ran)) (ID T,.2))\n"
        p = tmp_copy(odd)
        doc = Document(p, None)
        trees = parse(odd)
        trees[0].children[0].children[1].label = "VBP"  # change only tree 1
        doc.save("\n\n".join(canon(t) for t in trees))
        out = p.read_text(encoding="utf-8")
        self.assertTrue(out.endswith("( (IP-MAT (NP-SBJ (PRO he))\n   (VBD ran)) (ID T,.2))\n"))
        self.assertIn("(VBP ran)", out)

    def test_split_renumbers_ids(self):
        p = tmp_copy()
        doc = Document(p, None)
        trees = [parse(canon(t))[0] for t in doc.trees]
        # split "( (IP-MAT (CONJ and) ...) (ID TEST,.4))" into two trees
        last = trees[3]
        conj = last.children[0].children.pop(0)
        trees.insert(3, parse(f"( ({conj.label} {conj.text}))")[0])
        trees[3].children[0] = parse("( (FRAG (CONJ and)))")[0].children[0]
        result = doc.save("\n\n".join(canon(t) for t in trees))
        self.assertEqual(result["ids"], ["TEST,.1", None, "TEST,.3", "TEST,.4", "TEST,.5"])
        out = p.read_text(encoding="utf-8")
        self.assertIn("(ID TEST,.4))", out)
        self.assertIn("(ID TEST,.5))", out)
        self.assertEqual(out.count("(ID "), 4)

    def test_refuses_to_overwrite_a_file_changed_on_disk(self):
        p = tmp_copy()
        doc = Document(p, None)
        p.write_text(p.read_text(encoding="utf-8").replace("saw", "met"), encoding="utf-8")
        trees = [parse(canon(t))[0] for t in doc.trees]
        trees[2].children[0].children[1].label = "VBP"
        with self.assertRaises(PsdError):
            doc.save("\n\n".join(canon(t) for t in trees))
        self.assertIn("met", p.read_text(encoding="utf-8"))

    def test_no_ids_in_file_means_none_added(self):
        p = tmp_copy("( (IP (X a)))\n\n( (IP (X b)))\n")
        doc = Document(p, None)
        doc.save("\n\n".join(canon(t) for t in doc.trees))
        self.assertNotIn("(ID", p.read_text(encoding="utf-8"))


class KeptSchemeTest(unittest.TestCase):
    PAGED = ("( (IP (X a)) (ID T,5.1))\n\n( (IP (X b)) (ID T,5.2))\n\n"
             "( (IP (X c)) (ID T,6.1))\n\n( (IP (X d)) (ID T,6.2))\n")

    def test_page_numbered_ids_are_kept(self):
        p = tmp_copy(self.PAGED)
        doc = Document(p, None)
        self.assertEqual(doc.id_mode, "kept")
        self.assertEqual(doc.id_problems, {})
        trees = parse(self.PAGED)
        trees[1].children[0].children[0].label = "Y"  # edit tree 2
        doc.save("\n\n".join(canon(t) for t in trees))
        out = p.read_text(encoding="utf-8")
        for i in ("T,5.1", "T,5.2", "T,6.1", "T,6.2"):
            self.assertIn(f"(ID {i})", out)

    def test_positional_with_some_stale_ids(self):
        stale = "( (IP (X a)) (ID T,.1))\n\n( (IP (X b)) (ID T,.2))\n\n( (IP (X c)) (ID T,.4))\n"
        doc = Document(tmp_copy(stale), None)
        self.assertEqual(doc.id_mode, "positional")
        self.assertIn(2, doc.id_problems)

    def test_kept_duplicates_reported(self):
        self.assertEqual(ids.check_kept(parse("( (IP (X a)) (ID A))\n\n( (IP (X b)) (ID A))")), {1: "duplicate ID (also tree 1)"})


class LayoutTest(unittest.TestCase):
    def test_detect(self):
        self.assertTrue(Layout.detect("( (NP (D a) (N b))\n  (ID x))").inline)
        expanded = "( (NP (D a)\n      (N b)) (ID x))"
        lay = Layout.detect(expanded)
        self.assertFalse(lay.inline)
        self.assertFalse(lay.tabs)
        self.assertEqual(format_tree(parse(expanded)[0], lay.tabs, lay.inline), "( (NP (D a)\n      (N b))\n  (ID x))")


if __name__ == "__main__":
    unittest.main()
