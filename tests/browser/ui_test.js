// Browser tests: injected into the page by run.py (annotald2 --inject-js).
// Drives the UI with synthetic mouse and key events and writes PASS/FAIL
// lines into a pre element with id "results".
(async () => {
    const R = [];
    const ok = (c, name) => R.push((c ? "PASS " : "FAIL ") + name);
    const all = () => { const o = []; A2.tokens.forEach((t) => Model.walk(t, (n) => o.push(n))); return o; };
    const find = (label, text) => all().find((n) => n.label === label && (text === undefined || n.text === text || (n.children[0] && n.children[0].text === text)));
    const el = (n) => A2.elOfUid.get(n.uid);
    const click = (n, o) => el(n).dispatchEvent(new MouseEvent("mousedown", Object.assign({ bubbles: true, button: 0 }, o || {})));
    const rclick = (n) => (n ? el(n) : document.getElementById("sn0")).dispatchEvent(new MouseEvent("mousedown", { bubbles: true, button: 2 }));
    const key = (code, o) => document.dispatchEvent(new KeyboardEvent("keydown", Object.assign({ bubbles: true, keyCode: code }, o || {})));
    const doc = () => A2.tokens.map(Model.toBrackets).join("\n");
    const original = doc();
    const step = (name, f) => { try { f(); } catch (e) { ok(false, name + " threw " + e); } };

    step("no Lemmas checkbox unless configured", () => {
        ok(document.getElementById("lemmatoggle").style.display === "none", "Lemmas checkbox hidden by default");
        ok(!document.body.classList.contains("hidelemmata"), "lemmas shown");
    });

    step("select + setLabel + undo", () => {
        const np = find("NP-SBJ", "דער");
        click(np);
        ok(A2.start === np, "click selects");
        key(87);
        ok(np.label === "NP-OB1", "w cycles NP-SBJ -> NP-OB1");
        key(90);
        ok(find("NP-SBJ", "דער") !== undefined, "z undoes");
        ok(doc() === original, "document back to original");
    });

    step("extensions", () => {
        key(32);
        let np = find("NP-SBJ", "דער");
        click(np);
        key(52);
        ok(np.label === "NP-SBJ-PRN", "4 adds -PRN: " + np.label);
        key(52);
        ok(np.label === "NP-SBJ", "4 again removes it");
        key(53);
        key(87);
        ok(np.label === "NP-SBJ", "a label not in the key's list (NP-SBJ-SPE) gives the list's first, as in 1.x: " + np.label);
        key(90); key(90); key(90); key(90);
        ok(doc() === original, "undo all");
        // NP-SBJ with the NP key gives NP, not NP-PRN-SBJ, NP-POS-SBJ ...
        np = find("NP-SBJ", "דער");
        key(32);
        click(np);
        const NPKEY = ["NP", "NP-PRN", "NP-POS", "NP-COM"]; // the 2 key's list (IcePaHC)
        setLabel(NPKEY);
        ok(np.label === "NP", "NP-SBJ, then 2: NP (" + np.label + ")");
        setLabel(NPKEY);
        ok(np.label === "NP-PRN", "2 again: the next in the list (" + np.label + ")");
        ok(cycleLabel("NP-SBJ-3", ["NP", "NP-PRN"]) === "NP-3" && cycleLabel("NP-PRN=2", ["NP", "NP-PRN"]) === "NP=2",
           "the index is kept: NP-SBJ-3 -> NP-3, NP-PRN=2 -> NP=2");
        key(90); key(90);
        ok(doc() === original, "undo");
    });

    step("makeNode + pruneNode", () => {
        key(32);
        click(find("HVP"));
        click(find("VBN"));
        key(88);
        const xp = A2.start;
        ok(xp && xp.label === "XP" && xp.children.length === 2, "x wraps two sisters in XP");
        key(68);
        ok(doc() === original, "d removes the XP again");
    });

    step("deleting a tree's top node splits it", () => {
        key(32);
        const n0 = A2.tokens.length;
        const top = all().find((n) => n.label === "IP-MAT" && Model.words(n).join(" ").startsWith("I saw"));
        const tok = Model.tokenOf(top);
        const i = A2.tokens.indexOf(tok);
        const kids = top.children.slice();
        click(top);
        key(68);
        ok(A2.tokens.length === n0 + kids.length - 1, "one tree per daughter: " + (A2.tokens.length - n0 + 1));
        ok(A2.tokens[i] === tok && tok.children[0] === kids[0] && tok.children.some(Model.isIdNode),
           "the first daughter keeps the tree's place and ID");
        ok(kids.slice(1).every((k, j) => A2.tokens[i + 1 + j].children[0] === k && A2.tokens[i + 1 + j].children.length === 1),
           "the others follow, each a tree of its own");
        ok(A2.start === kids[0], "the first daughter is selected");
        key(90);
        ok(doc() === original, "undo puts the tree back together");
        key(32);
    });

    step("ctrl-click", () => {
        key(32);
        const vbn = find("VBN");
        click(vbn, { ctrlKey: true });
        ok(vbn.parent.label === "XP" && vbn.parent.children.length === 1, "ctrl-click with nothing selected: XP over the node");
        key(90);
        key(32);
        const hvp = find("HVP");
        const ob = find("NP-OB1", undefined);
        click(hvp);
        click(ob, { ctrlKey: true });
        const xp = hvp.parent;
        ok(xp.label === "XP" && xp.children[0] === hvp && xp.children[xp.children.length - 1] === ob && xp.children.length === 3,
           "ctrl-click a sister with one node selected: XP from the first to the second, " + (xp.children.length) + " daughters");
        ok(A2.start === xp && !A2.end, "the new XP is selected");
        key(90);
        ok(doc() === original, "undo");
        key(32);
        click(find("HVP"));
        click(find("D", "דער"), { ctrlKey: true });
        ok(doc() === original, "not sisters: nothing made");
        key(32);
    });

    step("text-preserving moves", () => {
        key(32);
        click(find("PUNC", "."));
        rclick(find("NP-SBJ", "דער"));
        ok(doc() === original, "moving . into an earlier NP is refused");
        const before = A2.tokens.length;
        key(32);
        click(find("CONJ", "and"));
        rclick(null);
        ok(A2.tokens.length === before + 1, "first daughter moved to the file: tree split");
        const conjToken = A2.tokens.find((t) => t.children[0].label === "CONJ");
        ok(conjToken && conjToken.children.length === 1, "split-off token has no ID");
        click(find("CONJ", "and"));
        rclick(find("IP-MAT", undefined) && all().find((n) => n.label === "IP-MAT" && Model.words(n).join(" ") === "he ran ."));
        ok(A2.tokens.length === before, "moved back: trees merged");
        ok(doc() === original, "merged tree equals the original");
    });

    step("two sisters moved out to the file", () => {
        // two IP-MATs (or other sisters) moved out of their tree together
        // stayed in one wrapper; each must become a tree of its own
        key(32);
        const ip = all().find((n) => n.label === "IP-MAT" && Model.words(n).join(" ") === "and he ran .");
        const tok = Model.tokenOf(ip);
        const at = A2.tokens.indexOf(tok);
        const n0 = A2.tokens.length;
        const words0 = A2.tokens.flatMap(Model.words).join(" ");
        click(ip.children[0]);
        click(ip.children[1]); // CONJ and NP-SBJ, the first two daughters
        rclick(null);
        const t1 = A2.tokens[at], t2 = A2.tokens[at + 1];
        ok(A2.tokens.length === n0 + 2, "two trees split off: " + n0 + " -> " + A2.tokens.length);
        ok(Model.contentChildren(t1).length === 1 && t1.children[0].label === "CONJ" &&
           Model.contentChildren(t2).length === 1 && t2.children[0].label === "NP-SBJ",
           "each moved node is a tree of its own, in order");
        ok(A2.tokens[at + 2] === tok && Model.contentChildren(tok)[0].label === "IP-MAT", "the rest stays in its tree");
        ok(A2.elOfToken.get(t1) && A2.elOfToken.get(t2) && A2.elOfToken.get(t1) !== A2.elOfToken.get(t2),
           "drawn as two trees");
        ok(A2.tokens.flatMap(Model.words).join(" ") === words0, "the words, in order, are unchanged");
        key(90);
        ok(doc() === original, "undo: back to one tree");
        // the last two daughters: after the tree
        const ip2 = all().find((n) => n.label === "IP-MAT" && Model.words(n).join(" ") === "and he ran .");
        const tok2 = Model.tokenOf(ip2);
        const at2 = A2.tokens.indexOf(tok2);
        key(32);
        const kids = Model.contentChildren(ip2);
        click(kids[kids.length - 2]);
        click(kids[kids.length - 1]); // VBD and PUNC
        rclick(null);
        ok(A2.tokens.length === n0 + 2 && A2.tokens[at2] === tok2 &&
           A2.tokens[at2 + 1].children[0].label === "VBD" && A2.tokens[at2 + 2].children[0].label === "PUNC",
           "the last two daughters: two trees after it");
        key(90);
        ok(doc() === original, "undo again");
        key(32);
    });

    step("two whole trees moved into another tree", () => {
        // select two trees' top nodes (IP-MATs that are trees of their
        // own) and move both into another IP-MAT; before, only one moved
        key(32);
        const n0 = A2.tokens.length;
        const words0 = A2.tokens.flatMap(Model.words).join(" ");
        const top = (i) => Model.contentChildren(A2.tokens[i])[0];
        const [r1, r2] = [top(1), top(2)]; // the CODE-only tree and "I saw the man who left ."
        click(r1);
        click(r2);
        ok(A2.start === r1 && A2.end === r2, "two trees' top nodes selected");
        rclick(top(0)); // into the IP-MAT of the tree before them
        const ip0 = top(0);
        const kids = Model.contentChildren(ip0);
        ok(A2.tokens.length === n0 - 2, "both trees moved: " + n0 + " -> " + A2.tokens.length + " trees");
        ok(kids[kids.length - 2] === r1 && kids[kids.length - 1] === r2, "at the end of the earlier tree, in order");
        ok(A2.tokens.flatMap(Model.words).join(" ") === words0, "the words, in order, are unchanged");
        key(90);
        ok(doc() === original, "undo: both trees back");
        // into a later tree: at its start
        const [s1, s2] = [top(1), top(2)];
        key(32);
        click(s1);
        click(s2);
        rclick(top(3));
        const k3 = Model.contentChildren(Model.contentChildren(A2.tokens[1])[0]);
        ok(A2.tokens.length === n0 - 2 && k3[0] === s1 && k3[1] === s2, "into a later tree: at its start, in order");
        ok(A2.tokens.flatMap(Model.words).join(" ") === words0, "the words, in order, are unchanged");
        key(90);
        ok(doc() === original, "undo again");
        // out to the file: they are trees already
        key(32);
        click(top(1));
        click(top(2));
        rclick(null);
        ok(doc() === original, "right-clicking the file with two trees selected: nothing to do");
        key(32);
    });

    step("CODE-only trees merge into neighbours", () => {
        const code = find("CODE", "{page_num:1}");
        const n0 = A2.tokens.length;
        const next = A2.tokens[A2.tokens.indexOf(Model.tokenOf(code)) + 1].children[0];
        const prev = A2.tokens[A2.tokens.indexOf(Model.tokenOf(code)) - 1].children[0];
        key(32);
        click(code);
        rclick(next);
        ok(A2.tokens.length === n0 - 1 && next.children[0] === code, "CODE tree moved into the next tree as first daughter");
        key(90);
        key(32);
        click(find("CODE", "{page_num:1}"));
        rclick(prev);
        ok(A2.tokens.length === n0 - 1 && prev.children[prev.children.length - 1].text === "{page_num:1}", "CODE tree moved into the previous tree as last daughter");
        key(90);
        ok(doc() === original, "undo both merges");
    });

    step("leaves and traces", () => {
        key(32);
        click(find("NP-SBJ", "he"));
        key(66);
        const leaf = A2.start;
        ok(leaf && leaf.label === "NP-SBJ" && leaf.text === "*con*", "b makes (NP-SBJ *con*)");
        key(68);
        ok(doc() === original, "d deletes the empty leaf");
        key(32);
        click(find("VBD", "left"));
        click(find("WNP-1"));
        key(65);
        const t = A2.start;
        ok(t && t.label === "NP" && t.text === "*T*-1", "a after VBD with WNP-1 selected makes (NP *T*-1): " + (t && t.label + " " + t.text));
        key(90);
        ok(doc() === original, "undo trace");
        key(32);
        click(find("VBD", "saw"));
        key(68);
        ok(doc() === original, "words cannot be deleted");
    });

    step("deleting a trace takes its index off a lone antecedent", () => {
        const byText = (x) => all().find((n) => n.text === x);
        const man = () => all().find((n) => n.label.startsWith("NP-OB1") && Model.words(n).includes("man"));
        const del = (n) => { key(32); select(n); key(68); };
        del(byText("*T*-1"));
        ok(!byText("*T*-1") && find("WNP") && !find("WNP-1"), "the antecedent's index goes: WNP-1 -> WNP");
        ok(document.getElementById("messages").firstChild.textContent.includes("WNP"), "a message says so");
        key(90);
        ok(doc() === original, "one undo brings back the trace and the index");
        // another node still has the index: it stays
        let ob = man();
        ob.label = "NP-OB1-1"; // for the test only (put back below)
        refresh([Model.tokenOf(ob)]);
        del(byText("*T*-1"));
        ok(find("WNP-1") && man().label === "NP-OB1-1", "two others have the index: both keep it");
        key(90);
        man().label = "NP-OB1=1";
        find("WNP-1").label = "WNP-2";
        del(byText("*T*-1"));
        ok(man().label === "NP-OB1" && find("WNP-2"), "a gapping index (=1) goes too; another index (-2) stays");
        key(90);
        // 0 and 00 are different indexes, and 0 is one
        man().label = "NP-OB1-0";
        find("WNP-2").label = "WNP-00";
        byText("*T*-1").text = "*T*-00";
        del(byText("*T*-00"));
        ok(find("WNP") && man().label === "NP-OB1-0", "-00 goes, -0 stays");
        key(90);
        // what is left is itself a trace: its index stays, to show what is missing
        man().label = "NP-OB1";
        find("WNP-00").label = "WNP";
        byText("*T*-00").text = "*T*-1";
        const extra = Model.node("NP-SBJ-1", [], "*exp*");
        Model.insertBefore(byText("*T*-1"), extra);
        refresh([Model.tokenOf(extra)]);
        del(extra);
        ok(byText("*T*-1"), "a trace left alone keeps its index");
        key(32);
        find("WNP").label = "WNP-1";
        refresh([Model.tokenOf(man())]);
        ok(doc() === original, "the tree as it was");
    });

    step("an index nothing else in the tree has is red", () => {
        const red = (n) => [...el(n).querySelectorAll(":scope > .label > .loneindex, :scope > .wnode > .loneindex")].map((e) => e.textContent).join(" ");
        const reds = () => document.querySelectorAll("#sn0 .loneindex").length;
        const lab = (n) => el(n).querySelector(":scope > .label").textContent;
        key(32);
        ok(reds() === 0, "WNP-1 and *T*-1: a pair, not red");
        const set = (n, label) => { select(n); editNode(); const i = document.querySelector(".edit-label") || document.querySelector(".labeledit"); i.value = label; i.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })); };
        const man = () => all().find((n) => n.label.startsWith("NP-OB1") && Model.words(n).includes("man"));
        const trace = () => all().find((n) => n.text && n.text.startsWith("*T*"));
        set(man(), "NP-OB1-2");
        ok(red(man()) === "-2" && lab(man()) === "NP-OB1-2" && reds() === 1, "a lone -2 is red, the label reads the same: " + lab(man()));
        const notes = () => [...document.querySelectorAll("#sn0 .formatnote")].map((e) => e.textContent).join(" ");
        ok(el(man()).querySelector(":scope > .formatnote").textContent === "lone-index" && notes() === "lone-index", "and has a flag");
        select(find("NP-SBJ", "I")); selectNode(man()); key(67);
        ok(find("NP-SBJ-2", "I") && reds() === 0, "linked with c: not red");
        key(67);
        ok(man().label === "NP-OB1=2" && reds() === 0, "-2 and =2 are a pair");
        key(90); key(90); key(90);
        ok(doc() === original && reds() === 0, "undo");
        set(find("WNP-1"), "WNP");
        ok(red(trace()) === "-1" && reds() === 1 && notes() === "lone-index", "a trace without its antecedent: red on its text, with a flag");
        key(90);
        const draw = (a, b) => { // for the test only: two labels set, and the tree drawn
            const x = find("VBD", "saw"), y = man(); const [p, q] = [x.label, y.label];
            x.label = a; y.label = b; refresh([Model.tokenOf(y)]);
            const r = red(x) + "|" + red(y); x.label = p; y.label = q; refresh([Model.tokenOf(y)]);
            return r;
        };
        ok(draw("IP-0", "IPX=0") === "|" && draw("IP-0", "IPX=00") === "-0|=00", "0 and 00: a pair only with the same");
        ok(draw("IP-o", "IPX=o") === "|" && draw("IP-oo", "IPX=o") === "-oo|=o", "the letters o, oo of IPCHG as well");
        ok(draw("IP-MAT-foo", "IPX") === "|", "a dash tag that ends in o is not an index");
        ok(draw("IP-001", "IPX") === "|" && Model.indexProblems(Model.token([Model.node("IP-001", [Model.node("N", [], "x")])])).malformed.join() === "001",
           "001 is malformed, not lone");
        const both = Model.token([Model.node("IP", [Model.node("NP-2", [], "*T*-1"), Model.node("WNP-1", [], "0")])]);
        const l = Model.indexProblems(both).lone;
        ok(l.size === 1 && l.get(both.children[0].children[0]).label && !l.get(both.children[0].children[0]).text,
           "(NP-2 *T*-1): only the one without a partner");
        key(32);
        ok(doc() === original && reds() === 0 && notes() === "", "the tree as it was, no flags");
    });

    // a tree for the test only, drawn after the others, and taken away again
    const withTree = (brackets, f) => {
        const at = brackets.match(/[()]|[^\s()]+/g);
        let i = 0;
        const read = () => { // at[i] is "("
            i++;
            const label = at[i] === "(" ? "" : at[i++];
            if (at[i] !== "(") { const n = Model.node(label, [], at[i++]); i++; return n; }
            const kids = [];
            while (at[i] === "(") kids.push(read());
            i++;
            return Model.node(label, kids);
        };
        const t = read();
        t.isToken = true;
        key(32);
        A2.tokens.push(t);
        refresh([t]);
        try { f(t, () => Model.toBrackets(t)); } finally {
            A2.tokens = A2.tokens.filter((x) => x !== t);
            key(32);
            refresh([]);
        }
    };
    const leaf = (t, text) => Model.leaves(t).find((n) => n.text === text);

    step("punctuation that could be attached higher is red", () => {
        const red = (brackets) => {
            let out;
            withTree(brackets, (t) => {
                out = [...A2.elOfToken.get(t).querySelectorAll(".lowpunct > .wnode")].map((e) => e.textContent).join(" ");
            });
            return out;
        };
        ok(document.querySelectorAll("#sn0 .lowpunct").length === 0, "none in the file");
        const cases = [
            ["( (IP (NP (N a)) (VB b) (. .)))", "", "a daughter of the top phrase"],
            ["( (IP (NP (N a) (, ,)) (VB b)))", ",", "last in an NP"],
            ["( (IP (VB b) (NP (\" \") (N a))))", "\"", "first in an NP"],
            ["( (IP (VB b) (NP (N a) (. !) (\" \"))))", "! \"", "two in a row"],
            ["( (IP (VB b) (NP (N a) (, ;) (N c))))", "", "between two words"],
            ["( (IP (VB b) (IP (VB c) (. .) (NP *T*-1)) (WNP-1 (D d))))", "", "an empty category after it"],
            ["( (IP (VB b) (NP (N a) (. .) (CODE <P_1>))))", "", "CODE after it"],
            ["( (IP (META (N a) (. .)) (VB b)))", "", "in META"],
            ["( (IP (VB b) (QP (. .) (. .))))", "", "a phrase of punctuation only"],
            ["( (IP (VB b) (NP (N a) (LB |))))", "", "a line break"],
            ["( (IP (VB b) (NP (N a) (PUNC .))) (ID X,1))", ".", "PUNC"],
            ["( (NP (N a) (. .)))", "", "the top phrase is an NP"],
        ];
        for (const [tree, want, name] of cases) { const got = red(tree); ok(got === want, name + ": " + (got || "not red")); }
        ok(red("( (IP (VB b) (NP (N a) (PON .))))") === "", "PON is a word");
        withTree("( (IP (VB b) (NP (N a) (. *T*-3))))", (t) => {
            const f = [...A2.elOfToken.get(t).querySelectorAll(".formatnote")];
            ok(f.length === 1 && f[0].textContent === "lone-index, low-punctuation" && f[0].title.split("\n").length === 2, "one flag for both");
            f[0].classList.replace("formatnote", "flagnote");
            const look = () => { const c = getComputedStyle(f[0]); return [c.fontSize, c.fontFamily, c.fontWeight, c.padding, c.borderRadius, f[0].offsetHeight].join(); };
            const check = look();
            f[0].classList.replace("flagnote", "formatnote");
            ok(look() === check, "the same size and font as a check's flag");
        });
        Model.setPunctuation(["PON", "LB"]);
        ok(red("( (IP (VB b) (NP (N a) (PON .))))") === ".", "unless the corpus's settings say punctuation");
        ok(red("( (IP (VB b) (NP (N a) (LB |))))") === "", "a line break still is not");
        Model.setPunctuation([]);
        A2.formatChecks = new Set(["indexes"]);
        ok(red("( (IP (VB b) (NP (N a) (. .))))") === "", "turned off");
        A2.formatChecks = new Set(["indexes", "punctuation"]);
        ok(doc() === original, "the file as it was");
    });

    step("p pushes a node as high as it goes in its tree", () => {
        const push = (tree, want, name, ...texts) => withTree(tree, (t, now) => {
            for (const x of texts) selectNode(typeof x === "string" ? leaf(t, x) : x(t));
            const undos = A2.undoStack.length;
            key(80);
            ok(now() === want, name + (now() === want ? "" : ": " + now()));
            if (want === tree) {
                ok(A2.undoStack.length === undos, "  refused, nothing to undo");
            } else {
                ok(!A2.start && document.querySelectorAll("#sn0 .lowpunct").length === 0, "  nothing selected or red");
                key(90);
                ok(now() === tree && A2.undoStack.length === undos, "  one undo takes it back");
            }
        });
        push("( (IP (VB a) (CP (C b) (IP (VB c) (. .)))) (ID X,1))", "( (IP (VB a) (CP (C b) (IP (VB c))) (. .)) (ID X,1))",
             "a full stop, up two phrases", ".");
        push("( (IP (VB a) (CP (IP (VB c) (, ,)) (ADV d))))", "( (IP (VB a) (CP (IP (VB c)) (, ,) (ADV d))))",
             "only as far as it is at the edge", ",");
        push("( (IP (NP (QP (\" \") (Q a)) (N b)) (VB c)))", "( (IP (\" \") (NP (QP (Q a)) (N b)) (VB c)))", "to the left", "\"");
        push("( (IP (VB a) (CP (C b) (IP (VB c) (. .) (\" \")))))", "( (IP (VB a) (CP (C b) (IP (VB c))) (. .) (\" \")))",
             "two sisters, in order", "\"", ".");
        push("( (IP (CP (IP (\" \") (, -) (N x) (VB c)) (ADV b)) (VB a)))", "( (IP (\" \") (, -) (N x) (CP (IP (VB c)) (ADV b)) (VB a)))",
             "a span of three to the left", "\"", "x");
        push("( (IP (VB a) (NP (N b) (PP (P c) (NP (N d))))))", "( (IP (VB a) (NP (N b)) (PP (P c) (NP (N d)))))",
             "a phrase", (t) => leaf(t, "c").parent);
        push("( (IP (VB a) (NP (N b) (CODE <P_1>))))", "( (IP (VB a) (NP (N b)) (CODE <P_1>)))", "CODE", "<P_1>");
        for (const [tree, name, ...texts] of [
            ["( (IP (VB a) (. .)))", "high already", "."],
            ["( (IP (VB a) (NP (N b) (, ,) (N c))))", "between two words", ","],
            ["( (IP (VB a) (NP (N b))))", "an only daughter", "b"],
            ["( (IP (VB a) (NP (N b) (, ,))))", "all the daughters", "b", ","],
            ["( (IP (VB a) (NP (N b) (, ,))))", "not sisters", "a", ","],
        ]) push(tree, tree, name, ...texts);
        push("( (IP (VB a) (VB b)))", "( (IP (VB a) (VB b)))", "the top node: the tree is not split", (t) => t.children[0]);
        ok(doc() === original, "the file as it was");
    });

    step("coindexing", () => {
        key(32);
        const a = find("NP-SBJ", "I");
        const b = all().find((n) => n.label === "NP-OB1" && Model.words(n).includes("man"));
        click(a); click(b);
        key(67);
        ok(a.label === "NP-SBJ-2" && b.label === "NP-OB1-2", "c coindexes with a new index: " + a.label + " " + b.label);
        key(67);
        ok(a.label === "NP-SBJ-2" && b.label === "NP-OB1=2",
           "c a second time: \"=\" on the later node (gapping): " + a.label + " " + b.label);
        key(67);
        ok(a.label === "NP-SBJ=2" && b.label === "NP-OB1-2", "a third time: \"=\" on the earlier one: " + a.label + " " + b.label);
        key(67);
        ok(a.label === "NP-SBJ=2" && b.label === "NP-OB1=2", "a fourth time: both: " + a.label + " " + b.label);
        key(67);
        ok(a.label === "NP-SBJ" && b.label === "NP-OB1", "a fifth time: no index: " + a.label + " " + b.label);
        // clicked the other way round: still "=" on the later node at the second press
        key(32);
        click(b); click(a);
        key(67); key(67);
        ok(a.label === "NP-SBJ-2" && b.label === "NP-OB1=2",
           "clicked later node first: the second press still puts \"=\" on it: " + a.label + " " + b.label);
        key(90); key(90);
        // a node and one inside it: "=" on the one inside
        // (undo restores trees from snapshots: find the live nodes again)
        const outer = all().find((n) => n.label === "NP-OB1" && Model.words(n).includes("man"));
        const inner = outer.children.find((n) => n.label.startsWith("CP-REL"));
        key(32);
        select(inner); selectNode(outer); // (a click on the outer box's middle would land on the inner one)
        key(67); key(67);
        ok(/^CP-REL=\d$/.test(inner.label) && /^NP-OB1-\d$/.test(outer.label),
           "a node and one inside it: \"=\" on the embedded one: " + outer.label + " " + inner.label);
        key(90); key(90);
        for (let k = 0; k < 5; k++) key(90);
        ok(doc() === original, "undo all that");
        key(32);
        click(find("NP-SBJ", "he"));
        click(a);
        const before = doc();
        key(67);
        ok(doc() === before, "c refuses nodes in different trees");
        ok(doc() === original, "nothing changed by the refused c");
        // an expletive subject's index goes on its label, (NP-SBJ-2 *exp*),
        // not on the text (*exp*-2); traces keep theirs on the text
        const sbjT = all().find((n) => n.label === "NP-SBJ" && n.text === "*T*-1");
        sbjT.text = "*exp*"; // for the test only (undone below)
        refresh([Model.tokenOf(sbjT)]);
        const obj = all().find((n) => n.label === "NP-OB1" && Model.words(n).includes("man"));
        key(32);
        select(sbjT); selectNode(obj);
        key(67);
        ok(/^NP-SBJ-\d$/.test(sbjT.label) && sbjT.text === "*exp*" && /^NP-OB1-\d$/.test(obj.label),
           "c on (NP-SBJ *exp*): the index on its label: (" + sbjT.label + " " + sbjT.text + ")");
        key(90);
        // (undo restores the tree from a snapshot: find the live node again)
        const sbjE = all().find((n) => n.text === "*exp*");
        ok(sbjE && sbjE.label === "NP-SBJ", "undo: no index again");
        const trace = Model.node("NP-OB1", [], "*T*");
        Model.setIndex(trace, 3, "-");
        ok(trace.text === "*T*-3" && trace.label === "NP-OB1", "a trace keeps its index on the text: *T*-3");
        const exp = Model.node("NP-SBJ", [], "*exp*");
        Model.setIndex(exp, 3, "-");
        ok(exp.label === "NP-SBJ-3" && exp.text === "*exp*", "*exp*: on the label: NP-SBJ-3");
        sbjE.text = "*T*-1";
        refresh([Model.tokenOf(sbjE)]);
        ok(doc() === original, "the tree as it was");
    });

    step("two index series: 1, 2, 3 and 0, 00, 000", () => {
        // values: 0 and 00 are different indexes; 001 is malformed, kept as written
        ok(Model.indexValue("0") === 0 && Model.indexValue("00") === -100 && Model.indexValue("000") === -1000 &&
           Model.indexValue("12") === 12 && Model.indexValue("001") === "001" && Model.indexValue("x") === null,
           "index values");
        ok(Model.indexText(0) === "0" && Model.indexText(-100) === "00" && Model.indexText(-1000) === "000" &&
           Model.indexText(12) === "12" && Model.indexText("001") === "001", "index texts");
        ok(cycleLabel("NP-SBJ-00", ["NP", "NP-PRN"]) === "NP-00" && cycleLabel("IPX-SUB=000", ["IPX"]) === "IPX=000" &&
           cycleLabel("NP-SBJ-001", ["NP"]) === "NP-001", "a relabel keeps 00, =000 and 001 as written");
        // c on IP-0 and IPX-00: not one index (before, both were 0)
        key(32);
        let a = find("NP-SBJ", "I");
        let b = all().find((n) => n.label === "NP-OB1" && Model.words(n).includes("man"));
        a.label = "NP-SBJ-0"; b.label = "NP-OB1-00"; // for the test only (put back below)
        refresh([Model.tokenOf(a)]);
        click(a); click(b);
        key(67);
        const m = /^NP-SBJ-(\d+)$/.exec(a.label);
        ok(m && m[1] !== "0" && b.label === "NP-OB1-" + m[1],
           "c on -0 and -00: a new link of the 1, 2, 3 series for both: " + a.label + " " + b.label);
        key(90);
        // a node linked to one with 00 gets 00; and the next c makes it =00
        a = find("NP-SBJ-0", "I");
        b = all().find((n) => n.label === "NP-OB1-00");
        b.label = "NP-OB1";
        refresh([Model.tokenOf(a)]);
        a.label = "NP-SBJ-00";
        refresh([Model.tokenOf(a)]);
        key(32);
        click(a); click(b);
        key(67);
        ok(b.label === "NP-OB1-00", "linked to NP-SBJ-00: gets 00 (" + b.label + ")");
        key(67);
        ok(a.label === "NP-SBJ-00" && b.label === "NP-OB1=00", "c again: =00 (" + a.label + " " + b.label + ")");
        key(90); key(90);
        a = find("NP-SBJ-00", "I");
        // a new link beside zeros: the 1, 2, 3 series, after its largest
        b = all().find((n) => n.label === "NP-OB1" && Model.words(n).includes("man"));
        ok(Model.maxIndex(Model.tokenOf(a)) === 1 && Model.maxZeros(Model.tokenOf(a)) === 2,
           "largest plain index 1 (the trace), longest zeros 2");
        // a malformed index is shown under its tree
        a.label = "NP-SBJ-001";
        refresh([Model.tokenOf(a)]);
        const note = A2.elOfToken.get(Model.tokenOf(a)).querySelector(".indexproblem");
        ok(note && /001/.test(note.textContent), "a malformed index is shown under the tree: " + (note && note.textContent));
        a.label = "NP-SBJ";
        refresh([Model.tokenOf(a)]);
        ok(!A2.elOfToken.get(Model.tokenOf(a)).querySelector(".indexproblem"), "and no longer once it is gone");
        ok(doc() === original, "the tree as it was");
        // merging: each series moves clear of the other tree's
        const V = (w) => Model.node("V", [], w);
        const into = Model.node("", [Model.node("IP", [Model.node("IP-0", [V("a")]), Model.node("IPX=00", [V("b")]),
                                                         Model.node("NP-3", [V("c")])])]);
        const moved = Model.node("IP", [Model.node("IP-0", [V("d")]), Model.node("IPX=0", [V("e")]),
                                        Model.node("IP-00", [V("f")]), Model.node("NP-1", [V("g")]),
                                        Model.node("NP", [], "*T*-1"), Model.node("NP-001", [V("h")])]);
        Model.shiftIndices(moved, into);
        const got = moved.children.map((n) => n.label + (n.text ? " " + n.text : "")).join(" ");
        ok(got === "IP-000 IPX=000 IP-0000 NP-4 NP *T*-4 NP-001", "merge: 0 -> 000, 00 -> 0000, 1 -> 4, 001 kept: " + got);
        // a label edited by hand: 000 allowed, 001 refused
        key(32);
        const np = find("NP-SBJ", "I");
        click(np);
        key(76);
        let input = document.querySelector("input.edit-label");
        input.value = "NP-SBJ-000";
        input.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, key: "Enter" }));
        ok(np.label === "NP-SBJ-000", "typed by hand: NP-SBJ-000 (" + np.label + ")");
        key(90);
        const np2 = find("NP-SBJ", "I");
        key(32);
        click(np2);
        key(76);
        input = document.querySelector("input.edit-label");
        input.value = "NP-SBJ-001";
        input.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, key: "Enter" }));
        ok(find("NP-SBJ", "I") !== undefined, "typed by hand: NP-SBJ-001 refused");
        ok(doc() === original, "nothing else changed");
        key(32);
    });

    step("sentence bar and copying words", () => {
        key(32);
        const bar = document.getElementById("urtext");
        ok(bar.style.display === "none", "nothing selected: no sentence bar");
        click(find("NP-SBJ", "I"));
        ok(bar.style.display === "" && bar.textContent === "TEST,.3: I saw the man who left.",
           "a node selected: its tree's text, ID first, no empty categories: " + bar.textContent);
        ok(getComputedStyle(bar).position === "fixed" && getComputedStyle(bar).userSelect === "text",
           "fixed at the bottom, and it can be selected and copied");
        key(32);
        const yid = A2.tokens[0];
        select(Model.contentChildren(yid)[0]);
        const span = bar.querySelector("span");
        ok(/דער זײגער האָט געשלאָגן דרײַצן\.$/.test(bar.textContent) && span.dir === "auto",
           "Hebrew script: the sentence, right to left: " + bar.textContent);
        const t = Model.token([Model.node("IP-MAT", [Model.node("N", [], "mál$-mál"), Model.node("D", [], "$inu-hinn"),
                                                     Model.node("NP-SBJ", [], "*pro*"), Model.node("VBDI", [], "kom-koma"),
                                                     Model.node(".", [], ".-.")])]);
        Model.setLemmaSep("-"); // this file has no lemmas
        ok(sentenceText(t) === "málinu kom.", "split words joined, lemmas and empty categories left out: " + sentenceText(t));
        Model.setLemmaSep("");
        clearSelection();
        ok(bar.style.display === "none", "selection cleared: the bar goes");
        // words can be selected with the mouse (and so copied); labels and lemmas not
        const w = document.querySelector(".wnode:not(.empty)");
        ok(getComputedStyle(w).userSelect === "text" && getComputedStyle(w.closest(".snode")).userSelect === "none",
           "words can be selected with the mouse, labels cannot");
        const lem = document.querySelector(".wnode .lemma");
        ok(!lem || getComputedStyle(lem).userSelect === "none", "a lemma is left out of a copied selection");
        const ev = new MouseEvent("mousedown", { bubbles: true, cancelable: true, button: 0 });
        w.dispatchEvent(ev);
        ok(!ev.defaultPrevented, "a click on a word does not stop a drag from selecting text");
        key(32);
    });

    step("context menu", () => {
        key(32);
        const np = find("NP-SBJ", "I");
        rclick(np);
        const menu = document.getElementById("conMenu");
        ok(menu.style.display !== "none", "right click with no selection opens the menu");
        const item = [...menu.querySelectorAll(".conMenuItem")].find((i) => i.textContent === "NP-OB2");
        ok(!!item, "menu suggests NP-OB2");
        if (item) item.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, button: 0 }));
        ok(np.label === "NP-OB2", "clicking a suggestion relabels");
        ok(menu.style.display === "none", "menu closes");
        key(90);
        ok(doc() === original, "undo relabel");
    });

    step("editNode", () => {
        key(32);
        const np = find("NP-SBJ", "I");
        click(np);
        key(76);
        const input = document.querySelector("input.edit-label");
        ok(!!input, "l opens the label editor");
        input.value = "np-x";
        input.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, key: "Enter" }));
        ok(np.label === "NP-X", "editor sets an upper-cased label: " + np.label);
        key(90);
        ok(doc() === original, "undo edit");
    });

    step("collapse and split word", () => {
        key(32);
        const np = find("NP-OB1");
        click(np);
        key(67, { shiftKey: true });
        ok(el(np).classList.contains("collapsed"), "C collapses");
        key(67, { shiftKey: true });
        key(32);
        click(find("N", "man"));
        key(50, { shiftKey: true });
        const input = document.querySelector("#dialog input");
        ok(!!input, "@ opens the split dialog");
        input.value = "ma@n";
        input.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, key: "Enter" }));
        ok(find("N", "ma@") && find("N", "@n"), "word split into ma@ and @n");
        key(90);
        ok(doc() === original, "undo split");
    });

    // split a tree, save: IDs are renumbered; undo, save: back to the original
    key(32);
    click(find("NP-SBJ", "דער"));
    rclick(null);
    ok(document.querySelectorAll(".tokid.idpending").length === 1, "split-off phrase is marked as getting an ID");
    await save();
    const idTexts = () => A2.tokens.map((t) => { const l = t.children.find(Model.isIdNode); return l ? l.text : "-"; }).join(" ");
    ok(idTexts() === "TEST,.1 TEST,.2 - TEST,.4 TEST,.5", "after saving the split, IDs are positional: " + idTexts());
    ok(document.querySelectorAll(".tokid.idpending").length === 0, "no pending IDs after saving");
    const said = () => [...document.querySelectorAll("#messages .msg")].map((m) => m.textContent);
    ok(said().some((m) => /^\d+ tree IDs? updated\.$/.test(m)), "the message about renumbered IDs: " + said()[1]);
    key(32);
    click(find("CONJ", "and"));
    rclick(null);
    ok(A2.tokens.length === 6 && document.querySelectorAll(".tokid.idpending").length === 0, "a split-off single word gets no ID (reid rule)");
    key(90);
    key(90);
    ok(A2.tokens.length === 4, "undo both splits");

    await save();
    ok(!A2.dirty, "saved");

    // IDs of another scheme are kept: a tree split off has none, and no ID was updated
    step("IDs that are kept", () => {
        const pane = document.getElementById("messages");
        const now = () => A2.tokens.map((t) => { const l = t.children.find(Model.isIdNode); return l ? l.text : null; });
        A2.useIds = "kept";
        const last = now().length - 1;
        pane.textContent = "";
        updateIds(now(), { [last]: "no ID" });
        ok(said().join("|") === "1 tree has no ID (marked).", "a tree without an ID is not an updated ID: " + said().join("|"));
        pane.textContent = "";
        updateIds(now(), { 0: "no ID", 2: "no ID", [last]: "duplicate ID (also tree 1)" });
        ok(said().join("|") === "2 trees have no ID, 1 tree has a duplicate ID (marked).", "two kinds of problems: " + said().join("|"));
        pane.textContent = "";
        updateIds(now(), {});
        ok(said().length === 0, "nothing to say when the problems are gone: " + said().join("|"));
        const ids = now();
        ids[0] = "X.1";
        updateIds(ids, {});
        ok(said().join("|") === "1 tree ID updated.", "one ID updated: " + said().join("|"));
        A2.useIds = "positional";
    });
    const pre = document.createElement("pre");
    pre.id = "results";
    pre.textContent = R.join("\n");
    document.body.appendChild(pre);
})();
