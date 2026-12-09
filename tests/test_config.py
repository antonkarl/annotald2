import tempfile
import unittest
from pathlib import Path

from annotald2 import config


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        (self.root / "proj" / "texts").mkdir(parents=True)
        self.psd = self.root / "proj" / "texts" / "a.psd"
        self.psd.write_text("( (X y))\n")

    def write(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    def test_user_project_and_defaults(self):
        ucfg = self.write("cfg/config.toml", f'''tbs = "tbs"
checks = "/elsewhere"

[[project]]
folder = "{self.root}"
checks = "outer"

[[project]]
folder = "{self.root / 'proj'}"
settings = "s.js"
checks = "checks"
''')
        cfg, origin = config.load(self.psd, ucfg)
        self.assertEqual(cfg["settings"], str(self.root / "proj" / "s.js"))
        self.assertEqual(cfg["checks"], str(self.root / "proj" / "checks"))  # deepest project wins
        self.assertEqual(cfg["tbs"], "tbs")  # a command stays a command
        self.assertIn("project", origin["checks"])

    def test_project_file_wins(self):
        self.write("proj/annotald.toml", 'checks = "mychecks"\n')
        ucfg = self.write("cfg/config.toml", f'[[project]]\nfolder = "{self.root}"\nchecks = "x"\nmanifest = "m.toml"\n')
        cfg, _ = config.load(self.psd, ucfg)
        self.assertEqual(cfg["checks"], str(self.root / "proj" / "mychecks"))
        self.assertEqual(cfg["manifest"], str(self.root / "m.toml"))

    def test_lemmas_flag(self):
        ucfg = self.write("cfg/config.toml", f'[[project]]\nfolder = "{self.root}"\nlemmas = true\n')
        cfg, _ = config.load(self.psd, ucfg)
        self.assertIs(cfg["lemmas"], True)

    def test_split_word_marker_is_not_a_path(self):
        self.write("corpus/annotald.toml", 'split_word_marker = "$"\n')
        psd = self.write("corpus/a.psd", "")
        cfg, _ = config.load(psd, self.root / "none.toml")
        self.assertEqual(cfg["split_word_marker"], "$")

    def test_nothing(self):
        cfg, _ = config.load(self.psd, self.root / "none.toml")
        self.assertEqual(cfg, {})


if __name__ == "__main__":
    unittest.main()
