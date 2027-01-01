// Browser test for the menus of --format-check (run_format.py).
(async () => {
    const R = [];
    const ok = (c, name) => R.push((c ? "PASS " : "FAIL ") + name);
    const done = () => { const p = document.createElement("pre"); p.id = "results"; p.textContent = R.join("\n"); document.body.appendChild(p); };
    const flags = (i) => [...A2.elOfToken.get(A2.tokens[i]).querySelectorAll(".formatnote")].map((e) => e.textContent).join("|");
    const buttons = (i) => [...A2.elOfToken.get(A2.tokens[i]).querySelectorAll(".fixbutton")];
    const until = async (f) => { for (let i = 0; i < 200 && !f(); i++) await new Promise((r) => setTimeout(r, 20)); return f(); };
    const choices = () => [...document.querySelectorAll(".fixchoice")].map((e) => e.textContent).join("|");
    const key = (k, code) => document.body.dispatchEvent(new KeyboardEvent("keydown", { key: k, keyCode: code || 0, bubbles: true, cancelable: true }));
    const click = (n) => A2.elOfUid.get(n.uid).dispatchEvent(new MouseEvent("mousedown", { bubbles: true, button: 0, cancelable: true }));
    const tree = (i) => Model.toBrackets(A2.tokens[i]);
    const top = (i) => A2.tokens[i].children[0].children;
    try {
        ok(buttons(0)[0].textContent === "Fix…", "the button says that it asks: " + buttons(0)[0].textContent);
        buttons(0)[0].click();
        ok(choices() === "1Remove the index: NP|2Link to another node …", "lone index: " + choices());
        key("Escape");
        ok(!choices() && !A2.fixMenu, "Esc closes the menu");
        buttons(0)[0].click();
        key("2");
        ok(A2.linking && /link NP-1 to/.test(document.getElementById("linkbar").textContent), "2 waits for a click");
        click(top(1)[0]);
        ok(A2.linking, "a node in another tree is refused");
        click(top(0)[2]);
        ok(!A2.linking && tree(0).includes("(NP-2 (N a-a))") && tree(0).includes("(NP *T*-2)"), "it joins the link that is there: " + tree(0));
        undo();
        await until(() => buttons(0).length === 1);
        buttons(0)[0].click();
        key("ArrowDown");
        key("Enter");
        click(top(0)[1]);
        ok(tree(0).includes("(NP-1 (N a-a)) (NP-1 (N b-b))"), "without an index there, its own is used: " + tree(0));
        undo();
        await until(() => buttons(0).length === 1);
        buttons(0)[0].click();
        key("2");
        key("Escape");
        ok(!A2.linking && !document.getElementById("linkbar"), "Esc gives up linking");
        buttons(0)[0].click();
        key("1");
        ok(tree(0).includes("(NP (N a-a))") && await until(() => flags(0) === ""), "1 removes the index");

        buttons(1)[0].click();
        ok(choices() === "1Mark the word before: haf$ $ið|2Remove the mark: ið", "split word: " + choices());
        document.querySelectorAll(".fixchoice")[0].click();
        ok(tree(1).includes("(N haf$-haf) (D $ið-hinn)"), "the mark goes before the lemma: " + tree(1));
        ok(await until(() => flags(1) === "lone-split-word" && buttons(1).length === 1), "the other is left");
        ok(buttons(1)[0].textContent === "Fix" , "next to a comma only one thing can be done: " + buttons(1)[0].title);
        buttons(1)[0].click();
        ok(tree(1).includes("(RP til-til)") && await until(() => flags(1) === ""), "its mark is gone");

        buttons(2)[0].click();
        ok(choices() === "1Keep 3: *T*-3|2Keep 4: *T*-4", "two indexes: " + choices());
        key("1");
        ok(await until(() => flags(2) === "lone-index|no-index"), "the other index is alone now: " + flags(2));
        setCurrentProblem(top(2)[3]);
        fixProblem(A2.currentProblem);
        ok(A2.linking && !choices(), "a trace can only be linked");
        click(top(2)[1]);
        ok(tree(2).includes("(NP *T*-3) (NP *T*-4)") && await until(() => flags(2) === ""), "linked: " + tree(2));

        buttons(3)[0].click();
        const [word, lemma] = document.querySelectorAll(".lemmafield input");
        const enter = () => word.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
        ok(word.value === "mynda" && lemma.value === "mynd", "word and lemma: " + word.value + " " + lemma.value);
        word.value = "mynd";
        enter();
        ok(A2.dialogOpen && tree(3).includes("mynda--mynd"), "a letter cannot go");
        word.value = "mynda-";
        enter();
        ok(A2.dialogOpen, "nor can it be left uneven");
        word.value = "mynda";
        enter();
        ok(!A2.dialogOpen && tree(3).includes("(N mynda-mynd)") && await until(() => flags(3) === ""), "corrected: " + tree(3));
        undo();
        ok(tree(3).includes("mynda--mynd"), "undone");
        redo();
        await until(() => !document.querySelector(".formatnote"));
        await save();
        ok(!A2.dirty && !document.querySelector(".fixbutton"), "saved, nothing left");
    } catch (e) {
        ok(false, "error: " + e.stack);
    }
    done();
})();
