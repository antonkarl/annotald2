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
        // context: the trees around a result, to read only
        const buttons = () => [...document.querySelectorAll(".contexttoggle")];
        const blocks = () => [...document.querySelectorAll(".treecontext")];
        const until = async (f) => { for (let i = 0; i < 100 && !f(); i++) await new Promise((r) => setTimeout(r, 20)); };
        ok(buttons().length === 4 && blocks().length === 0, "a context button for each result, no context at first");
        clearSelection();
        click(A2.tokens[1].children[0]);
        const selected = A2.start;
        buttons()[1].scrollIntoView({ block: "center" });
        const y = buttons()[1].getBoundingClientRect().top;
        buttons()[1].click();
        await until(() => blocks().length);
        await new Promise((r) => setTimeout(r, 100));
        ok(blocks().length === 2, "context before and after: " + blocks().length);
        ok(Math.abs(buttons()[1].getBoundingClientRect().top - y) < 2, "the tree stays where it is: " + y + " " + buttons()[1].getBoundingClientRect().top);
        const [bef, aft] = blocks();
        const tok1 = A2.elOfToken.get(A2.tokens[1]);
        ok(tok1.firstElementChild === bef && tok1.lastElementChild === aft, "around the result's tree");
        ok([...bef.querySelectorAll(".ctxhead")].map((e) => e.textContent).join("|") === "tree 1 · also a result, shown as last saved|tree 2", "the trees before, numbered");
        ok(bef.textContent.includes("Start of the file") && aft.textContent.includes("End of the file"), "the ends of the file are marked");
        const line = aft.querySelector("pre").textContent.split("\n");
        ok(line[0] === "( (IP-MAT (CONJ and)" && line[1] === "          (NP-SBJ (PRO he))", "full annotation with indentation: " + line.slice(0, 2).join("/"));
        ok(getComputedStyle(aft).backgroundColor !== getComputedStyle(document.getElementById("sn0")).backgroundColor, "its own background");
        // clicks in it do nothing to the trees
        const state = () => A2.tokens.map(Model.toBrackets).join("\n");
        const s0 = state();
        for (const button of [0, 2]) {
            aft.querySelector(".ctxword").dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true, button }));
        }
        ok(state() === s0 && A2.start === selected && !A2.dirty, "clicks in the context change nothing");
        // an edit redraws the tree: the context stays
        relabel(A2.tokens[1].children[0].children[1], "VBP");
        ok(blocks().length === 2 && blocks()[0].parentElement === A2.elOfToken.get(A2.tokens[1]), "still there after an edit");
        undo();
        ok(state() === s0 && blocks().length === 2, "and after undo");
        toggleContext();
        ok(blocks().length === 0 && buttons()[1].textContent === "Show context", "toggleContext hides it");
        await toggleContext();
        ok(blocks().length === 2 && buttons()[1].textContent === "Hide context", "and shows it");
        buttons()[0].click();
        await until(() => blocks().length === 4);
        ok(blocks().length === 4, "two results can have their context open");
        // splitting stays within the result
        clearSelection();
        click(A2.tokens[0].children[0].children[0]); // the NP-SBJ, first daughter
        rclick(null);
        ok(A2.tokens.length === 5 && A2.tokens[0].group === A2.tokens[1].group, "split: the new tree belongs to the same result");
        ok(document.querySelectorAll(".tokhead")[1].textContent.includes("split off"), "marked as split off");
        const parts = A2.tokens.slice(0, 2).map((t) => A2.elOfToken.get(t));
        ok(parts[0].querySelector(".treecontext.before") && !parts[0].querySelector(".treecontext.after") &&
           parts[1].querySelector(".treecontext.after") && !parts[1].querySelector(".treecontext.before"), "context around both parts of a split result");
        ok(buttons().length === 4, "one button for the two parts");
        // an edit in the other file
        const vbd = [];
        A2.tokens.forEach((t) => Model.walk(t, (n) => n.label === "VBD" && n.text === "left" && vbd.push(n)));
        relabel(vbd[vbd.length - 1], "VBP");
        await save();
        ok(!A2.dirty, "saved");
        const ctx = () => blocks().filter((b) => b.classList.contains("after")).map((b) => b.textContent).join();
        await until(() => ctx().includes("TEST,.5"));
        ok(ctx().includes("TEST,.5"), "after saving, the context shows the files as they are now");
        // a tree split and merged again, the part with the ID into the other one
        const ids = () => A2.tokens.map((t) => { const l = t.children.find(Model.isIdNode); return l ? l.text : null; });
        const last = A2.tokens.length - 1;
        const s1 = state(), id = ids()[last];
        clearSelection();
        click(A2.tokens[last].children[0].children[0]);
        rclick(null);
        ok(A2.tokens.length === last + 2 && ids()[last] === null && ids()[last + 1] === id, "the first daughter split off: the rest keeps the ID");
        ok(document.querySelector(".tokid.idpending").textContent === "new tree: gets an ID when saved", "the new tree's note is that of its file");
        clearSelection();
        click(A2.tokens[last + 1].children[0]);
        rclick(A2.tokens[last].children[0]);
        ok(A2.tokens.length === last + 1 && ids()[last] === id, "merged into the part without an ID: it gets the ID (" + ids()[last] + ")");
        undo(); undo();
        ok(state() === s1, "undo both");
        // a save that some of the files refused
        const fetched = window.fetch, alerted = window.alert, alerts = [];
        window.alert = (m) => alerts.push(m);
        window.fetch = async () => new Response(JSON.stringify({ message: "Saved 1 file", ids: ids(), idProblems: {}, notSaved: ["b.psd changed on disk"] }));
        await save();
        window.fetch = fetched;
        window.alert = alerted;
        ok(A2.dirty && alerts.length === 1 && alerts[0].includes("Saved 1 file") && alerts[0].includes("b.psd changed on disk"), "files that were not saved: said, and still marked as unsaved");
        await save();
        ok(!A2.dirty, "saved again");
    } catch (e) {
        R.push("FAIL threw " + e + " " + e.stack);
    }
    done();
})();
