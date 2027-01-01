// Browser test for --format-check (run_format.py): a comma that is too low
// and a lone index on page 1, a tree without an ID on page 2.
(async () => {
    const R = [];
    const ok = (c, name) => R.push((c ? "PASS " : "FAIL ") + name);
    const done = () => { const p = document.createElement("pre"); p.id = "results"; p.textContent = R.join("\n"); document.body.appendChild(p); };
    const text = (id) => document.getElementById(id).textContent;
    const flags = () => [...document.querySelectorAll(".formatnote")].map((e) => e.textContent).join("|");
    const until = async (f) => { for (let i = 0; i < 200 && !f(); i++) await new Promise((r) => setTimeout(r, 20)); return f(); };
    try {
        ok(A2.tokens.length === 1 && A2.page.count === 2, "one tree on each page: " + A2.tokens.length + " " + A2.page.count);
        ok(text("querysummary") === "2 trees with problems in 2 of 3 files", "summary: " + text("querysummary"));
        ok(/c\.psd is not opened.*line 6.*text editor/.test(text("querynotes")), "the broken file is named: " + text("querynotes"));
        ok(flags() === "low-punctuation|lone-index", "flags at once, each once: " + flags());
        ok(!document.querySelector(".flagnote"), "the flags are the pale ones");
        ok(document.querySelectorAll(".loneindex").length === 1, "the red marks are there too");
        ok(text("problemcount") === "2 problems on this page" && text("checkstitle") === "Found:", "count: " + text("problemcount"));
        ok(text("problemlist").startsWith("a 2: low-punctuation: , at the end of NP-SBJ"), "list: " + text("problemlist"));
        document.body.dispatchEvent(new KeyboardEvent("keydown", { keyCode: 78, bubbles: true, cancelable: true })); // n
        ok(A2.start && A2.start.text === ",", "n goes to the first problem");
        ok(document.querySelector(".currentproblem > .formatnote"), "which is marked");
        nextValidationError();
        ok(A2.start && A2.start.text === "*T*-7", "n goes to the second");
        select(A2.tokens[0].children[0].children[0].children[2]);
        pushHigh();
        ok(await until(() => flags() === "lone-index"), "the flag goes once the comma is high: " + flags());
        undo();
        ok(await until(() => flags() === "low-punctuation|lone-index"), "and is back after undo: " + flags());
        redo();
        await until(() => flags() === "lone-index");
        A2.cursor = A2.tokens[0].children[0].children[2];
        nextValidationError();
        ok(await until(() => A2.page.index === 1 && A2.currentProblem), "n goes on to the next page");
        ok(flags() === "no-id" && A2.start === A2.tokens[0].children[0], "its problem is on the top node: " + flags());
        ok(/gets one when an edit/.test(document.querySelector(".idpending").textContent), "the tree without an ID says so");
        nextValidationError();
        ok(await until(() => A2.page.index === 0 && A2.currentProblem), "after the last, n goes to the first page");
        ok(flags() === "lone-index" && A2.dirty, "the edit is still there, not saved");
        setChecksShown(false);
        ok(flags() === "" && text("problemcount") === "off", "the box hides the flags");
        setChecksShown(true);
        ok(await until(() => flags() === "lone-index"), "and shows them again");
        await save();
        ok(!A2.dirty, "saved");
    } catch (e) {
        ok(false, "error: " + e.stack);
    }
    done();
})();
