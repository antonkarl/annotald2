// Annotald default settings: the IcePaHC key bindings.
//
// Copy this file next to your .psd files as settings.js (or pass it with
// -s) and adapt it to your corpus.  Settings files written for Annotald 1.x
// work as they are.

// Case: word-level case is a dash tag (-N, -A, -D, -G) on these tags.  The
// context menu then offers to change the case of a word, or of all the
// words in a phrase (not going into the barriers).
var displayCaseMenu = true;
var caseTags = ["N", "NS", "NPR", "NPRS", "PRO", "D", "NUM", "ADJ", "ADJR", "ADJS", "Q", "QR", "QS"];
var casePhrases = ["NP", "QP", "ADJP"];
var caseMarkers = ["N", "A", "D", "G"];
var caseBarriers = ["IP", "CP", "NP"];

// Dash tags that are switched on and off, in the order they are written
// after the category.  (setLabel does not keep them: it keeps only the index.)
var extensions = ["SPE", "PRN", "SBJ", "LFD", "RSP", "XXX", "ZZZ"];
var clause_extensions = extensions;
var leaf_extensions = [];

// Clauses get a different background, to show the "floor" of each clause.
var ipnodes = ["IP-SUB", "IP-MAT", "IP-IMP", "IP-INF", "IP-PPL", "RRC"];

// Comments, (CODE {COM:some_words}), edited as text with L.
var commentTypes = ["COM", "TODO", "MAN"];

// What a and b insert when one node is selected.  (With two nodes selected
// they insert a trace of the second one: *T*, *ICH* or *CL*, coindexed.)
var defaultLeafLabel = "WADVP";
var defaultLeafText = "0";

// Keys: the keycode from the browser's keydown event (65 is a, 50 is 2).
function customCommands() {
    addCommand({ keycode: 65 }, leafAfter); // a
    addCommand({ keycode: 66 }, leafBefore); // b
    addCommand({ keycode: 69 }, setLabel, ["CP-ADV", "CP-CMP"]); // e
    addCommand({ keycode: 88 }, makeNode, "XP"); // x
    addCommand({ keycode: 88, shift: true }, setLabel, ["XP"]); // X
    addCommand({ keycode: 67 }, coIndex); // c
    addCommand({ keycode: 67, shift: true }, toggleCollapsed); // C
    addCommand({ keycode: 82 }, setLabel, ["CP-REL", "CP-FRL", "CP-CAR", "CP-CLF"]); // r
    addCommand({ keycode: 83 }, setLabel, ["IP-SUB", "IP-MAT", "IP-IMP"]); // s
    addCommand({ keycode: 86 }, setLabel, ["IP-SMC", "IP-INF", "IP-INF-PRP"]); // v
    addCommand({ keycode: 84 }, setLabel, ["CP-THT", "CP-THT-PRN", "CP-DEG", "CP-QUE"]); // t
    addCommand({ keycode: 71 }, setLabel, ["ADJP", "ADJP-SPR", "NP-MSR", "QP"]); // g
    addCommand({ keycode: 70 }, setLabel, ["PP", "ADVP", "ADVP-TMP", "ADVP-LOC", "ADVP-DIR"]); // f
    addCommand({ keycode: 50 }, setLabel, ["NP", "NP-PRN", "NP-POS", "NP-COM"]); // 2
    addCommand({ keycode: 50, shift: true }, splitWord); // @
    addCommand({ keycode: 52 }, toggleExtension, "PRN"); // 4
    addCommand({ keycode: 53 }, toggleExtension, "SPE"); // 5
    addCommand({ keycode: 81 }, setLabel, ["CONJP", "ALSO", "FP"]); // q
    addCommand({ keycode: 87 }, setLabel, ["NP-SBJ", "NP-OB1", "NP-OB2", "NP-PRD"]); // w
    addCommand({ keycode: 68 }, pruneNode); // d
    addCommand({ keycode: 80 }, pushHigh); // p: as high as it goes in the tree (punctuation)
    addCommand({ keycode: 90 }, undo); // z
    addCommand({ keycode: 89 }, redo); // y
    addCommand({ keycode: 76 }, editNode); // l
    addCommand({ keycode: 32 }, clearSelection); // space
    addCommand({ keycode: 192 }, toggleLemmata); // `
    addCommand({ keycode: 191 }, search); // /
    addCommand({ keycode: 78 }, nextValidationError); // n: next problem found by the checks
    addCommand({ keycode: 75 }, toggleContext); // k: query mode, show or hide the trees around this one
}

// Label suggestions in the context menu when nothing better is known.
var defaultConMenuGroup = ["VBPI", "VBPS", "VBDI", "VBDS", "VBI", "VAN", "VBN", "VB"];

// Labels offered in the context menu for a node with one of them.
function customConMenuGroups() {
    addConMenuGroup(["IP-SUB", "IP-MAT", "IP-INF", "IP-IMP", "CP-QUE", "QTP", "FRAG"]);
    addConMenuGroup(["ADJP", "ADJX", "NP-MSR", "QP", "NP", "ADVP", "IP-PPL"]);
    addConMenuGroup(["NP-SBJ", "NP-OB1", "NP-OB2", "NP-PRD", "NP-POS", "NP-PRN", "NP", "NX", "NP-MSR",
                     "NP-TMP", "NP-ADV", "NP-COM", "NP-CMP", "NP-DIR", "NP-ADT", "NP-VOC", "QP"]);
    addConMenuGroup(["PP", "ADVP", "ADVP-TMP", "ADVP-LOC", "ADVP-DIR", "NP-MSR", "NP-ADV"]);
    addConMenuGroup(["VBPI", "VBPS", "VBDI", "VBDS", "VBI", "VAN", "VBN", "VB", "HV"]);
    addConMenuGroup(["HVPI", "HVPS", "HVDI", "HVDS", "HVI", "HV"]);
    addConMenuGroup(["RP", "P", "ADV", "ADVR", "ADVS", "ADJ", "ADJR", "ADJS", "C", "CONJ", "ALSO"]);
    addConMenuGroup(["WADVP", "WNP", "WPP", "WQP", "WADJP"]);
    addConMenuGroup(["CP-THT", "CP-QUE", "CP-REL", "CP-DEG", "CP-ADV", "CP-CMP"]);
}

// Leaves offered in the context menu, inserted before (or after) the node.
function customConLeafBefore() {
    addConLeafBefore("NP-SBJ", "*con*");
    addConLeafBefore("NP-SBJ", "*exp*");
    addConLeafBefore("NP-SBJ", "*arb*");
    addConLeafBefore("NP-SBJ", "*pro*");
    addConLeafBefore("TO", "*");
    addConLeafBefore("WADVP", "0");
    addConLeafBefore("WNP", "0");
    addConLeafBefore("WQP", "0");
    addConLeafBefore("WADJP", "0");
    addConLeafBefore("WPP", "0");
    addConLeafBefore("C", "0");
    addConLeafBefore("P", "0");
    addConLeafBefore("CODE", "{COM:XXX}");
}

// Colors: styleTag("NP", "color: red") for a category, styleDashTag for a
// dash tag.  Validation queries mark problems with -FLAG.
styleDashTag("FLAG", "color: red");
