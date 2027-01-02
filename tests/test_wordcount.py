import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from annotald2 import cli
from annotald2.errors import InputError
from annotald2.psd import Counts, count, parse

A = """( (CODE <P_1>))

( (IP-MAT (NP-SBJ (N mál$-mál) (D $inu-hinn) (N §-§))
\t  (, ,-,)
\t  (VBD sá-sjá)
\t  (NP-1 *T*-2)
\t  (C 0)
\t  (CODE {COM:x})
\t  (LB |)
\t  (NP (NPR king) ($ 's))
\t  (. .-.))
  (ID A,1.2))

( (CODE (CODE <heading>) (NP (N Saga-saga))))
"""


class CountTest(unittest.TestCase):
    def test_every_kind(self):
        self.assertEqual(count(parse(A)), Counts(words=3, punctuation=3, empty=2, code=3, other=1))


class CommandTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        (self.dir / "a.psd").write_text(A, encoding="utf-8")
        (self.dir / "b.psd").write_text("( (IP (VB go) (. !)))\n" * 1000, encoding="utf-8")
        (self.dir / "notes.txt").write_text("not trees", encoding="utf-8")

    def run_it(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.run([*map(str, args)])
        return code, out.getvalue(), err.getvalue()

    def test_report(self):
        code, out, _ = self.run_it("--wordcount", self.dir)
        self.assertEqual(code, 0)
        lines = [" ".join(line.replace(str(self.dir) + "/", "").split()) for line in out.splitlines()]
        self.assertEqual(lines, [
            "file total words punctuation", "a.psd 6 3 3", "b.psd 2,000 1,000 1,000", "",
            "Total: 2,006 words and punctuation marks in 2 files (1,003 trees)", "words 1,003", "punctuation 1,003",
            "Not counted:", "empty categories 2", "CODE nodes 3", "line breaks and notes 1"])

    def test_plain(self):
        self.assertEqual(self.run_it("--wordcount", "--plain", self.dir), (0, "2006\n", ""))
        (self.dir / "more").mkdir()
        (self.dir / "more" / "c.psd").write_text("( (IP (VB go)))\n", encoding="utf-8")
        self.assertEqual(self.run_it("--wordcount", "--plain", self.dir), (0, "2006\n", ""))
        self.assertEqual(self.run_it("--wordcount", "--plain", "--recursive", self.dir), (0, "2007\n", ""))

    def test_a_file_with_an_error(self):
        (self.dir / "c.psd").write_text("( (IP (VB go))\n", encoding="utf-8")
        code, out, err = self.run_it("--wordcount", "--plain", self.dir)
        self.assertEqual((code, out), (1, "2006\n"))
        self.assertIn("c.psd: line 1: this tree is never closed", err)
        code, out, _ = self.run_it("--wordcount", self.dir)
        self.assertEqual(code, 1)
        self.assertIn("in 2 files", out)
        self.assertIn("c.psd: line 1", out)

    def test_options_together(self):
        a = str(self.dir / "a.psd")
        for args in (["--plain", a], ["--wordcount", "--format-check", a], ["--wordcount", "--reformat", "reid", a],
                     ["--wordcount", "--query", "NP exists", a], ["--wordcount", str(self.dir / "more")]):
            with self.subTest(args), self.assertRaises(InputError):
                self.run_it(*args)


if __name__ == "__main__":
    unittest.main()
