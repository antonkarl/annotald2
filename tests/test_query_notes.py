"""What a search says about the query: Treebank Studio's notes when it gives
them, else a guess at CorpusSearch's * when nothing is found."""
import tempfile
import unittest
from pathlib import Path

from annotald2.query import QuerySession, star_notes

TREE = "( (IP-MAT (NP-SBJ (PRO he)) (VBD ran) (. .)) (ID T,.1))\n"


class Worker:
    def __init__(self, hits, notes=None):
        self.hits, self.notes, self.asked = hits, notes, None

    def request(self, text, queries, base=None, hints=False):
        self.asked = hints
        res = {"hits": [{"tree": 0, "path": [0]}] if self.hits else [], "errors": {}}
        if self.notes is not None:
            res["notes"] = {"query": self.notes}
        return res


class NotesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "a.psd"
        self.file.write_text(TREE, encoding="utf-8")

    def session(self, query, worker):
        return QuerySession("q", query, [self.file], None, worker, progress=lambda text: None)

    def test_hints_are_asked_for(self):
        w = Worker(hits=True)
        self.session("IP.* idoms NP-SBJ.*", w)
        self.assertTrue(w.asked)

    def test_notes_from_treebank_studio_are_kept_and_shown(self):
        q = self.session("NP-SBJ* idoms PRO", Worker(hits=True, notes=["'NP-SBJ*' matches only NP-SBJ"]))
        self.assertEqual(q.notes, ["'NP-SBJ*' matches only NP-SBJ"])
        self.assertEqual(q.page_data(0)["notes"], q.notes)

    def test_its_notes_replace_the_guess(self):
        q = self.session("NP-SBJ* idoms PRO", Worker(hits=False, notes=[]))
        self.assertEqual(q.notes, [])

    def test_guess_only_when_nothing_is_found(self):
        self.assertIn("NP-SBJ.*", self.session("NP-SBJ* idoms PRO", Worker(hits=False)).notes[0])
        self.assertEqual(self.session("NP-SBJ* idoms PRO", Worker(hits=True)).notes, [])

    def test_star_patterns(self):
        self.assertIn("write NP-SBJ.*, PRO^A.*", star_notes("NP-SBJ* idoms PRO^A*")[0])
        self.assertIn("write NP-SBJ.*", star_notes("@[1]NP-SBJ* prec [2]NP-SBJ*")[0])
        for fine in ("IP.* idoms NP-SBJ.*", "NP.* idomsempty *T*", "NP.* idomsword lov*",
                     "# IP* in a comment\nIP.* idoms VB.*", "define: x.def\nIP.* idoms NP.*", "NP.* idoms PRO"):
            self.assertEqual(star_notes(fine), [], fine)


if __name__ == "__main__":
    unittest.main()
