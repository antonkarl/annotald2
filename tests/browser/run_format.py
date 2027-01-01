"""Browser tests for --format-check in headless Chrome/Edge: three files, one of
them broken, on two pages; and the Fix buttons. python3 tests/browser/run_format.py"""
import html, os, re, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
from run import browser  # noqa: E402

GOOD = "( (IP-MAT (NP-SBJ (D the) (N cat))\n\t  (VBD sat)\n\t  (. .))\n  (ID %s,.%d))\n\n"
LOW = "( (IP-MAT (NP-SBJ (D the) (N dog) (, ,))\n\t  (NP-OB1 *T*-7)\n\t  (VBD sat))\n  (ID A,.2))\n\n"
NO_ID = "( (IP-MAT (NP-SBJ (D a) (N b))\n\t  (VBD c)))\n\n"


BARE = "(IP-MAT (NP-SBJ (D a) (N d))\n\t(VBD e)\n\t(ID A,.6))\n\n"
RUNS = [
    ("format_test.js", "8475", "8", {
        "a.psd": GOOD % ("A", 1) + LOW + GOOD % ("A", 3),
        "b.psd": GOOD % ("B", 1) + NO_ID + GOOD % ("B", 3),
        "c.psd": GOOD % ("C", 1) + "( (IP-MAT (N a)\n  (ID C,.2))\n"}),
    ("format_fix_test.js", "8476", "50000", {
        "a.psd": GOOD % ("A", 1) + LOW.replace("(, ,)", "(, ,) (\" \")") + NO_ID + "( (IP-MAT (NP (N f) (ID A,.4))))\n\n"
                 + GOOD % ("A", 5) + BARE,
        # IDs of another kind, with what is around the number different from tree to tree
        "b.psd": "".join("( (IP (N a%d))\n  (ID B,x%d.%d))\n\n" % (i, i * 7, i) for i in (1, 2, 3))
                 + "( (IP (N a4)))\n\n" + "( (IP (N a5))\n  (ID B,x35.5))\n\n"}),
]
RUNS.append(("format_menu_test.js", "8477", "50000", {
    "a.psd": "( (IP (NP-1 (N a-a)) (NP (N b-b)) (NP-2 (N c-c)) (NP *T*-2))\n  (ID A,.1))\n\n"
             "( (IP (NP (N haf-haf) (D $ið-hinn)) (RP til$-til) (, ,-,))\n  (ID A,.2))\n\n"
             "( (IP (NP-3 (N d-d)) (NP-4 (N e-e)) (NP *T*-3-4) (NP *T*))\n  (ID A,.3))\n\n"
             "( (IP (NP (N mynda--mynd)))\n  (ID A,.4))\n\n" + "( (IP (N f$-f) (N $g-g) (N h-h))\n  (ID A,.5))\n\n" * 9}))

ID_A, ID_B = "( (IP (N w))\n  (ID A.,%s))\n\n", "( (IP (N w))\n  (ID B,x%d.%d))\n\n"
RUNS.append(("format_reid_test.js", "8479", "50000", {
    "a.psd": "".join(ID_A % x for x in ("1", "2a", "2b", "3")) + "( (IP (N w)))\n\n" + "".join(ID_A % x for x in "456"),
    "b.psd": "".join(ID_B % (7 * i, i) for i in (1, 2, 3)) + "( (IP (N w)))\n\n" + ID_B % (28, 4)
             + ID_B.replace("(N w)", "(NP-1 (N w))") % (35, 5) + ID_B % (42, 6)}))


def run(script, port, nodes, files):
    """(the lines of the page's test, the files afterwards)"""
    tmp = Path(tempfile.mkdtemp())
    data = tmp / "data"
    data.mkdir()
    for name, text in files.items():
        (data / name).write_text(text, encoding="utf-8")
    srv = subprocess.Popen([sys.executable, str(ROOT / "annotald2"), "--no-browser", "-p", port,
                            "-s", str(HERE.parent / "fixtures" / "settings.js"), "--format-check",
                            "--inject-js", str(HERE / script), str(data)],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           env={**os.environ, "ANNOTALD_PAGE_NODES": nodes, "XDG_CONFIG_HOME": str(tmp)})
    try:
        time.sleep(1.5)
        br = browser()
        profile = f"C:\\Windows\\Temp\\annotald2-ftest{port}" if br.endswith(".exe") else str(tmp / "profile")
        out = subprocess.run([br, "--headless=new", "--disable-gpu", "--no-first-run", "--user-data-dir=" + profile,
                              "--virtual-time-budget=15000", "--dump-dom", f"http://127.0.0.1:{port}/"],
                             capture_output=True, text=True, encoding="utf-8", timeout=120).stdout
    finally:
        srv.terminate()
    found = re.findall(r'<pre id="results">(.*?)</pre>', out, re.S)
    lines = html.unescape(found[-1]).split("\n") if found else [f"FAIL {script}: no results (page error?)"]
    return lines, {name: (data / name).read_text(encoding="utf-8") for name in files}


def main():
    with ThreadPoolExecutor() as pool:
        (lines, saved), (more, fixed), (menu, chosen), (reid, numbered) = pool.map(lambda r: run(*r), RUNS)
    lines += more + menu + reid
    check = lambda c, n: lines.append(("PASS " if c else "FAIL ") + n)
    a, b = RUNS[0][3]["a.psd"], RUNS[0][3]["b.psd"]
    check(saved["a.psd"] == a.replace("(N dog) (, ,))\n", "(N dog))\n\t  (, ,)\n"), "a.psd: only the comma moved")
    check(saved["b.psd"] == b, "b.psd: as it was")
    want = (RUNS[1][3]["a.psd"].replace('(N dog) (, ,) (" "))\n', '(N dog))\n\t  (, ,)\n\t  (" ")\n')
            .replace("(VBD c)))", "(VBD c))\n  (ID A,.3))")
            .replace("( (IP-MAT (NP (N f) (ID A,.4))))", "( (IP-MAT (NP (N f)))\n  (ID A,.4))")
            .replace(BARE, "( (IP-MAT (NP-SBJ (D a) (N d))\n\t  (VBD e))\n  (ID A,.6))\n\n"))
    check(fixed["a.psd"] == want, "a.psd: each tree corrected, the others as they were" + ("" if fixed["a.psd"] == want else ": " + fixed["a.psd"]))
    want = RUNS[1][3]["b.psd"].replace("( (IP (N a4)))", "( (IP (N a4))\n  (ID B,x28.4))")
    check(fixed["b.psd"] == want, "b.psd: the tree has the ID that was typed" + ("" if fixed["b.psd"] == want else ": " + fixed["b.psd"]))
    got = [re.findall(r"\(ID [^ ]*?[.,]*(\w+)\)", numbered[f]) for f in ("a.psd", "b.psd")]
    check(got == [["1", "2a", "2b", "3a", "3b", "4", "5", "6"], list("1234567")], f"the IDs in the files: {got}")
    for part in ("(NP (N b-b))", "(N haf$-haf)", "(RP til-til)", "(NP *T*-1)\n      (NP *T*-2)", "(N mynda-mynd)"):
        check(part in chosen["a.psd"], f"saved: {part}")
    print("\n".join(lines))
    fails = sum(l.startswith("FAIL") for l in lines)
    print(f"\n{len(lines) - fails} passed, {fails} failed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
