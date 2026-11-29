// Browser test for the Checks and Lemmas checkboxes (run_toggles.py).
(async () => {
    const R = [];
    const ok = (c, name) => R.push((c ? "PASS " : "FAIL ") + name);
    const done = () => { const p = document.createElement("pre"); p.id = "results"; p.textContent = R.join("\n"); document.body.appendChild(p); };
    const click = (n) => {
        const el = A2.elOfUid.get(n.uid);
        el.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, button: 0, clientX: 1, clientY: 1 }));
    };
    const key = (code) => document.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, keyCode: code }));
    const tick = (id, on) => { const b = document.getElementById(id); b.checked = on; b.dispatchEvent(new Event("change")); };
    try {
        await runChecks();
        const n = document.querySelectorAll(".snode.flagged").length;
        ok(n > 0, "checks on: " + n + " flagged nodes");
        // after "Next problem", the keys go to the tree, not the button
        const btn = document.getElementById("butnextproblem");
        btn.click();
        const problem = A2.start;
        ok(problem && A2.flags.has(problem) && document.activeElement !== btn, "Next problem: goes to a problem and lets go of the focus");
        btn.focus(); // as if it still had the focus (e.g. tabbed to)
        btn.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, keyCode: 32, key: " " }));
        ok(!A2.start && document.activeElement !== btn, "Space with the button focused: clears the selection, no next problem");
        const tokens = A2.tokens.length;
        select(problem);
        btn.focus();
        btn.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, keyCode: 88, key: "x" }));
        ok(A2.start && A2.start.label === "XP" && A2.start.children[0] === problem, "x with the button focused: makes an XP");
        key(90);
        tick("chkchecks", false);
        ok(document.querySelectorAll(".snode.flagged").length === 0, "unticked: no flags shown");
        ok(document.getElementById("checkbody").style.display === "none", "unticked: problem list hidden");
        ok(document.getElementById("problemcount").textContent === "off", "unticked: says off");
        const seq = A2.checkSeq;
        relabel(A2.tokens[0].children[0], "IP-SUB");
        await new Promise((r) => setTimeout(r, 800));
        ok(A2.checkSeq === seq && A2.flags.size === 0, "unticked: edits do not start checks");
        undo();
        tick("chkchecks", true);
        await runChecks();
        ok(document.querySelectorAll(".snode.flagged").length === n, "ticked again: flags back");
        ok(document.getElementById("checkbody").style.display === "", "ticked again: list shown");
        // the label editor open on a root while the checks redraw its
        // tree; every key and click was ignored after that
        {
            const ftok = Model.tokenOf([...A2.flags.keys()][0]);
            const froot = Model.contentChildren(ftok)[0];
            key(32);
            select(froot);
            editNode();
            ok(A2.editing && document.querySelector(".editor"), "l: the label editor is open");
            refresh([ftok]); // as the checks do when the flags change
            ok(!A2.editing && !document.querySelector(".editor"), "its tree redrawn: the edit is given up, not stuck");
            key(32);
            ok(!A2.start, "space clears the selection again");
            // a stuck flag with no editor (any other cause): the next key frees it
            select(froot);
            A2.editing = true;
            key(32);
            ok(!A2.editing && !A2.start, "editing flag without an editor: the next key works");
            // Esc gives up an edit even when its field has lost the focus
            select(froot);
            editNode();
            document.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, keyCode: 27, key: "Escape" }));
            ok(!A2.editing && !document.querySelector(".editor") && froot.label === Model.contentChildren(ftok)[0].label,
               "Esc with the focus elsewhere: the edit is given up");
            key(32);
        }
        // the problem being reviewed
        key(32);
        A2.cursor = null;
        document.getElementById("butnextproblem").click();
        const p1 = A2.currentProblem;
        const el1 = A2.elOfUid.get(p1.uid);
        const all = problemNodes();
        ok(p1 === A2.start && el1.classList.contains("currentproblem") &&
           document.querySelectorAll(".snode.currentproblem").length === 1, "Next problem: that problem is marked as the current one");
        ok(getComputedStyle(el1.querySelector(".flagnote"), "::before").content.includes("\u25B6") &&
           getComputedStyle(el1.querySelector(".flagnote")).backgroundColor === "rgb(139, 0, 0)",
           "its note looks different: dark red, with a pointer");
        const count = document.getElementById("problemcount").textContent;
        ok(count === (all.indexOf(p1) + 1) + " of " + all.length + (all.length === 1 ? " problem" : " problems"),
           "the count says which one: " + count);
        ok(document.querySelectorAll("#problemlist .problem.current").length === 1, "its line in the list is marked");
        if (all.length > 1) {
            document.getElementById("butnextproblem").click();
            ok(A2.currentProblem !== p1 && !el1.classList.contains("currentproblem") &&
               document.querySelectorAll(".snode.currentproblem").length === 1, "Next problem again: the mark moves on");
        }
        const cur = A2.currentProblem;
        key(32);
        window.scrollTo(0, 0);
        document.getElementById("butcurproblem").click();
        ok(A2.start === cur && document.activeElement.id !== "butcurproblem", "Current goes back to the problem being reviewed");
        // clicking a flagged node makes it the current one
        const other = all.find((n) => n !== cur) || cur;
        key(32);
        click(other);
        ok(A2.currentProblem === other, "clicking a flagged node makes it the current problem");
        // a tall node: its top (with the note) stays in view
        const bigEl = A2.elOfUid.get(cur.uid);
        bigEl.style.minHeight = (window.innerHeight * 2) + "px";
        window.scrollTo(0, 0);
        goToNode(cur);
        const top = bigEl.getBoundingClientRect().top;
        ok(top >= 0 && top < 150, "a node taller than the window: its top near the top of the window (" + Math.round(top) + " px)");
        bigEl.style.minHeight = "";
        // a click in another tree starts a new selection there
        key(32);
        const n0 = Model.contentChildren(A2.tokens[0])[0], n2 = Model.contentChildren(A2.tokens[2])[0];
        click(n0);
        click(n2);
        ok(A2.start === n0 && A2.end === n2, "a second click in another tree selects a second node there (two trees can be moved together)");
        key(32);
        // the sentence bar: the side panel's light colour
        click(n2);
        ok(getComputedStyle(document.getElementById("urtext")).backgroundColor === "rgb(254, 246, 234)",
           "the sentence bar has the side panel's light background");
        key(32);
        ok(document.getElementById("lemmatoggle").style.display === "", "--lemmas: the Lemmas checkbox is shown");
        tick("chklemmas", false);
        ok(document.body.classList.contains("hidelemmata"), "Lemmas unticked: lemmas hidden");
        toggleLemmata();
        ok(!document.body.classList.contains("hidelemmata") && document.getElementById("chklemmas").checked,
           "toggleLemmata (a key) shows them and ticks the box");
    } catch (e) {
        R.push("FAIL threw " + e + " " + e.stack);
    }
    setDirty(false); // nothing to save: no "leave page?" prompt when the browser closes
    done();
})();
