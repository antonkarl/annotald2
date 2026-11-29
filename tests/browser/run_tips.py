"""Browser test for the Tips panel. python3 tests/browser/run_tips.py"""
import html, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
from run import browser  # noqa: E402


def main():
    tmp = Path(tempfile.mkdtemp())
    psd = tmp / "sample.psd"
    shutil.copy(HERE.parent / "fixtures" / "sample.psd", psd)
    fake = f"{sys.executable} {HERE.parent / 'fixtures' / 'fake_tbs.py'} {ROOT / 'src'}"
    port = "8471"
    srv = subprocess.Popen([sys.executable, str(ROOT / "annotald2"), "--no-browser", "-p", port,
                            "-s", str(HERE.parent / "fixtures" / "settings.js"), "--tbs", fake,
                            "--checks", str(HERE.parent / "fixtures" / "checks"), "--lemmas",
                            "--inject-js", str(HERE / "tips_test.js"), str(psd)],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        time.sleep(1.5)
        b = browser()
        profile = "C:\\Windows\\Temp\\annotald2-tipstest" if b.endswith(".exe") else str(tmp / "profile")
        out = subprocess.run([b, "--headless=new", "--disable-gpu", "--no-first-run", "--user-data-dir=" + profile,
                              "--window-size=1400,900", "--virtual-time-budget=20000", "--dump-dom", f"http://127.0.0.1:{port}/"],
                             capture_output=True, text=True, encoding="utf-8", timeout=120).stdout
    finally:
        srv.terminate()
    found = re.findall(r'<pre id="results">(.*?)</pre>', out, re.S)
    lines = html.unescape(found[-1]).split("\n") if found else ["FAIL no results (page error?)"]
    print("\n".join(lines))
    fails = sum(l.startswith("FAIL") for l in lines)
    print(f"\n{len(lines) - fails} passed, {fails} failed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
