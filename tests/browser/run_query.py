"""Browser test for query mode: two copies of the fixture, a stand-in
Treebank Studio, headless Chrome/Edge. python3 tests/browser/run_query.py"""
import html, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "src"))
from run import browser  # noqa: E402
from annotald2.psd import canon, parse  # noqa: E402


def main():
    tmp = Path(tempfile.mkdtemp())
    data = tmp / "data"
    data.mkdir()
    for name in ("a.psd", "b.psd"):
        shutil.copy(HERE.parent / "fixtures" / "sample.psd", data / name)
    fake = f"{sys.executable} {HERE.parent / 'fixtures' / 'fake_tbs.py'} {ROOT / 'src'}"
    port = "8498"
    srv = subprocess.Popen([sys.executable, str(ROOT / "annotald2"), "--no-browser", "-p", port,
                            "-s", str(HERE.parent / "fixtures" / "settings.js"), "--tbs", fake,
                            "--query", "IP-MAT idoms @NP-SBJ", "--inject-js", str(HERE / "query_test.js"),
                            str(data)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        time.sleep(1.5)
        b = browser()
        profile = "C:\\Windows\\Temp\\annotald2-qtest" if b.endswith(".exe") else str(tmp / "profile")
        out = subprocess.run([b, "--headless=new", "--disable-gpu", "--no-first-run", "--user-data-dir=" + profile,
                              "--virtual-time-budget=10000", "--dump-dom", f"http://127.0.0.1:{port}/"],
                             capture_output=True, text=True, encoding="utf-8", timeout=120).stdout
    finally:
        srv.terminate()
    found = re.findall(r'<pre id="results">(.*?)</pre>', out, re.S)
    lines = html.unescape(found[-1]).split("\n") if found else ["FAIL no results (page error?)"]
    a = parse((data / "a.psd").read_text(encoding="utf-8"))
    b_ = (data / "b.psd").read_text(encoding="utf-8")
    orig = (HERE.parent / "fixtures" / "sample.psd").read_text(encoding="utf-8")
    check = lambda c, n: lines.append(("PASS " if c else "FAIL ") + n)
    check(len(a) == 5 and canon(a[0]).startswith("( (NP-SBJ"), "a.psd: the split-off subject is its own tree, in place")
    check("(ID TEST,.2)" in canon(a[1]) and "(ID TEST,.5)" in canon(a[4]), "a.psd: IDs renumbered after the split")
    check(b_ == orig.replace("(VBD left)", "(VBP left)"), "b.psd: only the edited word's tag changed, the rest byte for byte")
    print("\n".join(lines))
    fails = sum(l.startswith("FAIL") for l in lines)
    print(f"\n{len(lines) - fails} passed, {fails} failed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
