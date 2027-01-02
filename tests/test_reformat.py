import contextlib
import io
import json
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
