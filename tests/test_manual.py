"""The manual (packaging/annotald-manual.html) describes everything a user can
set: every option, config key, settings variable and command a key can have."""
import re
import subprocess
import sys
import unittest
from pathlib import Path

from annotald2 import config, formatcheck

ROOT = Path(__file__).resolve().parents[1]
MANUAL = (ROOT / "packaging" / "annotald-manual.html").read_text(encoding="utf-8")
STATIC = ROOT / "src" / "annotald2"


class ManualTest(unittest.TestCase):
    def has(self, text):
        self.assertTrue(text in MANUAL, f"not in the manual: {text}")

    def test_options_are_current(self):
        r = subprocess.run([sys.executable, str(ROOT / "tools" / "manual_options.py"), "--check"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_config_keys(self):
        for key in config.KEYS:
            if key == "tips":  # corpus tips are experimental and off
                continue
            self.has(f"<td><code>{key}</code></td>")

    def test_format_check_kinds(self):
        for kind in formatcheck.KINDS:
            self.has(f"<tr><td><code>{kind}</code></td>")

    def test_settings_variables(self):
        js = (STATIC / "static" / "annotald.js").read_text(encoding="utf-8")
        names = re.findall(r"^var (\w+)", js, re.M)
        self.assertIn("extensions", names)
        for name in names:
            if name != "logDetail":  # for finding faults, not for users
                self.has(f"<code>{name}</code>")

    def test_commands_and_keys(self):
        defaults = (STATIC / "default_settings.js").read_text(encoding="utf-8")
        bound = re.findall(r"addCommand\(\{[^}]*\}, (\w+)", defaults)
        self.assertGreater(len(bound), 20)
        for fn in {*bound, "nextQueryMatch", "toggleContext"}:
            self.assertRegex(MANUAL, rf"<code>{fn}[<,]", f"not in the manual: {fn}")
        # every key of the default settings has its row in the key table
        for key in re.findall(r"addCommand\(\{[^}]*\}, \w+(?:, [^;]*)?\); // ([^\s:]+)", defaults):
            self.has(f"<kbd>{key}</kbd>")
        for fn in ("addConMenuGroup", "addConMenu", "addConLeafBefore", "addConLeafAfter", "styleTag", "styleTags",
                   "styleDashTag", "addStyle", "basesAndDashes"):
            self.has(fn)

    def test_key_finder(self):
        # the box in the settings section that tells a key's code
        for part in ('id="keybox"', 'id="keyline"', "e.keyCode", "addCommand({ "):
            self.has(part)

    def test_links_inside(self):
        ids = set(re.findall(r'id="([^"]+)"', MANUAL))
        for target in re.findall(r'href="#([^"]+)"', MANUAL):
            self.assertIn(target, ids)


if __name__ == "__main__":
    unittest.main()
