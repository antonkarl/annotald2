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


# words split with $: what is typed in the dialog is still @; and joining
DOLLAR = """( (IP-MAT (NP-SBJ (PRO-N hann-hann)) (VBDI sá-sjá) (NP-OB1 (N-A mál$-mál) (D-A $ið-hinn)) (NP-OB2 (N-A húsið-hús)))
  (ID X,.1))

( (IP-MAT (VBPI kveð$-kveða) (NP-SBJ (PRO-N $k-ég)) (ADVP (ADV þar$-þar)) (CP-REL (WADVP-5 0) (C $s-er) (N-A x$-x) (D-A-3 $i-hinn)) (NP-3 (N-N orð-orð)) (, ,$-,) (N-N $q-q) (N-A y@-y) (D-A @i-hinn))
  (ID X,.2))

( (IP-MAT (PP (P inn$-inn) (NP (ADV $an$-an) (N-D $húss-hús))) (N-N endir$-endir))
  (ID X,.3))

( (IP-MAT (D-N $inn-hinn) (VBDI kom-koma) (N-N bók$) (D-N $in))
  (ID X,.4))
"""
DOLLAR_TEST = TEST[:TEST.index("        const msgs")] + r"""
        select(byText("húsið-hús")); splitWord();
        const box = document.getElementById("dialogBack");
        const [word, a, b] = box.querySelectorAll("input");
        word.value = "hús@ið"; b.value = "hinn";
        box.querySelector(".dialogButtons button").click();
        ok(byText("hús$-hús") && byText("$ið-hinn"), "split with the symbol of the file", Model.toBrackets(A2.tokens[0]));
        ok(sentenceText(A2.tokens[0]) === "hann sá málið húsið", "both split words are joined in the sentence", sentenceText(A2.tokens[0]));

        // the same key with the two parts selected joins them
        const all = () => A2.tokens.map(Model.toBrackets).join("\\n");
        const leaf = (i, t) => Model.leaves(A2.tokens[i]).find((n) => n.text === t);
        const press = (...nodes) => {
            clearSelection();
            nodes.forEach(selectNode);
            document.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, keyCode: 50, shiftKey: true }));
        };
        const answer = (lemma, button) => {
            const d = document.getElementById("dialogBack");
            const i = d.querySelector("input"), was = i.value;
            if (lemma !== undefined) i.value = lemma;
            d.querySelectorAll(".dialogButtons button")[button || 0].click();
            return was;
        };
        const s0 = all();
        press(leaf(0, "mál$-mál"), leaf(0, "$ið-hinn"));
        ok(A2.dialogOpen && all() === s0, "joining asks for the lemma first", all());
        answer(undefined, 1);
        ok(all() === s0 && !A2.dialogOpen, "cancelled: nothing changed", all());
        press(leaf(0, "$ið-hinn"), leaf(0, "mál$-mál")); // in the other order
        const was = answer("a b");
        ok(all() === s0 && A2.dialogOpen, "a lemma with a space is refused", all());
        answer("máll");
        ok(was === "mál" && leaf(0, "málið-máll").label === "N-A" && Model.words(A2.tokens[0]).join(" ") === "hann-hann sá-sjá málið-máll hús$-hús $ið-hinn", "joined: the first part's label, its lemma suggested, the lemma typed", was + all());
        ok(sentenceText(A2.tokens[0]) === "hann sá málið húsið", "the sentence is the same", sentenceText(A2.tokens[0]));
        ok(A2.start === leaf(0, "málið-máll") && !A2.end, "the joined word is selected", "no");
        const s1 = all();
        undo();
        ok(all() === s0, "undo", all());
        redo();
        ok(all() === s1, "redo", all());
        const refused = (i, x, j, y, why) => {
            const before = all(), steps = A2.undoStack.length;
            document.getElementById("messages").textContent = "";
            press(leaf(i, x), leaf(j, y));
            const said = document.getElementById("messages").textContent;
            ok(all() === before && A2.undoStack.length === steps && !A2.dialogOpen && said.includes(why), "refused: " + why, said.slice(0, 300));
        };
        refused(1, "kveð$-kveða", 1, "$k-ég", "would leave NP-SBJ empty");
        refused(1, "þar$-þar", 1, "$s-er", "something between");
        refused(1, "x$-x", 1, "$i-hinn", "has an index");
        refused(1, ",$-,", 1, "$q-q", "punctuation label");
        refused(1, "y@-y", 1, "@i-hinn", "not the two parts");
        refused(1, "orð-orð", 1, "$q-q", "not the two parts");
        refused(2, "endir$-endir", 3, "$inn-hinn", "different trees");
        // in three parts, from another phrase
        press(leaf(2, "inn$-inn"), leaf(2, "$an$-an"));
        answer();
        ok(leaf(2, "innan$-inn") && sentenceText(A2.tokens[2]).startsWith("innanhúss"), "the first two of three parts", all());
        refused(2, "innan$-inn", 2, "$húss-hús", "would leave NP empty");
        press(leaf(3, "bók$"), leaf(3, "$in"));
        ok(leaf(3, "bókin") && !A2.dialogOpen, "words without lemmas are joined at once", all());
        await save();
""" + TEST[TEST.index("    } catch (e)"):]



# a part of a split word split again, as in 1.x: the dialog shows it without
# its marks, which stay on the outer ends; any two neighbouring parts join
AGAIN = """( (IP-MAT (NP-SBJ (PRO er)) (VBD ging) (PP (P zu@) (N @markt)) (. .))
  (ID A,1))
"""
AGAIN_TEST = TEST[:TEST.index("        const msgs")] + r"""
        const all = () => A2.tokens.map(Model.toBrackets).join("\\n");
        const leaf = (t) => Model.leaves(A2.tokens[0]).find((n) => n.text === t);
        const split = (t, typed) => {
            clearSelection(); select(leaf(t)); splitWord();
            const d = document.getElementById("dialogBack");
            const i = d.querySelector("input"), shown = i.value;
            i.value = typed;
            d.querySelector(".dialogButtons button").click();
            return shown;
        };
        const press = (x, y) => {
            clearSelection(); selectNode(leaf(x)); selectNode(leaf(y));
            document.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, keyCode: 50, shiftKey: true }));
        };
        const parts = () => Model.leaves(A2.tokens[0]).filter((n) => n.label !== "ID").map((n) => n.text).join(" ");
        let shown = split("@markt", "mar@kt");
        ok(shown === "markt" && parts() === "er ging zu@ @mar@ @kt .", "the last part, shown without its @, split again", shown + " | " + parts());
        shown = split("@mar@", "m@ar");
        ok(shown === "mar" && parts() === "er ging zu@ @m@ @ar@ @kt .", "a middle part split again: four parts", shown + " | " + parts());
        shown = split("zu@", "z@u");
        ok(shown === "zu" && parts() === "er ging z@ @u@ @m@ @ar@ @kt .", "the first part split again: five parts", shown + " | " + parts());
        ok(sentenceText(A2.tokens[0]) === "er ging zumarkt.", "the sentence has the word whole", sentenceText(A2.tokens[0]));
        const s5 = all();
        clearSelection(); select(leaf("@ar@")); splitWord();
        const d = document.getElementById("dialogBack");
        d.querySelector("input").value = "a@r@";
        d.querySelector(".dialogButtons button").click();
        ok(all() === s5, "two @ at once are refused", all());
        if (A2.dialogOpen) d.querySelectorAll(".dialogButtons button")[1].click();
        for (const typed of ["@ar", "ar@"]) {
            clearSelection(); select(leaf("@ar@")); splitWord();
            const e = document.getElementById("dialogBack");
            e.querySelector("input").value = typed;
            e.querySelector(".dialogButtons button").click();
            ok(all() === s5, "an @ at the edge of the part is refused: " + typed, all());
            if (A2.dialogOpen) e.querySelectorAll(".dialogButtons button")[1].click();
        }
        press("@m@", "@ar@");
        ok(parts() === "er ging z@ @u@ @mar@ @kt .", "two middle parts joined", parts());
        press("@mar@", "@kt");
        ok(parts() === "er ging z@ @u@ @markt .", "a middle part and the last joined", parts());
        press("z@", "@u@");
        ok(parts() === "er ging zu@ @markt .", "the first part and a middle one joined", parts());
        press("zu@", "@markt");
        ok(parts() === "er ging zumarkt .", "the last two parts make the word", parts());
        ok(sentenceText(A2.tokens[0]) === "er ging zumarkt.", "the sentence is the same", sentenceText(A2.tokens[0]));
        for (let k = 0; k < 4; k++) undo();
        ok(all() === s5, "undo the joins", all());
        await save();
""" + TEST[TEST.index("    } catch (e)"):]

AGAIN_DOLLAR = """( (IP-MAT (NP-SBJ (N-N hús$-hús) (D-N $ið-hinn)) (VBDI brann-brenna))
  (ID X,.1))
"""
AGAIN_DOLLAR_TEST = TEST[:TEST.index("        const msgs")] + r"""
        const leaf = (t) => Model.leaves(A2.tokens[0]).find((n) => n.text === t);
        clearSelection(); select(leaf("$ið-hinn")); splitWord();
        const d = document.getElementById("dialogBack");
        const [word, a, b] = d.querySelectorAll("input");
        ok(word.value === "ið" && a.value === "hinn" && b.value === "hinn", "shown without its $ and its lemma, the lemma offered for both", word.value + " " + a.value + " " + b.value);
        word.value = "i@ð";
        d.querySelector(".dialogButtons button").click();
        ok(leaf("$i$-hinn") && leaf("$ð-hinn"), "the second part split again, with the file's $", Model.toBrackets(A2.tokens[0]));
        ok(sentenceText(A2.tokens[0]) === "húsið brann", "the sentence has the word whole", sentenceText(A2.tokens[0]));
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
    lines += run(AGAIN, AGAIN_TEST, "again.psd", "8523", ["(P z@) (P @u@) (N @m@) (N @ar@) (N @kt)"])
    lines += run(AGAIN_DOLLAR, AGAIN_DOLLAR_TEST, "again2.psd", "8524", ["(N-N hús$-hús) (D-N $i$-hinn) (D-N $ð-hinn)"])
    lines += run(DOLLAR, DOLLAR_TEST, "x.psd", "8522", ["(N-A hús$-hús) (N-A $ið-hinn)", "(N-A málið-máll)", "(P innan$-inn) (NP (N-D $húss-hús))", "(N-N bókin)"])
    print("\n".join(lines))
    fails = sum(x.startswith("FAIL") for x in lines)
    print(f"\n{len(lines) - fails} passed, {fails} failed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
