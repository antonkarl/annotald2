"""Corpora in .txt files, with word=lemma and split words zu@ @m (as the IPCHG
is written); made-up trees."""
import tempfile
import tomllib
import unittest
from pathlib import Path

from annotald2 import cli
from annotald2.checks import TbsWorker
from annotald2.errors import InputError
from annotald2.psd import lemma_separator, parse, split_marker, word_count
from annotald2.query import QuerySession, has_trees, psd_files
from annotald2.server import Document

EQUALS = """( (CODE annotation_version1))

( (IP-MAT-o (NP-SBJ (PRO^N^SG er=er))
\t    (VBPI^3^SG gat=gan)
\t    (PP (P zu@=ze)
\t\t(NP (D^D^SG @m=der) (N^D^SG boum-gart=boum-garte)))
\t    (. .=.))
  (ID 1300_X.,1))
"""
DASH = "( (IP-MAT (NP-SBJ (PRO-N hann-hann)) (VBDI fór-fara) (NP-OB1 (N-A mál$-mál) (D-A $ið-hinn))))\n"
PLAIN = "( (IP-MAT (NP-SBJ (PRO he)) (VBD saw) (NP-OB1 (D the) (ADJ old) (N by-word) (N man) (N y=e=t) (N x) (N y) (N z))))\n"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()

    def write(self, name, text):
        p = self.dir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p


class WordsTest(Base):
    def test_detection(self):
        for text, sep, marker in ((EQUALS, "=", "@"), (DASH, "-", "$"), (PLAIN, "", ""), ("", "", "")):
            self.assertEqual((lemma_separator(parse(text)), split_marker(parse(text))), (sep, marker))

    def test_word_count(self):
        # er gat zum boum-gart
        self.assertEqual(word_count(parse(EQUALS)), 4)

    def test_note_only_when_detected(self):
        d = Document(self.write("a.txt", EQUALS), None)
        self.assertIn("word=lemma) and words split with '@'", d.page_data(0)["wordNote"])
        d.lemma_given = "="
        self.assertIsNone(d.word_note)
        self.assertIsNone(Document(self.write("b.psd", DASH), None).word_note)

    def test_option(self):
        m = self.write("m.toml", "[corpus]\n[format]\nlemma_separator = '='\n")
        self.assertEqual(cli.lemma_option(None, str(m)), "=")
        self.assertEqual(cli.lemma_option("", str(m)), "")
        self.assertIsNone(cli.lemma_option(None, None))
        for bad in ("==", " ", "("):
            with self.assertRaises(InputError):
                cli.lemma_option(bad, None)

    def test_save_keeps_and_edits(self):
        from annotald2.psd import canon
        p = self.write("a.txt", EQUALS)
        d = Document(p, None)
        payload = "\n".join(canon(t) for t in d.trees)
        d.save(payload)
        self.assertEqual(p.read_text(encoding="utf-8"), EQUALS)
        d.save(payload.replace("VBPI", "VBPS"))
        self.assertEqual(p.read_text(encoding="utf-8"), EQUALS.replace("VBPI", "VBPS"))


class FilesTest(Base):
    def test_txt_files_of_a_folder(self):
        self.write("c/a.txt", EQUALS)
        self.write("c/sub/b.TXT", PLAIN)
        self.write("c/readme.txt", "Notes (with brackets)\n")
        notes = []
        self.assertEqual([p.name for p in psd_files([self.dir / "c"], notes.append)], ["a.txt", "b.TXT"])
        self.assertIn("readme.txt", notes[0])

    def test_psd_files_go_first(self):
        self.write("c/a.txt", EQUALS)
        self.write("c/b.psd", PLAIN)
        notes = []
        self.assertEqual([p.name for p in psd_files([self.dir / "c"], notes.append)], ["b.psd"])
        self.assertIn("a.txt", notes[0])
        self.assertEqual(len(psd_files([self.dir / "c", self.dir / "c" / "a.txt"])), 2)

    def test_has_trees(self):
        for text, want in (("/* x */\n" + EQUALS, True), ("(IP (N x))", True), ("\ufeff" + EQUALS, True),
                           ("1300_" + EQUALS, True), ("", False), ("a (b) c\n(d) e\n", False)):
            self.assertEqual(has_trees(self.write("x.txt", text)), want, text)

    def test_suffix_left_out(self):
        p = self.write("1300_x.ver0_8.txt", EQUALS)
        self.assertEqual(cli.find_file(str(self.dir / "1300_x.ver0_8"), False), p)


class Answers:
    """Stands in for TbsWorker: every tree matches."""
    word_format = None

    def request(self, text, queries, base=None):
        return {"hits": [{"check": "query", "tree": i, "path": [0]} for i in range(len(parse(text)))], "errors": {}}


class QueryTest(Base):
    def test_lemmas_in_some_files(self):
        self.write("c/a.txt", EQUALS)
        self.write("c/b.txt", PLAIN)
        w = Answers()
        q = QuerySession("q", "A idoms B", [self.dir / "c"], None, w, progress=lambda text: None)
        self.assertEqual(q.page_data(0)["lemmaSep"], "=")
        self.assertEqual(w.word_format, {"lemma_separator": "=", "split_word_marker": "@"})

    def test_unreadable_file_is_in_the_page(self):
        self.write("c/a.txt", EQUALS)
        self.write("c/b.txt", "1300_" + EQUALS)
        said = []
        q = QuerySession("q", "A idoms B", [self.dir / "c"], None, Answers(), progress=said.append)
        self.assertEqual(len(q.docs), 1)
        self.assertIn("b.txt: line 1", q.page_data(0)["unread"][0])
        self.assertIn("left out", said[0])

    def test_manifest_for_treebank_studio(self):
        w = TbsWorker(["tbs"])
        self.addCleanup(w.close)
        self.assertIsNone(w._manifest())
        w.word_format = {"lemma_separator": "=", "split_word_marker": "@"}
        fmt = tomllib.loads(Path(w._manifest()).read_text())["format"]
        self.assertEqual(fmt, {"ignore_labels": [], "lemma_separator": "=", "split_word_marker": "@"})


if __name__ == "__main__":
    unittest.main()
