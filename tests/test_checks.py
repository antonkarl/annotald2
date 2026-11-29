import sys
import unittest
from pathlib import Path

from annotald2.checks import Checker, find_checks_dir, load_checks, tbs_command

HERE = Path(__file__).parent
FIXTURES = HERE / "fixtures"


class CheckerTest(unittest.TestCase):
    def test_load_checks(self):
        checks = load_checks(FIXTURES / "checks")
        self.assertEqual([(c["name"], c["description"]) for c in checks],
                         [("two-subjects", "Two subjects in one clause")])

    def test_find_checks_dir(self):
        self.assertEqual(find_checks_dir(None, FIXTURES / "sample.psd", None), FIXTURES / "checks")
        self.assertIsNone(find_checks_dir(None, HERE / "test_checks.py", None))

    def test_runs_worker_and_restarts_it(self):
        cmd = [sys.executable, str(FIXTURES / "fake_tbs.py"), str(HERE.parent / "src")]
        c = Checker(FIXTURES / "checks", cmd)
        self.assertIsNone(c.status)
        text = (FIXTURES / "sample.psd").read_text(encoding="utf-8")
        res = c.run(text)
        self.assertEqual({h["tree"] for h in res["hits"]}, {0, 2})
        self.assertEqual(res["checks"][0]["name"], "two-subjects")
        c.proc.kill()
        c.proc.wait()
        res = c.run(text)  # restarted
        self.assertEqual(len(res["hits"]), 2)
        c.close()

    def test_off_without_tbs(self):
        self.assertIn("not found", Checker(FIXTURES / "checks", None).status)
        self.assertEqual(Checker(None, ["x"]).status, "no checks folder")

    def test_tbs_command_from_folder(self):
        self.assertEqual(tbs_command(str(HERE))[:3], ["uv", "run", "--quiet"])


if __name__ == "__main__":
    unittest.main()
