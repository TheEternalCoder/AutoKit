/* The Macro page, part 2: several macros (the tabs above the code), each with its own name
   and hotkey, the last versions of each one's code, and "Copy for AI".
   (MacroPage itself is in macro.js; these functions are added to it.) */
"use strict";

const macroTabs = {
  /* The tabs. A click opens a macro; a click on the open one (or its ▾) shows what can be done with it. */
  renderTabs() {
    const s = this.macros, box = this.tabsEl, running = !!bat.tools.macro.running;
    const at = box.scrollLeft;
    const nodes = s.list.map(m => {
      const on = m.id === s.current;
      const t = el(`<button class="mtab" role="tab"><i class="dot"></i><span class="mname">${esc(m.name)}</span>` +
        `${m.key ? `<span class="mkey">${esc(m.key)}</span>` : ""}${on ? '<span class="more">▾</span>' : ""}</button>`);
      t.dataset.id = m.id;
      t.title = on ? "Rename, hotkey, versions, duplicate, delete" : `Open "${m.name}"` + (m.key ? ` (${m.key} starts it)` : "");
      t.classList.toggle("on", on);
      t.setAttribute("aria-selected", on);
      t.classList.toggle("running", running && m.id === this.runId);
      t.onclick = () => on ? this.tabMenu(t, m) : this.openMacro(m.id);
      t.oncontextmenu = e => { e.preventDefault(); this.tabMenu(t, m); };
      return t;
    });
    const add = el('<button class="mtab add" title="A new macro">+</button>');
    add.onclick = () => this.newMacro();
    box.replaceChildren(...nodes, add);
    box.scrollLeft = at;
    const open = box.querySelector(".mtab.on");
    if (open && this._shownTab !== s.current) { this._shownTab = s.current; open.scrollIntoView({block: "nearest", inline: "nearest"}); }
  },

  tabMenu(button, m) {
    const run = bat.tools.macro.running && this.runId === m.id;
    const items = [{label: run ? "Stop" : "Start", value: "run", hint: m.key || ""},
      {label: "Rename...", value: "rename"}, {label: "Hotkey...", value: "key", hint: m.key ? `${m.key} starts and stops it from any window` : "a key that starts and stops this macro from any window"},
      {label: "Versions...", value: "versions", hint: "the last 20 states of its code"}, {label: "Duplicate", value: "copy"},
      {label: "Save as...", value: "save", hint: "its code as a file (.akc), where you want"}, {label: "Share...", value: "share", hint: "its code as a file, with the pictures it uses"},
      {label: "Delete...", value: "delete"}];
    popMenu(button, items, v => ({run: () => this.runMacro(m, run), rename: () => this.renameMacro(m), key: () => this.macroKey(m),
      versions: () => this.showVersions(m), copy: () => this.take(bat.call("macro_duplicate", m.id)),
      save: () => this.codeFile(m, "save"), share: () => this.codeFile(m, "share"), delete: () => this.deleteMacro(m)})[v]());
  },

  /* The code of a macro as a file: save it where you want, share it, or copy it for a chat. */
  async codeFile(m, how) {
    const code = m.id === this.macros.current ? this.editor.value : await bat.call("macro_code", m.id);
    if (how === "share") return share.out("macro", m.name, {code}, true);
    if (how === "file") return share.copyFile("macro", m.name, {code}, true);
    const r = await share.saveAs("macro", m.name, {code}, true);
    if (r) bat.toast(`Saved ${r.file} ${r.where}.`, "ok", 6000);
  },

  async runMacro(m, stop) {
    if (stop) return bat.call("tool_stop", "macro");
    await this.saveNow(false);
    if (bat.tools.macro.running) return bat.toast("A macro is running. Stop it first.", "warn");
    const r = await bat.call("macro_run", m.id);
    if (!r.ok) bat.toast(r.message, "error", 6000);
  },

  /* Python answers with the macro that is open now: show it. */
  async take(call, text) {
    await this.saveNow(false);
    const r = await call;
    if (!r || !r.ok) { bat.toast((r && r.message) || "That did not work.", "warn", 5000); return false; }
    this.macros = r.macros;
    if (r.macro) this.apply(r.macro, false);
    this.renderTabs();
    if (text) bat.toast(text, "ok");
    return true;
  },

  async openMacro(id) {
    if (id === this.macros.current) return true;
    await this.saveNow(false);                 // (first what is in the editor now)
    return this.take(bat.call("macro_open", id));
  },

  async newMacro(code = "", name = "") {
    await this.saveNow(false);
    const ok = await this.take(bat.call("macro_new", name, code));
    if (ok && !code) this.editor.ta.focus({preventScroll: true});
    return ok;
  },

  async renameMacro(m) {
    const name = await dialog("Rename the macro", {input: m.name, max: 40, okText: "Rename"});
    if (!name || name === m.name) return;
    const r = await bat.call("macro_rename", m.id, name);
    if (!r.ok) return bat.toast(r.message, "warn", 5000);
    this.macros = r.macros;
    this.renderTabs();
  },

  async deleteMacro(m) {
    if (!await dialog(`Delete the macro "${m.name}"?`, {text: "Its code and its hotkey are gone then. (To keep the code, copy it first.)", okText: "Delete", danger: true})) return;
    await this.take(bat.call("macro_delete", m.id), `Deleted "${m.name}".`);
  },

  /* "Press the key ..." for a macro's own hotkey. */
  async macroKey(m) {
    this.keyFor = m;
    bat.call("key_capture", "macro");
    const buttons = m.key ? ["Cancel", "No hotkey"] : ["Cancel"];
    const answer = await choose(`Hotkey for "${m.name}"`, "Press the key (or the combo, like Ctrl+F6) that starts and stops this macro, from any window.",
      buttons, {onOpen: close => { this._closeKey = close; }});
    this._closeKey = null;
    if (answer === "key") return;               // it was pressed: macroKeyCaptured goes on
    this.keyFor = null;
    bat.call("key_capture_cancel");
    if (answer === "No hotkey") this.setMacroKey(m, "");
  },

  /* Returns true when the pressed key was for a hotkey (and not for the code). */
  macroKeyCaptured(msg) {
    const m = this.keyFor;
    if (!m) return false;
    this.keyFor = null;
    if (this._closeKey) this._closeKey("key");
    if (msg.combo) this.setMacroKey(m, msg.combo);
    return true;
  },

  async setMacroKey(m, combo) {
    const r = await bat.call("hotkey_set", "macro:" + m.id, combo);
    if (!r.ok) return bat.toast(r.message, "error", 6000);
    bat.toast(r.message || (combo ? `${prettyCombo(combo)} starts and stops "${m.name}".` : `"${m.name}" has no hotkey now.`), r.message ? "warn" : "ok", 5000);
  },

  /* Code from somewhere else (a profile, a recording, an example, a version) replaces the code
     in the editor. The old code is kept as a version, and Ctrl+Z brings it back too. */
  async replaceCode(code, why) {
    await bat.call("macro_keep", this.macros.current, why, this.editor.value);
    this.editor.replaceAll(code);
    await this.saveNow(false);
  },

  /* The last versions of a macro's code: look at one, bring it back. */
  async showVersions(m) {
    await this.saveNow(false);
    const list = await bat.call("macro_versions", m.id);
    const back = el(`<div class="dialog-back"><div class="dialog versions"><h3>Versions of "${esc(m.name)}"</h3>
      <p class="dim">AutoKit keeps the last 20: at each start of a changed macro, before its code is replaced, and now and then while you write.</p>
      <div class="ver-cols"><div class="ver-list"></div><pre class="ver-code"></pre></div>
      <div class="row"><button class="btn btn-primary use" disabled>Bring this one back</button><button class="btn copy" disabled>Copy</button><button class="btn close">Close</button></div></div></div>`);
    const box = back.querySelector(".ver-list"), pre = back.querySelector(".ver-code"), use = back.querySelector(".use"), cp = back.querySelector(".copy");
    let code = null;
    const close = () => back.remove();
    const look = async (v, row) => {
      code = await bat.call("macro_version", m.id, v.n);
      box.querySelectorAll(".ver").forEach(x => x.classList.toggle("on", x === row));
      pre.textContent = code.length > 60000 ? code.slice(0, 60000) + "\n... (the rest is not shown here)" : code;
      pre.scrollTop = 0;
      use.disabled = cp.disabled = false;
    };
    if (!list.length) { box.append(hintEl("No versions yet. The first one is kept when you start the macro.")); pre.style.display = "none"; }
    for (const v of list) {
      const row = el(`<button class="ver"><b>${esc(fmtWhen(v.t))}</b><span>${esc(v.why)} · ${v.lines} line${v.lines === 1 ? "" : "s"}</span><span class="dim">${esc(v.first)}</span></button>`);
      row.onclick = () => look(v, row);
      box.append(row);
    }
    use.onclick = async () => {
      close();
      if (this.macros.current !== m.id && !await this.openMacro(m.id)) return;
      await this.replaceCode(code, "Before another version came back");
      bat.toast("The old version is back. Ctrl+Z brings the other one back.", "ok", 5000);
    };
    cp.onclick = () => copy(code);
    back.querySelector(".close").onclick = close;
    back.addEventListener("keydown", e => { if (e.key === "Escape") close(); });
    back.addEventListener("pointerdown", e => { if (e.target === back) close(); });
    trapTab(back);
    document.body.append(back);
    const first = box.querySelector(".ver");
    if (first) { first.click(); first.focus(); } else back.querySelector(".close").focus();
  },

  async copyForAI() {
    await this.saveNow(false);
    const r = await bat.call("macro_for_ai", this.editor.value);
    const c = await bat.call("copy_text", r.text, true);
    if (!c || !c.ok) {
      try { await navigator.clipboard.writeText(r.text); }
      catch (e) { return bat.toast("Could not copy: " + ((c && c.message) || e), "error"); }
    }
    bat.toast("Copied for an AI: your code" + (r.problems ? ", its problems" : "") + " and the macro language. Add your question at the end.", "ok", 8000);
  },
};
window.macroTabs = macroTabs;
