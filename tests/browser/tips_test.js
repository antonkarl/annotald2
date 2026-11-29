// Browser test for the Tips panel (run_tips.py): the server's /tips is
// stood in for by a fetch stub, so this tests what is sent and what is shown.
(async () => {
    const R = [];
    const ok = (c, name) => R.push((c ? "PASS " : "FAIL ") + name);
    const done = () => { const p = document.createElement("pre"); p.id = "results"; p.textContent = R.join("\n"); document.body.appendChild(p); };
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));
    const sent = [];
    const wheres = [];
    const contexts = [];
    const nodes = [];
    let delay = 0;
    const answer = (leaves) => ({
        words: leaves.filter((l) => /[a-z]/i.test(l[0]) && !l[1].startsWith("*")).map((l) => l[1]),
        query: ".* spansstring '...'",
        results: [{
            corpus: "testcorpus", occurrences: 24, seconds: 0.1,
            levels: [{
                level: "exact", description: "x", occurrences: 24, total: 5000, looked: 3000,
                tags: [], labels: [["NP-SBJ", 20], ["NP-OB1", 4]],
                analyses: [
                    { shape: "(NP PRO)", count: 13, cased: [["(NP PRO-N)", 11], ["(NP PRO-A)", 2]],
                      examples: [{ file: "a.psd", tree: 3, penn: "(NP-SBJ (PRO-N I))", pretty: "(NP-SBJ (PRO-N I)\n        (CP-REL (C 0)))", path: [0] },
                                 { file: "b.psd", tree: 9, penn: "(NP-SBJ (PRO-N I))" }] },
                    { shape: "(NP N)", count: 11, cased: [],
                      examples: [{ file: "c.psd", tree: 1, penn: "(NP-OB1 (N man))" }] },
                ],
            }, {
                level: "slot", description: "I [a dative word]", occurrences: 7, total: 7, looked: 7,
                tags: [], labels: [["PP", 7]],
                analyses: [{ shape: "(PP P NP)", count: 7, cased: [], examples: [{ file: "d.psd", tree: 2, penn: "(PP (P á) (NP x))" },
                                                                                 { file: "sample.psd", tree: 3, penn: "(PP (P á) (NP y))", same: true }] },
                           { shape: "(PP P ADVP)", count: 1, cased: [], onlySame: true,
                             examples: [{ file: "sample.psd", tree: 3, penn: "(PP (P á) (ADVP z))", same: true }] }],
            }],
        }],
    });
    const realFetch = window.fetch;
    window.fetch = async (url, opts) => {
        if (String(url) === "tipcontext") {
            const q = new URLSearchParams(opts.body);
            contexts.push([q.get("corpus"), q.get("file"), q.get("tree"), q.get("path")]);
            const text = "( (IP-MAT (NP-SBJ (PRO-N I))\n          (VBD saw))\n  (ID A,.3))";
            const start = text.indexOf("(NP-SBJ"), end = text.indexOf("(VBD") - 11;
            return { json: async () => ({ file: "a.psd", tree: 3, text, start, end: text.indexOf("))") + 2,
                                          before: "", match: "I", after: "saw" }) };
        }
        if (String(url) !== "tips") return realFetch(url, opts);
        const params = new URLSearchParams(opts.body);
        const leaves = JSON.parse(params.get("leaves"));
        sent.push(leaves);
        wheres.push(JSON.parse(params.get("where")));
        nodes.push(JSON.parse(params.get("node")));
        const d = delay;
        if (d) await wait(d);
        return { json: async () => (leaves.length === 1 ? { words: ["x"], results: [], note: "select two or more words" } : answer(leaves)) };
    };
    try {
        // as the page does when the server has a tips corpus
        A2.tipsOn = true;
        document.getElementById("tippane").style.display = "";
        document.getElementById("chktips").addEventListener("change", (e) => setTipsShown(e.target.checked));
        setTipsShown(true);
        A2.commands.set(keyId(9, false, false, false), { fn: acceptTip, args: [] }); // as the page does
        const status = () => document.getElementById("tipstatus").textContent;
        let ip = A2.tokens[2].children[0]; // IP-MAT of "I saw the man who left ."
        let sbj = ip.children[0], obj = ip.children[2];
        const reread = () => { ip = A2.tokens[2].children[0]; sbj = ip.children[0]; obj = ip.children[2]; };
        select(obj);
        await wait(500);
        const last = sent[sent.length - 1] || [];
        ok(sent.length === 1, "one lookup after the selection settles");
        ok(last.map((l) => l[1]).join(" ") === "the man who 0 *T*-1 left", "leaves of the node, in order: " + last.map((l) => l[1]).join(" "));
        ok(!last.some((l) => l[0] === "ID"), "no ID node sent");
        ok(document.querySelectorAll("#tipbody .tip").length === 4, "four analyses shown (two exact, two open slot)");
        const w = wheres[wheres.length - 1];
        ok(w && w.file === "sample.psd" && w.tree === 3, "the selected tree is sent: " + JSON.stringify(w));
        // the card: beside the selection, level with it
        const card = document.getElementById("tipfloat");
        const selEl = A2.elOfUid.get(obj.uid);
        const br = card.getBoundingClientRect(), sr = selEl.getBoundingClientRect();
        ok(card.style.display === "" && Math.abs(br.top - sr.top) < 2, "the card is shown level with the selection");
        const walk = document.createTreeWalker(selEl, NodeFilter.SHOW_TEXT);
        let textRight = 0;
        for (let t = walk.nextNode(); t; t = walk.nextNode()) {
            const rg = document.createRange(); rg.selectNodeContents(t);
            for (const q of rg.getClientRects()) textRight = Math.max(textRight, q.right);
        }
        ok(br.left > textRight, "to the right of the selection's words (" + Math.round(textRight) + " -> " + Math.round(br.left) + ")");
        ok(!card.classList.contains("below"), "not below when there is room");
        // no word of the page under the card (the sentence below stays readable)
        let covered = 0, below = 0;
        for (const tok of document.querySelectorAll("#sn0 > .token")) {
            const w2 = document.createTreeWalker(tok, NodeFilter.SHOW_TEXT);
            for (let t = w2.nextNode(); t; t = w2.nextNode()) {
                if (!t.textContent.trim()) continue;
                const rg = document.createRange(); rg.selectNodeContents(t);
                for (const q of rg.getClientRects()) {
                    if (q.width && q.bottom > br.top && q.top < br.bottom) {
                        if (q.top > sr.bottom) below++;
                        if (q.right > br.left && q.left < br.right) covered++;
                    }
                }
            }
        }
        ok(below > 0 && covered === 0, "lines below the selection beside the card (" + below + " words), none of them covered");
        // a narrow window: below the selection
        Object.defineProperty(document.documentElement, "clientWidth", { configurable: true, get: () => Math.round(textRight) + 100 });
        positionTips();
        const br2 = card.getBoundingClientRect();
        ok(card.classList.contains("below") && br2.top >= sr.bottom - 1, "too little room on the right: below the selection");
        delete document.documentElement.clientWidth;
        positionTips();
        ok(!card.classList.contains("below"), "room again: beside it");
        // the selected tree among the results
        const same = document.querySelector("#tipbody .tipitem.same");
        ok(same && same.querySelector(".tipsame").textContent === "The same tree" &&
           same.querySelector(".tipshape").textContent === "(PP P ADVP)", "an analysis found only in this tree says \"The same tree\"");
        ok(document.querySelectorAll("#tipbody .tipitem.same").length === 1, "only that one is marked so");
        ok(document.querySelector("#tipbody .tipshape").textContent === "(NP PRO)", "most common analysis first");
        ok(document.querySelectorAll("#tipbody .tipcased").length === 2, "the cased versions under it");
        const labelsLine = [...document.querySelectorAll("#tipbody .tiplabels")].map((e) => e.textContent);
        ok(labelsLine[0] === "label: NP-SBJ 20 · NP-OB1 4", "the label line: " + labelsLine[0]);
        ok(/first 3,000 of 5,000/.test(document.getElementById("tipbody").textContent), "says when only the first matches were looked at");
        ok(/I \[a dative word\]: 7/.test(document.querySelector("#tipbody .tiplevel").textContent), "the open-slot level is headed");
        const exs = [...document.querySelectorAll("#tipbody .tipex")];
        ok(exs.length === 4 && exs[0].textContent === "(NP-SBJ (PRO-N I))", "one example line per analysis");
        ok(exs[0].title === "a, tree 3", "the example's file and tree in its tooltip");
        const boxes = [...document.querySelectorAll("#tipbody .tiptrees")];
        ok(boxes.length === 4 && boxes[0].style.display === "" && boxes[1].style.display === "" &&
           boxes[2].style.display === "none" && boxes[3].style.display === "none",
           "the two most common analyses come with their examples open, the others closed");
        const tips = [...document.querySelectorAll("#tipbody .tip")];
        tips[2].click();
        ok(boxes[2].querySelector(".tipthis") && /d, tree 2/.test(boxes[2].children[0].textContent),
           "the selected tree, among others, is labelled \"this tree\"");
        tips[2].click();
        ok(tips.every((t) => t.classList.contains("more")), "every analysis can be clicked, one example or several");
        const pres = [...boxes[0].querySelectorAll("pre.tiptree")];
        ok(exs[0].style.display === "none", "an open analysis shows its trees instead of the one-line example");
        ok(pres.length === 2 && pres[0].textContent === "(NP-SBJ (PRO-N I)\n        (CP-REL (C 0)))",
           "laid out with line breaks and indentation: " + JSON.stringify(pres[0] && pres[0].textContent));
        ok(boxes[0].querySelector(".tipwhere").textContent.startsWith("a, tree 3"), "each tree says where it is from");
        ok(pres[0].getBoundingClientRect().height > 20, "the trees take up room (not empty)");
        // the whole tree of an example
        const ctx = boxes[0].querySelector(".tipctx");
        ok(ctx && boxes[1].querySelector(".tipctx") === null, "a context icon where the example has a path, none where not");
        ctx.click();
        await wait(150);
        const whole = boxes[0].querySelector(".tipcontext");
        ok(contexts.length === 1 && contexts[0].join("|") === "testcorpus|a.psd|3|[0]", "asks for the example's tree: " + contexts.join(" "));
        ok(whole && whole.querySelector(".tipmatch").textContent === "(NP-SBJ (PRO-N I))", "the whole tree, the matched part marked");
        ok(whole.querySelector(".tipsentence b").textContent === "I" && /saw/.test(whole.querySelector(".tipsentence").textContent),
           "the sentence above it, the matched words in bold");
        ok(pres[0].style.display === "none" && ctx.classList.contains("on"), "the matched part alone is hidden meanwhile");
        ctx.click();
        ok(whole.style.display === "none" && pres[0].style.display === "" && contexts.length === 1,
           "the icon again: back to the matched part (nothing fetched again)");
        ok(boxes[1].querySelectorAll("pre.tiptree").length === 1, "an analysis with one example opens too");
        tips[0].click();
        ok(boxes[0].style.display === "none" && exs[0].style.display === "", "clicking an open analysis closes it");
        tips[0].click();
        // labels: Tab and clicks
        const chips = [...document.querySelectorAll("#tipbody .tiplabel")];
        ok(chips.map((c) => c.textContent).join(",") === "NP-SBJ,NP-OB1,PP", "the labels can be clicked: " + chips.map((c) => c.textContent));
        ok(A2.tipLabels.join(",") === "NP-SBJ,NP-OB1,PP", "Tab's labels, in the order shown");
        const label0 = obj.label;
        const tab = () => document.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, keyCode: 9, key: "Tab" }));
        const bar = () => document.getElementById("tipsuggest");
        ok(bar().classList.contains("change") && bar().textContent === "Tab \u2192 NP-SBJ" && bar() === document.getElementById("tipbody").firstChild,
           "at the top of the card, on green: what Tab will do: " + bar().textContent);
        ok(chips[0].classList.contains("next") && !chips[1].classList.contains("next"), "the label Tab gives is green in the label line too");
        tab();
        ok(obj.label === "NP-SBJ" && chips[0].classList.contains("on"), "Tab: the most common label (" + label0 + " -> " + obj.label + ")");
        ok(bar().classList.contains("same") && bar().textContent === "\u2713 NP-SBJ is the most common \u00b7 Tab \u2192 NP-OB1",
           "with the most common label: a quiet line, no green: " + bar().textContent);
        tab();
        ok(obj.label === "NP-OB1" && chips[1].classList.contains("on") && !chips[0].classList.contains("on"),
           "Tab again: the next label");
        ok(bar().textContent === "Tab \u2192 PP" && bar().classList.contains("same") && !chips[2].classList.contains("next"),
           "going on with Tab: the next label, not green (it is not the recommendation): " + bar().textContent);
        tab();
        ok(obj.label === "PP", "and the next");
        tab();
        ok(obj.label === "NP-SBJ", "then round to the first again");
        const lookups = sent.length;
        await wait(500);
        ok(sent.length === lookups && document.getElementById("tipfloat").style.display === "",
           "applying a label does not look up again; the card stays");
        chips[2].click();
        ok(obj.label === "PP", "clicking a label applies it");
        for (let k = 0; k < 5; k++) undo();
        reread();
        ok(obj.label === label0, "undo goes back to " + label0 + ": " + obj.label);
        // the coindex stays
        select(sbj);
        await wait(500);
        relabel(sbj, "NP-SBJ-4");
        reread();
        select(sbj);
        applyTipLabel("NP-OB1");
        reread();
        ok(sbj.label === "NP-OB1-4", "a label from a tip keeps the node's coindex: " + sbj.label);
        undo(); undo();
        reread();
        // the daughters of a phrase go with the lookup; Esc closes the card
        select(obj);
        await wait(500);
        ok(nodes.length && nodes[nodes.length - 1] && nodes[nodes.length - 1].daughters.join(" ") === "D N CP-REL",
           "the phrase's daughters are sent: " + JSON.stringify(nodes[nodes.length - 1]));
        document.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, keyCode: 27, key: "Escape" }));
        ok(document.getElementById("tipfloat").style.display === "none", "Esc closes the card");
        select(sbj);
        ok(/24 in testcorpus/.test(status()), "status: count and corpus: " + status());
        // a span of sisters
        select(sbj);
        selectNode(ip.children[1]);
        await wait(500);
        ok(sent[sent.length - 1].map((l) => l[1]).join(" ") === "I saw", "a span of sisters: their leaves");
        // the same words again: no new lookup
        const n = sent.length;
        clearSelection();
        await wait(400);
        ok(status() === "select words" && document.getElementById("tipfloat").style.display === "none", "nothing selected: the card is gone");
        select(sbj);
        await wait(400);
        ok(status() === "select two or more words", "one word: the server's note shown");
        // an old answer arriving after a newer selection is ignored
        delay = 600;
        select(obj);
        await wait(350);
        delay = 0;
        select(sbj);
        selectNode(ip.children[1]);
        await wait(1200);
        ok(/I saw/.test(status()), "a slow answer to an old selection does not overwrite the new one: " + status());
        // two nodes that are not sisters: nothing to look up
        select(sbj);
        selectNode(obj.children[0]);
        await wait(400);
        ok(status() === "select words", "not sisters: no lookup");
        // unticked: no lookups
        const before = sent.length;
        const box = document.getElementById("chktips");
        box.checked = false; box.dispatchEvent(new Event("change"));
        select(obj);
        await wait(500);
        ok(sent.length === before && status() === "off", "unticked: no lookups, says off");
        box.checked = true; box.dispatchEvent(new Event("change"));
        await wait(500);
        ok(sent.length === before + 1, "ticked again: looks up the selection");
    } catch (e) {
        R.push("FAIL threw " + e + " " + e.stack);
    }
    setDirty(false);
    done();
})();
