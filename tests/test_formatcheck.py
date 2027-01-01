import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from annotald2 import cli, formatcheck
from annotald2.errors import InputError
from annotald2.psd import parse

CASES = json.loads((Path(__file__).parent / "fixtures" / "format_cases.json").read_text(encoding="utf-8"))
GOOD = "( (IP-MAT (NP-SBJ (D the) (N cat))\n\t  (VBD sat)\n\t  (. .))\n  (ID T,.1))\n\n"


def found(text, labels=(), marker=None):
    """[(line, tree, kind, description)] for a file's text, by line."""
    out = formatcheck.check_text(text, Path("x.psd"), set(labels), marker)[0]
    return sorted((p.line, p.tree, p.kind, p.text) for p in out)


def kinds(text, **kw):
    return [k for _, _, k, _ in found(text, **kw)]


class RulesTest(unittest.TestCase):
    def test_same_as_the_browser(self):
        for c in CASES:  # also run by tests/browser/ui_test.js
            with self.subTest(c["name"]):
                t, = parse(c["tree"])
                low = list(formatcheck.low_punctuation(t, set()))
                self.assertEqual([m.text for m, _, _, sure in low if sure], c["low"])
                self.assertEqual([m.text for m, _, _, sure in low if not sure], c["possible"])
                lone = [n.label for n, kind, _ in formatcheck.index_problems(t) if kind == "lone-index"]
                self.assertEqual(sorted(lone), sorted(c["lone"]))

    def test_labels_from_the_settings(self):
        tree = "( (IP (VB b)\n      (NP (N a) (PON .)))\n  (ID T,1))"
        self.assertEqual(kinds(tree), [])
        self.assertEqual(kinds(tree, labels=["PON"]), ["low-punctuation"])

    def test_ids(self):
        bare = "( (IP-MAT (VB a)))\n\n"
        self.assertEqual(found(GOOD + bare), [(6, 2, "no-id", "no ID")])
        self.assertEqual(found(GOOD + GOOD), [(9, 2, "repeated-id", "tree 1 has the same ID")])
        self.assertEqual(found(bare + bare), [(1, 0, "no-id", "no tree in this file has an ID")])
        self.assertEqual(kinds(GOOD + "( (CODE <P_1>))\n"), [])  # a tree that gets no ID
        self.assertEqual(kinds(GOOD + "( (IP (VB a) (ID T,2)))\n"), ["misplaced-id", "no-id"])
        self.assertEqual(kinds("( (IP (VB a))\n  (ID T,1)\n  (ID T,2))\n"), ["misplaced-id"])

    def test_nodes_and_wrapper(self):
        self.assertEqual(found("(IP-MAT (VB a))\n"), [(1, 0, "no-id", "no tree in this file has an ID"),
                                                      (1, 1, "no-wrapper", "(IP-MAT ...)")])
        self.assertEqual(kinds("( (IP-MAT (NP )\n\t  (VB a))\n  (ID T,1))\n"), ["empty-node"])
        self.assertIn("no-label", kinds("( (IP-MAT ( (VB a)))\n  (ID T,1))\n"))

    def test_indexes(self):
        self.assertEqual(kinds("( (IP-001 (VB a))\n  (ID T,1))\n"), ["malformed-index"])
        self.assertEqual(kinds("( (IP (NP *T*)\n      (VB a))\n  (ID T,1))\n"), ["no-index"])
        self.assertEqual(kinds("( (IP (NP *con*)\n      (VB a))\n  (ID T,1))\n"), [])

    def test_split_words(self):
        pairs = "( (PP (P zu@) (D @m) (N x@) (N @y) (N z))\n  (ID T,1))\n"
        self.assertEqual(kinds(pairs), [])
        self.assertEqual(kinds("( (PP (H u@^and) (N @x^y) (P zu@) (D @m))\n  (ID T,1))\n"), [])
        lone = "( (PP (P zu@) (CODE <P_1>) (D @m) (N x@) (N z) (N @))\n  (ID T,2))\n"
        self.assertEqual([x[3] for x in found(pairs + lone) if x[2] == "lone-split-word"],
                         ["x@: the word after it does not start with @"])

    def test_split_word_over_two_trees(self):
        pair = "( (PP (P zu@) (D @m) (PUNC -@)%s)\n  (ID T,1))\n( (IP (VB @a))\n  (ID T,2))\n"
        self.assertEqual(kinds(pair % ""), [])
        self.assertEqual(kinds(pair % " (N b)"), ["lone-split-word"] * 2)

    def test_two_indexes(self):
        self.assertEqual([x[2:] for x in found("( (IP (NP-1 (D a))\n      (NP-2 (D b))\n      (NP *T*-1-2))\n  (ID T,1))\n")],
                         [("malformed-index", "(NP *T*-1-2) has more than one index")])

    def lemmas(self, *leaves, sep="-", **kw):
        words = [f"(N w{sep}l)"] * 40
        text = "( (NP " + " ".join([*words, *leaves]) + ")\n  (ID T,1))\n"
        out = formatcheck.check_text(text, Path("x.psd"), set(), **kw)[0]
        return [(p.kind, p.text) for p in out]

    def test_lemmas(self):
        self.assertEqual(self.lemmas("(N Ytri-Tungu-ytri-tunga)", "(N fram--fram-)", "(, -)", "(, ---)", "(. .-.)",
                                     "(CODE a-b-c)", "(, <dash/>)"), [])
        self.assertEqual(self.lemmas("(N mynda--mynd)", '(" "-"-")', "(N -x)", "(N x-)"), [
            ("malformed-lemma", "(N mynda--mynd) has 2 -, which do not divide it evenly"),
            ("malformed-lemma", '(" "-"-") has 2 -, which do not divide it evenly'),
            ("malformed-lemma", "(N -x) has no word before the -"),
            ("malformed-lemma", "(N x-) has no lemma after the -")])
        self.assertEqual([k for k, _ in self.lemmas("(N a=b=c)", "(N a-b-c=a-b)", "(X ===)", sep="=")], ["malformed-lemma"])

    def test_no_lemma(self):
        self.assertEqual(self.lemmas("(N x)", "(, ,)", '(" ")'), [("no-lemma", "(N x)")])
        self.assertEqual(self.lemmas(*["(N x)"] * 5), [])  # only some of the words have lemmas
        self.assertEqual(self.lemmas("(N x)", "(N a--b)", lemmas=""), [])  # as configured: none
        self.assertEqual(kinds("( (NP (N a-b-c) " + "(N d) " * 9 + "(N e))\n  (ID T,1))\n"), [])  # no lemmas in the file

    def test_escape_dash(self):
        leaves = "(N Ytri-Tungu-ytri-tunga)", "(, -)", "(, ---)", "(N Ytri<dash/>Tungu-ytri<dash/>tunga)", "(N a--b)"
        self.assertEqual(self.lemmas(*leaves, escape_dash=True), [
            ("unescaped-dash", "(N Ytri-Tungu-ytri-tunga)"), ("unescaped-dash", "(, -)"), ("unescaped-dash", "(, ---)"),
            ("malformed-lemma", "(N a--b) has 2 -, which do not divide it evenly")])
        self.assertEqual(self.lemmas("(N a-b=a-b)", sep="=", escape_dash=True), [])

    def test_line_of_a_node(self):
        text = GOOD + "( (IP-MAT (VBD sat)\n\t  (NP (N a)\n\t      (PP (P in) (, ,)))\n\t  (. .))\n  (ID T,.2))\n"
        self.assertIn((8, 2, "low-punctuation", ", at the end of PP"), found(text))

    def test_indentation(self):
        bad = "( (IP-MAT (NP-SBJ (D the) (N cat))\n  (VBD sat))\n  (ID T,.2))\n\n"
        self.assertEqual(found(GOOD + bad + GOOD.replace(".1", ".3")),
                         [(6, 0, "indentation", "1 of 3 trees is indented unlike the rest of the file")])
        self.assertEqual(kinds((GOOD + GOOD.replace(".1", ".2")).replace("\n", "\r\n")), [])


class BracketsTest(unittest.TestCase):
    def test_an_error_does_not_hide_the_rest(self):
        text = (GOOD
                + "( (IP-MAT (NP (N a) (, ,))\n\t  (VB b)\n  (ID T,.2))\n\n"        # never closed
                + "( (IP-MAT (VB a)))\n  (ID T,.3))\n\n"                            # one too many
                + "( (IP-MAT (N two words))\n  (ID T,.4))\n\n"
                + "( (IP-MAT (NP (N a) (, ,))\n\t  (VB b))\n  (ID T,.5))\n")
        problems, trees, broken, _ = formatcheck.check_text(text, Path("x.psd"), set())
        self.assertEqual([(p.line, p.tree, p.kind) for p in problems],
                         [(6, 2, "brackets"), (11, 3, "brackets"), (13, 4, "brackets"), (16, 5, "low-punctuation")])
        self.assertEqual((trees, broken), (5, 3))
        self.assertIn("line 10", problems[0].text)  # where the next tree starts

    def test_text_before_the_trees(self):
        problems, trees, broken, _ = formatcheck.check_text("//v2\n" + GOOD, Path("x.psd"), set())
        self.assertEqual([(p.line, p.tree, p.kind) for p in problems], [(1, 0, "brackets")])
        self.assertEqual((trees, broken), (1, 0))

    def test_a_tree_in_a_comment(self):
        text = "/*\n( (IP (VB a)\n*/\n" + GOOD + "( (IP (VB a) b))\n"
        self.assertEqual([(x[0], x[2]) for x in found(text)], [(9, "brackets")])

    def test_no_line_starts_a_tree(self):
        self.assertEqual(kinds("hello"), ["brackets"])
        self.assertEqual(kinds(""), [])


class CommandTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        low = "( (IP-MAT (NP (N a) (, ,))\n\t  (VB b))\n  (ID T,.%d))\n\n"
        (self.dir / "a.psd").write_text("".join(low % i for i in range(1, 251)), encoding="utf-8")
        (self.dir / "b.psd").write_text(GOOD + "( (IP-MAT (VB a))\n", encoding="utf-8")
        (self.dir / "ok.psd").write_text(GOOD, encoding="utf-8")

    def run_it(self, *args, terminal=True):
        out = io.StringIO()
        out.isatty = lambda: terminal
        with mock.patch.dict("os.environ", XDG_CONFIG_HOME=str(self.dir / "cfg")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.run(["--format-check", *map(str, args)])
        return code, out.getvalue()

    def test_many(self):
        code, text = self.run_it("--list", self.dir)
        self.assertEqual(code, 1)
        self.assertEqual(text.count(", at the end of NP"), formatcheck.SHOWN_OF_KIND)
        self.assertIn("... and 240 more", text)
        self.assertIn("never closed", text)
        self.assertIn("251 problems in 2 of 3 files (253 trees)", text)
        self.assertRegex(text, r"low-punctuation +250  in 1 file\n")
        self.assertIn("1 tree cannot be read, and was not checked", text)
        self.assertIn("--only low-punctuation", text)
        for args, terminal in ((("--all",), True), (("--list",), False)):
            text = self.run_it(*args, self.dir, terminal=terminal)[1]
            self.assertEqual(text.count(", at the end of NP"), 250)
            self.assertNotIn("To see them all", text)

    def test_only(self):
        text = self.run_it("--list", "--only", "brackets,no-id", self.dir)[1]
        self.assertIn("1 problem in 1 of 3 files", text)
        with self.assertRaisesRegex(InputError, "no kind 'bracket'.*low-punctuation"):
            self.run_it("--list", "--only", "bracket", self.dir)

    def test_nothing_found(self):
        self.assertEqual(self.run_it("--list", self.dir / "ok.psd"), (0, "No problems in 1 file (1 tree).\n"))

    def test_a_warning_is_no_failure(self):
        (self.dir / "w.psd").write_text("( (IP (VB b)\n      (IP (VB c)\n\t  (. .)\n\t  (NP *con*)))\n  (ID T,1))\n")
        code, text = self.run_it("--list", self.dir / "w.psd")
        self.assertIn("possible-low-punctuation", text)
        self.assertEqual(code, 0)

    def test_output(self):
        target = self.dir / "p.tsv"
        code, text = self.run_it("--output", target, self.dir)
        self.assertNotIn("at the end", text)
        self.assertIn("All of them are in", text)
        rows = target.read_text(encoding="utf-8-sig").splitlines()
        self.assertEqual(rows[0], "file\tline\ttree\tid\tkind\tdescription")
        self.assertEqual(len(rows), 252)
        self.assertEqual(rows[1].split("\t")[1:], ["1", "1", "T,.1", "low-punctuation", ", at the end of NP"])
        self.run_it("-o", target, self.dir)  # an earlier list may go
        psd = self.dir / "ok.psd"
        with self.assertRaisesRegex(InputError, "not overwritten"):
            self.run_it("--output", psd, self.dir / "a.psd")
        self.assertEqual(psd.read_text(encoding="utf-8"), GOOD)
        with self.assertRaisesRegex(InputError, "no folder"):
            self.run_it("--output", self.dir / "no" / "p.tsv", self.dir)

    def test_mixed_layouts(self):
        (self.dir / "old.psd").write_text("( (IP-MAT (NP-SBJ (D the)\n                  (N cat))\n          (VBD sat))\n  (ID T,.1))\n")
        text = self.run_it("--list", "--only", "mixed-layouts", self.dir)[1]
        self.assertIn("in the CorpusSearch layout", text)
        self.assertIn("1 in the expanded layout (Annotald 1.x), such as old.psd", text)

    def test_options_together(self):
        for args, why in (([], "add --list"), (["--list", "--query", "a b c"], "one of them"),
                          (["--all", "--output", "x"], "not both")):
            with self.assertRaisesRegex(InputError, why):
                self.run_it(*args, self.dir)
        with self.assertRaisesRegex(InputError, "--list is for --format-check"):
            cli.run(["--list", str(self.dir / "a.psd")])


if __name__ == "__main__":
    unittest.main()
