// Settings for the browser tests, in the Annotald 1.x style.
var displayCaseMenu = true;
var caseTags = ["PRO", "D", "N"];
var casePhrases = ["NP"];
var extensions = ["SBJ", "RSP", "LFD", "SPE", "PRN", "XXX"];
var clause_extensions = ["SBJ", "RSP", "LFD", "SPE", "PRN", "XXX"];
var leaf_extensions = [];
var commentTypes = ["COM", "TODO"];

function customCommands() {
    addCommand({ keycode: 65 }, leafAfter); // a
    addCommand({ keycode: 66 }, leafBefore); // b
    addCommand({ keycode: 88 }, makeNode, "XP"); // x
    addCommand({ keycode: 67 }, coIndex); // c
    addCommand({ keycode: 67, shift: true }, toggleCollapsed); // C
    addCommand({ keycode: 83 }, setLabel, ["IP-SUB", "IP-MAT", "IP-IMP"]); // s
    addCommand({ keycode: 50, shift: true }, splitWord); // @
    addCommand({ keycode: 52 }, toggleExtension, "PRN"); // 4
    addCommand({ keycode: 53 }, toggleExtension, "SPE"); // 5
    addCommand({ keycode: 87 }, setLabel, ["NP-SBJ", "NP-OB1", "NP-OB2", "NP-PRD"]); // w
    addCommand({ keycode: 68 }, pruneNode); // d
    addCommand({ keycode: 90 }, undo); // z
    addCommand({ keycode: 76 }, editNode); // l
    addCommand({ keycode: 32 }, clearSelection); // space
}

var defaultConMenuGroup = ["VBP", "VBD", "VB"];

function customConMenuGroups() {
    addConMenuGroup(["NP-SBJ", "NP-OB1", "NP-OB2", "NP-PRD"]);
}

function customConLeafBefore() {
    addConLeafBefore("NP-SBJ", "*pro*");
    addConLeafAfter("CODE", "{COM:XXX}");
}

styleDashTag("FLAG", "color: red");
