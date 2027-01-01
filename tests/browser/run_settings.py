"""Browser test for errors in settings files: the page says where, and what
came before the error works. python3 tests/browser/run_settings.py"""
import html, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
from run import browser  # noqa: E402

SHOW = """
const pre = document.createElement("pre");
pre.id = "results";
pre.textContent = JSON.stringify([A2.commands.size, document.getElementById("messages").textContent,
    (A2.commands.get("80") || {fn: {}}).fn.name, document.querySelectorAll("#sn0 .lowpunct").length,
    document.querySelectorAll("#sn0 .loneindex").length]);
document.body.appendChild(pre);
"""


def main():
    import json
    tmp = Path(tempfile.mkdtemp())
    shutil.copy(HERE.parent / "fixtures" / "sample.psd", tmp / "a.psd")
    (tmp / "show.js").write_text(SHOW)
    (tmp / "one.js").write_text("// ends with </script>\naddCommand({ keycode: 65 }, leafAfter);\n")
    (tmp / "two.js").write_text("\naddCommand({ keycode: 66 }, 'leafBefore');\naddCommand({ keycode: 67 }, noSuchFunction);\n")
    (tmp / "three.js").write_text("// a mistake\n\naddCommand({ keycode: 65 }, leafAfter;\n")
    b = browser()
    fails = 0

    (tmp / "p.js").write_text("addCommand({ keycode: 80 }, leafAfter);\n")
    (tmp / "low.psd").write_text("( (IP-MAT (VB a) (NP-1 (N b) (, ,))))\n")

    def load(port, *files, psd="a.psd"):
        srv = subprocess.Popen([sys.executable, str(ROOT / "annotald2"), "--no-browser", "-p", str(port),
                                "--inject-js", str(tmp / "show.js"), *(x for f in files for x in ("-s", str(tmp / f))),
                                str(tmp / psd)], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        try:
            time.sleep(1.5)
            profile = f"C:\\Windows\\Temp\\annotald2-stest{port}" if b.endswith(".exe") else str(tmp / f"profile{port}")
            out = subprocess.run([b, "--headless=new", "--disable-gpu", "--no-first-run", "--user-data-dir=" + profile,
                                  "--virtual-time-budget=5000", "--dump-dom", f"http://127.0.0.1:{port}/"],
                                 capture_output=True, text=True, encoding="utf-8", timeout=120).stdout
        finally:
            srv.terminate()
            srv.wait()
        found = re.findall(r'<pre id="results">(.*?)</pre>', out, re.S)
        return json.loads(html.unescape(found[-1])) if found else [None, "no results (page error?)", None, None, None]

    def check(ok, name, got):
        nonlocal fails
        fails += not ok
        print(("PASS " if ok else "FAIL ") + name + ("" if ok else f": {got}"))

    keys, text, p, _, _ = load(8511, "one.js")
    check(keys == 2 and "Error" not in text, "</script> in a comment does not end the settings", (keys, text))
    check(p == "pushHigh", "p pushes high, also with settings that do not say so", p)
    keys, text, p, _, _ = load(8512, "one.js", "two.js")
    check(keys == 2, "the keys before the error work", keys)
    check("two.js, line 3): ReferenceError: noSuchFunction" in text, "an unknown function: file and line", text)
    check('key 66: "leafBefore" is not a function' in text, "a command that is not a function", text)
    keys, text, p, _, _ = load(8513, "one.js", "three.js")
    check("three.js, line 3): SyntaxError" in text, "a syntax error: file and line", text)
    _, _, p, low, lone = load(8514, "p.js", psd="low.psd")
    check(p == "leafAfter", "settings that use p keep it", p)
    check((low, lone) == (1, 1), "low punctuation and a lone index are marked", (low, lone))
    for port, value, want in ((8515, "false", (0, 0)), (8516, '["indexes"]', (0, 1)), (8517, '["punctuation"]', (1, 0))):
        (tmp / "annotald.toml").write_text(f"format_checks = {value}\n")
        _, _, _, low, lone = load(port, "p.js", psd="low.psd")
        check((low, lone) == want, f"format_checks = {value}", (low, lone))
    print(f"\n{11 - fails} passed, {fails} failed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
