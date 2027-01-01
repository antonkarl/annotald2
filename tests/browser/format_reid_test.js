// Browser test for new IDs in files that keep their own (run_format.py).
(async () => {
    const R = [];
    const ok = (c, name) => R.push((c ? "PASS " : "FAIL ") + name);
    const done = () => { const p = document.createElement("pre"); p.id = "results"; p.textContent = R.join("\n"); document.body.appendChild(p); };
    const el = (i) => A2.elOfToken.get(A2.tokens[i]);
    const flags = (i) => [...el(i).querySelectorAll(".formatnote")].map((e) => e.textContent).join("|");
    const note = (i) => el(i).querySelector(".tokid").textContent;
    const button = (i) => el(i).querySelector(".fixbutton");
    const until = async (f) => { for (let i = 0; i < 200 && !f(); i++) await new Promise((r) => setTimeout(r, 20)); return f(); };
    const choices = () => [...document.querySelectorAll(".fixchoice")].map((e) => e.textContent).join("|");
    const key = (k) => document.body.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true, cancelable: true }));
    const press = (name) => [...document.querySelectorAll("button")].find((b) => b.textContent === name).click();
    try {
        ok(A2.tokens.length === 3 && button(0).textContent === "Fix…", "three trees, and the button asks");
        button(0).click();
        ok(choices() === "1Same sentence as the tree before: 3 → 3a, this tree 3b|2Same sentence as the tree after: 4 → 4b, this tree 4a" +
            "|3Reid the whole file: 3 other IDs, this tree 4 …", "the choices: " + choices());
        key("1");
        ok(await until(() => flags(0) === "") && note(0) === "gets the ID A.,3b when saved", "a letter: " + note(0));
        ok(A2.dirty, "it is an edit");
        undo();
        ok(await until(() => flags(0) === "no-id") && /^no ID/.test(note(0)), "undone: " + note(0));
        redo();
        ok(await until(() => flags(0) === ""), "and done again");

        button(1).click();
        key("3");
        const box = () => document.querySelector(".reidexample");
        ok(box() && box().textContent === "B,x28.4 → B,x28.5", "what will change: " + (box() && box().textContent));
        const input = document.getElementById("newid");
        ok(input.value === "B,x21.4", "the ID can be corrected: " + input.value);
        input.value = "B,x";
        press("Reid the file");
        ok(A2.dialogOpen, "one without the number is refused");
        press("Cancel");
        ok(!A2.dialogOpen && flags(1) === "no-id", "cancelled");
        button(1).click();
        key("3");
        document.getElementById("newid").value = "B,x25.4";
        press("Reid the file");
        ok(await until(() => note(1) === "gets the ID B,x25.4 when saved"), "reid: " + note(1));
        ok(note(2) === "B,x35.5 → B,x35.6 when saved", "another tree of the file says so, too: " + note(2));
        await save();
        ok(!A2.dirty && note(0) === "A.,3b" && note(1) === "B,x25.4" && note(2) === "B,x35.6", "saved: " + [0, 1, 2].map(note).join(" "));
        undo();
        redo();
        ok(await until(() => note(1) === "B,x25.4") && !A2.tokens[1].newId, "redo after saving has the new ID: " + note(1));
        await save();
    } catch (e) {
        ok(false, "error: " + e.stack);
    }
    done();
})();
