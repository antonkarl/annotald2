// Browser test for query mode (run_query.py): the stand-in worker finds
// every NP-SBJ that is the first daughter of a tree's top node.
(async () => {
    const R = [];
    const ok = (c, name) => R.push((c ? "PASS " : "FAIL ") + name);
    const done = () => { const p = document.createElement("pre"); p.id = "results"; p.textContent = R.join("\n"); document.body.appendChild(p); };
    try {
        const el = (n) => A2.elOfUid.get(n.uid);
        const click = (n) => el(n).dispatchEvent(new MouseEvent("mousedown", { bubbles: true, button: 0 }));
        const rclick = (n) => (n ? el(n) : document.getElementById("sn0")).dispatchEvent(new MouseEvent("mousedown", { bubbles: true, button: 2 }));
        ok(A2.tokens.length === 4, "4 result trees from 2 files: " + A2.tokens.length);
        const heads = [...document.querySelectorAll(".tokhead")].map((h) => h.textContent);
        ok(heads.join("|") === "a.psd · tree 1|a.psd · tree 3|b.psd · tree 1|b.psd · tree 3", "each tree says where it is from: " + heads.join("|"));
        ok(document.querySelectorAll(".snode.querymatch").length === 4, "the matched nodes are marked: " + document.querySelectorAll(".snode.querymatch").length + " drawn");
        ok(document.getElementById("querysummary").textContent.startsWith("4 trees in 2 of 2 files"), "summary shown");
        nextQueryMatch();
        ok(A2.start && A2.matchSet.has(A2.start), "Next match selects a match");
        // Next match continues from the tree last clicked, and wraps to the first
        const matches = [];
        A2.tokens.forEach((t) => Model.walk(t, (n) => A2.matchSet.has(n) && matches.push(n)));
        clearSelection();
        click(A2.tokens[2].children[0]); // the third result's top node
        nextQueryMatch();
        ok(A2.start === matches[3], "after a click in result 3, Next match goes to result 4");
        nextQueryMatch();
        ok(A2.start === matches[0], "after the last, Next match goes to the first");
        clearSelection();
        click(A2.tokens[0].children[0]);
        click(A2.tokens[1].children[0]); // second click adds a second selection
        nextQueryMatch();
        ok(A2.start === matches[2], "it goes on from the node clicked last, not the first selection");
        // merging trees from different places is refused
        const before = A2.tokens.map(Model.toBrackets).join("\n");
        clearSelection();
        click(A2.tokens[1].children[0]);
        rclick(A2.tokens[0].children[0]);
        ok(A2.tokens.map(Model.toBrackets).join("\n") === before, "no merge across results");
        // splitting stays within the result
        clearSelection();
        click(A2.tokens[0].children[0].children[0]); // the NP-SBJ, first daughter
        rclick(null);
        ok(A2.tokens.length === 5 && A2.tokens[0].group === A2.tokens[1].group, "split: the new tree belongs to the same result");
        ok(document.querySelectorAll(".tokhead")[1].textContent.includes("split off"), "marked as split off");
        // an edit in the other file
        const vbd = [];
        A2.tokens.forEach((t) => Model.walk(t, (n) => n.label === "VBD" && n.text === "left" && vbd.push(n)));
        relabel(vbd[vbd.length - 1], "VBP");
        await save();
        ok(!A2.dirty, "saved");
    } catch (e) {
        R.push("FAIL threw " + e + " " + e.stack);
    }
    done();
})();
