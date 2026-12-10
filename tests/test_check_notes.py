"""Notes about the checks' queries themselves, asked for when they change."""
import tempfile
import unittest
from pathlib import Path

from annotald2.checks import Checker, TbsError


class Worker:
    manifest = None

    def __init__(self, form=True):
        self.form, self.asked = form, []

    def request(self, text, queries, base=None, hints=False):
        if hints == "form":
            self.asked.append([q[0] for q in queries])
            if not self.form:
                raise TbsError("old Treebank Studio")
            return {"hits": [], "errors": {}, "notes": {q[0]: (["starred"] if "*" in q[1].replace(".*", "") else [])
                                                         for q in queries}}
        return {"hits": [], "errors": {}}


class CheckNotesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        (self.dir / "a.pacql").write_text("# A\nIP* idoms NP.*\n")
        (self.dir / "b.pacql").write_text("# B\nIP.* idoms NP.*\n")

    def test_notes_once_per_set_of_checks(self):
        w = Worker()
        c = Checker(self.dir, ["tbs"], worker=w)
        self.assertEqual(c.run("( (IP (NP x)))")["notes"], {"a": ["starred"]})
        c.run("( (IP (NP y)))")
        self.assertEqual(len(w.asked), 1)
        (self.dir / "b.pacql").write_text("# B\nNP* idoms N.*\n")
        self.assertEqual(c.run("( (IP (NP x)))")["notes"], {"a": ["starred"], "b": ["starred"]})
        self.assertEqual(len(w.asked), 2)

    def test_no_notes_from_a_treebank_studio_that_cannot_say(self):
        c = Checker(self.dir, ["tbs"], worker=Worker(form=False))
        res = c.run("( (IP (NP x)))")
        self.assertEqual(res["notes"], {})
        self.assertNotIn("disabled", res)


if __name__ == "__main__":
    unittest.main()
