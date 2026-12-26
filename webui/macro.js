/* The Macro page: code editor, live check, Run settings, Problems / Log, Profiles. */
"use strict";

const MAX_LOG = 1000;  // the Log keeps the newest lines only

class MacroPage {
  constructor(t) {
    this.tool = t;
    this.problemsList = [];
    this._seq = 0;
    this.runbar = new RunBar(t, () => this.toggle());
    const {el: page, body} = pageShell("macro", t.name, t.summary, {runbar: this.runbar, scroll: false});
    this.el = page;
    // Pause / Continue and Next line: shown while the macro runs
    this.paused = false;
    this.pauseBtn = el(`<button class="btn run-extra" title="Pause the macro at its next line (${esc(bat.data.pause_key || "F10")})">⏸ Pause</button>`);
    this.stepBtn = el('<button class="btn run-extra" title="Run one line, then pause again">⏭ Next line</button>');
    this.pauseBtn.onclick = () => bat.call(this.paused ? "macro_resume" : "macro_pause");
    this.stepBtn.onclick = () => bat.call("macro_step");
    this.runbar.button.after(this.pauseBtn, this.stepBtn);

    // -- how often it runs, and the test mode: next to the Start button
    this.repeat = seg(["Once", "Times", "Loop"], "Once", v => this.repeatChanged(v, true));
    this.count = el('<input class="input" inputmode="numeric" maxlength="7" title="How many times the code runs. Variables start fresh each time.">');
    this.countWrap = el('<span class="run-count"><span class="dim">times</span></span>');
    this.countWrap.prepend(this.count);
    this.count.addEventListener("input", () => this.saveSoon());
    this.testMode = toggleButton("Test mode", on => {
      this.saveSoon();
      this.testChanged();
      if (on) bat.toast("Test mode: nothing is really clicked or typed. The Log shows what the macro would do.", "warn", 6000);
    }, "The macro runs (and reads the screen), but every click, key and move is only written in the Log.");
    const mode = el('<div class="run-mode"></div>');
    mode.append(this.testMode, this.repeat, this.countWrap);
    this.runbar.statusEl.after(mode);

    // -- above the code: the macros (tabs), and what you can put into the code
    const code = el('<div class="card macro-code"></div>');
    this.macros = bat.data.macros;                  // the tabs: several macros (macros.js)
    this.runId = null;                              // the macro that runs (or ran last)
    this.tabsEl = el('<div class="macro-tabs" role="tablist"></div>');
    this.tabsEl.addEventListener("wheel", e => { if (e.deltaY && !e.shiftKey) { this.tabsEl.scrollLeft += e.deltaY; e.preventDefault(); } }, {passive: false});
    this.view = seg(["Code", "Blocks"], "Code", v => this.setView(v, true));
    this.view.classList.add("macro-view");
    this.view.title = "The same macro, as code or as blocks to drag";
    const bar = el(`<div class="macro-bar"><div class="macro-tools"><button class="btn examples">Examples ▾</button><button class="btn insert">Insert ▾</button>
      <span class="split-btn"><button class="btn rec"></button><button class="btn rec-more" title="What is recorded">▾</button></span>
      <button class="btn files">Save / Share ▾</button><button class="btn full"></button></div></div>`);
    const tools = bar.querySelector(".macro-tools");
    tools.prepend(this.view);
    bar.prepend(this.tabsEl);
    this.recBtn = tools.querySelector(".rec");
    this.recBtn.onclick = () => this.toggleRecord();
    this.insertBtn = tools.querySelector(".insert");
    this.insertBtn.onclick = () => this.menu.toggle();
    this.fullBtn = tools.querySelector(".full");
    this.fullBtn.onclick = () => this.setFull(!this.full);

    // -- the code
    const w = bat.data.macro_words;
    this.editor = new CodeEditor({keywords: new Set(w.keywords), commands: new Set(w.commands), builtins: new Set(w.builtins)}, {
      onChange: () => this.changed(), onSave: () => this.saveNow(true), onCheck: () => this.checkNow(true),
      onCaret: before => this.signature(before), complete: word => this.completions(word)});
    this.blocks = new BlocksView(this);             // the same macro as blocks (blocks.js)

    // -- below it: the problems, the variables and the log (a click opens them)
    this.out = el('<div class="macro-out" hidden><div class="out-grip" title="Drag to resize"></div></div>');
    this.problemsEl = el('<div class="panel"></div>');
    this.logEl = el('<div class="panel log"></div>');
    this.varsEl = el('<div class="panel vars"></div>');
    this.clearBtn = el('<button class="btn btn-sm out-clear">Clear</button>');
    this.clearBtn.onclick = () => this.logEl.replaceChildren();
    this.out.append(this.problemsEl, this.varsEl, this.logEl, this.clearBtn);
    this.outResize(this.out.querySelector(".out-grip"));
    this.tabs = el(`<div class="out-tabs" role="tablist"><button role="tab" data-v="Problems" class="check-label" title="The problems in the code (Ctrl+Enter checks it again)"></button>
      <button role="tab" data-v="Variables" title="The variables and their values while the macro runs">Variables</button><button role="tab" data-v="Log" title="What the macro writes with Log(...), and what it did">Log</button></div>`);
    this.tabs.value = "";
    this.checkLabel = this.tabs.querySelector(".check-label");
    for (const b of this.tabs.children) b.onclick = () => {
      if (this.tabs.value === b.dataset.v) return this.showTab("", true);
      this.showTab(b.dataset.v, true);
      if (b.dataset.v === "Problems") this.checkNow(true);
    };
    this.foot = el('<div class="code-foot"></div>');
    const bottom = el(`<div class="code-bottom"><button class="btn btn-sm ai" title="Copies your code, what is wrong with it, and the whole macro language as one text. Paste it into a chat with an AI and ask your question. (Is there a password in your code? Take it out first.)">Copy for AI</button><button class="btn btn-sm lang" title="Save the whole macro language as a text file, where you choose: the rules, every command, the examples and the key names. For you, or to give to an AI so it can write macros for you.">⤓ Language .txt</button></div>`);
    bottom.prepend(this.tabs, this.foot);
    bottom.querySelector(".lang").onclick = () => saveLanguageFile();
    bottom.querySelector(".ai").onclick = () => this.copyForAI();
    code.append(bar, this.editor.el, this.blocks.el, this.out, bottom);
    body.append(code);

    // -- the menus
    this.menu = new InsertMenu(this, this.insertBtn);
    this.examplesBtn = tools.querySelector(".examples");
    this.examples = new ExamplesMenu(this, this.examplesBtn);
    this.examplesBtn.onclick = () => this.examples.toggle();
    this.buildWords();
    this.signature("");

    // -- recording: what is recorded (the small arrow next to Record)
    const opt = (key, text, on) => { const r = switchRow(text, on, () => { this.saveSoon(); this.summarize(); }); r.classList.add("small"); r.dataset.key = key; return r; };
    this.recOpts = [opt("moves", "Mouse movement", true), opt("clicks", "Clicks and wheel", true),
                    opt("keys", "Keyboard keys", true), opt("type_text", "Letters as Type(...)", true),
                    opt("waits", "Pauses (Wait)", true), opt("minimize", "Minimize this window", true),
                    opt("pictures", "Pictures of clicks (smart)", false)];
    this.recOpts[6].title = "Takes a small picture where you click. The macro waits for that picture and clicks on it, " +
      "wherever it is on the screen then. The pictures go into the Image Library.";
    this.recOpts[3].title = "Typed letters become one Type(\"...\") line. Off: every key is its own Press(...).";
    this.recOpts[5].title = "Minimize AutoKit while recording (it comes back when you stop).";
    this.recBox = el('<div class="rec-opts"></div>');
    this.recBox.append(...this.recOpts);
    const recKeys = keyLabel(el('<div class="hint rec-hint"></div>'), "{record} starts and stops, {emergency} stops too", "{emergency} stops it");
    this.recMenu = new Popover(tools.querySelector(".rec-more"), "What is recorded", [this.recBox, recKeys]);
    this.recording = !!bat.data.recording;
    this.updateRecordButton();
    this.lastRecorded = null;

    // -- save and share: the code of the open macro as a file, and the profiles (the code with its run settings)
    this.profiles = new ProfileCard("macro", () => this.collect(), d => this.loadProfile(d));
    this.profiles.nameNow = () => this.openOne.name;
    const codeFile = el(`<div class="card code-files"><div class="card-title"><span>The code of this macro</span></div>
      <div class="row"><button class="btn saveas" title="Saves the code as a file where you want (Name.akc). It is a text: any editor can open it.">Save as...</button>
      <button class="btn out" title="Send the code as a file, with the pictures it uses, with an app of this PC (WhatsApp, mail ...): Windows' Share window opens">Share...</button>
      <button class="btn copyfile" title="Copies the code as a file. Press Ctrl+V in a chat (Discord, WhatsApp, a mail ...) to send it.">Copy file</button></div></div>`);
    for (const [cls, how] of [["saveas", "save"], ["out", "share"], ["copyfile", "file"]]) codeFile.querySelector("." + cls).onclick = () => this.codeFile(this.openOne, how);
    this.profiles.el.querySelector(".card-title span").textContent = "Profiles: the code with Once / Times / Loop";
    this.files = new Popover(tools.querySelector(".files"), "", [codeFile, this.profiles.el]);

    this.setFull(false);
    this.renderVars([], false);
    const out = bat.data.macro_out || {};           // the panel below the code, like the last time
    if (out.h) this.out.style.height = out.h + "px";
    this.showTab(out.tab || "");
    this.apply(bat.data.macro, false);
    this.running();
    if (bat.data.macro_view === "blocks") this.setView("Blocks");
  }

  /* Full size: only the code, in a window as big as the screen. The same button goes back. */
  setFull(on, byWindow = true) {
    const was = !!this.full;
    this.full = on;
    document.documentElement.toggleAttribute("data-full", on);
    this.fullBtn.innerHTML = `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="${
      on ? "M14 2 9.5 6.5M9.5 2.8v3.7h3.7M2 14l4.5-4.5M6.5 13.2V9.5H2.8" : "M9.8 6.2 14 2M10.3 2H14v3.7M6.2 9.8 2 14M2 10.3V14h3.7"}"/></svg>${on ? "Normal size" : "Full size"}`;
    this.fullBtn.title = on ? "Back to the normal size" : "Only the code, as big as the screen";
    this.fullBtn.classList.toggle("btn-primary", on);
    if (was !== on && byWindow) bat.call("window_full", on).catch(() => {});
  }

  /* The panel below the code gets higher or lower with the mouse. */
  outResize(grip) {
    grip.addEventListener("pointerdown", e => {
      if (e.button !== 0) return;
      e.preventDefault();
      grip.setPointerCapture(e.pointerId);
      const y0 = e.clientY, h0 = this.out.offsetHeight, most = h0 + (this.blocks.active ? this.blocks.el : this.editor.el).offsetHeight - 120;
      const move = ev => { this.out.style.height = Math.round(Math.max(70, Math.min(most, h0 + y0 - ev.clientY))) + "px"; };
      const up = () => {
        for (const [name, f] of [["pointermove", move], ["pointerup", up], ["pointercancel", up]]) grip.removeEventListener(name, f);
        grip.classList.remove("drag");
        this.saveOut();
      };
      grip.classList.add("drag");
      grip.addEventListener("pointermove", move);
      grip.addEventListener("pointerup", up);
      grip.addEventListener("pointercancel", up);
    });
    grip.addEventListener("dblclick", () => { this.out.style.height = ""; this.saveOut(); });
  }

  saveOut() {
    bat.data.macro_out = {tab: this.tabs.value, h: parseInt(this.out.style.height, 10) || 0};
    bat.call("set_setting", "ui.macro_out", bat.data.macro_out);
  }

  /* Code or blocks: two ways to look at the same macro. */
  setView(v, byUser = false) {
    const on = v === "Blocks", ed = this.editor, b = this.blocks;
    this.view.set(v);
    if (on === b.active) return;
    if (on) {
      const line = ed.value.slice(0, ed.ta.selectionStart).split("\n").length;
      b.active = true;
      ed.other = b;
      ed.el.hidden = true;
      b.el.hidden = false;
      b.load(ed.value);
      b.setProblems(this.problemsList);
      b.setRunLine(ed.runLine);
      if (line > 1) b.goto(line);
    } else {
      const now = ed.value, line = b.lineNow();
      b.active = false;
      ed.other = null;
      b.el.hidden = true;
      ed.el.hidden = false;
      ed.value = b.start;                  // so one Ctrl+Z in the code takes back what the blocks changed
      ed.replaceAll(now);
      ed.render();
      ed.setProblems(this.problemsList);
      ed.goto(line);
    }
    this.insertBtn.style.display = on ? "none" : "";
    this._footShown = "";
    this.signature("");
    if (byUser) {
      bat.data.macro_view = on ? "blocks" : "code";
      bat.call("set_setting", "ui.macro_view", bat.data.macro_view);
      (on ? b.space : ed.ta).focus({preventScroll: true});
    }
  }

  get openOne() { return this.macros.list.find(m => m.id === this.macros.current) || {id: this.macros.current, name: "Macro"}; }

  // -- settings ---------------------------------------------------------------------------
  collect() {
    const record = {};
    for (const r of this.recOpts) record[r.dataset.key] = r.get();
    return {id: this.macros.current, code: this.editor.value, repeat: this.repeat.value, count: this.count.value.trim(), record,
            test: this.testMode.get()};
  }

  /* A profile goes into the open macro. Its old code is not lost: Ctrl+Z, or the versions. */
  async loadProfile(data) {
    const code = typeof data.code === "string" ? data.code : "";
    if (code !== this.editor.value) await this.replaceCode(code, "Before a profile was loaded");
    this.apply(data, true, false);
  }

  apply(data, save, withCode = true) {
    data = data || {};
    if (withCode) {
      this.editor.setRunLine(0);
      this.editor.value = typeof data.code === "string" ? data.code : "";
    }
    this.repeat.set(["Once", "Times", "Loop"].includes(data.repeat) ? data.repeat : "Once");
    this.count.value = data.count || "10";
    this.testMode.set(!!data.test);
    this.testChanged();
    const record = data.record && typeof data.record === "object" ? data.record : {};
    for (const r of this.recOpts) r.set(record[r.dataset.key] ?? (r.dataset.key !== "pictures"));
    this.summarize();
    this.repeatChanged(this.repeat.value, false);
    this.checkNow(false);
    if (save) this.saveNow(false);
  }

  repeatChanged(v, save) {
    this.countWrap.style.display = v === "Times" ? "" : "none";
    this.repeat.title = {
      Once: "Once: runs the code one time",
      Times: "Times: runs the code as often as you say",
      Loop: `Loop: runs the code again and again until you stop it (${this.tool.hotkey || "the hotkey"} or ${bat.data.emergency})`,
    }[v];
    if (save) this.saveSoon();
  }

  changed() {
    clearTimeout(this._checkJob);
    this._checkJob = setTimeout(() => this.checkNow(false), 350);
    this.saveSoon();
  }

  saveSoon() {
    clearTimeout(this._saveJob);
    this._saveJob = setTimeout(() => this.saveNow(false), 300);
  }

  saveNow(tell) {
    clearTimeout(this._saveJob);
    const done = bat.call("tool_save", "macro", this.collect());
    if (tell) bat.toast("Saved.", "ok", 1500);
    return done;
  }

  hide() {
    this.saveNow(false);
    if (this.full) this.setFull(false);
    if (this.watching) { this.watching = false; bat.call("macro_watch", false); }
  }

  show() {
    this._shownTab = null;             // (a page that is hidden cannot scroll: now the open macro's tab comes into view)
    this.renderTabs();
    if (this.tabs.value === "Variables" && !this.watching) { this.watching = true; bat.call("macro_watch", true); }
  }

  // -- checking -----------------------------------------------------------------------------
  async checkNow(byUser) {
    clearTimeout(this._checkJob);
    const seq = ++this._seq;
    const problems = await bat.call("macro_check", this.editor.value);
    if (seq !== this._seq) return;            // the code changed meanwhile: a newer check follows
    this.problemsList = problems;
    this.editor.setProblems(problems);
    this.renderProblems();
    if (!byUser) return;
    this.showTab("Problems");
    const first = problems.find(p => p.level === "error");
    if (first) this.editor.goto(first.line, true);
    else if (problems.some(p => p.level === "warning")) bat.toast("No errors. Look at the warnings.", "warn");
    else bat.toast(problems.length ? "The code looks good. There are some tips to make it shorter." : "The code looks good.", "ok");
  }

  renderProblems() {
    const all = this.problemsList;
    const ps = all.filter(p => p.level !== "tip"), tips = all.filter(p => p.level === "tip");
    const errors = ps.filter(p => p.level === "error").length, warnings = ps.length - errors;
    const parts = [];
    if (errors) parts.push(`${errors} error${errors === 1 ? "" : "s"}`);
    if (warnings) parts.push(`${warnings} warning${warnings === 1 ? "" : "s"}`);
    const tipText = tips.length ? `${tips.length} tip${tips.length === 1 ? "" : "s"}` : "";
    this.checkLabel.textContent = ps.length ? parts.join(", ") : "✓ No problems" + (tipText ? " · 💡 " + tipText : "");
    this.checkLabel.className = "check-label " + (errors ? "error" : (warnings ? "warn" : "ok"));
    this.checkLabel.classList.toggle("on", this.tabs.value === "Problems");
    const frag = document.createDocumentFragment();
    if (!ps.length) frag.appendChild(el('<div class="ok-line">✓  No problems found.</div>'));
    for (const p of ps.slice(0, 200)) {
      const row = el(`<div class="problem ${p.level}"><i class="pdot"></i><span class="pline">Line ${p.line}</span><span>${esc(p.text)}</span></div>`);
      row.onclick = () => this.editor.goto(p.line, true);
      frag.appendChild(row);
    }
    if (ps.length > 200) frag.appendChild(el(`<div class="hint">... and ${ps.length - 200} more.</div>`));
    if (tips.length) {
      frag.appendChild(el(`<div class="tips-head">💡 Tips: not mistakes, ways to make the code shorter or clearer</div>`));
      for (const p of tips.slice(0, 50)) {
        const row = el(`<div class="problem tip"><i class="pdot">💡</i><span class="pline">Line ${p.line}</span><span>${esc(p.text)}</span></div>`);
        row.onclick = () => this.editor.goto(p.line, true);
        frag.appendChild(row);
      }
    }
    this.problemsEl.replaceChildren(frag);
  }

  /* Problems, Variables or Log below the code. "" closes the panel. */
  showTab(name, byUser = false) {
    this.tabs.value = name;
    for (const b of this.tabs.children) { b.classList.toggle("on", b.dataset.v === name); b.setAttribute("aria-selected", b.dataset.v === name); }
    this.out.hidden = !name;
    this.problemsEl.style.display = name === "Problems" ? "" : "none";
    this.varsEl.style.display = name === "Variables" ? "" : "none";
    this.logEl.style.display = this.clearBtn.style.display = name === "Log" ? "" : "none";
    const watch = name === "Variables";
    if (watch !== !!this.watching) { this.watching = watch; bat.call("macro_watch", watch); }
    if (name === "Log") {
      this.logNews(0);
      this.logEl.scrollTop = this.logEl.scrollHeight;   // the newest lines
    }
    if (byUser) this.saveOut();
  }

  /* The Log is closed: its button says how many lines are new. */
  logNews(n) {
    this.newLines = n;
    this.tabs.querySelector('[data-v="Log"]').textContent = n ? `Log (${n > 999 ? "999+" : n})` : "Log";
  }

  // -- running --------------------------------------------------------------------------------
  toggle() {
    if (bat.tools.macro.running) return bat.call("tool_stop", "macro");
    return this.start();
  }

  get here() { return this.runId === null || this.runId === this.macros.current; }   // the open macro is the one that runs

  async start() {
    this.saveNow(false);
    const r = await bat.call("tool_start", "macro", this.collect());
    if (!r.ok) {
      this.runbar.setStatus(r.message, "error");
      const m = /^Line (\d+):/.exec(r.message || "");
      this.showTab("Problems");
      if (m) this.editor.goto(+m[1], true);
      return r;
    }
    this.editor.setRunLine(0);
    return r;
  }

  running() {
    const on = !!bat.tools.macro.running;
    this.runbar.setRunning(on);
    this.el.classList.toggle("running", on);
    this.renderTabs();
    if (!on) this.setPaused(false);
    this.pauseBtn.style.display = this.stepBtn.style.display = on ? "" : "none";
    this.updateRecordButton();
  }

  setPaused(on, line = 0) {
    this.paused = on;
    this.pauseBtn.textContent = on ? "▶ Continue" : "⏸ Pause";
    this.pauseBtn.classList.toggle("btn-primary", on);
    this.stepBtn.disabled = !on;
    this.editor.el.classList.toggle("paused", on);
    if (on && line && this.here) this.editor.setRunLine(line, true);
  }

  testChanged() {
    this.el.classList.toggle("test-mode", this.testMode.get());
  }

  // -- the Variables tab
  renderVars(rows, running) {
    this.varsRows = rows;
    if (!rows.length) {
      this.varsEl.replaceChildren(el(`<div class="hint vars-empty">${running ? "No variables yet." :
        "The macro's variables and their values show here while it runs (and after it ends). " +
        "Pause it (" + esc(bat.data.pause_key || "F10") + ") to look at them one line at a time."}</div>`));
      return;
    }
    const frag = document.createDocumentFragment();
    for (const v of rows) {
      const sw = v.swatch ? `<i class="swatch" style="background:${v.swatch}"></i>` : "";
      frag.appendChild(el(`<div class="var-row"><span class="vname">${esc(v.name)}</span>` +
        `<span class="vval">${sw}${esc(v.value)}</span><span class="vkind">${esc(v.kind)}</span></div>`));
    }
    this.varsEl.replaceChildren(frag);
  }

  mouse(m) { this.menu.mouse(m); this.blocks.mouse(m); }

  // -- the Image Library changed: check the code again (picture names), update the menu
  libraryChanged() {
    this.checkNow(false);
    this.menu.build();
    this.blocks.libraryChanged();
  }

  async keysChanged() {           // a key was named, renamed or blocked: the code is checked again
    this.checkNow(false);
    this.menu.keyCombos = (await bat.keysData()).combos;
    this.menu.build();
  }

  pictureChange(m) {    // a picture was renamed or deleted: the code follows
    const code = this.editor.value;
    const changed = pictureCodeChange(code, m);
    if (changed === code) return;
    this.editor.replaceAll(changed);
    this.saveNow(false);
    bat.toast(m.t === "library_renamed" ? `The macro now uses the new name "${m.new}".`
      : "The picture numbers in the macro were updated (a picture was deleted).", "ok", 5000);
  }

  summarize() {
    const o = {};
    for (const r of this.recOpts) o[r.dataset.key] = r.get();
    const parts = [];
    if (o.moves) parts.push("Movement");
    if (o.clicks) parts.push("Clicks");
    if (o.keys) parts.push("Keys");
    if (o.waits) parts.push("Pauses");
    if (o.clicks && o.pictures) parts.push("Pictures");
    this.recBtn.title = "Records your mouse and keyboard as a macro: " + (parts.join(", ").toLowerCase() || "nothing is switched on (the small arrow)") +
      (o.keys && o.type_text ? ". Typed letters become Type(...)" : "") + (o.minimize ? ". The window is minimized while recording." : ".");
  }

  // -- recording ----------------------------------------------------------------------------------
  hotkeysChanged() {                  // Settings > Hotkeys
    this.updateRecordButton();
    for (const r of bat.data.hotkey_table || []) {         // the macros' own hotkeys are in that list too
      const m = r.name.startsWith("macro:") && this.macros.list.find(x => x.id === r.name.slice(6));
      if (m) { m.hotkey = r.combo; m.key = r.text; }
    }
    this.renderTabs();
    this.menu.build();                // Insert > Position (F9)
    this.pauseBtn.title = `Pause the macro at its next line (${bat.data.pause_key || "F10"})`;
  }

  updateRecordButton() {
    const key = bat.data.record_key;
    this.recBtn.innerHTML = this.recording ? `<i class="rec-dot"></i>Stop (${esc(key)})` : `<i class="rec-dot"></i>Record (${esc(key)})`;
    this.recBtn.classList.toggle("recording", this.recording);
    this.recBtn.disabled = !this.recording && !!bat.tools.macro.running;
  }

  async toggleRecord() {
    if (this.recording) return bat.call("record_stop");
    const r = await bat.call("record_start", this.collect());
    if (!r.ok) bat.toast(r.message, "error", 6000);
  }

  async recorded(m) {
    if (!m.code) return;
    bat.show("macro");
    const code = m.code, what = `${m.info.actions} action${m.info.actions === 1 ? "" : "s"}`;
    await this._asking;                   // a recording before this one is still waiting for its answer
    const current = this.editor.value;
    let choice = "Replace";
    if (current.trim() && current !== this.lastRecorded) {
      this._asking = choose("What should happen with the recorded code?",
        `${what} in ${m.info.lines} line${m.info.lines === 1 ? "" : "s"}. There is other code in the editor.`,
        ["New macro", "Replace", "Paste at end", "Copy", "Throw it away"], {firm: true});
      choice = await this._asking;
      this._asking = null;
    }
    if (choice === "New macro") { if (!await this.newMacro(code, "Recording")) choice = "Copy"; else this.lastRecorded = this.editor.value; }
    if (choice === "Replace") { await this.replaceCode(code, "Before a recording replaced it"); this.lastRecorded = this.editor.value; }
    else if (choice === "Paste at end") { this.editor.appendText(code); this.lastRecorded = null; this.saveNow(false); }
    else if (choice === "Copy") { copy(code); return; }
    else if (choice !== "New macro") return;
    this.runbar.setStatus(`Recorded ${what}.` + (choice === "Replace" ? " Ctrl+Z brings the old code back." : ""), "ok");
  }

  // -- the help line under the editor: what the command at the caret wants --------------------------
  signature(before) {
    if (this.blocks && this.blocks.active) {
      this.foot.className = "code-foot";
      this.foot.textContent = "Drag blocks, or click one to add it  ·  Del delete  ·  Ctrl+D copy  ·  Alt+↑↓ move  ·  Ctrl+Z undo  ·  right-click for more";
      return;
    }
    const ref = this.cmdIndex;
    let depth = 0, inText = false, arg = 0, name = null;
    for (let i = before.length - 1; i >= 0; i--) {   // the innermost open bracket before the caret
      const ch = before[i];
      if (ch === '"') { inText = !inText; continue; }
      if (inText) continue;
      if (ch === ")") depth++;
      else if (ch === "(") {
        if (depth === 0) { const m = /([A-Za-z_]\w*)\s*$/.exec(before.slice(0, i)); name = m && m[1].toLowerCase(); break; }
        depth--;
      } else if (ch === "," && depth === 0) arg++;
    }
    let c = name && ref && ref[name];
    if (!c && name) c = this.userFunction(name);
    if (!c) {
      if (this._footShown !== "keys") {
        this._footShown = "keys";
        this.foot.className = "code-foot";
        this.foot.textContent = "Tab indent  ·  Ctrl+Space suggest  ·  Ctrl+/ note  ·  Ctrl+D copy line  ·  Alt+↑↓ move line  ·  Ctrl+S save  ·  Ctrl+Enter check";
      }
      return;
    }
    const key = name + ":" + arg;
    if (this._footShown === key) return;
    this._footShown = key;
    const parts = c.params.map((p, i) => {
      const t = esc(p.default === null ? p.name : `${p.name}=${p.default}`);
      return i === arg ? `<b>${t}</b>` : t;
    });
    for (const f of c.flags || []) parts.push(`[${esc(f)}]`);
    if (c.variadic) parts.push("<b>value, ...</b>");
    const p = c.params[arg];
    this.foot.className = "code-foot sig";
    this.foot.innerHTML = `<span class="sig-call">${esc(c.name)}(${parts.join(", ")})</span>` +
      `<span class="sig-help">${esc(p ? p.name + ": " + p.text : c.help)}</span>`;
  }

  /* One of the macro's own functions, shaped like a command for the help line (or null). */
  userFunction(name) {
    const m = new RegExp("^[ \\t]*function[ \\t]+(" + name + ")\\b[ \\t]*(?:\\(([^)]*)\\))?", "mi").exec(this.editor.value);
    if (!m) return null;
    const params = (m[2] || "").split(",").map(x => x.trim()).filter(Boolean)
      .map(p => ({name: p, text: "a value for your function", default: null}));
    return {name: m[1], params, flags: [], variadic: false, help: "Your own function (written in this macro)."};
  }

  // -- autocomplete ---------------------------------------------------------------------------------
  buildWords() {
    const ref = bat.data.reference;
    this.cmdIndex = {};
    this.words = [];
    for (const g of ref.groups) for (const c of g.items) {
      this.cmdIndex[c.name.toLowerCase()] = c;
      this.words.push({label: c.name, insert: c.name + "(|)", kind: "command", detail: c.usage.slice(c.name.length)});
    }
    for (const k of ["if", "else", "end", "repeat", "while", "loop", "break", "continue", "stop", "and", "or", "not", "between", "contains", "true", "false",
                     "always", "together", "lock", "once", "interrupt", "function", "return"])
      this.words.push({label: k, insert: k, kind: "keyword", detail: ""});
    for (const b of ref.builtins) this.words.push({label: b, insert: b, kind: "value", detail: ""});
  }

  completions(word) {
    const w = word.toLowerCase();
    const vars = new Map();
    for (const m of this.editor.value.matchAll(/^[ \t]*([A-Za-z_]\w*)\s*=(?!=)/gm)) vars.set(m[1].toLowerCase(), m[1]);
    // the macro's own functions, and their values (inside the function)
    const funcs = [];
    for (const m of this.editor.value.matchAll(/^[ \t]*function[ \t]+([A-Za-z_]\w*)[ \t]*(?:\(([^)]*)\))?/gmi)) {
      funcs.push({label: m[1], insert: m[1] + "(|)", kind: "function", detail: "(" + (m[2] || "").trim() + ")"});
      for (const p of (m[2] || "").split(",")) if (p.trim()) vars.set(p.trim().toLowerCase(), p.trim());
    }
    const all = this.words.concat(funcs, [...vars.values()].map(v => ({label: v, insert: v, kind: "variable", detail: ""})));
    const starts = all.filter(x => x.label.toLowerCase().startsWith(w));
    const inside = all.filter(x => !x.label.toLowerCase().startsWith(w) && x.label.toLowerCase().includes(w) && w.length >= 3);
    return starts.sort((a, b) => a.label.length - b.label.length).concat(inside);
  }

  handle(m) {
    if (m.t === "recording") {
      this.recording = m.on;
      this.updateRecordButton();
      if (m.on) {
        const t = Math.floor(m.seconds);
        this.runbar.setStatus(`Recording  ${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}  ·  ${m.actions} action${m.actions === 1 ? "" : "s"}`, "error");
      } else this.runbar.setStatus("Recording stopped.", "info");
      return;
    }
    if (m.t === "recorded") return this.recorded(m);
    if (m.t === "picked" || m.t === "overlay" || m.t === "captured_image") return m.for === "block" ? this.blocks.picked(m) : this.menu.picked(m);
    if (m.t === "captured") return this.macroKeyCaptured(m) || (this.blocks.waiting ? this.blocks.picked(m) : this.menu.keyCaptured(m));
    if (m.t === "macros") { this.macros = m.macros; return this.renderTabs(); }
    if (m.t === "library_renamed" || m.t === "library_renumbered") return this.pictureChange(m);
    if (m.t === "mouse") return this.mouse(m);
    if (m.t === "vars") return this.renderVars(m.rows, m.running);
    if (m.macro !== undefined && m.macro !== this.runId) { this.runId = m.macro; this.renderTabs(); }
    if (m.t === "paused") {
      this.setPaused(true, m.line);
      this.runbar.setStatus(m.text + (bat.data.pause_key === NO_KEY ? "  ·  Continue goes on" : `  ·  ${bat.data.pause_key || "F10"} or Continue goes on`), "warn");
      if (m.vars) this.renderVars(m.vars, true);
      return;
    }
    if (m.t === "resumed") {
      this.setPaused(false);
      this.runbar.setStatus("Running", "running");
      return;
    }
    if (m.t === "status") {
      if (this.paused && m.kind === "running") return;   // it stays "Paused" until Continue
      this.runbar.setStatus(m.text, m.kind);
      if (m.kind === "running" && m.text === "Starting...") {
        this.logNews(0);
        this.addLog([[null, `── Started${m.macro_name ? ` "${m.macro_name}"` : ""} ${new Date().toLocaleTimeString()} ──`]], "sep");
      }
      if (m.kind === "running" && m.line && this.here) this.editor.setRunLine(m.line, document.activeElement !== this.editor.ta);
    } else if (m.t === "done") {
      this.setPaused(false);
      this.editor.setRunLine(0);
      this.runbar.setStatus(m.text, m.kind);
      if (m.kind === "error") {
        this.addLog([[m.line, "Error: " + (m.error || m.text).replace(/^Line \d+: /, "")]], "error");
        if (m.line && this.here) this.editor.goto(m.line, true);
        this.showTab("Log");
      } else {
        this.addLog([[null, m.kind === "ok" ? "── Finished ──" : "── Stopped ──"]], "sep");
      }
    } else if (m.t === "log") {
      if (m.dropped) this.addLog([[null, `(${m.dropped.toLocaleString()} lines skipped: the macro logs too fast to show all)`]], "sep");
      this.addLog(m.rows);
    }
  }

  addLog(rows, cls = "") {
    const box = this.logEl;
    const atBottom = box.offsetParent === null || box.scrollTop + box.clientHeight >= box.scrollHeight - 4;
    const frag = document.createDocumentFragment();
    for (const [line, text] of rows) {
      const row = document.createElement("div");
      row.className = "log-row " + cls;
      if (line) {
        const n = document.createElement("span");
        n.className = "ln";
        n.textContent = line;
        row.appendChild(n);
      }
      row.appendChild(document.createTextNode(text));
      frag.appendChild(row);
    }
    box.appendChild(frag);
    if (this.tabs.value !== "Log" && cls !== "sep") this.logNews((this.newLines || 0) + rows.length);
    while (box.childElementCount > MAX_LOG) box.firstElementChild.remove();
    if (atBottom) box.scrollTop = box.scrollHeight;
  }
}
Object.assign(MacroPage.prototype, macroTabs);
window.MacroPage = MacroPage;


/* A choice between a few buttons (the recorder asks this). Resolves to the button text, or
   "Cancel". firm: only a button answers it - a click next to the window or Esc must not throw
   something away. onOpen(close): close(answer) closes it from outside. */
function choose(title, text, buttons, {firm = false, onOpen = null} = {}) {
  return new Promise(resolve => {
    const back = el(`<div class="dialog-back"><div class="dialog wide"><h3>${esc(title)}</h3><p class="dim">${esc(text)}</p><div class="row"></div></div></div>`);
    const done = v => { back.remove(); resolve(v); };
    buttons.forEach((b, i) => {
      const btn = el(`<button class="btn ${i === 0 ? "btn-primary" : ""}">${esc(b)}</button>`);
      btn.onclick = () => done(b);
      back.querySelector(".row").appendChild(btn);
    });
    if (!firm) {
      back.addEventListener("keydown", e => { if (e.key === "Escape") done("Cancel"); });
      back.addEventListener("pointerdown", e => { if (e.target === back) done("Cancel"); });
    } else back.addEventListener("pointerdown", e => {
      if (e.target !== back) return;
      const d = back.querySelector(".dialog");
      d.classList.remove("nudge"); void d.offsetWidth; d.classList.add("nudge");      // "answer me first"
    });
    trapTab(back);
    document.body.appendChild(back);
    back.querySelector(".btn").focus();
    if (onOpen) onOpen(done);
  });
}

/* Save a text file where the person chooses (Windows' Save dialog), or as a download. */
/* The whole macro language as a text file, saved where you choose. It is made from the app's
   code each time (every command, the examples, your own key names), so it is always up to date. */
async function saveLanguageFile() {
  const text = await bat.call("macro_reference_text");
  const {how} = await saveTextFile(bat.data.language_file || "AutoKit macro language.txt", text);
  if (how === "saved") bat.toast("Saved the macro language as a text file.", "ok");
  else if (how === "downloaded") bat.toast("The macro language was saved in your Downloads folder.", "ok", 5000);
}

/* Gives {how: "saved", "downloaded" or "cancelled", name: the name you gave the file}. */
async function saveTextFile(name, text, {ext = ".txt", type = "text/plain", about = "Text file", raw = false} = {}) {
  if (!raw) text = text.replace(/\n/g, "\r\n");
  if (window.pywebview && bat.api && bat.api.save_file) {      // this window cannot save files itself: Python asks where
    const r = await bat.call("save_file", name, text, about, ext);
    if (!r.ok && !r.cancelled) bat.toast(r.message, "error", 7000);
    return {how: r.ok ? "saved" : "cancelled", name: r.name || name};
  }
  const blob = new Blob([text], {type});
  if (window.showSaveFilePicker) {
    try {
      const handle = await window.showSaveFilePicker({suggestedName: name, types: [{description: about, accept: {[type]: [ext]}}]});
      const w = await handle.createWritable();
      await w.write(blob);
      await w.close();
      return {how: "saved", name: handle.name || name};
    } catch (e) {
      if (e && e.name === "AbortError") return {how: "cancelled", name};
    }
  }
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.appendChild(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  return {how: "downloaded", name};
}

/* The Insert menu: pick a spot / area / color from the screen, blocks, every command.
   Type to search, arrows to move, Enter to insert. */
class ExamplesMenu {
  /* Ready-made macros (Anti-AFK, a clicker with a human rhythm ...): one click puts one in the editor. */
  constructor(page, button) {
    this.page = page;
    this.button = button;
    this.el = el(`<div class="insert-menu examples-menu" hidden><div class="im-group" style="padding-top:2px">Examples: click one to put it in the editor</div><div class="im-list"></div>
      <div class="im-foot"><button class="btn export">The whole language as a text file...</button></div>
      <div class="hint" style="font-size:11.5px;margin-top:6px">For you or an AI: every command, the rules and these examples (the same as the Language .txt button).</div></div>`);
    this.el.querySelector(".export").onclick = () => { this.close(); saveLanguageFile(); };
    this.el.dataset.nosave = "1";
    const list = this.el.querySelector(".im-list");
    (bat.data.macro_examples || []).forEach((ex, i) => {
      const row = el(`<div class="im-row" data-i="${i}"><div class="im-name">${esc(ex.name)}</div><div class="im-help">${esc(ex.about)}</div></div>`);
      row.onclick = () => this.choose(ex);
      list.appendChild(row);
    });
    document.addEventListener("pointerdown", e => {
      if (!this.el.hidden && !this.el.contains(e.target) && e.target !== this.button) this.close();
    });
    document.body.appendChild(this.el);
  }

  toggle() { this.el.hidden ? this.open() : this.close(); }

  open() {
    const r = this.button.getBoundingClientRect();
    this.el.hidden = false;
    const w = this.el.offsetWidth;
    this.el.style.left = Math.max(8, Math.min(r.right - w, innerWidth - w - 8)) + "px";
    this.el.style.top = (r.bottom + 6) + "px";
    this.el.style.maxHeight = Math.max(240, innerHeight - r.bottom - 50) + "px";
  }

  close() { this.el.hidden = true; }

  async choose(ex) {
    this.close();
    const now = this.page.editor.value.trim();
    let how = "Replace";
    if (now && now !== ex.code.trim()) {
      how = await choose(`The example "${ex.name}"`, "There is code in the editor. Where should the example go?",
        ["New macro", "Replace", "Cancel"]);
      if (how === "Cancel") return;
    }
    if (how === "New macro") { if (!await this.page.newMacro(ex.code, ex.name)) return; }
    else if (now !== ex.code.trim()) await this.page.replaceCode(ex.code, "Before an example replaced it");
    const key = bat.tools.macro && bat.tools.macro.hotkey;
    bat.toast(`Example: ${ex.name}. ${key ? key + " or " : ""}Start runs it.`, "ok", 3000);
  }
}

class InsertMenu {
  constructor(page, button) {
    this.page = page;
    this.button = button;
    this.el = el(`<div class="insert-menu" hidden><input class="input search" placeholder="Search commands..." spellcheck="false">
      <div class="im-list"></div><div class="im-foot"><button class="btn export">Export command list...</button>
      <span class="hint">A text file with every command, for you or an AI.</span></div></div>`);
    this.el.dataset.nosave = "1";
    this.search = this.el.querySelector(".search");
    this.list = this.el.querySelector(".im-list");
    this.el.querySelector(".export").onclick = () => this.exportList();
    this.search.addEventListener("input", () => this.render());
    this.search.addEventListener("keydown", e => this.key(e));
    this.list.addEventListener("pointerdown", e => {
      const row = e.target.closest(".im-row");
      if (row) { e.preventDefault(); this.choose(this.items[+row.dataset.i]); }
    });
    document.addEventListener("pointerdown", e => {
      if (!this.el.hidden && !this.el.contains(e.target) && e.target !== this.button) this.close();
    });
    document.body.appendChild(this.el);
    this.build();
    bat.keysData().then(d => { this.keyCombos = d.combos; this.build(); }).catch(() => {});
  }

  build() {
    const ref = bat.data.reference, key = bat.data.pick_key;
    this.all = [
      {group: "From the screen", name: "Picture (new)", help: "Drag a rectangle around something on the screen: it goes into the " +
        "Image Library and the code that finds it and clicks it is written for you.", pick: "picture"},
      {group: "From the screen", name: `Position (${key})`, help: key === NO_KEY ? "It needs a key: choose one for \"Pick a spot\" in Settings > Hotkeys." : `Move the mouse to a spot and press ${key}: writes it like 750x550.`, pick: "position"},
      {group: "From the screen", name: "Area", help: "Drag a rectangle on the screen: writes it like 100x200, 500x400.", pick: "area"},
      {group: "From the screen", name: "Color", help: "Click a pixel on the screen: writes its color like #FF8800.", pick: "color"},
      {group: "Keys", name: "Key (press it)", help: "Press any key or combo: writes Press(\"...\") with its name (inside brackets: just the name). " +
        "A key the app does not know gets a name first.", pick: "key"},
    ];
    for (const c of (this.keyCombos || [])) {
      this.all.push({group: "Keys", name: c.label, usage: `Press("${c.label}")`, help: `Your combo: ${c.text}.`, keyName: c.label});
    }
    for (const p of bat.data.library || []) {
      this.all.push({group: "Pictures in the Image Library", name: p.name, usage: `"${p.name}"`,
        help: `#${p.id} · ${p.w} x ${p.h} px. Inside SearchForImage( ) it writes the name; on its own line, the code that finds it and clicks it.`, picture: p.name});
    }
    for (const b of ref.blocks) this.all.push({group: "Blocks", name: b.name, usage: "", help: b.help, insert: b.insert, mode: "line"});
    for (const g of ref.groups) for (const c of g.items) {
      this.all.push({group: g.name, name: c.name, usage: c.usage, help: c.help, insert: c.insert, mode: c.returns ? "inline" : "line"});
    }
  }

  toggle() { this.el.hidden ? this.open() : this.close(); }

  open() {
    const ta = this.page.editor.ta;
    this.at = [ta.selectionStart, ta.selectionEnd];      // where to insert
    const r = this.button.getBoundingClientRect();
    this.el.hidden = false;
    const w = this.el.offsetWidth;
    this.el.style.left = Math.max(8, Math.min(r.right - w, innerWidth - w - 8)) + "px";
    this.el.style.top = (r.bottom + 6) + "px";
    this.el.style.maxHeight = Math.max(240, innerHeight - r.bottom - 50) + "px";
    this.search.value = "";
    this.render();
    this.search.focus();
  }

  close() { this.el.hidden = true; }

  render() {
    const q = this.search.value.trim().toLowerCase();
    const score = it => {     // the name first, then words in the help
      const n = it.name.toLowerCase();
      if (!q) return 0;
      if (n.startsWith(q)) return 1;
      if (n.includes(q)) return 2;
      if (it.group.toLowerCase().includes(q) || (it.help || "").toLowerCase().includes(q)) return 3;
      return 9;
    };
    this.items = this.all.map((it, i) => [score(it), i, it]).filter(x => x[0] < 9)
      .sort((a, b) => a[0] - b[0] || a[1] - b[1]).map(x => x[2]);
    if (q) this.items = this.items.map(it => Object.assign({}, it, {group: it.name.toLowerCase().includes(q) ? "Best matches" : "Also about " + this.search.value.trim()}));
    this.index = 0;
    let html = "", group = null;
    this.items.forEach((it, i) => {
      if (it.group !== group) { group = it.group; html += `<div class="im-group">${esc(group)}</div>`; }
      html += `<div class="im-row${i ? "" : " on"}" data-i="${i}"><div class="im-name">${esc(it.usage || it.name)}</div><div class="im-help">${esc(it.help || "")}</div></div>`;
    });
    this.list.innerHTML = html || '<div class="hint" style="padding:10px">Nothing found.</div>';
  }

  key(e) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!this.items.length) return;
      this.index = (this.index + (e.key === "ArrowDown" ? 1 : -1) + this.items.length) % this.items.length;
      const rows = this.list.querySelectorAll(".im-row");
      rows.forEach((r, i) => r.classList.toggle("on", i === this.index));
      rows[this.index].scrollIntoView({block: "nearest"});
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (this.items[this.index]) this.choose(this.items[this.index]);
    } else if (e.key === "Escape") {
      e.preventDefault();
      this.close();
      this.page.editor.ta.focus();
    }
  }

  choose(it) {
    this.close();
    const ed = this.page.editor;
    if (it.pick === "position") {
      if (noPickKey()) return;
      this.waiting = "position";
      this.page.runbar.setStatus(`Move the mouse to the spot, then press ${bat.data.pick_key}. ${bat.data.emergency} cancels.`, "running");
      return bat.call("pick_start", "macro", "insert");
    }
    if (it.picture) return this.insertPicture(it.picture);
    if (it.keyName) return this.insertKey(it.keyName);
    if (it.pick === "key") {
      this.waiting = "key";
      this.page.runbar.setStatus(`Press the key (or the combo) to write. ${bat.data.emergency} cancels.`, "running");
      return bat.call("key_capture", "macro");
    }
    if (it.pick === "picture") {
      this.waiting = "picture";
      return bat.call("library_capture", "macro", "insert");
    }
    if (it.pick === "area" || it.pick === "color") {
      this.waiting = it.pick;
      return bat.call("overlay_pick", "macro", it.pick === "area" ? "area" : "pixel", "insert");
    }
    ed.insertSnippet(it.insert, it.mode, this.at);
  }

  /* A key: inside the brackets of a command just its name, otherwise Press("name"). */
  insertKey(text) {
    const ed = this.page.editor, v = ed.ta.value, at = this.at || [ed.ta.selectionStart, ed.ta.selectionEnd];
    const before = v.slice(v.lastIndexOf("\n", at[0] - 1) + 1, at[0]);
    const open = (before.match(/\(/g) || []).length > (before.match(/\)/g) || []).length;
    ed.insertSnippet(open ? JSON.stringify(text) : `Press(${JSON.stringify(text)})|`, open ? "inline" : "line", at);
  }

  async keyCaptured(m) {
    if (this.waiting !== "key") return;
    this.waiting = null;
    this.page.runbar.setStatus("Ready", "info");
    if (m.unknown) {
      const name = await nameNewKey(m.unknown);
      if (name) this.insertKey((bat.data.key_labels || {})[name] || name);
      return;
    }
    if (!m.combo) return;
    if (m.problem && !/is used by/.test(m.problem)) return bat.toast(m.problem, "warn", 5000);
    this.insertKey(prettyCombo(m.combo).split(" + ").map(p => p.replace(/\s*\(.*\)\s*$/, "")).join("+"));
  }

  /* Inside the brackets of a command: just the name. Otherwise: find it and click it. */
  insertPicture(name) {
    const ed = this.page.editor, v = ed.ta.value, at = this.at || [ed.ta.selectionStart, ed.ta.selectionEnd];
    const before = v.slice(v.lastIndexOf("\n", at[0] - 1) + 1, at[0]);
    const open = (before.match(/\(/g) || []).length > (before.match(/\)/g) || []).length;
    if (open) return ed.insertSnippet(JSON.stringify(name), "inline", at);
    ed.insertSnippet(`Found = WaitForImage(${JSON.stringify(name)}, 5000)\nif Found:\n    MoveMouse(Found)\n    LeftClick()|\nend`, "line", at);
  }

  mouse(m) {
    if (this.waiting === "position") this.page.runbar.setStatus(`Press ${bat.data.pick_key} at (${m.x}, ${m.y})  ·  ${bat.data.emergency} cancels`, "running");
  }

  picked(m) {
    const what = this.waiting;
    if (!what || m.for !== "insert") return;
    this.waiting = null;
    if (m.t === "captured_image") return this.pictureTaken(m);
    this.page.runbar.setStatus("Ready", "info");
    let text = null;
    if (m.t === "picked" && m.pos) text = `${m.pos[0]}x${m.pos[1]}`;
    else if (m.t === "overlay" && m.value && what === "area") text = `${m.value[0]}x${m.value[1]}, ${m.value[2]}x${m.value[3]}`;
    else if (m.t === "overlay" && m.value && what === "color" && m.color) text = m.color;
    if (text) this.page.editor.insertSnippet(text, "inline", this.at);
  }

  async pictureTaken(m) {
    if (m.message) return bat.toast(m.message, "error", 7000);
    if (!m.item) return;
    let name = await dialog("A name for the new picture", {input: m.item.name, okText: "Save"});
    if (name && name !== m.item.name) {
      const r = await bat.call("library_rename", m.item.id, name);
      if (!r.ok) { bat.toast(r.message, "error", 5000); name = m.item.name; }
    }
    this.insertPicture(name || m.item.name);
  }

  exportList() {
    this.close();
    saveLanguageFile();
  }
}


/* Keep macro code in step with the Image Library: a renamed picture's name, and the numbers
   after a delete (the pictures below it move up; the deleted one's number becomes a name that
   does not exist, so the editor shows the problem). The same as core/imagelib.py does. */
function pictureCodeChange(code, m) {
  if (m.t === "library_renamed") {
    const re = new RegExp('"' + m.old.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + '"', "gi");
    return code.replace(re, () => JSON.stringify(m.new));
  }
  if (m.t === "library_renumbered") {
    return code.replace(/((?:SearchForImage|WaitForImage|MoveUntilTouch)\(\s*)(\d+)(?=\s*[,)])/gi, (all, head, num, at, text) => {
      const before = text.slice(text.lastIndexOf("\n", at - 1) + 1, at);
      if (!(num in m.changes) || (before.match(/"/g) || []).length % 2) return all;   // inside text: leave it
      const now = m.changes[num];
      return head + (now === null ? `"deleted picture ${num}"` : String(now));
    });
  }
  return code;
}
