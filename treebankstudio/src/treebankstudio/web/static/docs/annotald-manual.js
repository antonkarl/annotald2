// Made by tools/manuals.py from packaging/annotald-manual.html (its <script>).
// the key finder of section 10.4: what Annotald's addCommand needs for a key
// (Annotald matches the browser's keyCode, with Ctrl or Cmd, Shift and Alt)
(function () {
  const box = document.getElementById("keybox");
  const result = document.getElementById("keyresult");
  const line = document.getElementById("keyline");
  const MODIFIERS = { 16: "Shift", 17: "Ctrl", 18: "Alt", 91: "Cmd", 92: "Cmd", 93: "Cmd", 224: "Cmd" };
  const esc = (t) => t.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[c]);
  box.addEventListener("keydown", (e) => {
    if (e.key === "Tab" && !e.ctrlKey && !e.altKey && !e.metaKey) return; // Tab leaves the box
    e.preventDefault();
    if (MODIFIERS[e.keyCode]) {
      result.textContent = "Now press a key together with " + MODIFIERS[e.keyCode] + ".";
      line.hidden = true;
      return;
    }
    const ctrl = e.ctrlKey || e.metaKey;
    const names = [];
    if (ctrl) names.push(e.metaKey && !e.ctrlKey ? "Cmd" : "Ctrl");
    if (e.altKey) names.push("Alt");
    if (e.shiftKey) names.push("Shift");
    const name = e.key === " " ? "space" : e.key;
    const keyName = [...names, name].join("-");
    box.value = keyName;
    const spec = ["keycode: " + e.keyCode];
    if (e.shiftKey) spec.push("shift: true");
    if (ctrl) spec.push("ctrl: true");
    if (e.altKey) spec.push("alt: true");
    let html = esc(keyName) + ": key code <strong>" + e.keyCode + "</strong>";
    const taken = (ctrl && e.keyCode === 83) || e.keyCode === 27;
    if (ctrl && e.keyCode === 83) {
      html += ' <span class="warn">(Annotald saves with this key; it cannot be given another command)</span>';
    } else if (e.keyCode === 27) {
      html += ' <span class="warn">(Annotald uses Esc to close menus and boxes; it cannot be given a command)</span>';
    } else if (ctrl || e.altKey) {
      html += " (the browser or the system may use this key itself; test it on the page)";
    }
    result.innerHTML = html;
    line.value = "addCommand({ " + spec.join(", ") + " }, COMMAND);  // " + keyName;
    line.hidden = taken;
  });
  line.addEventListener("focus", () => line.select());
})();
