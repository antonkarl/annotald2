// Browser test for pages (run_paging.py sets a tiny page size).
(async () => {
    const R = [];
    const ok = (c, name) => R.push((c ? "PASS " : "FAIL ") + name);
    const done = () => { const p = document.createElement("pre"); p.id = "results"; p.textContent = R.join("\n"); document.body.appendChild(p); };
    const find = (label, text) => { let f = null; A2.tokens.forEach((t) => Model.walk(t, (n) => { if (!f && n.label === label && (text === undefined || n.text === text)) f = n; })); return f; };
    try {
        const mode = A2.queryMode ? "query" : "file";
        ok(A2.page.count > 1, mode + ": more than one page: " + A2.page.count);
        ok(document.getElementById("pagepane").style.display === "", mode + ": page bar shown: " + document.getElementById("pageinfo").textContent);
        if (!A2.queryMode) {
            const first = A2.tokens.map(Model.toBrackets).join(" ");
            relabel(find("NP-SBJ"), "NP-X");
            await goToPage(A2.page.count - 1);
            ok(A2.page.index === A2.page.count - 1, "went to the last page");
            ok(A2.dirty, "edits on the other page are kept, not yet saved");
            relabel(find("VBD", "ran"), "VBP");
            await save();
            ok(!A2.dirty, "saved from the last page");
            await goToPage(0);
            ok(find("NP-X") !== null, "page 1 shows its edit after coming back");
            ok(A2.tokens.map(Model.toBrackets).join(" ") !== first, "(and is not the original)");
        } else {
            // Next match goes through every result, page by page, and wraps
            const seen = [];
            for (let i = 0; i <= A2.page.total; i++) {
                await nextQueryMatch();
                seen.push(A2.page.index + ":" + (A2.start ? A2.start.label : "-"));
            }
            ok(seen[seen.length - 1] === seen[0], "after the last result, back to the first: " + seen.join(" "));
            ok(new Set(seen).size === A2.page.total, "every result visited once: " + seen.length);
        }
    } catch (e) {
        R.push("FAIL threw " + e + " " + e.stack);
    }
    done();
})();
