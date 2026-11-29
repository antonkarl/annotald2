"""Browser test for pages, in normal and query mode, with a tiny page size.
python3 tests/browser/run_paging.py"""
import html, os, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
from run import browser  # noqa: E402


def run(args, port):
    env = dict(os.environ, ANNOTALD_PAGE_NODES="15")
    srv = subprocess.Popen([sys.executable, str(ROOT / "annotald2"), "--no-browser", "-p", port,
                            "-s", str(HERE.parent / "fixtures" / "settings.js"),
                            "--inject-js", str(HERE / "paging_test.js")] + args,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    try:
        time.sleep(1.5)
        b = browser()
        tmp = tempfile.mkdtemp()
        profile = f"C:\\Windows\\Temp\\annotald2-ptest{port}" if b.endswith(".exe") else tmp
        out = subprocess.run([b, "--headless=new", "--disable-gpu", "--no-first-run", "--user-data-dir=" + profile,
                              "--virtual-time-budget=20000", "--dump-dom", f"http://127.0.0.1:{port}/"],
                             capture_output=True, text=True, encoding="utf-8", timeout=120).stdout
    finally:
        srv.terminate()
    found = re.findall(r'<pre id="results">(.*?)</pre>', out, re.S)
    return html.unescape(found[-1]).split("\n") if found else ["FAIL no results (page error?)"]


def main():
    tmp = Path(tempfile.mkdtemp())
    psd = tmp / "sample.psd"
    shutil.copy(HERE.parent / "fixtures" / "sample.psd", psd)
    lines = run([str(psd)], "8471")
    text = psd.read_text(encoding="utf-8")
    lines.append(("PASS " if "(NP-X (D" in text and "(VBP ran)" in text else "FAIL ")
                 + "file mode: edits from two pages both saved")
    qdir = tmp / "q"
    qdir.mkdir()
    for n in ("a.psd", "b.psd"):
        shutil.copy(HERE.parent / "fixtures" / "sample.psd", qdir / n)
    fake = f"{sys.executable} {HERE.parent / 'fixtures' / 'fake_tbs.py'} {ROOT / 'src'}"
    lines += run(["--tbs", fake, "--query", "IP-MAT idoms @NP-SBJ", str(qdir)], "8472")
    print("\n".join(lines))
    fails = sum(l.startswith("FAIL") for l in lines)
    print(f"\n{len(lines) - fails} passed, {fails} failed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
