// Browser test for the Fix buttons of --format-check (run_format.py).
(async () => {
    const R = [];
    const ok = (c, name) => R.push((c ? "PASS " : "FAIL ") + name);
    const done = () => { const p = document.createElement("pre"); p.id = "results"; p.textContent = R.join("\n"); document.body.appendChild(p); };
    const flags = (i) => [...A2.elOfToken.get(A2.tokens[i]).querySelectorAll(".formatnote")].map((e) => e.textContent).join("|");
    const button = (i) => A2.elOfToken.get(A2.tokens[i]).querySelector(".fixbutton");
    const until = async (f) => { for (let i = 0; i < 200 && !f(); i++) await new Promise((r) => setTimeout(r, 20)); return f(); };
    const all = () => A2.tokens.map(Model.toBrackets).join("\n");
    const words = () => corpusText(A2.tokens);
    try {
        const text = words();
        const start = all();
        ok([0, 1, 2, 3, 4].map(flags).join(" / ") === "low-punctuation|low-punctuation|lone-index / no-id / no-id|misplaced-id / no-wrapper / no-id",
           "the flags: " + [0, 1, 2, 3, 4].map(flags).join(" / "));
        ok(document.querySelectorAll(".fixbutton").length === 7, "a button for each problem that can be corrected here: " + document.querySelectorAll(".fixbutton").length);
        const lone = [...document.querySelectorAll(".formatnote")].find((e) => e.textContent === "lone-index");
        ok(lone.nextElementSibling.textContent === "Fix…", "the lone trace asks for the node to link it to");

        button(0).click();
        ok(await until(() => flags(0) === "lone-index"), "both marks go up together: " + flags(0));
        ok(all().includes("(N dog)) (, ,) (\" \")"), "in the same order");
        undo();
        ok(all() === start && await until(() => flags(0).startsWith("low")), "undo puts them back");
        redo();

        button(1).click();
        ok(await until(() => flags(1) === ""), "the tree has its ID");
        ok(A2.tokens[1].children[1].text === "A,.3", "the one that saving gives: " + A2.tokens[1].children[1].text);

        button(2).click();
        ok(await until(() => flags(2) === ""), "the ID inside is now the tree's own: " + flags(2));

        setCurrentProblem(A2.tokens[3].children[0]);
        document.body.dispatchEvent(new KeyboardEvent("keydown", { keyCode: 70, shiftKey: true, bubbles: true, cancelable: true }));
        ok(await until(() => flags(3) === ""), "Shift-F corrects the current problem: the bracket");
        undo();
        ok(await until(() => flags(3) === "no-wrapper"), "undone");
        redo();
        ok(await until(() => flags(3) === ""), "and done again");

        button(4).click();
        const input = document.getElementById("newid");
        ok(input && input.value === "B,x21.4", "the ID is shown before it is used: " + (input && input.value));
        input.value = "B, x";
        input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
        ok(A2.dialogOpen && A2.tokens[4].children.length === 1, "one with a space is refused");
        input.value = "B,x28.4";
        input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
        ok(!A2.dialogOpen && await until(() => flags(4) === ""), "the corrected one is used");

        ok(words() === text, "the words are the same");
        setCurrentProblem(A2.tokens[0].children[0].children.find((n) => n.text === "*T*-7"));
        const was = all();
        fixProblem(A2.currentProblem);
        ok(all() === was && A2.linking, "linking waits for a click, and changes nothing yet");
        stopLinking();
        await save();
        ok(!A2.dirty, "saved");
        ok(await until(() => flags(3) === "") && document.querySelectorAll(".fixbutton").length === 1, "only the lone trace is left");
    } catch (e) {
        ok(false, "error: " + e.stack);
    }
    done();
})();
