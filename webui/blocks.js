/* The Macro page as blocks: build a macro by dragging, like in Scratch.

   The code stays the truth (blockcode.js reads it and writes it): every block is one line of
   the macro, and you can go to the code and back whenever you want. Nothing is lost: notes,
   and lines the blocks do not know, stay as they are. */
"use strict";

/* Friendlier names for the commands (the others get their own name, in words). */
const BLOCK_TITLES = {
  MoveMouse: "Move the mouse to", MoveMouseBy: "Move the mouse by", LeftClick: "Left click", RightClick: "Right click", MiddleClick: "Middle click",
  MouseDown: "Hold the mouse button", MouseUp: "Let go of the mouse button", Scroll: "Turn the wheel", Drag: "Drag", Jitter: "A spot near",
  Press: "Press", KeyDown: "Hold the key", KeyUp: "Let go of the key", Hotkey: "Press together", Type: "Type",
  Wait: "Wait", WaitUntil: "Wait until", Random: "A random number", Position: "Position", RGB: "Color",
  SearchForImage: "Find the picture", WaitForImage: "Wait for the picture", SearchForColor: "Find the color", WaitForColor: "Wait for the color",
  GetPixelColor: "The color of the pixel at", CheckPixel: "Is this pixel", MoveUntilTouch: "Aim at (FPS)",
  WindowActive: "Is this window in front", WindowExists: "Is this window open", FocusWindow: "Bring this window to the front", WaitForWindow: "Wait for the window",
  SetClipboard: "Copy this text", GetClipboard: "The copied text", Log: "Write in the log", Notify: "Show a message", PlaySound: "Play the sound",
  StopwatchStart: "Start the stopwatch", StopwatchPause: "Pause the stopwatch", StopwatchLap: "Stopwatch: a lap", StopwatchReset: "Stopwatch back to 0", StopwatchTime: "The time of the stopwatch",
  TimerStart: "Start the timer", TimerPause: "Pause the timer", TimerReset: "Reset the timer", TimerLeft: "The time left on the timer", WaitForTimer: "Wait until the timer ends",
  Flash: "Show big text on the screen", ShowOverlay: "Show the overlay", HideOverlay: "Hide the overlay",
  DetectorStart: "Start the Detector", DetectorStop: "Stop the Detector", DetectorOn: "Turn on the detector", DetectorOff: "Turn off the detector", DetectorFired: "How often it fired:",
  SoundLevel: "How loud the PC is now (%)", WaitForSound: "Wait for a sound louder than", WaitForRecordedSound: "Wait for the recorded sound", IdleTime: "How long you are away (ms)",
  WaitForChange: "Wait until the screen changes", WaitForFile: "Wait for a file in", IsKeyDown: "Is this key held down", WaitForKey: "Wait until you press",
  ProgramRunning: "Does this program run", CPU: "How busy the CPU is (%)", Battery: "The battery (%)", Online: "Is there internet",
};
const BLOCK_LABELS = {timeout: "at most", delay: "pause", hold: "hold", times: "times", accuracy: "accuracy %", crosshair: "crosshair", percent: "percent", tolerance: "tolerance"};
const BLOCK_ARGS = {          // the words before the fields of these commands ("" = none)
  random: {low: "from", high: "to"}, checkpixel: {position: "", color: "the color"}, jitter: {position: "", radius: "within"},
  waitforfile: {folder: "", pattern: "with the name"}, waitforsound: {level: ""}, waitforrecordedsound: {sound: ""}, movemouse: {position: ""},
};
const BLOCK_VARS = {spot: "Found", position: "Spot", color: "PixelColor", number: "Number", text: "Text", bool: "Answer"};

class BlocksView {
  constructor(page) {
    this.page = page;
    this.tree = null;
    this.sel = null;             // the chosen block: its id
    this.after = false;          // ... its lower end is chosen: new blocks go below it
    this.undo = []; this.redo = [];
    this.problems = [];
    this.runLine = 0;
    this.active = false;
    this.el = el(`<div class="bk-wrap" hidden><div class="bk-pal"><input class="input bk-search" placeholder="Search blocks..." spellcheck="false"><div class="bk-list"></div></div>
      <div class="bk-space" tabindex="0"><div class="bk-tree bk-body" data-owner="0" data-part="0"></div><button class="btn btn-sm bk-add">+ Add a block</button></div></div>`);
    this.el.dataset.nosave = "1";
    this.space = this.el.querySelector(".bk-space");
    this.treeEl = this.el.querySelector(".bk-tree");
    this.pal = this.el.querySelector(".bk-pal");
    this.search = this.el.querySelector(".bk-search");
    this.list = this.el.querySelector(".bk-list");
    this.search.addEventListener("input", () => this.renderPalette());
    this.el.querySelector(".bk-add").onclick = () => { this.pal.classList.toggle("open"); this.search.focus(); };
    this.catalog();
    this.renderPalette();
    this.list.addEventListener("pointerdown", e => {
      const row = e.target.closest(".bk-item");
      if (row && e.button === 0) { e.preventDefault(); this.drag(e, {item: this.items[+row.dataset.i], from: row}); }
    });
    this.list.addEventListener("keydown", e => {
      const row = e.target.closest(".bk-item");
      if (row && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); this.add(this.items[+row.dataset.i].code); }
    });
    this.space.addEventListener("pointerdown", e => this.down(e));
    this.space.addEventListener("keydown", e => this.key(e));
    this.space.addEventListener("contextmenu", e => {
      const box = e.target.closest(".bk");
      if (!box || e.target.closest("input")) return;
      e.preventDefault();
      this.choose(+box.dataset.id);
      this.menu(box.querySelector(".bk-more"), +box.dataset.id);
    });
    this.space.addEventListener("paste", e => {
      if (e.target.closest("input")) return;
      const text = e.clipboardData && e.clipboardData.getData("text");
      if (text && text.trim()) { e.preventDefault(); this.add(text.replace(/\r/g, "").replace(/\n+$/, "")); }
    });
  }

  // -- what there is ---------------------------------------------------------------------------
  static title(name) {
    return BLOCK_TITLES[name] || (name === name.toUpperCase() ? name : name.replace(/([a-z])([A-Z])/g, (_, a, b) => `${a} ${b.toLowerCase()}`));
  }

  catalog() {
    const ref = bat.data.reference, first = (bat.data.library || [])[0];
    const strip = s => s.replace("|", "").replace("Picture name", first ? first.name : "Picture name").split("\n").filter(l => l.trim()).join("\n");
    this.cmds = {};
    this.all = [];
    const names = {if: "If", "if / else": "If / else", repeat: "Repeat", while: "While", loop: "Loop forever", break: "Leave the loop", continue: "Next round",
      stop: "Stop the macro", variable: "Set a variable", note: "Note", function: "My own command (function)", return: "Give back a value"};
    const skip = ["else if", "function that gives back a value", "always value (kept up to date)"];
    const order = ["if", "if / else", "repeat", "loop", "while", "variable", "find a picture and click it"];
    const steps = ref.blocks.filter(b => !skip.includes(b.name)).sort((a, b) => ((order.indexOf(a.name) + 100) % 100) - ((order.indexOf(b.name) + 100) % 100));
    for (const b of steps) {
      const code = {note: "# note", variable: "Count = 0", return: "return Count"}[b.name] || strip(b.insert);
      this.all.push({group: "Steps", name: names[b.name] || b.name[0].toUpperCase() + b.name.slice(1), help: b.help, code, words: b.name});
    }
    for (const g of ref.groups) for (const c of g.items) {
      this.cmds[c.name.toLowerCase()] = Object.assign({g: g.name, title: BlocksView.title(c.name)}, c);
      const value = this.starter(c), as = /^\s*([A-Za-z_]\w*)\s*=(?!=)/.exec(c.example);
      this.all.push({group: g.name, name: BlocksView.title(c.name), help: c.help, words: c.name, value: c.returns ? value : "",
        code: c.returns && !/^wait/i.test(c.name) ? `${as ? as[1] : BLOCK_VARS[c.returns] || "Value"} = ${value}` : value});
    }
    for (const b of ref.builtins) this.all.push({group: "Values", name: b, help: "Put it into a field of a block.", words: b, value: b, code: `Value = ${b}`});
  }

  /* The command as it is when it is new: only what it needs. */
  starter(c) {
    const need = c.params.filter(p => p.default === null).length;
    const first = (bat.data.library || [])[0];
    const used = BlockCode.call(c.insert.replace("|", ""));
    if (!used) return c.name + "()";
    used.args = c.variadic ? [{pre: "", key: "", eq: "", raw: '"Hello"', post: ""}] : used.args.filter(a => !a.key).slice(0, need);
    used.args.forEach((a, i) => { if (first && c.params[i] && /^(image|target)$/.test(c.params[i].kind)) a.raw = BlockCode.quote(first.name); });
    return BlockCode.joinCall(used);
  }

  renderPalette() {
    const q = this.search.value.trim().toLowerCase();
    this.items = this.all.filter(x => !q || x.name.toLowerCase().includes(q) || x.words.toLowerCase().includes(q) || x.group.toLowerCase().includes(q));
    if (q && !this.items.length) this.items = this.all.filter(x => x.help.toLowerCase().includes(q));
    const frag = document.createDocumentFragment();
    let group = null;
    this.items.forEach((it, i) => {
      if (it.group !== group) { group = it.group; frag.append(el(`<div class="im-group">${esc(group)}</div>`)); }
      const row = el(`<button class="bk-item" data-g="${esc(it.group)}" data-i="${i}" title="${esc(it.help)}"><span>${esc(it.name)}</span></button>`);
      frag.append(row);
    });
    if (!this.items.length) frag.append(hintEl("Nothing found."));
    this.list.replaceChildren(frag);
  }

  /* The macro's own functions and variables, for the menus and for the names of values. */
  names() {
    const funcs = {}, vars = new Map();
    BlockCode.eachLine(this.tree, l => {
      const s = BlockCode.statement(l.core);
      if (s.form === "set") vars.set(s.name.toLowerCase(), s.name);
      if (s.form === "function") {
        const params = s.params.split(",").map(x => x.trim()).filter(Boolean);
        funcs[s.name.toLowerCase()] = {name: s.name, title: s.name, g: "Steps", params: params.map(p => ({name: p, kind: "any", default: null, text: "a value for your function"})),
          flags: [], help: "Your own function (written in this macro).", returns: null};
        for (const p of params) vars.set(p.toLowerCase(), p);
      }
    });
    this.funcs = funcs;
    this.vars = [...vars.values()];
  }

  command(name) { const k = name.toLowerCase(); return this.cmds[k] || (this.funcs || {})[k] || null; }
  params(raw) { const m = /^\s*([\p{L}_][\p{L}\p{N}_]*)/u.exec(raw), c = m && this.command(m[1]); return c ? c.params.map(p => p.name) : []; }

  // -- in and out -------------------------------------------------------------------------------
  /* Other code came in (another macro, a profile, an example ...). */
  load(code, keep = false) {
    if (!keep) { this.undo = []; this.redo = []; this.sel = null; this.after = false; this.start = code; }
    this.code = code;
    this.tree = BlockCode.parse(code);
    this.render();
    if (!keep) this.space.scrollTop = 0;
  }

  /* New code from the app while the blocks are open: Ctrl+Z brings the old one back. */
  external(code) {
    if (code === this.code) return;
    this.remember();
    this.load(code, true);
    this.put();
  }

  insertSnippet(snippet, mode) {
    if (mode === "line") this.add(snippet.replace("|", "").split("\n").filter(l => l.trim()).join("\n"));
  }

  remember(same = null) {
    const now = performance.now();
    if (same && this._same === same && now - this._when < 1500) { this._when = now; return; }     // typing in one field = one step
    this._same = same; this._when = now;
    this.undo.push({code: this.code, sel: this.sel});
    if (this.undo.length > 200) this.undo.shift();
    this.redo = [];
  }

  /* The code goes to the page: it is checked, saved, and runs from there. */
  put() {
    this.page.editor.ta.value = this.code;
    this.page.changed();
  }

  /* Something in one line changed. */
  changed(line) {
    const code = BlockCode.toCode(this.tree);
    if (code === this.code) return;
    this.remember(line);
    this.code = code;
    this.put();
  }

  /* The blocks themselves changed (moved, new, gone): fn changes the tree. */
  edit(fn) {
    if (fn() === false) return;
    const code = BlockCode.toCode(this.tree);
    if (code !== this.code) {
      this.remember();
      this.code = code;
      this.put();
    }
    this.render();
  }

  back(from, to) {
    const s = from.pop();
    if (!s) return;
    to.push({code: this.code, sel: this.sel});
    this._same = null;
    this.code = s.code;
    this.tree = BlockCode.parse(s.code);
    this.sel = null;
    this.render();
    this.put();
  }

  // -- drawing --------------------------------------------------------------------------------------
  render() {
    const top = this.space.scrollTop;
    this.names();
    this.lineEls = [];
    const lines = this.code.split("\n").length;
    this.tooLong = lines > 3000;
    if (this.tooLong) {
      this.treeEl.replaceChildren(hintEl(`This macro has ${lines.toLocaleString("en-US")} lines: too many for blocks. Use the code.`));
      return;
    }
    const frag = document.createDocumentFragment();
    this.fill(frag, this.tree.body);
    this.treeEl.replaceChildren(frag);
    if (!this.tree.body.some(n => n.kind !== "blank")) this.treeEl.append(el('<div class="bk-empty big">Drag a block here, or click one on the left.</div>'));
    this.number();
    this.paint();
    this.space.scrollTop = top;
  }

  fill(box, nodes) {
    for (const n of nodes) if (n.kind !== "blank") box.append(this.node(n));
  }

  number() {               // the line numbers of the blocks (for problems and for the line that runs)
    this.lineEls = [];
    let n = 0;
    BlockCode.eachLine(this.tree, (l, node, where, i) => { n++; l.n = n; l.node = node; l.where = where; l.part = i; });
    for (const h of this.treeEl.querySelectorAll("[data-line]")) if (h._line) this.lineEls[h._line.n] = h;
  }

  bodyEl(node, part, nodes) {
    const body = el(`<div class="bk-body" data-owner="${node.id}" data-part="${part}"></div>`);
    this.fill(body, nodes);
    if (!nodes.some(n => n.kind !== "blank")) body.append(el('<div class="bk-empty">Drag blocks here</div>'));
    return body;
  }

  node(n) {
    const box = el(`<div class="bk ${n.kind}" data-id="${n.id}"></div>`);
    box.append(this.head(n, n.line, "head"));
    if (n.kind === "block") {
      box.append(this.bodyEl(n, 0, n.body));
      n.parts.forEach((p, i) => box.append(this.head(n, p.line, "else", i), this.bodyEl(n, i + 1, p.body)));
      const foot = el(`<div class="bk-foot" data-line="1">${n.end ? "" : "<span>no end</span>"}</div>`);
      if (n.end) foot._line = n.end;
      box.append(foot);
    }
    box.dataset.g = this.group(n);
    return box;
  }

  group(n) {
    if (n.kind === "note") return "Note";
    if (n.kind === "block") return "Steps";
    const s = BlockCode.statement(n.line.core);
    if (s.form === "code") return "Code";
    if (s.form !== "call" && s.form !== "set") return "Steps";
    const raw = s.form === "set" ? (BlockCode.alwaysValue(s.expr) || {raw: s.expr}).raw : s.expr;
    const c = BlockCode.call(raw), known = c && this.command(c.name);
    return known ? known.g : "Steps";
  }

  /* One line as a row of words and fields. */
  head(node, line, where, part = 0) {
    const head = el('<div class="bk-head" data-line="1"></div>');
    head._line = line;
    const say = t => head.append(el(`<span class="bk-say">${esc(t)}</span>`));
    const s = node.kind === "note" ? {form: "note"} : BlockCode.statement(line.core);
    const put = () => { const t = BlockCode.joinStatement(s); if (t !== null) { BlockCode.setCore(line, t); this.changed(line); } };
    const slot = (key, kind) => head.append(this.slot(s[key], kind, v => { s[key] = v; put(); }, {node}));
    switch (s.form) {
      case "note": {
        head.append(el('<span class="bk-say">📝</span>'));
        const w = this.input(line.note.replace(/^# ?/, ""), {cls: "wide", max: 2000});
        w.addEventListener("input", () => { line.note = w.value ? "# " + w.value : "#"; this.changed(line); });
        head.append(w);
        break;
      }
      case "if": say("If"); slot("expr", "cond"); break;
      case "elseif": say("Else if"); slot("expr", "cond"); break;
      case "while": say("While"); slot("expr", "cond"); break;
      case "repeat": say("Repeat"); slot("expr", "count"); say("times"); break;
      case "return": say("Give back"); slot("expr", "any"); break;
      case "else": say("Else"); break;
      case "loop": say("Loop forever"); break;
      case "together": say("At the same time"); break;
      case "lock": say("Without interruptions"); break;
      case "break": say("Leave the loop"); break;
      case "continue": say("Next round"); break;
      case "stop": say("Stop the macro"); break;
      case "always": this.alwaysHead(head, s, put, node); break;
      case "function": {
        say("My command");
        const name = this.input(s.name, {}), params = this.input(s.params, {ph: "no values"});
        name.addEventListener("input", () => { if (/^[\p{L}_][\p{L}\p{N}_]*$/u.test(name.value)) { s.name = name.value; put(); } });
        params.addEventListener("input", () => { if (/^[\p{L}\p{N}_,\s]*$/u.test(params.value)) { s.params = params.value; put(); } });
        params.title = "The values it gets, with commas between them, like: Spot, Times";
        head.append(name, el('<span class="bk-say dim">with</span>'), params);
        break;
      }
      case "set": {
        const name = this.input(s.name, {cls: "var"});
        name.title = "The name of the variable";
        name.addEventListener("input", () => {
          const good = /^[\p{L}_][\p{L}\p{N}_]*$/u.test(name.value);
          name.classList.toggle("bad", !good);
          if (good) { s.name = name.value; put(); }
        });
        const v = BlockCode.alwaysValue(s.expr);
        head.append(name, el(`<span class="bk-say">${v ? "= always, every" : "="}</span>`));
        if (v) {
          const now = () => { s.expr = v.pre + v.every + v.mid + v.raw; put(); };
          head.append(this.slot(v.every, "time", x => { v.every = x; now(); }, {node}), this.slot(v.raw, "any", x => { v.raw = x; now(); }, {node}));
        } else slot("expr", "any");
        break;
      }
      case "call": head.append(...this.callParts(BlockCode.call(s.expr, this.params(s.expr)), c => { s.expr = BlockCode.joinCall(c); put(); }, node, true)); break;
      default: {
        const w = this.input(line.core, {cls: "wide code", max: 5000});
        w.title = "A line of code that has no block of its own";
        w.addEventListener("input", () => { if (w.value.trim()) { BlockCode.setCore(line, w.value.trim()); this.changed(line); } });
        head.append(w);
      }
    }
    if (line.note && node.kind !== "note") {
      const note = el('<span class="bk-note" title="Click to change the note"></span>');
      note.textContent = line.note;
      note.onclick = () => this.noteOf(node, line);
      head.append(note);
    }
    const tools = el('<span class="bk-tools"></span>');
    if (where === "else") {
      const x = el('<button class="icon-btn" title="Remove this part">✕</button>');
      x.onclick = () => {
        const had = node.parts[part].body.filter(n => n.kind !== "blank").length;
        this.edit(() => { node.parts.splice(part, 1); });
        if (had) bat.toast(`Removed this part and ${had} block${had === 1 ? "" : "s"} in it. Ctrl+Z brings ${had === 1 ? "it" : "them"} back.`, "info", 5000);
      };
      tools.append(x);
    } else {
      if (s.form === "if" && !node.parts.some(p => /^else\s*:$/i.test(p.line.core))) {
        const plus = el('<button class="icon-btn" title="Add: else, else if">+</button>');
        plus.onclick = () => popMenu(plus, [{label: "Else", hint: "what to do when it is not true", value: "else:"}, {label: "Else if", hint: "another condition", value: "else if Count > 5:"}],
          v => this.edit(() => {
            const p = {line: {indent: node.line.indent, core: v, gap: "", note: ""}, body: []};
            node.parts.push(p);
          }));
        tools.append(plus);
      }
      const more = el('<button class="icon-btn bk-more" title="Duplicate, delete, note ...">⋯</button>');
      more.onclick = () => { this.choose(node.id); this.menu(more, node.id); };
      tools.append(more);
    }
    head.append(tools);
    head.classList.toggle("two", tools.childElementCount > 1);
    return head;
  }

  alwaysHead(head, s, put, node) {
    const say = t => head.append(el(`<span class="bk-say">${esc(t)}</span>`));
    const word = w => s.args.slice(1).find(a => a.raw.toLowerCase() === w);
    say("Always, every");
    head.append(this.slot(s.args[0] ? s.args[0].raw : "100", "time", v => {
      if (s.args[0]) s.args[0].raw = v; else s.args.unshift({pre: "", key: "", eq: "", raw: v, post: ""});
      put();
    }, {node}));
    if (s.cond !== null) {
      say("if");
      head.append(this.slot(s.cond, "cond", v => { s.cond = v; put(); }, {node}));
    }
    for (const [w, text, title] of [["once", "only once", "Only the first time it is true"], ["interrupt", "the rest waits", "The main code waits while these lines run"]]) {
      const b = el(`<button class="bk-flag" title="${title}">${text}</button>`);
      b.classList.toggle("on", !!word(w));
      b.onclick = () => {
        const had = word(w);
        if (had) s.args.splice(s.args.indexOf(had), 1);
        else {
          if (!s.args.length) s.args.push({pre: "", key: "", eq: "", raw: "100", post: ""});
          s.args.push({pre: " ", key: "", eq: "", raw: w, post: ""});
        }
        b.classList.toggle("on", !had);
        put();
      };
      head.append(b);
    }
  }

  /* A command with its fields. c = BlockCode.call(...); set(c) after a change. */
  callParts(c, set, node, whole = false) {
    const cmd = this.command(c.name), out = [el(`<span class="bk-say${cmd ? "" : " bad"}" title="${esc(cmd ? cmd.help : "AutoKit does not know this command.")}">${esc(cmd ? cmd.title : c.name)}</span>`)];
    const flags = cmd ? (cmd.flags || []).map(f => f.toLowerCase()) : [];
    const isFlag = a => !a.key && flags.includes(a.raw.toLowerCase());
    const params = cmd ? cmd.params : [];
    let pos = 0;
    const used = new Set(), redraw = () => { set(c); this.redraw(node); };
    c.args.forEach((a, i) => {
      if (isFlag(a)) {
        const b = el(`<button class="bk-flag on" title="Click to take it away">${esc(a.raw)}</button>`);
        b.onclick = () => { c.args.splice(i, 1); redraw(); };
        out.push(b);
        return;
      }
      const at = a.key ? params.findIndex(p => p.name.toLowerCase() === a.key.toLowerCase()) : pos++;
      const p = params[at] || null;
      if (p) used.add(p.name);
      const needed = params.filter(x => x.default === null);
      const own = p && (BLOCK_ARGS[c.name.toLowerCase()] || {})[p.name];
      const label = !p ? (a.key || "") : own !== undefined ? own : p.default === null && needed.length === 1 ? "" : BLOCK_LABELS[p.name] || p.name;
      const opt = p ? p.default !== null : c.args.length > 1 || !(cmd && cmd.variadic);
      const last = a.key || !c.args.slice(i + 1).some(x => !x.key);              // it can go without moving the others
      const wrap = el(`<span class="bk-arg">${label ? `<span class="bk-lab">${esc(label)}</span>` : ""}</span>`);
      if (p) wrap.title = `${p.name}: ${p.text}`;
      wrap.append(this.slot(a.raw, p ? p.kind : "any", v => { a.raw = v; set(c); }, {node, param: p && p.name, cmd: c.name}));
      if (opt && last) {
        const x = el('<button class="bk-x" title="Take it away (the normal value is used then)">✕</button>');
        x.onclick = () => { if (c.args[i + 1]) c.args[i + 1].pre = a.pre; c.args.splice(i, 1); redraw(); };
        wrap.append(x);
      }
      out.push(wrap);
    });
    const missing = params.filter(p => !used.has(p.name));
    const free = flags.filter(f => !c.args.some(a => isFlag(a) && a.raw.toLowerCase() === f));
    if (cmd && (missing.length || free.length || cmd.variadic)) {
      const plus = el('<button class="icon-btn bk-plus" title="More values">+</button>');
      plus.onclick = () => popMenu(plus, [...missing.map(p => ({label: BLOCK_LABELS[p.name] || p.name, hint: p.text, value: p})),
        ...free.map(f => ({label: f, hint: "an extra word of this command", value: {flag: f}})), ...(cmd.variadic ? [{label: "One more value", value: {more: true}}] : [])],
      p => {
        const arg = {pre: "", key: "", eq: "", raw: "", post: "", fresh: true};
        const lastPlain = c.args.reduce((n, a, i) => a.key || isFlag(a) ? n : i + 1, 0);
        if (p.flag) { arg.raw = p.flag; c.args.splice(c.args.filter(a => !a.key).length, 0, arg); }
        else if (p.more) { arg.raw = '"text"'; c.args.push(arg); }
        else {
          arg.raw = BlocksView.example(p, c.name);
          const next = params.indexOf(p) === pos && !c.args.some(a => a.key || isFlag(a));
          if (next) c.args.splice(lastPlain, 0, arg);
          else { arg.key = p.name; arg.eq = "="; c.args.push(arg); }
        }
        redraw();
      });
      out.push(plus);
    }
    return out;
  }

  /* A first value for a field that was empty. */
  static example(p) {
    const d = p.default;
    if (d && /^(-?\d+(\.\d+)?|"[^"]*")$/.test(d) && d !== "0") return d;
    return {time: "1000", position: p.name === "to" ? "960x540" : "0x0", speed: "700", number: "10", count: "2", text: '"text"', button: '"right"', key: '"W"', color: "#FF0000"}[p.kind] || "1";
  }

  // -- fields ------------------------------------------------------------------------------------------
  input(value, {cls = "", ph = "", max = 400} = {}) {
    const w = el(`<input class="bf ${cls}" spellcheck="false" maxlength="${max}" placeholder="${esc(ph)}">`);
    const size = () => { w.style.width = cls.includes("wide") ? "" : `calc(${Math.max(ph && !w.value ? ph.length : 1, Math.min(34, w.value.length)) + 0.6}ch + ${/fx/.test(cls) ? 28 : 18}px)`; };
    w.value = value;
    size();
    w.addEventListener("input", size);
    return w;
  }

  /* A value in the code as a field, or as several when it has parts (A > B, A and B, a command).
     set(text) is called for every good change. */
  slot(raw, kind, set, info = {}) {
    const e = BlockCode.expr(raw, r => this.params(r));
    const box = el('<span class="bx"></span>');
    box._drop = v => { set(v); this.redraw(info.node); };             // a block with a value was dropped on it
    const say = t => box.append(el(`<span class="bk-say">${esc(t)}</span>`));
    const part = (i, k) => box.append(this.slot(e.texts[i], k, v => { e.texts[i] = BlockCode.wrapped(v, e); set(BlockCode.joinExpr(e)); }, info));
    const choice = (values, now, fn) => {
      const s = el(`<select class="bf op">${values.map(v => `<option value="${esc(v)}">${esc({"!=": "≠", "<=": "≤", ">=": "≥", "==": "="}[v] || v)}</option>`).join("")}</select>`);
      s.value = now;
      s.onchange = () => { fn(s.value); set(BlockCode.joinExpr(e)); };
      box.append(s);
    };
    const away = (title, fn) => {
      const x = el(`<button class="bk-x" title="${title}">✕</button>`);
      x.onclick = () => { fn(); set(BlockCode.joinExpr(e)); this.redraw(info.node); };
      BlocksView.glue(box, x);
    };
    box.classList.toggle("leaf", e.type === "call" || e.type === "value");
    if (e.type === "logic") {
      box.classList.add("many");
      e.texts.forEach((t, i) => {
        if (i) choice(["and", "or"], e.op, v => { e.op = v; e.texts = e.texts.map(x => BlockCode.wrapped(x, e)); e.seps = e.seps.map(() => ` ${v} `); this.redraw(info.node); });
        part(i, "cond");
        away("Take this condition away", () => { e.texts.splice(i, 1); e.seps.splice(Math.max(0, i - 1), 1); });
      });
    } else if (e.type === "not") {
      say("not");
      away("Without not", () => { e.lead = /^\s*/.exec(e.lead)[0]; });
      part(0, "cond");
    }
    else if (e.type === "paren") { say("("); part(0, kind); say(")"); }
    else if (e.type === "compare") {
      const other = t => this.kindOf(t);
      part(0, other(e.texts[1]));
      choice(["=", "!=", "<", ">", "<=", ">=", "contains"], e.op === "==" ? "=" : e.op, v => { e.op = v; e.seps[0] = ` ${v} `; });
      part(1, other(e.texts[0]));
    } else if (e.type === "between") { part(0, "any"); say("between"); part(1, "any"); say("and"); part(2, "any"); }
    else if (e.type === "call") {
      const pill = el('<span class="bk-pill"></span>'), known = this.command(e.name);
      if (known) pill.dataset.g = known.g;
      pill.append(...this.callParts(e, c => set(BlockCode.joinCall(c)), info.node));
      const x = el('<button class="bk-x" title="A plain value instead">✕</button>');
      x.onclick = () => { set(kind === "cond" ? "true" : BlocksView.plain(kind)); this.redraw(info.node); };
      BlocksView.glue(pill, x);
      box.append(pill);
    } else this.leaf(box, raw, kind, set, info);
    if (e.type === "value" || (kind === "cond" && e.type !== "logic" && e.type !== "not")) this.moreButton(box, raw, kind, set, info, () => BlockCode.joinExpr(e));
    return box;
  }

  /* Puts a small button next to the last part of a box, so it never stands on a line alone. */
  static glue(box, button) {
    const last = box.lastElementChild;
    if (!last || box.classList.contains("leaf")) return box.append(button);
    if (last.classList.contains("bk-part")) return last.append(button);
    const both = el('<span class="bk-part"></span>');
    last.replaceWith(both);
    both.append(last, button);
  }

  static plain(kind) {
    return {time: "500", number: "5", count: "2", speed: "700", text: '"text"', key: '"W"', position: "960x540", color: "#FF0000", offset: "50x0", byte: "128", image: '"Picture"', target: "#FF0000", button: '"left"'}[kind] || "5";
  }

  /* Comparing with a color or a text: the other side is one too. */
  kindOf(raw) {
    if (/^\s*#/.test(raw) || /PixelColor/i.test(raw)) return "color";
    if (/^\s*"/.test(raw) || /^\s*(Window\.Title|GetClipboard)/i.test(raw)) return "text";
    if (/^\s*-?\d+x-?\d+/.test(raw)) return "position";
    return "any";
  }

  leaf(box, raw, kind, set, info) {
    const literal = BlockCode.isText(raw), trimmed = raw.trim();
    const good = (w, v) => {
      const p = BlockCode.problem(v);
      w.classList.toggle("bad", !!p);
      w.title = p;
      if (!p) set(v);
      return !p;
    };
    const asCode = () => {            // the value as it stands in the code
      const w = this.input(trimmed, {cls: "fx"});
      let last = trimmed;
      w.addEventListener("input", () => { if (good(w, w.value.trim())) last = w.value.trim(); });
      w.addEventListener("change", () => {
        const t = BlockCode.expr(w.value.trim()).type;
        if (!w.classList.contains("bad") && (t !== "value" || BlockCode.isText(w.value) !== literal || ["image", "color", "button", "target", "key"].includes(kind))) this.redraw(info.node);
        else if (w.classList.contains("bad")) { w.value = last; w.dispatchEvent(new Event("input")); }
      });
      box.append(w);
      return w;
    };
    const asText = (cls = "") => {     // a text: what is inside the quotes
      const q = el('<span class="bf-q"></span>');
      const w = this.input(BlockCode.textOf(raw), {cls: "text " + cls, max: 4000});
      w.addEventListener("input", () => set(BlockCode.quote(w.value)));
      q.append(w);
      box.append(q);
      return w;
    };
    const select = (items, now) => {
      const s = el('<select class="bf"></select>');
      for (const [v, t] of items) { const o = document.createElement("option"); o.value = v; o.textContent = t; s.append(o); }
      s.value = now;
      box.append(s);
      return s;
    };
    const button = (text, title, fn) => { const b = el(`<button class="bk-x on" title="${esc(title)}">${text}</button>`); b.onclick = fn; box.append(b); };
    if (kind === "image" || (kind === "target" && !trimmed.startsWith("#"))) {
      const lib = bat.data.library || [], num = /^\d+$/.test(trimmed);
      if (!literal && !num) return asCode();
      const now = num ? (lib.find(p => String(p.id) === trimmed) || {name: "#" + trimmed}).name : BlockCode.textOf(raw);
      const here = lib.find(p => p.name.toLowerCase() === now.toLowerCase());
      const s = select([...(here ? [] : [["?" + now, `${now} (not in the library)`]]), ...lib.map(p => ["=" + p.name, p.name]), ["+", "A new picture from the screen..."],
        ...(kind === "target" ? [["#", "A color instead..."]] : [])], here ? "=" + here.name : "?" + now);
      s.onchange = () => {
        if (s.value === "+") { s.value = here ? "=" + here.name : "?" + now; return this.pick("picture", v => { set(v); this.redraw(info.node); }); }
        if (s.value === "#") { set("#FF0000"); return this.redraw(info.node); }
        if (s.value[0] === "=") set(BlockCode.quote(s.value.slice(1)));
      };
      return;
    }
    if (kind === "button" && (literal || !trimmed)) {
      const now = BlockCode.textOf(raw).toLowerCase();
      const s = select([["left", "left"], ["right", "right"], ["middle", "middle"]], now);
      s.onchange = () => set(BlockCode.quote(s.value));
      return;
    }
    if (info.cmd && /^playsound$/i.test(info.cmd) && literal) {
      const s = select(["beep", "ding", "error", "question"].map(x => [x, x]), BlockCode.textOf(raw).toLowerCase());
      s.onchange = () => set(BlockCode.quote(s.value));
      return;
    }
    if (/^#[0-9a-f]{6}$/i.test(trimmed)) {
      const c = el('<input type="color" class="bf-color" title="Choose a color">');
      c.value = trimmed.toLowerCase();
      const w = asCode();
      box.insertBefore(c, w);
      c.addEventListener("input", () => { w.value = c.value.toUpperCase(); w.dispatchEvent(new Event("input")); });
      w.addEventListener("input", () => { if (/^#[0-9a-f]{6}$/i.test(w.value)) c.value = w.value.toLowerCase(); });
      w.addEventListener("paste", e => {         // a copied color in another form (rgb(255, 136, 0) ...) becomes #FF8800
        const p = parseColor(e.clipboardData && e.clipboardData.getData("text"));
        if (p) { e.preventDefault(); w.value = p; w.dispatchEvent(new Event("input")); }
      });
      button("⌖", "Take a color from the screen", () => this.pick("color", v => { set(v); this.redraw(info.node); }));
      return;
    }
    if (kind === "key" && literal) {
      const w = asText("key");
      w.setAttribute("list", "bk-keys");
      BlocksView.keyNames();
      button("⌨", "Press the key", () => this.pick("key", v => { set(v); this.redraw(info.node); }));
      return;
    }
    if (literal) {
      asText();
      if (info.param === "title") button("▾", "Choose one of the open windows", async () => {
        const b = box.querySelector(".bk-x.on"), list = await bat.call("windows_list").catch(() => []);
        popMenu(b, (list || []).map(w => ({label: w.title, hint: w.program, value: w.title})), v => { set(BlockCode.quote(v)); this.redraw(info.node); }, {title: "Windows that are open", empty: "No open windows were found."});
      });
      return;
    }
    asCode();
    if (kind === "position" || /^-?\d+x-?\d+$/i.test(trimmed) && kind !== "offset") button("⌖", `Take a spot from the screen (${bat.data.pick_key})`, () => this.pick("position", v => { set(v); this.redraw(info.node); }));
    if (kind === "time" && /^\d+(\.\d+)?$/.test(trimmed)) box.append(el('<span class="bk-unit">ms</span>'));
  }

  /* The ▾ of a field: other things that can stand there. */
  moreButton(box, raw, kind, set, info, now) {
    const b = el('<button class="bk-x bk-choose" title="Something else here">▾</button>');
    b.onclick = () => {
      const cur = now(), pic = BlockCode.quote(((bat.data.library || [])[0] || {name: "Picture"}).name), v = this.vars, n = v.find(x => /count|number|step/i.test(x)) || "Count";
      const items = [];
      const it = (label, value, hint = "") => items.push({label, value, hint});
      if (kind === "cond") {
        it("A picture is on the screen", `SearchForImage(${pic})`);
        it("A pixel has a color", "CheckPixel(960x540, #FF0000)");
        it("A color is on the screen", "SearchForColor(#FF0000)");
        it("A key is held down", 'IsKeyDown("Shift")');
        it("A window is in front", 'WindowActive("Roblox")');
        it("Compare two values", `${n} > 5`);
        it("By chance", "Random(1, 2) = 1", "true 1 time in 2");
        const plain = cur.trim() && cur.trim() !== "true";
        if (plain) {
          it("... and ...", {join: "and"}, "both must be true");
          it("... or ...", {join: "or"}, "one of them is enough");
          it("not ...", {not: true}, "when it is not true");
        }
      }
      if (["time", "number", "count", "speed", "any"].includes(kind)) it("A random number", {time: "Random(100, 300)", count: "Random(2, 5)"}[kind] || "Random(1, 10)", "a new one each time");
      if (kind === "position" || kind === "any") it("Where the mouse is", "Mouse.Position");
      if (kind === "position") it("Somewhere near it", `Jitter(${cur.trim() || "960x540"}, 5)`, "a little different each time");
      if (kind === "text") it("A text with a value in it", `${BlockCode.isText(cur) ? cur.trim() : '"Count: "'} + ${n}`);
      if (kind === "any") { it("A text", '"text"'); it("A number", "5"); it("true", "true"); it("false", "false"); }
      for (const x of v.slice(0, 40)) it(x, x, "a value of this macro");
      popMenu(b, items, x => {
        if (x && x.join) x = `${BlockCode.wrapped(cur, {type: "logic", op: x.join})} ${x.join} ${n} > 5`;
        else if (x && x.not) x = "not " + BlockCode.wrapped(cur, {type: "not"});
        set(x);
        this.redraw(info.node);
      }, {empty: "Nothing else fits here."});
    };
    BlocksView.glue(box, b);
  }

  static keyNames() {                  // one list of every key name, for all the key fields
    if (document.getElementById("bk-keys")) return;
    const list = el('<datalist id="bk-keys"></datalist>');
    document.body.append(list);
    bat.keysData().then(d => { for (const g of d.groups) for (const k of g.keys) { const o = document.createElement("option"); o.value = k.code || k.label; list.append(o); } }).catch(() => {});
  }

  /* From the screen or the keyboard: done(code) with the new value. */
  pick(what, done) {
    if (what === "position" && noPickKey()) return;
    this.waiting = {what, done};
    const p = this.page;
    if (what === "position") {
      p.runbar.setStatus(`Move the mouse to the spot, then press ${bat.data.pick_key}. ${bat.data.emergency} cancels.`, "running");
      bat.call("pick_start", "macro", "block");
    } else if (what === "key") {
      p.runbar.setStatus(`Press the key (or the combo). ${bat.data.emergency} cancels.`, "running");
      bat.call("key_capture", "macro");
    } else if (what === "color") bat.call("overlay_pick", "macro", "pixel", "block");
    else bat.call("library_capture", "macro", "block");
  }

  mouse(m) {
    if (this.waiting && this.waiting.what === "position")
      this.page.runbar.setStatus(`Press ${bat.data.pick_key} at (${m.x}, ${m.y})  ·  ${bat.data.emergency} cancels`, "running");
  }

  /* The Image Library changed: its pictures are in the menus and in the list of blocks. */
  libraryChanged() {
    this.catalog();
    this.renderPalette();
    if (this.active && !document.querySelector(".bk-ghost")) this.render();
  }

  /* The answer for pick(). */
  async picked(m) {
    const w = this.waiting;
    if (!w) return;
    this.waiting = null;
    this.page.runbar.setStatus("Ready", "info");
    if (m.t === "picked" && m.pos) return w.done(`${m.pos[0]}x${m.pos[1]}`);
    if (m.t === "overlay" && m.color) return w.done(m.color);
    if (m.t === "captured" && m.unknown) {
      const name = await nameNewKey(m.unknown);
      return name ? w.done(BlockCode.quote((bat.data.key_labels || {})[name] || name)) : null;
    }
    if (m.t === "captured" && m.combo) return w.done(BlockCode.quote(prettyCombo(m.combo).split(" + ").map(p => p.replace(/\s*\(.*\)\s*$/, "")).join("+")));
    if (m.t !== "captured_image") return;
    if (m.message) return bat.toast(m.message, "error", 7000);
    if (!m.item) return;
    let name = await dialog("A name for the new picture", {input: m.item.name, okText: "Save"});
    if (name && name !== m.item.name) {
      const r = await bat.call("library_rename", m.item.id, name);
      if (!r.ok) { bat.toast(r.message, "error", 5000); name = m.item.name; }
    }
    w.done(BlockCode.quote(name || m.item.name));
  }

  /* Draw one block again (the form of a field changed); the same field keeps the focus. */
  redraw(node) {
    if (!node) return;
    setTimeout(() => {
      const old = this.treeEl.querySelector(`.bk[data-id="${node.id}"]`);
      if (!old) return;
      const all = x => [...x.querySelectorAll("input, select")], at = all(old).indexOf(document.activeElement);
      this.names();
      const now = this.node(node);
      old.replaceWith(now);
      this.number();
      this.paint();
      if (at >= 0) (all(now)[Math.min(at, all(now).length - 1)] || this.space).focus({preventScroll: true});
    });
  }

  // -- marks: chosen, problems, the line that runs -----------------------------------------------------
  paint() {
    for (const x of this.treeEl.querySelectorAll(".bk.sel, .bk.sel-end")) x.classList.remove("sel", "sel-end");
    const box = this.sel && this.treeEl.querySelector(`.bk[data-id="${this.sel}"]`);
    if (box) box.classList.add(this.after && box.classList.contains("block") ? "sel-end" : "sel");
    for (const x of this.treeEl.querySelectorAll(".bk-msg")) x.remove();
    for (const x of this.treeEl.querySelectorAll(".bk-head.error, .bk-head.warning")) x.classList.remove("error", "warning");
    const told = new Set();
    for (const p of [...this.problems].sort((a, b) => (a.level === "error" ? 0 : 1) - (b.level === "error" ? 0 : 1))) {
      const h = p.level === "tip" ? null : this.lineEls[p.line];
      if (!h || told.has(p.line)) continue;
      told.add(p.line);
      h.classList.add(p.level);
      const msg = el(`<div class="bk-msg ${esc(p.level)}"></div>`);
      msg.textContent = p.text;
      h.after(msg);
    }
    this.paintRun();
  }

  setProblems(list) { this.problems = list || []; if (this.active && !this.tooLong) this.paint(); }

  setRunLine(line) { this.runLine = line; if (this.active) this.paintRun(true); }

  paintRun(follow = false) {
    for (const x of this.treeEl.querySelectorAll(".runs")) x.classList.remove("runs");
    const h = this.runLine && this.lineEls[this.runLine];
    if (!h) return;
    h.classList.add("runs");
    if (follow) this.reveal(h);
  }

  reveal(h) {
    const a = h.getBoundingClientRect(), b = this.space.getBoundingClientRect();
    if (a.top < b.top + 10) this.space.scrollTop -= b.top - a.top + 60;
    else if (a.bottom > b.bottom - 10) this.space.scrollTop += a.bottom - b.bottom + 60;
  }

  goto(line) {
    const h = this.lineEls[line];
    if (!h) return;
    const l = h._line;
    this.choose(l.node.id, l.where === "end");
    this.reveal(h);
  }

  /* The line of the chosen block (so the code can show the same place). */
  lineNow() {
    const at = this.sel && BlockCode.find(this.tree, this.sel);
    return at ? at.node.line.n || 1 : 1;
  }

  choose(id, after = false) {
    this.sel = id;
    this.after = after;
    for (const x of this.treeEl.querySelectorAll(".bk.sel, .bk.sel-end")) x.classList.remove("sel", "sel-end");
    const box = id && this.treeEl.querySelector(`.bk[data-id="${id}"]`);
    if (box) box.classList.add(after && box.classList.contains("block") ? "sel-end" : "sel");
  }

  // -- changing the blocks ----------------------------------------------------------------------------------
  /* New blocks from code: below the chosen one, or inside it when it is a block with lines inside. */
  add(code) {
    const nodes = BlockCode.parse(code).body.filter(n => n.kind !== "blank");
    if (!nodes.length || this.tooLong) return;
    const at = this.sel && BlockCode.find(this.tree, this.sel);
    this.edit(() => {
      if (!this.code.trim()) this.tree.body.length = 0;          // (an empty macro is one empty line)
      if (!at) BlockCode.insert(this.tree, this.tree, this.tree.body, BlocksView.end(this.tree.body), nodes);
      else if (at.node.kind === "block" && !this.after) BlockCode.insert(this.tree, at.node, at.node.body, BlocksView.end(at.node.body), nodes);
      else BlockCode.insert(this.tree, at.owner, at.body, at.index + 1, nodes);
      this.sel = nodes[nodes.length - 1].id;
      this.after = nodes.length > 1 && nodes[nodes.length - 1].kind === "block";
    });
    const box = this.treeEl.querySelector(`.bk[data-id="${this.sel}"]`);
    if (box) this.reveal(box);
  }

  static end(body) {            // the place after the last block (empty lines at the end stay there)
    let i = body.length;
    while (i > 0 && body[i - 1].kind === "blank") i--;
    return i;
  }

  remove(id) {
    const at = BlockCode.find(this.tree, id);
    if (!at) return;
    this.edit(() => {
      at.body.splice(at.index, 1);
      const near = at.body.slice(at.index).find(n => n.kind !== "blank") || at.body.slice(0, at.index).reverse().find(n => n.kind !== "blank") || (at.owner.kind === "root" ? null : at.owner);
      this.sel = near ? near.id : null;
      this.after = false;
    });
  }

  copyOf(node) {
    const copy = BlockCode.parse(BlockCode.toCode(node)).body;
    return copy;
  }

  duplicate(id) {
    const at = BlockCode.find(this.tree, id);
    if (!at) return;
    this.edit(() => { const c = this.copyOf(at.node); BlockCode.insert(this.tree, at.owner, at.body, at.index + 1, c); this.sel = c[0].id; });
  }

  /* Alt + arrows: one step up or down, also into and out of other blocks. */
  step(id, dir) {
    const at = BlockCode.find(this.tree, id);
    if (!at) return;
    this.edit(() => {
      const {node, body, owner} = at;
      let i = at.index + dir;
      while (body[i] && body[i].kind === "blank") i += dir;
      const next = body[i];
      let to;
      if (next && next.kind === "block") {               // into it
        const b = BlockCode.bodies(next), inside = dir < 0 ? b[b.length - 1] : b[0];
        to = [next, inside, dir < 0 ? BlocksView.end(inside) : 0];
      } else if (next) to = [owner, body, i];
      else {
        if (owner.kind === "root") return false;
        const all = BlockCode.bodies(owner), k = all.indexOf(body) + dir;          // the next part (else), or out of it
        if (all[k]) to = [owner, all[k], dir < 0 ? BlocksView.end(all[k]) : 0];
        else { const o = BlockCode.find(this.tree, owner.id); to = [o.owner, o.body, o.index + (dir > 0 ? 1 : 0)]; }
      }
      const before = to[2] > 0 ? to[1][to[2] - 1] : null, swap = to[1] === body;
      body.splice(at.index, 1);
      let k = to[2];
      if (!swap && before) k = to[1].indexOf(before) + 1;
      BlockCode.insert(this.tree, to[0], to[1], Math.max(0, k), [node]);
    });
    const box = this.treeEl.querySelector(`.bk[data-id="${id}"]`);
    if (box) this.reveal(box);
  }

  async noteOf(node, line) {
    const text = await dialog("Note", {input: line.note.replace(/^# ?/, ""), max: 300, okText: "Save", text: "For people: it does nothing in the macro. Empty takes it away."});
    if (text === null) return;
    this.edit(() => { line.note = text ? "# " + text : ""; line.gap = text ? line.gap || "   " : ""; });
  }

  menu(button, id) {
    const at = BlockCode.find(this.tree, id);
    if (!at) return;
    const n = at.node, off = n.kind === "note" && !["code", "note"].includes(BlockCode.statement(n.line.note.replace(/^#\s?/, "").trim()).form) &&
      !/:$/.test(n.line.note.trim()) && BlockCode.parse(n.line.note.replace(/^#\s?/, "")).body[0].kind === "line";
    const items = [{label: "Duplicate", value: "dup", hint: "Ctrl+D"}, {label: "Delete", value: "del", hint: "Delete"}];
    if (n.kind !== "note") items.push({label: n.line.note ? "Change the note..." : "Add a note...", value: "note"}, {label: "Turn off", value: "off", hint: "it stays as a note and does nothing"});
    if (off) items.push({label: "Turn on", value: "on", hint: "this note is a step: use it again"});
    if (n.kind === "block") items.push({label: "Take the steps out", value: "out", hint: "the block goes away, what is inside stays"});
    items.push({label: "Copy as code", value: "code", hint: "Ctrl+C"});
    popMenu(button, items, v => {
      if (v === "dup") this.duplicate(id);
      else if (v === "del") this.remove(id);
      else if (v === "note") this.noteOf(n, n.line);
      else if (v === "code") this.copy(n);
      else this.edit(() => {
        if (v === "on") { const fresh = BlockCode.parse(n.line.indent + n.line.note.replace(/^#\s?/, "")).body; at.body.splice(at.index, 1, ...fresh); this.sel = fresh[0].id; }
        if (v === "off") {
          const base = n.line.indent, notes = [];
          BlockCode.eachLine(n, l => { if (l.core || l.note) notes.push(...BlockCode.parse(base + "# " + (l.indent.startsWith(base) ? l.indent.slice(base.length) : "") + l.core + l.gap + l.note).body); });
          at.body.splice(at.index, 1, ...notes);
          this.sel = notes[0].id;
        }
        if (v === "out") {
          const inside = BlockCode.bodies(n).flat();
          at.body.splice(at.index, 1);
          if (inside.length) BlockCode.insert(this.tree, at.owner, at.body, at.index, inside);
          this.sel = inside.length ? inside[0].id : null;
        }
      });
      this.space.focus({preventScroll: true});
    });
  }

  copy(node) {
    const base = node.line.indent.length;
    const text = BlockCode.toCode(node).split("\n").map(l => l.slice(Math.min(base, /^[ \t]*/.exec(l)[0].length))).join("\n");
    navigator.clipboard.writeText(text).then(() => bat.toast("Copied as code.", "ok", 1500)).catch(() => bat.call("copy_text", text, true));
  }

  // -- keys ------------------------------------------------------------------------------------------------------
  key(e) {
    const field = e.target.closest("input") || (!e.ctrlKey && !e.altKey && e.target.closest("select"));
    if (e.key === "Escape" && field) { e.preventDefault(); this.space.focus({preventScroll: true}); return; }
    if (e.key === "Enter" && field) { e.preventDefault(); field.blur(); this.space.focus({preventScroll: true}); return; }
    if (e.ctrlKey && !e.altKey && ctrlKeyOf(e) === "s") { e.preventDefault(); return this.page.saveNow(true); }
    if (field || (e.target.closest("button") && !e.ctrlKey && !e.altKey && e.key !== "Delete")) return;
    const k = e.ctrlKey ? ctrlKeyOf(e) : e.key.toLowerCase(), id = this.sel, at = id && BlockCode.find(this.tree, id);
    const done = () => { e.preventDefault(); e.stopPropagation(); };
    if (e.ctrlKey && !e.altKey) {
      if (k === "z" && !e.shiftKey) { done(); return this.back(this.undo, this.redo); }
      if (k === "y" || (k === "z" && e.shiftKey)) { done(); return this.back(this.redo, this.undo); }
      if (k === "d" && id) { done(); return this.duplicate(id); }
      if (k === "c" && at) { done(); return this.copy(at.node); }
      if (k === "x" && at) { done(); this.copy(at.node); return this.remove(id); }
      return;
    }
    if (e.altKey && (k === "arrowup" || k === "arrowdown") && id) { done(); return this.step(id, k === "arrowup" ? -1 : 1); }
    if ((k === "delete" || k === "backspace") && id) { done(); return this.remove(id); }
    if (k === "arrowup" || k === "arrowdown") {
      done();
      const all = [...this.treeEl.querySelectorAll(".bk")].map(x => +x.dataset.id);
      if (!all.length) return;
      const i = all.indexOf(id), next = all[Math.max(0, Math.min(all.length - 1, i < 0 ? (k === "arrowup" ? all.length - 1 : 0) : i + (k === "arrowup" ? -1 : 1)))];
      this.choose(next);
      return this.reveal(this.treeEl.querySelector(`.bk[data-id="${next}"] > .bk-head`));
    }
    if (k === "enter" && id) {
      const w = this.treeEl.querySelector(`.bk[data-id="${id}"] > .bk-head input, .bk[data-id="${id}"] > .bk-head select`);
      if (w) { done(); w.focus(); if (w.select) w.select(); }
    }
  }

  // -- the mouse: choose and drag ------------------------------------------------------------------------------------
  down(e) {
    if (e.button !== 0 || e.target.closest("input, select, button, .bk-note")) return;
    this.pal.classList.remove("open");
    const box = e.target.closest(".bk"), foot = e.target.closest(".bk-foot");
    e.preventDefault();
    this.space.focus({preventScroll: true});
    if (!box) return this.choose(null);
    this.choose(+box.dataset.id, !!foot);
    this.drag(e, {id: +box.dataset.id, from: box});
  }

  /* what: {item} from the list, or {id} of a block here. */
  drag(e, what) {
    const x0 = e.clientX, y0 = e.clientY;
    let on = false, ghost = null, timer = 0, last = e;
    const r = what.from.getBoundingClientRect(), dx = x0 - r.left, dy = Math.min(y0 - r.top, 30);
    const move = ev => {
      last = ev;
      if (!on) {
        if (Math.hypot(ev.clientX - x0, ev.clientY - y0) < 6) return;
        on = true;
        ghost = el('<div class="bk-ghost"></div>');
        const copy = what.from.cloneNode(true);
        copy.classList.remove("sel", "sel-end");
        copy.style.width = Math.min(r.width, 460) + "px";
        ghost.append(copy);
        document.body.append(ghost);
        this.el.classList.add("dragging");
        if (what.id) what.from.classList.add("moving");
        this.line = el('<div class="bk-drop" hidden></div>');
        this.space.append(this.line);
        timer = setInterval(() => {              // near the edge the blocks scroll by themselves
          const s = this.space.getBoundingClientRect(), y = last.clientY, inside = last.clientX > s.left && last.clientX < s.right;
          const v = !inside ? 0 : y < s.top + 36 ? -(s.top + 36 - y) : y > s.bottom - 36 ? y - s.bottom + 36 : 0;
          if (v) { this.space.scrollTop += Math.max(-24, Math.min(24, v / 2)); this.aim(last, what); }
        }, 30);
      }
      ghost.style.transform = `translate(${ev.clientX - dx}px, ${ev.clientY - dy}px)`;
      this.aim(ev, what);
    };
    const end = (ev, drop) => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", cancel);
      window.removeEventListener("keydown", esc_, true);
      window.removeEventListener("blur", cancel);
      clearInterval(timer);
      const to = this.target;
      this.target = null;
      if (on) {
        ghost.remove();
        this.line.remove();
        this.el.classList.remove("dragging", "deleting");
        what.from.classList.remove("moving");
        for (const x of this.treeEl.querySelectorAll(".drop-here")) x.classList.remove("drop-here");
        if (drop && to) this.drop(what, to);
      } else if (drop && what.item) this.add(what.item.code);              // a click, no drag
      this.space.focus({preventScroll: true});
    };
    const up = ev => { if (on) this.aim(ev, what); end(ev, true); };
    const cancel = ev => end(ev, false);
    const esc_ = ev => { if (ev.key === "Escape" && on) { ev.preventDefault(); ev.stopPropagation(); end(ev, false); } };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", cancel);
    window.addEventListener("keydown", esc_, true);
    window.addEventListener("blur", cancel);
  }

  /* Where would it go now? Shows a line there (or marks the field). */
  aim(ev, what) {
    this.target = null;
    for (const x of this.treeEl.querySelectorAll(".drop-here")) x.classList.remove("drop-here");
    this.line.hidden = true;
    const x = ev.clientX, y = ev.clientY, s = this.space.getBoundingClientRect(), p = this.pal.getBoundingClientRect();
    const overList = what.id && p.width && x >= p.left && x <= p.right && y >= p.top && y <= p.bottom;
    this.el.classList.toggle("deleting", !!overList);
    if (overList) { this.target = {remove: true}; return; }
    if (x < s.left || x > s.right || y < s.top - 20 || y > s.bottom + 20) return;
    if (what.item && what.item.value) {                       // a value: into a field
      const under = document.elementFromPoint(x, y), box = under && under.closest(".bx");
      if (box && box._drop && this.treeEl.contains(box)) { box.classList.add("drop-here"); this.target = {field: box}; return; }
    }
    const moving = what.id ? BlockCode.find(this.tree, what.id).node : null;
    let body = this.treeEl, index = 0;
    for (;;) {                    // from the outside to the inside
      const rows = [...body.children].filter(c => c.classList.contains("bk"));
      index = rows.length;
      let into = null;
      for (let i = 0; i < rows.length; i++) {
        const r = rows[i].getBoundingClientRect();
        if (y < r.top) { index = i; break; }
        if (y > r.bottom) continue;
        const inside = rows[i] !== what.from && [...rows[i].children].filter(c => c.classList.contains("bk-body")).find(b => {
          const q = b.getBoundingClientRect();
          return y >= q.top - 10 && y <= q.bottom + 8;
        });
        if (inside && x > r.left - 4) { into = inside; break; }
        index = y < (r.top + r.bottom) / 2 ? i : i + 1;
        if (rows[i].classList.contains("block") && rows[i] !== what.from) index = y < r.top + 16 ? i : i + 1;
        break;
      }
      if (!into) break;
      body = into;
    }
    const rows = [...body.children].filter(c => c.classList.contains("bk"));
    this.target = {body, before: rows[index] ? +rows[index].dataset.id : null};
    if (moving && (rows[index] === what.from || rows[index - 1] === what.from)) { this.target = null; return; }       // it is there already
    const b = body.getBoundingClientRect();
    const at = rows[index] ? rows[index].getBoundingClientRect().top - 3 : rows.length ? rows[rows.length - 1].getBoundingClientRect().bottom + 1 : b.top + 6;
    Object.assign(this.line.style, {top: at - s.top + this.space.scrollTop + "px", left: b.left - s.left + this.space.scrollLeft + "px", width: Math.max(60, Math.min(b.width, 420)) + "px"});
    this.line.hidden = false;
  }

  drop(what, to) {
    if (to.remove) return this.remove(what.id);
    if (to.field) return to.field._drop(what.item.value);
    const id = +to.body.dataset.owner, part = +to.body.dataset.part;
    this.edit(() => {
      if (!this.code.trim()) this.tree.body.length = 0;
      const owner = id ? BlockCode.find(this.tree, id).node : this.tree;
      const body = id ? BlockCode.bodies(owner)[part] : this.tree.body;
      let nodes;
      if (what.id) {
        const at = BlockCode.find(this.tree, what.id);
        if (BlockCode.contains(at.node, owner)) return false;
        at.body.splice(at.index, 1);
        nodes = [at.node];
      } else nodes = BlockCode.parse(what.item.code).body.filter(n => n.kind !== "blank");
      let index = to.before ? body.findIndex(n => n.id === to.before) : BlocksView.end(body);
      if (index < 0) index = body.length;
      BlockCode.insert(this.tree, owner, body, index, nodes);
      this.sel = nodes[nodes.length - 1].id;
      this.after = false;
    });
  }
}
window.BlocksView = BlocksView;
