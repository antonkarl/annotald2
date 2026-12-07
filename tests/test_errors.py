"""Bad input when starting Annotald: a message that says what is wrong, never
a Python traceback."""
import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from annotald2 import cli, errors
from annotald2.checks import Checker
from annotald2.server import Document, serve, settings_lines, settings_js

TREE = "( (IP-MAT (NP-SBJ (PRO he)) (VBD left)))\n"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.psd = self.write("a.psd", TREE)
        env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.dir / "config")})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ANNOTALD_TBS", None)

    def write(self, name, content):
        p = self.dir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return p

    @property
    def log(self):
        return self.dir / "config" / "annotald2" / "error.log"


class StartTest(Base):
    def start(self, *args):
        """Start Annotald without serving: (exit code, what it printed)."""
        out = io.StringIO()
        server = mock.Mock(server_address=("127.0.0.1", 1))
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(cli, "serve", return_value=server):
            try:
                code = cli.main(["--no-browser", *map(str, args)])
            except SystemExit as e:
                code = e.code
        self.assertNotIn("Traceback", out.getvalue())
        return code, out.getvalue()

    def refused(self, *args):
        code, out = self.start(*args)
        self.assertNotEqual(code, 0, out)
        self.assertNotIn("Unexpected", out)
        self.assertFalse(self.log.exists())
        return out

    def test_good_start(self):
        code, out = self.start(self.psd)
        self.assertEqual(code, 0)
        self.assertNotIn("warning", out)

    def test_port(self):
        for port in ("99999", "-5", "abc"):
            self.assertIn("0 to 65535", self.refused("-p", port, self.psd))

    def test_empty_query(self):
        for q in ("", "  "):
            self.assertIn("the query is empty", self.refused("-q", q, self.psd))

    def test_query_file_not_utf8(self):
        q = self.write("q.pacql", "# one\n# þ\nA idoms B\n".encode("latin-1"))
        self.assertIn("q.pacql is not in UTF-8 (line 2)", self.refused("-q", q, self.psd))

    def test_query_file_with_byte_order_mark(self):
        q = self.write("q.pacql", "A idoms B\r\n".encode("utf-8-sig"))
        self.assertEqual(cli.read_query(str(q))[1], "A idoms B\n")

    def test_settings_not_utf8(self):
        s = self.write("s.js", "// þ\n".encode("latin-1"))
        self.assertIn("s.js is not in UTF-8", self.refused("-s", s, self.psd))

    def test_tbs_command(self):
        self.assertIn("no closing quotation", self.refused("--tbs", "x 'y", self.psd))

    def test_checks_on_the_command_line(self):
        (self.dir / "none").mkdir()
        self.assertIn("no such folder", self.refused("--checks", self.dir / "nothere", self.psd))
        self.assertIn("not a folder", self.refused("--checks", self.psd, self.psd))
        self.assertIn("no .pacql files", self.refused("--checks", self.dir / "none", self.psd))

    def test_manifest_on_the_command_line(self):
        self.assertIn("no such manifest", self.refused("--manifest", self.dir / "nothere", self.psd))
        self.assertIn("has an error", self.refused("--manifest", self.psd, self.psd))

    def test_checks_in_a_config_file(self):
        self.write("annotald.toml", 'checks = "nothere"\n')
        code, out = self.start("--tbs", "tbs", self.psd)
        self.assertEqual(code, 0)
        self.assertIn("(off: no such folder", out)

    def test_unknown_key(self):
        self.write("annotald.toml", 'setings = "s.js"\n')
        code, out = self.start(self.psd)
        self.assertEqual(code, 0)
        self.assertIn("unknown key 'setings'", out)
        self.assertIn("did you mean 'settings'?", out)

    def test_config_error_names_the_file(self):
        self.write("annotald.toml", "settings = s.js\n")
        self.assertIn("annotald.toml has an error", self.refused(self.psd))

    def test_user_config(self):
        self.write("config/annotald2/config.toml", f"[project]\nfolder = '{self.dir}'\nlemmas = true\n")
        self.assertIn("lemmas from", self.start(self.psd)[1])
        self.write("config/annotald2/config.toml", "[[project]]\nfoldr = 'x'\n")
        out = self.start(self.psd)[1]
        self.assertIn("did you mean 'folder'?", out)
        self.assertIn("without a folder", out)
        self.write("config/annotald2/config.toml", "project = 3\n")
        self.assertIn("[[project]]", self.refused(self.psd))

    def test_file_that_cannot_be_read(self):
        with mock.patch("annotald2.server.read_text", side_effect=PermissionError(13, "Permission denied")):
            self.assertIn("a.psd: Permission denied", self.refused(self.psd))
            self.assertIn("a.psd: Permission denied", self.refused("-q", "A idoms B", self.psd))

    def test_too_deep(self):
        n = 100_000
        deep = self.write("deep.psd", "( " + "(A " * n + "(N x)" + ")" * (n + 1) + "\n")
        self.assertIn("too many levels", self.refused(deep))

    def test_unexpected_error(self):
        with mock.patch.object(cli, "Document", side_effect=KeyError("oops")):
            code, out = self.start(self.psd)
        self.assertEqual(code, 1)
        self.assertIn("Unexpected error: KeyError: 'oops'", out)
        self.assertIn(str(self.log), out)
        self.assertIn("Traceback", self.log.read_text(encoding="utf-8"))

    def test_log_stays_small(self):
        for _ in range(3):
            errors._write_log("x" * errors.LOG_SIZE)
        self.assertEqual(len(self.log.read_text()), errors.LOG_SIZE)


class ServerTest(Base):
    def open(self, doc):
        httpd = serve(doc, "127.0.0.1", 0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        self.url = f"http://127.0.0.1:{httpd.server_address[1]}/"

    def get(self, path="", data=None):
        try:
            with contextlib.redirect_stderr(io.StringIO()), \
                    urllib.request.urlopen(self.url + path, data=data, timeout=10) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode("utf-8")

    def test_file_broken_on_disk(self):
        self.open(Document(self.psd, None))
        self.psd.write_text("( (IP (N x)\n")
        code, text = self.get()
        self.assertEqual(code, 500)
        self.assertIn("unbalanced", text)
        self.psd.write_text(TREE + TREE)
        self.assertEqual(self.get()[0], 200)

    def test_settings_broken_later(self):
        s = self.write("s.js", "var a = 1;\n")
        self.open(Document(self.psd, [s]))
        self.assertEqual(self.get()[0], 200)
        s.write_bytes(b"// \xfe\n")
        code, text = self.get()
        self.assertEqual(code, 500)
        self.assertIn("not in UTF-8", text)

    def test_unexpected_error_when_saving(self):
        doc = Document(self.psd, None)
        self.open(doc)
        with mock.patch.object(doc, "render", side_effect=KeyError("oops")):
            code, text = self.get("doSave", b"trees=( (X y))")
        self.assertEqual(code, 500)
        self.assertTrue(text.startswith("NOT SAVED"))
        self.assertTrue(self.log.exists())
        self.assertEqual(self.psd.read_text(), TREE)

    def test_unreadable_check_is_reported(self):
        good = self.write("checks/good.pacql", "A idoms B\n").parent
        self.write("checks/bad.pacql", "# þ\n".encode("latin-1"))
        worker = mock.Mock(manifest=None)
        worker.request.return_value = {"hits": [], "errors": {}}
        res = Checker(good, ["tbs"], None, worker).run(TREE)
        self.assertEqual([c["name"] for c in res["checks"]], ["good"])
        self.assertIn("not in UTF-8", res["errors"]["bad"])

    def test_unexpected_error_in_the_checks(self):
        doc = Document(self.psd, None)
        doc.checker = mock.Mock(status=None)
        doc.checker.run.side_effect = KeyError("oops")
        self.open(doc)
        code, text = self.get("check", b"trees=")
        self.assertEqual(code, 200)
        self.assertIn("Unexpected error", json.loads(text)["disabled"])

    def test_settings_in_the_page(self):
        a = self.write("a.js", "// </script> here\nvar a = 1;\n")
        b = self.write("b.js", "var second = 2;\n")
        page = Document(self.psd, [a, b]).page()
        lines = page.split("\n")
        start = dict(settings_lines(settings_js([a, b])))
        # line 2 of a.js and line 1 of b.js, counted from 1 in the page
        self.assertEqual(lines[start[str(a)] + 2 - 1], "var a = 1;")
        self.assertEqual(lines[start[str(b)] + 1 - 1], "var second = 2;")
        self.assertNotIn("</script> here", page)


if __name__ == "__main__":
    unittest.main()
