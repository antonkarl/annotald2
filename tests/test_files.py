"""The order of files, and *.psd where the shell leaves it to the program."""
import itertools
import os
import tempfile
import unicodedata
import unittest
from pathlib import Path, PurePosixPath, PureWindowsPath

from annotald2 import cli
from annotald2.checks import load_checks
from annotald2.errors import InputError
from annotald2.files import expand, file_order
from annotald2.query import QuerySession, psd_files

TREE = "( (IP-MAT (NP-SBJ (PRO he)) (VBD went))\n  (ID A,.1))\n"
IN_ORDER = ["1846_DreiSommer.psd", "1846_bernstein.psd", "Beta.psd", "Zeta.psd", "a_b.psd", "alpha.psd", "Ævi.psd", "è.psd"]


class OrderTest(unittest.TestCase):
    def test_same_for_windows_and_other_paths(self):
        names = ["B/z.psd", "a/Z.psd", "a/b.psd", "a/b/c.psd", "a-b/c.psd", "a.psd", *IN_ORDER]
        for shuffled in (names, names[::-1], sorted(names, key=str.lower)):
            posix = [str(p) for p in sorted(map(PurePosixPath, shuffled), key=file_order)]
            windows = [p.as_posix() for p in sorted(map(PureWindowsPath, shuffled), key=file_order)]
            self.assertEqual(posix, windows)
        self.assertEqual([x for x in posix if x in IN_ORDER], IN_ORDER)

    def test_the_folders_above_do_not_matter(self):
        for a, b in itertools.combinations(IN_ORDER, 2):
            self.assertLess(file_order(PureWindowsPath("C:/Users/x", a)), file_order(PureWindowsPath("C:/Users/x", b)))
            self.assertLess(file_order(PurePosixPath("/home/y", a)), file_order(PurePosixPath("/home/y", b)))

    def test_accents_stored_in_two_ways(self):
        two = [unicodedata.normalize("NFD", x) for x in ("é.psd", "f.psd", "ez.psd")]
        self.assertEqual([unicodedata.normalize("NFC", p.name) for p in sorted(map(PurePosixPath, two), key=file_order)],
                         ["ez.psd", "f.psd", "é.psd"])


class FilesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        for x in IN_ORDER:
            (self.dir / x).write_text(TREE, encoding="utf-8")
        (self.dir / "notes.md").write_text("x")

    def names(self, paths):
        return [p.name for p in psd_files([Path(p) for p in paths])]

    def test_folder_list_and_star_give_the_same(self):
        files = [self.dir / x for x in IN_ORDER]
        self.assertEqual(self.names([self.dir]), IN_ORDER)
        self.assertEqual(self.names(expand([str(self.dir / "*.psd")])), IN_ORDER)
        for shell in (files[::-1], sorted(files, key=lambda p: p.name.lower()), [*files[3:], *files, self.dir]):
            self.assertEqual(self.names(shell), IN_ORDER)

    def test_results_follow_it(self):
        class Worker:
            def request(self, text, queries, base=None, hints=False):
                return {"hits": [{"tree": i, "path": [0]} for i in range(text.count("(ID "))], "errors": {}}
        q = QuerySession("q", "x", [self.dir / x for x in IN_ORDER[::-1]], None, Worker(), progress=lambda text: None)
        self.assertEqual([s["file"] for s in q.page_data(0)["sources"].values()], IN_ORDER)

    def test_expand(self):
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(self.dir)
        self.assertEqual(expand(["184*.psd", "notes.md", "?eta.psd"]),
                         ["1846_DreiSommer.psd", "1846_bernstein.psd", "notes.md", "Beta.psd", "Zeta.psd"])
        self.assertEqual(expand(["x*.psd", "NP*"]), ["x*.psd", "NP*"])
        Path("t[1].psd").write_text(TREE)
        Path("t1.psd").write_text(TREE)
        self.assertEqual(expand(["t[1].psd"]), ["t[1].psd"])  # the file of that name
        with self.assertRaisesRegex(InputError, r"no files match x\*\.psd"):
            cli.find_file("x*.psd", True)

    def test_checks(self):
        for x in ("b", "A", "a", "B"):
            (self.dir / f"{x}.pacql").write_text("A idoms B\n")
        self.assertEqual([c["name"] for c in load_checks(self.dir)], ["A", "B", "a", "b"] if not (self.dir / "NOTES.MD").exists()
                         else ["A", "b"])


if __name__ == "__main__":
    unittest.main()


class FolderRuleTest(unittest.TestCase):
    """Which files of a folder query mode searches: Treebank Studio's rule."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()

    def write(self, *names):
        for name in names:
            (self.dir / name).parent.mkdir(parents=True, exist_ok=True)
            (self.dir / name).write_text(TREE, encoding="utf-8")

    def found(self, recursive=False, notes=None):
        return [p.relative_to(self.dir).as_posix()
                for p in psd_files([self.dir], (notes if notes is not None else []).append, recursive)]

    def test_not_below_a_folder_with_trees(self):
        self.write("a.psd", "old/a.psd", "old/older/a.psd")
        notes = []
        self.assertEqual(self.found(notes=notes), ["a.psd"])
        self.assertIn("old, old/older", notes[0])
        self.assertIn("--recursive", notes[0])
        self.assertEqual(self.found(recursive=True), ["a.psd", "old/a.psd", "old/older/a.psd"])

    def test_down_to_the_first_folder_with_trees(self):
        self.write("x/a.psd", "x/drafts/a.psd", "y/z/b.psd", "y/z/old/b.psd")
        self.assertEqual(self.found(), ["x/a.psd", "y/z/b.psd"])
        self.assertEqual(len(self.found(recursive=True)), 4)

    def test_psd_anywhere_goes_before_txt(self):
        self.write("x/a.txt", "y/b.psd")
        self.assertEqual(self.found(), ["y/b.psd"])

    def test_hidden_folders_are_left_out(self):
        self.write(".git/a.psd", "texts/b.psd")
        self.assertEqual(self.found(recursive=True), ["texts/b.psd"])
