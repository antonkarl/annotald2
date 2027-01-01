"""Browser test for --format-check: three files, one of them broken, on two
pages, in headless Chrome/Edge. python3 tests/browser/run_format.py"""
import html, os, re, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
from run import browser  # noqa: E402

GOOD = "( (IP-MAT (NP-SBJ (D the) (N cat))\n\t  (VBD sat)\n\t  (. .))\n  (ID %s,.%d))\n\n"
LOW = "( (IP-MAT (NP-SBJ (D the) (N dog) (, ,))\n\t  (NP-OB1 *T*-7)\n\t  (VBD sat))\n  (ID A,.2))\n\n"
NO_ID = "( (IP-MAT (NP-SBJ (D a) (N b))\n\t  (VBD c)))\n\n"


def main():
    tmp = Path(tempfile.mkdtemp())
    data = tmp / "data"
    data.mkdir()
    a = GOOD % ("A", 1) + LOW + GOOD % ("A", 3)
    b = GOOD % ("B", 1) + NO_ID + GOOD % ("B", 3)
    (data / "a.psd").write_text(a, encoding="utf-8")
    (data / "b.psd").write_text(b, encoding="utf-8")
    (data / "c.psd").write_text(GOOD % ("C", 1) + "( (IP-MAT (N a)\n  (ID C,.2))\n", encoding="utf-8")
    port = "8475"
    srv = subprocess.Popen([sys.executable, str(ROOT / "annotald2"), "--no-browser", "-p", port,
                            "-s", str(HERE.parent / "fixtures" / "settings.js"), "--format-check",
                            "--inject-js", str(HERE / "format_test.js"), str(data)],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           env={**os.environ, "ANNOTALD_PAGE_NODES": "8", "XDG_CONFIG_HOME": str(tmp)})
    try:
        time.sleep(1.5)
        br = browser()
        profile = "C:\\Windows\\Temp\\annotald2-ftest" if br.endswith(".exe") else str(tmp / "profile")
        out = subprocess.run([br, "--headless=new", "--disable-gpu", "--no-first-run", "--user-data-dir=" + profile,
                              "--virtual-time-budget=15000", "--dump-dom", f"http://127.0.0.1:{port}/"],
                             capture_output=True, text=True, encoding="utf-8", timeout=120).stdout
    finally:
        srv.terminate()
    found = re.findall(r'<pre id="results">(.*?)</pre>', out, re.S)
    lines = html.unescape(found[-1]).split("\n") if found else ["FAIL no results (page error?)"]
    check = lambda c, n: lines.append(("PASS " if c else "FAIL ") + n)
    saved = (data / "a.psd").read_text(encoding="utf-8")
    check(saved == a.replace("(N dog) (, ,))\n", "(N dog))\n\t  (, ,)\n"), "a.psd: only the comma moved")
    check((data / "b.psd").read_text(encoding="utf-8") == b, "b.psd: as it was")
    print("\n".join(lines))
    fails = sum(l.startswith("FAIL") for l in lines)
    print(f"\n{len(lines) - fails} passed, {fails} failed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
