"""Browser test for a .txt file with word=lemma, split words zu@ @m and labels
in small letters. python3 tests/browser/run_lemmas.py"""
import html, re, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
from run import browser  # noqa: E402

SRC = """( (IP-MAT-o (NP-SBJ (PRO^N^SG er=er))
\t    (VBPI^3^SG gat=gan)
\t    (PP (P zu@=ze)
\t\t(NP (D^D^SG @m=der) (N^D^SG boum-gart=boum-garte)))
\t    (PP (P zum=ze)
\t\t(NP (N^D^SG hus=hus)))
\t    (. .=.))
  (ID 1300_X.,1))
"""
TEST = r"""
const lines = [];
const ok = (c, name, got) => lines.push((c ? "PASS " : "FAIL ") + name + (c ? "" : ": " + got));
const find = (f) => { let r; Model.walk(A2.tokens[0], (n) => { if (!r && f(n)) r = n; }); return r; };
const byText = (t) => find((n) => n.text === t);
const enter = (el) => el.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
(async () => {
    try {
        const msgs = document.getElementById("messages").textContent;
        ok(msgs.includes("word=lemma) and words split with '@'"), "the page says what was detected", msgs);
        const w = A2.elOfUid.get(byText("boum-gart=boum-garte").uid).querySelector(".lemma");
        ok(w && w.textContent === "=boum-garte", "the lemma is what follows '='", w && w.textContent);
        ok(sentenceText(A2.tokens[0]) === "er gat zum boum-gart zum hus.", "the sentence, split words joined", sentenceText(A2.tokens[0]));
        const ip = find((n) => n.label === "IP-MAT-o");
        select(ip); editNode(); enter(document.querySelector(".edit-label"));
        ok(ip.label === "IP-MAT-o", "a label is not changed by looking at it", ip.label);
        select(ip); editNode(); document.querySelector(".edit-label").value = "ip-sub-o"; enter(document.querySelector(".edit-label"));
        ok(ip.label === "IP-SUB-o", "small letters stay where the trees have them", ip.label);
        const gat = byText("gat=gan");
        select(gat); editNode(); document.querySelector(".edit-lemma").value = "gên"; enter(document.querySelector(".edit-lemma"));
        ok(byText("gat=gên") && !byText("gat=gan"), "the lemma is edited, the word is not", Model.toBrackets(A2.tokens[0]));
        select(byText("hus=hus")); editNode(); document.querySelector(".edit-lemma").value = "a=b"; enter(document.querySelector(".edit-lemma"));
        ok(byText("hus=hus"), "a lemma that would change the word is refused", Model.toBrackets(A2.tokens[0]));
        select(byText("zum=ze")); splitWord();
        const box = document.getElementById("dialogBack");
        const [word, a, b] = box.querySelectorAll("input");
        ok(word.value === "zum", "splitting shows the word without its lemma", word.value);
        word.value = "zu@m"; b.value = "der";
        box.querySelector(".dialogButtons button").click();
        ok(byText("zu@=ze") && byText("@m=der") && !byText("zum=ze"), "each part has its lemma", Model.toBrackets(A2.tokens[0]));
        await save();
    } catch (e) { lines.push("FAIL " + e.stack); }
    const pre = document.createElement("pre");
    pre.id = "results";
    pre.textContent = lines.join("\n");
    document.body.appendChild(pre);
})();
"""


# words split with $: what is typed in the dialog is still @
DOLLAR = """( (IP-MAT (NP-SBJ (PRO-N hann-hann)) (VBDI sá-sjá) (NP-OB1 (N-A mál$-mál) (D-A $ið-hinn)) (NP-OB2 (N-A húsið-hús)))
  (ID X,.1))
"""
DOLLAR_TEST = TEST[:TEST.index("        const msgs")] + r"""
        select(byText("húsið-hús")); splitWord();
        const box = document.getElementById("dialogBack");
        const [word, a, b] = box.querySelectorAll("input");
        word.value = "hús@ið"; b.value = "hinn";
        box.querySelector(".dialogButtons button").click();
        ok(byText("hús$-hús") && byText("$ið-hinn"), "split with the symbol of the file", Model.toBrackets(A2.tokens[0]));
        ok(sentenceText(A2.tokens[0]) === "hann sá málið húsið", "both split words are joined in the sentence", sentenceText(A2.tokens[0]));
        await save();
""" + TEST[TEST.index("    } catch (e)"):]


def run(src, test, name, port, good):
    tmp = Path(tempfile.mkdtemp())
    f = tmp / name
    f.write_text(src, encoding="utf-8")
    (tmp / "test.js").write_text(test, encoding="utf-8")
    srv = subprocess.Popen([sys.executable, str(ROOT / "annotald2"), "--no-browser", "-p", port, "--inject-js",
                            str(tmp / "test.js"), str(f)], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        time.sleep(1.5)
        b = browser()
        profile = "C:\\Windows\\Temp\\annotald2-ltest" + port if b.endswith(".exe") else str(tmp / "profile")
        out = subprocess.run([b, "--headless=new", "--disable-gpu", "--no-first-run", "--user-data-dir=" + profile,
                              "--virtual-time-budget=10000", "--dump-dom", f"http://127.0.0.1:{port}/"],
                             capture_output=True, text=True, encoding="utf-8", timeout=120).stdout
    finally:
        srv.terminate()
    found = re.findall(r'<pre id="results">(.*?)</pre>', out, re.S)
    lines = html.unescape(found[-1]).split("\n") if found else ["FAIL no results (page error?)"]
    saved = f.read_text(encoding="utf-8")
    flat = re.sub(r"\s+", " ", saved)
    lines.append("PASS the file is saved" if all(x in flat for x in good) else "FAIL saved: " + saved)
    return lines


def main():
    lines = run(SRC, TEST, "1300_x.ver0_8.txt", "8521", ["(IP-SUB-o ", "(VBPI^3^SG gat=gên)", "(P zu@=ze) (P @m=der)"])
    lines += run(DOLLAR, DOLLAR_TEST, "x.psd", "8522", ["(N-A hús$-hús) (N-A $ið-hinn)"])
    print("\n".join(lines))
    fails = sum(x.startswith("FAIL") for x in lines)
    print(f"\n{len(lines) - fails} passed, {fails} failed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
