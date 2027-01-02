import contextlib
import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from annotald2 import cli, reformat
from annotald2.errors import InputError
from annotald2.formatcheck import low_punctuation
from annotald2.psd import canon, parse
from annotald2.server import Document

CASES = json.loads((Path(__file__).parent / "fixtures" / "format_cases.json").read_text(encoding="utf-8"))
LOW = "( (IP-MAT (NP-SBJ (N a) (, ,))\n\t  (VB b))\n  (ID T,.%d))"
HIGH = "( (IP-MAT (NP-SBJ (N a))\n\t  (, ,)\n\t  (VB b))\n  (ID T,.%d))"
# oddly indented, with indexes that saving in the browser would renumber
OTHER = "( (IP-MAT (NP-7 (N a))  (VB b)\n (NP *T*-7))\n  (ID T,.9))"


class PunctuationTest(unittest.TestCase):
    def test_same_as_the_browser(self):
        for c in CASES:  # also run by tests/browser/ui_test.js
            with self.subTest(c["name"]):
                t, = parse(c["tree"])
                reformat.raise_punctuation(t, set())
                self.assertEqual(canon(t), c.get("raised", c["tree"]))
                self.assertFalse([m for m in low_punctuation(t, set()) if m[3]])
                self.assertEqual(reformat.punctuation(c["tree"], set()).marks, len(c["low"]))

    def test_only_the_trees_that_change(self):
        src = f"/* a comment */\n{OTHER}\n\n\n{LOW % 2}\n/* another */\n\n{OTHER}  \n"
        r = reformat.punctuation(src, set())
        self.assertEqual((r.text, r.marks, r.trees), (src.replace(LOW % 2, HIGH % 2), 1, 1))
        again = reformat.punctuation(r.text, set())
        self.assertEqual((again.text, again.trees), (r.text, 0))

    def test_line_endings_and_byte_order_mark(self):
        src = f"\ufeff{LOW % 1}\n\n{OTHER}\n".replace("\n", "\r\n")
        self.assertEqual(reformat.punctuation(src, set()).text,
                         f"\ufeff{HIGH % 1}\n\n{OTHER}\n".replace("\n", "\r\n"))

    def test_without_the_outer_bracket(self):
        bare = "(IP-MAT (NP (N a) (, ,))\n\t(VB b) (ID T,1))"
        r = reformat.punctuation(f"{bare}\n\n{OTHER}\n", set())
        self.assertEqual(canon(parse(r.text)[0]), "(IP-MAT (NP (N a)) (, ,) (VB b) (ID T,1))")
        self.assertTrue(r.text.endswith(f"\n\n{OTHER}\n"))

    def test_as_saving_in_the_browser_writes_it(self):
        for src in (f"{LOW % 1}\n\n{LOW % 2}\n",  # the two places for an ID, and the expanded layout
                    f"{LOW % 1}\n\n{LOW % 2}\n".replace("\n  (ID", " (ID"),
                    "( (IP (NP (N a)\n          (, ,))\n      (VB b))\n  (ID T,.1))\n"):
            with self.subTest(src), tempfile.TemporaryDirectory() as d:
                path = Path(d) / "a.psd"
                path.write_text(src, encoding="utf-8")
                doc = Document(path, None)
                trees = parse(src)
                for t in trees:
                    reformat.raise_punctuation(t, set())
                doc.save("\n\n".join(map(canon, trees)))
                self.assertEqual(reformat.punctuation(src, set()).text, path.read_text(encoding="utf-8"))

    def test_labels_from_the_settings(self):
        src = "( (IP (VB b)\n      (NP (N a) (PON .))))\n"
        self.assertEqual(reformat.punctuation(src, set()).trees, 0)
        self.assertEqual(reformat.punctuation(src, {"PON"}).trees, 1)

    def test_the_comparison(self):
        same = reformat.only_punctuation_moved
        self.assertTrue(same(LOW % 1, HIGH % 1, set()))
        for old, new in (("(N a)", "(N c)"), ("(N a)", "(NS a)"), ("NP-SBJ", "NP"), ("T,.1", "T,.2"),
                         ("(NP-SBJ (N a))", "(N a)"), ("(, ,)", "")):
            with self.subTest(new):
                self.assertFalse(same(LOW % 1, (HIGH % 1).replace(old, new), set()))
        self.assertFalse(same(LOW % 1, HIGH % 1 + "\n\n" + HIGH % 1, set()))
        self.assertFalse(same(LOW % 1, "( (IP-MAT (, ,) (NP-SBJ (N a)) (VB b)) (ID T,.1))", set()))


TREE = "( (IP-MAT (NP (N a))\n\t  (VB b))\n  (ID %s))"


def joined(*names):
    return "\n\n".join(TREE % x for x in names) + "\n"


class ReidTest(unittest.TestCase):
    def reid(self, src, name="1250.saga.nar-sag.psd"):
        """The new IDs; nothing else may change, nor anything the second time."""
        r = reformat.reid(src, Path(name))
        self.assertEqual(re.sub(r"\s*\(ID [^)]*\)", "", r.text), re.sub(r"\s*\(ID [^)]*\)", "", src))
        again = reformat.reid(r.text, Path(name))
        self.assertEqual((again.text, again.trees), (r.text, 0))
        return re.findall(r"\(ID ([^)]*)\)", r.text), r

    def test_parts_joined(self):
        # the second part is the longer one: most numbers are wrong
        new, r = self.reid(joined("S,.1", "S,.2", "S,.1", "S,.2", "S,.3", "S,.4"))
        self.assertEqual(new, [f"S,.{i}" for i in range(1, 7)])
        self.assertEqual((r.trees, r.says), (4, "4 of 6 IDs new, S,.1 to S,.6"))

    def test_parts_with_names_of_their_own(self):
        new, _ = self.reid(joined("PART1,.1", "PART1,.2", "PART2,.1"))
        self.assertEqual(new, [f"1250.SAGA.NAR-SAG,.{i}" for i in (1, 2, 3)])

    def test_pages(self):
        src = joined("S,.1") + "\n( (CODE <P_7>))\n\n" + joined("S,7.3", "S,7.1")
        self.assertEqual(self.reid(src)[0], ["S,.1", "S,7.3", "S,7.4"])

    def test_no_ids(self):
        bare = "( (IP-MAT (VB b)))\n\n( (CODE x))\n\n( (IP-MAT (VB c)))\n"
        new, r = self.reid(bare)
        self.assertEqual(new, ["1250.SAGA.NAR-SAG,.1", "1250.SAGA.NAR-SAG,.3"])
        self.assertIn("(VB b))\n  (ID 1250.SAGA.NAR-SAG,.1))\n\n( (CODE x))", r.text)

    def test_id_on_the_last_line_and_windows(self):
        src = joined("S,.1", "S,.2").replace("\n  (ID", " (ID") + "\n( (IP (VB c)))\n"
        self.assertTrue(self.reid(src)[1].text.endswith("( (IP (VB c)) (ID S,.3))\n"))
        r = self.reid((joined("S,.1") + "\n( (IP (VB c)))\n").replace("\n", "\r\n"))[1]
        self.assertTrue(r.text.endswith("( (IP (VB c))\r\n  (ID S,.2))\r\n"))

    def test_an_id_that_should_not_be_there(self):
        new, r = self.reid(joined("S,.1") + "\n( (CODE x)\n  (ID S,.2))\n\n" + joined("S,.3"))
        self.assertEqual(new, ["S,.1", "S,.3"])
        self.assertIn("\n( (CODE x))\n", r.text)

    def test_without_the_outer_bracket(self):
        r = reformat.reid("(IP (VB a))\n\n(IP (VB b) (ID S,.9))\n", Path("x.psd"))
        self.assertEqual([canon(t) for t in parse(r.text)], ["( (IP (VB a)) (ID S,.1))", "( (IP (VB b)) (ID S,.2))"])

    def test_ids_of_another_form(self):
        new, _ = self.reid(joined(*(f"T.,{i}" for i in (1, 2, 3, 4, "5a", "5b", *range(7, 21), *range(1, 10)))))
        self.assertEqual(new, [f"T.,{i}" for i in (1, 2, 3, 4, "5a", "5b", *range(6, 29))])
        # a page that is not in the text is kept
        new, _ = self.reid(joined(*(f"T,{5 if i < 7 else 6}.{i}" for i in (*range(1, 13), 15))))
        self.assertEqual(new, [f"T,{5 if i < 7 else 6}.{i}" for i in range(1, 14)])

    def test_a_tree_without_one_among_others(self):
        ids = [f"T.,{i}" for i in range(1, 9)]
        none = "( (IP-MAT (VB x)))\n\n"
        new, _ = self.reid(joined(*ids[:3]) + "\n" + none + joined(*ids[3:]))
        self.assertEqual(new, [f"T.,{i}" for i in range(1, 10)])
        # the page is a guess between two pages
        src = joined("T,5.1", "T,5.2", "T,5.3") + "\n" + none + joined("T,6.4", "T,6.5", "T,6.6")
        new, r = self.reid(src)
        self.assertEqual(new, ["T,5.1", "T,5.2", "T,5.3", "T,6.5", "T,6.6", "T,6.7"])
        self.assertIn("1 tree still without", r.says)

    def test_no_order(self):
        with self.assertRaisesRegex(ValueError, "not numbered in a way"):
            reformat.reid(joined("x", "q", "b", "k"), Path("x.psd"))


class CommandTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.low = f"{LOW % 1}\n\n{LOW % 2}\n"
        self.put("a.psd", self.low)
        self.put("broken.psd", f"{LOW % 1}\n\n( (IP-MAT (VB a))\n")
        self.put("ok.psd", f"{OTHER}\n")

    def put(self, name, text):
        (self.dir / name).write_text(text, encoding="utf-8")

    def files(self):
        return {p.name: p.read_text(encoding="utf-8") for p in self.dir.iterdir() if p.is_file()}

    def run_it(self, *args):
        out = io.StringIO()
        with mock.patch.dict("os.environ", XDG_CONFIG_HOME=str(self.dir / "cfg")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.run([*map(str, args)])
        return code, out.getvalue()

    def test_files(self):
        before = self.files()
        code, out = self.run_it("--reformat", "punctuation", "--dry-run", self.dir)
        self.assertEqual((code, self.files()), (1, before))
        self.assertIn("2 punctuation marks would be moved up, in 2 trees of 1 of 3 files.", out)
        self.assertIn("broken.psd: line 5: this tree is never closed", out)
        code, out = self.run_it("--reformat", "punctuation", self.dir)
        self.assertEqual(code, 1)
        self.assertIn("2 punctuation marks moved up, in 2 trees of 1 of 3 files.", out)
        self.assertEqual(self.files(), {**before, "a.psd": f"{HIGH % 1}\n\n{HIGH % 2}\n", "a.psd.bak": self.low})
        # nothing the second time, and the first .bak stays
        code, out = self.run_it("--reformat", "punctuation", self.dir / "a.psd")
        self.assertEqual((code, out), (0, "No punctuation to move up in 1 file.\n"))
        self.assertEqual(self.files()["a.psd.bak"], self.low)

    def test_reid(self):
        both = joined("S,.1", "S,.1")
        self.put("a.psd", both)
        (self.dir / "broken.psd").unlink()
        code, out = self.run_it("--reformat", "reid", "--dry-run", self.dir / "a.psd")
        self.assertEqual((code, self.files()["a.psd"]), (0, both))
        self.assertIn("1 of 2 IDs new, S,.1 to S,.2\n\n1 ID would be changed, in 1 of 1 file.\nNothing was written.\n", out)
        self.put("ok.psd", joined("S,.1"))
        code, out = self.run_it("--reformat", "reid", self.dir)
        self.assertEqual((code, self.files()["a.psd"], self.files()["a.psd.bak"]), (0, joined("S,.1", "S,.2"), both))
        self.assertIn("Warning: 1 ID is in more than one of the files, such as S,.1 in ", out)
        self.assertEqual(self.run_it("--reformat", "reid", self.dir / "a.psd"), (0, "No IDs to change in 1 file.\n"))

    def test_nothing_is_written_if_more_would_change(self):
        before = self.files()
        with mock.patch.object(reformat, "only_punctuation_moved", return_value=False):
            code, out = self.run_it("--reformat", "punctuation", self.dir / "a.psd")
        self.assertEqual((code, self.files()), (1, before))
        self.assertIn("more than punctuation would change", out)

    def test_changed_by_another_program(self):
        def meanwhile(*args):
            self.put("a.psd", "( (X (Y z)))\n")
            return True
        with mock.patch.object(reformat, "only_punctuation_moved", meanwhile):
            code, out = self.run_it("--reformat", "punctuation", self.dir / "a.psd")
        self.assertEqual(code, 1)
        self.assertEqual(self.files()["a.psd"], "( (X (Y z)))\n")

    def test_annotald_does_not_overwrite_it(self):
        doc = Document(self.dir / "a.psd", None)  # open in the browser meanwhile
        self.run_it("--reformat", "punctuation", self.dir / "a.psd")
        with self.assertRaisesRegex(ValueError, "changed on disk"):
            doc.save("\n\n".join(canon(t).replace("(N a)", "(NS a)") for t in doc.trees))

    def test_options_together(self):
        a = self.dir / "a.psd"
        for args in (["--reformat", str(a), str(a)], ["--reformat", "", str(a)],
                     ["--reformat", "punctuation", "--format-check", str(a)],
                     ["--reformat", "punctuation", "--query", "NP exists", str(a)],
                     ["--reformat", "punctuation", "--only", "no-id", str(a)], ["--dry-run", str(a)]):
            with self.subTest(args), self.assertRaises(InputError):
                self.run_it(*args)
        self.assertEqual(self.files()["a.psd"], self.low)


if __name__ == "__main__":
    unittest.main()
