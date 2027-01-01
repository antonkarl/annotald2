"""Run the browser tests in headless Chrome or Edge.

    python3 tests/browser/run.py [path/to/browser]

Starts annotald2 on a copy of tests/fixtures/sample.psd, loads the page with
tests/browser/ui_test.js injected, and prints the PASS/FAIL lines.
"""
import os, re, shutil, subprocess, sys, tempfile, time, html
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
CANDIDATES = [
    "google-chrome", "chromium", "chromium-browser", "microsoft-edge",
    "/mnt/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "/mnt/c/Program Files/Google/Chrome/Application/chrome.exe",
]


def browser():
    if len(sys.argv) > 1:
        return sys.argv[1]
    for c in CANDIDATES:
        p = shutil.which(c) or (c if os.path.exists(c) else None)
        if p:
            return p
    sys.exit("no Chrome/Edge found; pass its path as an argument")


def main():
    sys.path.insert(0, str(ROOT / "src"))

    tmp = Path(tempfile.mkdtemp())
    psd = tmp / "sample.psd"
    shutil.copy(HERE.parent / "fixtures" / "sample.psd", psd)
    js = tmp / "ui_test.js"
    js.write_text("const FORMAT_CASES = " + (HERE.parent / "fixtures" / "format_cases.json").read_text(encoding="utf-8")
                  + ";\n" + (HERE / "ui_test.js").read_text(encoding="utf-8"), encoding="utf-8")
    port = "8499"
    srv = subprocess.Popen([sys.executable, str(ROOT / "annotald2"), "--no-browser", "-p", port,
                            "-s", str(HERE.parent / "fixtures" / "settings.js"),
                            "--inject-js", str(js), str(psd)],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        time.sleep(1)
        b = browser()
        profile = "C:\\Windows\\Temp\\annotald2-test" if b.endswith(".exe") else str(tmp / "profile")
        out = subprocess.run([b, "--headless=new", "--disable-gpu", "--no-first-run",
                              "--user-data-dir=" + profile, "--virtual-time-budget=10000",
                              "--dump-dom", f"http://127.0.0.1:{port}/"],
                             capture_output=True, text=True, encoding="utf-8", timeout=120).stdout
    finally:
        srv.terminate()
    found = re.findall(r'<pre id="results">(.*?)</pre>', out, re.S)
    lines = html.unescape(found[-1]).split("\n") if found else ["FAIL no results (page error?)"]
    orig = (HERE.parent / "fixtures" / "sample.psd").read_text(encoding="utf-8")
    lines.append(("PASS " if psd.read_text(encoding="utf-8") == orig else "FAIL ")
                 + "saved file equals the original, byte for byte")
    print("\n".join(lines))
    fails = sum(l.startswith("FAIL") for l in lines)
    print(f"\n{len(lines) - fails} passed, {fails} failed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
