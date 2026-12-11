"""How Treebank Studio reads the files when no manifest is given (asked for
once, then sent with each request), and annotald2 --save."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from annotald2.checks import TbsError, TbsWorker
from annotald2.save import save

READING = {"settings": {"id_label": "ID", "punctuation_labels": [",", "."], "code_labels": ["CODE"],
                        "ignore_labels": [",", ".", "CODE"], "skip_root_labels": [],
                        "lemma_separator": "-", "split_word_marker": None},
           "how": "guessed from the files", "source": None, "kind": "guessed",
           "describe": "lemmas: word-lemma; punctuation: , .; ID label: ID",
           "toml": "[format]\nid_label = \"ID\"\n"}


class Worker(TbsWorker):
    """Records the requests; answers settings_for with `reading`."""

    def __init__(self, manifest=None, reading=READING):
        super().__init__(["tbs"], manifest)
        self.sent = []
        self.answer = reading

    def _send(self, req):
        self.sent.append(req)
        if "settings_for" in req:
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
        return {"hits": [], "errors": {}, "trees": 0}


class ReadingTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.psd = self.dir / "a.psd"
        self.psd.write_text("( (IP (NP-SBJ (N x))) (ID a,1))\n", encoding="utf-8")

    def test_asked_once_and_sent_with_each_request(self):
        w = Worker()
        w.settings_file = self.psd
        w.request("t", [("c", "q")])
        w.request("t", [("c", "q")], hints="form")
        asks = [r for r in w.sent if "settings_for" in r]
        self.assertEqual(asks, [{"settings_for": str(self.psd.resolve())}])
        for r in w.sent[1:]:
            self.assertEqual(r["format"], READING["settings"])
        # the server is started without a manifest, so that "format" counts
        self.assertIsNone(w._manifest())

    def test_options_go_over_what_was_found(self):
        w = Worker()
        w.settings_file = self.psd
        w.overrides = {"lemma_separator": None, "split_word_marker": "@"}
        w.request("t", [("c", "q")])
        fmt = w.sent[-1]["format"]
        self.assertIsNone(fmt["lemma_separator"])
        self.assertEqual(fmt["split_word_marker"], "@")
        self.assertEqual(fmt["punctuation_labels"], [",", "."])

    def test_not_asked_with_a_manifest(self):
        m = self.dir / "m.toml"
        m.write_text("[corpus]\nid = \"m\"\nfiles = \"*.psd\"\n", encoding="utf-8")
        w = Worker(manifest=str(m))
        w.settings_file = self.psd
        w.request("t", [("c", "q")])
        self.assertEqual(len(w.sent), 1)
        self.assertNotIn("format", w.sent[0])

    def test_an_older_treebank_studio(self):
        for answer in (TbsError("KeyError: 'psd'"), {"hits": []}):
            w = Worker(reading=answer)
            w.settings_file = self.psd
            w.word_format = {"lemma_separator": "="}
            w.request("t", [("c", "q")])
            self.assertIsNone(w.reading_settings())
            self.assertNotIn("format", w.sent[-1])
            # then its own manifest for the words, as before
            self.assertTrue(w._manifest())
            w.close()


class SaveTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "texts").mkdir()
        self.psd = self.dir / "texts" / "a.psd"
        self.psd.write_text("( (IP (N x)) (ID a,1))\n", encoding="utf-8")
        self.checks = self.dir / "checks"
        self.checks.mkdir()

    def test_a_new_project_file(self):
        lines = save(self.psd, READING, self.checks, True, None)
        self.assertEqual((self.dir / "texts" / "treebankstudio.toml").read_text(encoding="utf-8"), READING["toml"])
        project = (self.dir / "texts" / "annotald.toml").read_text(encoding="utf-8")
        self.assertIn('checks = "../checks"', project)
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(line.startswith("Saved: ") for line in lines))

    def test_nothing_is_overwritten(self):
        own = self.dir / "texts" / "treebankstudio.toml"
        own.write_text("# mine\n", encoding="utf-8")
        lines = save(self.psd, READING, None, False, None)
        self.assertEqual(own.read_text(encoding="utf-8"), "# mine\n")
        self.assertIn("Not saved", lines[0])

    def test_settings_from_a_file_are_not_saved(self):
        reading = {**READING, "toml": None, "kind": "known",
                   "how": "as Treebank Studio's description of ppceme-r3 says"}
        lines = save(self.psd, reading, None, False, None)
        self.assertFalse((self.dir / "texts" / "treebankstudio.toml").exists())
        self.assertIn("nothing to save", lines[0])

    def test_checks_added_to_a_project_file(self):
        project = self.dir / "annotald.toml"
        project.write_text("# my project\nsettings = \"s.js\"", encoding="utf-8")
        save(self.psd, None, self.checks, True, None)
        text = project.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# my project\nsettings = \"s.js\"\n"))
        self.assertIn('checks = "checks"', text)

    def test_a_project_file_with_checks(self):
        project = self.dir / "annotald.toml"
        project.write_text('checks = "checks"\n', encoding="utf-8")
        self.assertIn("already", save(self.psd, None, self.checks, True, None)[0])
        other = self.dir / "other"
        other.mkdir()
        lines = save(self.psd, None, other, True, None)
        self.assertIn("names other checks", lines[0])
        self.assertEqual(project.read_text(encoding="utf-8"), 'checks = "checks"\n')

    def test_a_missing_manifest_is_commented_out(self):
        project = self.dir / "annotald.toml"
        project.write_text('checks = "checks"\nmanifest = "treebankstudio.toml"\n', encoding="utf-8")
        lines = save(self.psd, READING, self.checks, True, project)
        text = project.read_text(encoding="utf-8")
        self.assertIn('# manifest = "treebankstudio.toml"', text)
        self.assertNotIn('\nmanifest', text)
        self.assertIn("Commented out", lines[-1])

    def test_checks_far_away_are_a_full_path(self):
        far = Path(tempfile.mkdtemp())
        with mock.patch.object(Path, "home", return_value=Path("/nowhere")):
            save(self.psd, None, far, True, None)
        text = (self.dir / "texts" / "annotald.toml").read_text(encoding="utf-8")
        self.assertIn(f'checks = "{far.resolve().as_posix()}"', text)


if __name__ == "__main__":
    unittest.main()
