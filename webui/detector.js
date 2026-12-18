/* The Detector page: a list of detectors ("when this happens -> do that"), each with its
   own editor, and a log of what happened. What can be watched and done comes from Python
   (bat.data.detector_schema), so the page and the engine always agree. */
"use strict";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const TOOL_LABELS = {any: "Any tool", autoclicker: "AutoClicker", autopress: "AutoPress", macro: "Macro", screenfinder: "Screen Finder"};
const REPEAT = ["Once when it starts", "Again and again while it is true"];
const REPEAT_IDS = {"Once when it starts": "once when it starts", "Again and again while it is true": "again and again while it is true"};

class DetectorPage extends FormPage {
  constructor(t) {
    super(t);
    this.schema = bat.data.detector_schema || {triggers: {}, actions: {}, groups: []};
    this.rules = [];
    this.open = null;
    this.sounds = [];
    this.tests = {};           // what the Test button said: rule id -> {text, cls}
    this.discord = bat.data.discord || {set: false, hidden: ""};
    // -- the detectors
    const dc = card("Detectors");
    dc.dataset.minw = 560;
    this.addSel = el('<select class="input add-det"></select>');
    this.addSel.dataset.nosave = "1";
    const opts = ['<option value="">+ Add a detector...</option>'];
    for (const g of this.schema.groups) {
      const items = Object.entries(this.schema.triggers).filter(([, s]) => s.group === g);
      opts.push(`<optgroup label="${esc(g)}">` + items.map(([k, s]) => `<option value="${k}">${esc(s.name)}</option>`).join("") + "</optgroup>");
    }
    this.addSel.innerHTML = opts.join("");
    this.addSel.addEventListener("change", () => { const k = this.addSel.value; this.addSel.selectedIndex = 0; if (k) this.addRule(k); });
    dc.append(keyLabel(hintEl(""), "Each detector watches for one thing and then does what you choose. Start watches with all the detectors that are on " +
      "({tool:detector} from any window).", "Each detector watches for one thing and then does what you choose. Start watches with all the detectors that are on."),
      field("", this.addSel));
    this.list = el('<div class="det-list"></div>');
    dc.append(this.list);
    // -- what happened
    const lc = card("What happened");
    const clear = el('<button class="btn btn-sm">Clear</button>');
    clear.onclick = () => this.logEl.replaceChildren();
    lc.querySelector(".card-title").append(el('<span class="grow"></span>'), clear);
    this.logEl = el('<div class="panel log det-log"></div>');
    lc.append(this.logEl);
    lc.dataset.minw = 320;
    this.mount({v: [dc, {h: [lc, this.profileCard()], weights: [0.62, 0.38]}]});
    this.applyData(bat.data.settings[t.id] || {}, false);
    bat.call("detector_sounds").then(s => { this.sounds = s || []; this.render(); }).catch(() => {});
  }

  // -- rules -------------------------------------------------------------------------------
  newId() { return "r" + Date.now().toString(36) + Math.floor(Math.random() * 1000); }

  defaults(fields) {
    const o = {};
    for (const f of fields) if (f.default !== null && f.default !== undefined) o[f.key] = JSON.parse(JSON.stringify(f.default));
    return o;
  }

  /* The first picture (or sound, or tool) is chosen already when a detector or an action is new. */
  firstChoice(fields, obj) {
    for (const f of fields) {
      if (f.kind === "image" && !obj[f.key] && (bat.data.library || []).length) obj[f.key] = bat.data.library[0].name;
      if (f.kind === "sound" && !obj[f.key] && this.sounds.length) obj[f.key] = this.sounds[0].name;
    }
    return obj;
  }

  addRule(kind) {
    if (this.rules.length >= 40) return bat.toast("At most 40 detectors.", "warn");
    const s = this.schema.triggers[kind];
    const same = this.rules.filter(r => r.trigger.type === kind).length;
    const rule = {id: this.newId(), name: (s.short || s.name) + (same ? ` ${same + 1}` : ""), on: true,
      trigger: this.firstChoice(s.fields, Object.assign({type: kind}, this.defaults(s.fields))), every: "", cooldown: "1", repeat: "once when it starts",
      max_times: "0", actions: [Object.assign({type: "notify"}, this.defaults(this.schema.actions.notify.fields))]};
    this.rules.push(rule);
    this.open = rule.id;
    this.render();
    this.saveSoon();
  }

  summary(r) {
    const s = this.schema.triggers[r.trigger.type];
    const t = r.trigger;
    const where = a => Array.isArray(a) ? " in an area" : "";
    const pt = Array.isArray(t.point) ? t.point.join(" x ") : "?";
    const days = Array.isArray(t.days) && t.days.length < 7 ? " on " + (t.days.length ? t.days.map(d => DAYS[d]).join(", ") : "no day") : "";
    const when = {
      image: () => `Picture "${t.image || "?"}" ${t.mode || "appears"}${where(t.area)}`,
      pixel: () => `Pixel ${pt} ${t.mode === "is not this color" ? "is not" : "is"} ${t.color}`,
      color: () => `${t.color} shows up${where(t.area)}`,
      change: () => `${t.percent}% changes${where(t.area) || " on the screen"}`,
      loud: () => `Computer sound over ${t.level}%` + (Number(t.for_ms) ? ` for ${t.for_ms} ms` : ""),
      mic: () => `Microphone over ${t.level}%`,
      sound_match: () => `"${t.sound || "?"}" plays (${t.similar}% similar)`,
      window: () => `"${t.title || "?"}" ${t.mode}`,
      idle: () => t.mode === "you come back" ? `You come back after ${t.seconds} s` : `No input for ${t.seconds} s`,
      key: () => `You press ${t.key ? prettyCombo(t.key) : "?"}`,
      time: () => `At ${t.at}${days}`,
      every: () => `Every ${t.minutes} min`,
      process: () => `${t.name || "?"} ${t.mode}`,
      file: () => `A file ${t.mode} in ${(t.folder || "?").split(/[\\/]/).filter(Boolean).pop() || "?"}` + (t.pattern && t.pattern !== "*" ? ` (${t.pattern})` : ""),
      clipboard: () => "Something is copied" + (t.contains ? ` with "${t.contains}"` : ""),
      internet: () => `The internet ${t.mode}`,
      cpu: () => `CPU over ${t.percent}% for ${t.seconds} s`,
      battery: () => t.mode === "below" ? `Battery below ${t.percent}%` : "The charger is unplugged",
      app: () => t.event.startsWith("a tool") ? `${TOOL_LABELS[t.tool] || "A tool"} ${t.event.slice(7)}` : t.event[0].toUpperCase() + t.event.slice(1),
    }[t.type];
    let text = s ? s.name : "?";
    try { if (when) text = when(); } catch (_) { /* half-filled: the name is enough */ }
    const then = r.actions.map(a => (this.schema.actions[a.type] || {}).name || a.type).join(", ");
    return `${text}${r.only ? ` (only in "${r.only}")` : ""}  →  ${then || "nothing"}`;
  }

  render() {
    const frag = document.createDocumentFragment();
    if (!this.rules.length) frag.append(hintEl("No detectors yet. Choose one in \"+ Add a detector...\"."));
    this.rules.forEach((r, i) => {
      const row = el(`<div class="item-row det-row${r.id === this.open ? " sel" : ""}"><span class="det-name"></span><span class="dim det-sum"></span></div>`);
      const sw = switchRow("", r.on, on => { r.on = on; this.saveSoon(); });
      sw.dataset.nosave = "1";
      row.prepend(sw);
      row.querySelector(".det-name").textContent = r.name;
      row.querySelector(".det-sum").textContent = this.summary(r);
      const edit = el(`<button class="btn btn-sm">${r.id === this.open ? "Close" : "Edit"}</button>`);
      edit.onclick = () => { this.open = this.open === r.id ? null : r.id; this.render(); };
      const up = el('<button class="icon-btn" title="Move up">↑</button>');
      up.onclick = () => { if (i > 0) { [this.rules[i - 1], this.rules[i]] = [this.rules[i], this.rules[i - 1]]; this.render(); this.saveSoon(); } };
      const dup = el('<button class="icon-btn" title="Make a copy">⧉</button>');
      dup.onclick = () => { const c = JSON.parse(JSON.stringify(r)); c.id = this.newId(); c.name += " (copy)"; this.rules.splice(i + 1, 0, c); this.render(); this.saveSoon(); };
      const out = el('<button class="icon-btn" title="Share this detector: one file for a friend">⇪</button>');
      out.onclick = () => share.out("detector", r.name, {rules: [JSON.parse(JSON.stringify(r))], mode: "Toggle"}).catch(reportError);
      const del = el('<button class="icon-btn" title="Delete">✕</button>');
      del.onclick = async () => {
        if (!await dialog(`Delete the detector "${r.name}"?`, {okText: "Delete", danger: true})) return;
        this.rules.splice(this.rules.indexOf(r), 1);
        this.render(); this.saveSoon();
      };
      row.append(edit, up, dup, out, del);
      frag.append(row);
      if (r.id === this.open) frag.append(this.editor(r));
    });
    this.list.replaceChildren(frag);
  }

  editor(r) {
    const box = el('<div class="det-editor"></div>');
    box.dataset.nosave = "1";
    const save = () => { this.saveSoon(); const row = this.list.querySelector(".det-row.sel .det-sum"); if (row) row.textContent = this.summary(r); };
    const s = this.schema.triggers[r.trigger.type];
    const name = el('<input class="input" maxlength="40" style="width:240px">');
    name.value = r.name;
    name.addEventListener("input", () => { r.name = name.value.trim() || "Detector"; this.list.querySelector(".det-row.sel .det-name").textContent = r.name; this.saveSoon(); });
    box.append(field("Name", name));
    // when
    const when = el('<div class="det-sec"><div class="sub-head">When</div></div>');
    when.append(el(`<div class="det-what">${esc(s.name)}</div>`), hintEl(s.help));
    for (const f of s.fields) {
      if (r.trigger.type === "idle" && f.key === "own" && r.trigger.mode === "you come back") continue;
      when.append(this.widget(f, r.trigger, save, r, "t", r.trigger.type === "idle" ? () => this.render() : null));
    }
    const every = numField(String(r.every || ""), {lo: 10, hi: 3600000, integer: true, width: 72, empty: true, unit: `ms between checks (empty = ${s.every})`,
      onChange: () => { r.every = every.get(); save(); }});
    every.querySelector("input").placeholder = String(s.every);
    const cool = numField(String(r.cooldown ?? "1"), {lo: 0, hi: 86400, width: 60, unit: "s at least between two",
      onChange: () => { r.cooldown = cool.get(); save(); }});
    const times = numField(String(r.max_times ?? "0"), {lo: 0, hi: 1000000, integer: true, width: 60, unit: "times, then it stops (0 = never)",
      onChange: () => { r.max_times = times.get(); save(); }});
    const opts = el('<div class="det-opts"></div>');
    opts.append(field("Check", every), field("Fire", cool), field("Fire at most", times));
    if (s.state) {
      const rep = seg(REPEAT, Object.keys(REPEAT_IDS).find(k => REPEAT_IDS[k] === r.repeat) || REPEAT[0], v => { r.repeat = REPEAT_IDS[v]; save(); });
      opts.append(field("It fires", rep));
    }
    opts.append(field("Only while this window is in front", windowField(r.only || "", v => { r.only = v; save(); })));
    when.append(opts, this.testRow(r));
    // then
    const then = el('<div class="det-sec"><div class="sub-head">Then</div></div>');
    r.actions.forEach((a, i) => {
      const as = this.schema.actions[a.type];
      const row = el('<div class="det-action"><div class="det-action-head"></div></div>');
      const head = row.firstChild;
      head.append(el(`<span class="nr">${i + 1}</span>`), el(`<b>${esc(as.name)}</b>`), el('<span class="grow"></span>'));
      const up = el('<button class="icon-btn" title="Move up">↑</button>');
      up.onclick = () => { if (i > 0) { [r.actions[i - 1], r.actions[i]] = [r.actions[i], r.actions[i - 1]]; this.render(); this.saveSoon(); } };
      const x = el('<button class="icon-btn" title="Remove">✕</button>');
      x.onclick = () => { r.actions.splice(i, 1); this.render(); this.saveSoon(); };
      head.append(up, x);
      for (const f of as.fields) {
        if (a.type === "click" && f.key === "point" && a.where !== "at a point") continue;
        if (a.type === "click" && f.key === "move" && a.where === "where the mouse is") continue;
        row.append(this.widget(f, a, save, r, "a" + i, () => this.render()));
      }
      if (a.type === "notify" || a.type === "discord") row.append(hintEl("{rule} is the detector's name, {detail} what it saw."));
      if (a.type === "discord" && a.shot !== "nothing") row.append(hintEl("The picture shows everything that is on it, also private things. Anyone in the channel can see it."));
      then.append(row);
    });
    const addA = el('<select class="input"></select>');
    addA.innerHTML = '<option value="">+ Add something to do...</option>' +
      Object.entries(this.schema.actions).map(([k, a]) => `<option value="${k}">${esc(a.name)}</option>`).join("");
    addA.addEventListener("change", () => {
      const k = addA.value;
      if (!k) return;
      if (r.actions.length >= 10) return bat.toast("At most 10 things to do.", "warn");
      r.actions.push(Object.assign({type: k}, this.defaults(this.schema.actions[k].fields)));
      this.render(); this.saveSoon();
    });
    then.append(field("", addA));
    box.append(when, then);
    return box;
  }

  /* The Test button: what does this detector see right now? (It does nothing but look.) */
  testRow(r) {
    const row = el(`<div class="row det-test"><button class="btn btn-sm" title="It only looks. The things to do are not done.">Test</button><span class="det-test-text"></span></div>`);
    const b = row.querySelector("button"), out = row.querySelector(".det-test-text");
    const now = this.tests[r.id] || {text: "What does it see right now?", cls: ""};
    out.textContent = now.text;
    out.className = "det-test-text " + now.cls;
    b.onclick = async () => {
      this.showTest(r.id, "Looking...", "busy");
      const a = await bat.call("detector_test", r).catch(e => ({ok: false, message: String(e.message || e)}));
      if (!a.ok) this.showTest(r.id, a.message, "no");
      else if (this.tests[r.id] && this.tests[r.id].cls === "busy") this.showTest(r.id, a.message, "busy");
    };
    return row;
  }

  showTest(id, text, cls) {
    this.tests[id] = {text, cls};
    const out = this.open === id && this.list.querySelector(".det-test-text");
    if (out) { out.textContent = text; out.className = "det-test-text " + cls; }
  }

  /* The Discord link: it stays in AutoKit on this computer (the page only knows its last 4 numbers). */
  discordField() {
    const w = el(`<span class="inline"><span class="det-val">${this.discord.set ? esc(this.discord.hidden) : "not set"}</span></span>`);
    const act = (text, title, fn) => { const b = el(`<button class="btn btn-sm" title="${esc(title)}">${esc(text)}</button>`); b.onclick = fn; w.append(b); };
    const put = async link => {
      const r = await bat.call("discord_set", link);
      if (!r.ok) return bat.toast(r.message, "warn", 7000);
      this.discord = bat.data.discord = r.state;
      bat.toast(r.message, "ok", 5000);
      this.render();
    };
    act(this.discord.set ? "Change..." : "Put in the link...", "The webhook link of a channel of yours", async () => {
      const link = await dialog("Discord webhook link", {input: "", max: 300, okText: "Save", placeholder: "https://discord.com/api/webhooks/...",
        text: this.discord.how + " The link is like a password: AutoKit keeps it only on this computer, and never puts it into a profile or the log."});
      if (link) put(link);
    });
    if (this.discord.set) {
      act("Send a test", "Sends \"Hello from AutoKit\" to the channel", async () => { const r = await bat.call("discord_test"); bat.toast(r.message, r.ok ? "info" : "warn", 5000); });
      act("Remove", "AutoKit forgets the link", () => put(""));
    }
    return w;
  }

  /* One field of a trigger or an action. obj[f.key] holds the value. */
  widget(f, obj, save, rule, where, rerender) {
    const v = obj[f.key];
    const set = val => { obj[f.key] = val; save(); };
    const purpose = `${rule.id}|${where}|${f.key}`;
    let w;
    switch (f.kind) {
      case "number":
        w = numField(String(v ?? f.default ?? ""), {lo: f.lo ?? 0, hi: f.hi ?? 1e9, width: 64, unit: f.unit || "",
          onChange: () => set(w.get())});
        break;
      case "choice":
        if (f.options.length <= 3 && f.options.join("").length < 40) w = seg(f.options, v || f.default, val => { set(val); if (rerender) rerender(); });
        else w = selectBox(f.options, v || f.default, val => { set(val); if (rerender) rerender(); });
        break;
      case "image": {
        const names = (bat.data.library || []).map(p => p.name);
        if (!names.length) { w = el('<span class="hint">No pictures yet: add one in the Image Library.</span>'); break; }
        w = selectBox(names, v || names[0], set);
        if (!v) obj[f.key] = names[0];
        break;
      }
      case "point": {
        const txt = el(`<span class="mono det-val">${Array.isArray(v) ? v.join(" x ") : "not chosen"}</span>`);
        const b = this.pickButton("Pick ({pick})", purpose, pos => { obj[f.key] = pos; txt.textContent = pos.join(" x "); save(); });
        w = el('<span class="inline"></span>'); w.append(txt, b);
        break;
      }
      case "area": {
        const show = val => Array.isArray(val) ? `${val[0]}x${val[1]} → ${val[2]}x${val[3]}` : "the whole screen";
        const txt = el(`<span class="mono det-val">${show(v)}</span>`);
        const b = el('<button class="btn btn-sm">Choose an area</button>');
        b.onclick = () => { this.waiting = {purpose, done: val => { obj[f.key] = val; txt.textContent = show(val); save(); }}; bat.call("overlay_pick", this.id, "area", purpose); };
        const all = el('<button class="btn btn-sm">Whole screen</button>');
        all.onclick = () => { obj[f.key] = null; txt.textContent = show(null); save(); };
        w = el('<span class="inline"></span>'); w.append(txt, b, all);
        break;
      }
      case "color": {
        const c = el(`<input type="color" class="color-in" value="${/^#[0-9a-f]{6}$/i.test(v || "") ? v : "#ff0000"}">`);
        const txt = el(`<span class="mono det-val">${esc(v || "")}</span>`);
        c.addEventListener("input", () => { set(c.value.toUpperCase()); txt.textContent = c.value.toUpperCase(); });
        const b = el('<button class="btn btn-sm">Pick from the screen</button>');
        b.onclick = () => { this.waiting = {purpose, done: (val, color) => { if (color) { obj[f.key] = color; c.value = color; txt.textContent = color; save(); } }};
          bat.call("overlay_pick", this.id, "pixel", purpose); };
        w = el('<span class="inline"></span>'); w.append(c, txt, b);
        break;
      }
      case "key": {
        const b = el(`<button class="btn btn-sm">${v ? esc(prettyCombo(v)) : "Press a key..."}</button>`);
        b.onclick = () => { this.waitingKey = {done: combo => { set(combo); b.textContent = prettyCombo(combo); }, button: b};
          b.textContent = "Press the key now..."; bat.call("key_capture", this.id); };
        w = b;
        break;
      }
      case "time":
        w = el(`<input class="input" type="time" value="${esc(v || "12:00")}" style="width:110px">`);
        w.addEventListener("input", () => set(w.value));
        break;
      case "days": {
        const on = new Set(Array.isArray(v) ? v : [0, 1, 2, 3, 4, 5, 6]);
        w = el('<span class="days"></span>');
        DAYS.forEach((d, i) => {
          const b = el(`<button class="day${on.has(i) ? " on" : ""}">${d}</button>`);
          b.onclick = () => { on.has(i) ? on.delete(i) : on.add(i); b.classList.toggle("on", on.has(i)); set([...on].sort()); };
          w.append(b);
        });
        break;
      }
      case "discord_link":
        w = this.discordField();
        break;
      case "code":
        w = el('<textarea class="input det-code" spellcheck="false" rows="4"></textarea>');
        w.value = v || "";
        w.addEventListener("input", () => set(w.value));
        break;
      case "tool": {
        const ids = Object.keys(TOOL_LABELS).filter(k => k !== "any" || where === "t");
        w = selectBox(ids.map(k => TOOL_LABELS[k]), TOOL_LABELS[v] || TOOL_LABELS[ids[0]], val => set(ids.find(k => TOOL_LABELS[k] === val)));
        if (!v) obj[f.key] = ids[0];
        break;
      }
      case "sound_kind": {
        w = el('<span class="inline"></span>');
        const sel = selectBox(["None", "Beep", "Chime", "Alarm"], v || "Chime", set);
        const play = el('<button class="btn btn-sm" title="Play it now">▶</button>');
        play.onclick = () => bat.call("timing_cmd", "test_sound", sel.value);
        w.append(sel, play);
        break;
      }
      case "sound": {
        w = el('<span class="inline"></span>');
        const names = this.sounds.map(s => s.name);
        const sel = selectBox(names.length ? names : ["(record one first)"], v || names[0] || "(record one first)", val => set(names.includes(val) ? val : ""));
        if (!v && names.length) obj[f.key] = names[0];
        const rec = el('<button class="btn btn-sm">Record (3 s)</button>');
        rec.title = "Records what the computer plays for 3 seconds: start it, then play the sound";
        rec.onclick = async () => {
          const nm = await dialog("Name of the sound (like Fish bite). Click Record, then play the sound within 3 seconds:", {input: v || "", okText: "Record"});
          if (!nm) return;
          this.recordFor = {obj, key: f.key};
          const r2 = await bat.call("detector_record", nm, 3);
          bat.toast(r2.message, r2.ok ? "info" : "warn", r2.ok ? 3500 : 6000);
        };
        w.append(sel, rec);
        break;
      }
      default: {     // text, folder
        w = el(`<input class="input" maxlength="200" style="width:${f.kind === "folder" ? 320 : 220}px">`);
        if (f.kind === "folder") w.placeholder = "C:\\Users\\you\\Downloads";
        w.value = v ?? "";
        w.addEventListener("input", () => set(w.value));
      }
    }
    return field(f.label, w);
  }

  // -- messages ------------------------------------------------------------------------------
  overlay(m) {
    const w = this.waiting;
    if (!w || m.for !== w.purpose) return;
    this.waiting = null;
    if (m.value) w.done(m.value, m.color);
  }

  captured(m) {
    const w = this.waitingKey;
    this.waitingKey = null;
    if (!w) return;
    if (m.combo && !m.unknown) w.done(m.combo);
    else { w.button.textContent = "Press a key..."; if (m.unknown) bat.toast("Name this key first (Settings > Configure keys).", "warn"); }
  }

  handle(m) {
    if (m.t === "log") return this.addLog(m.rows);
    if (m.t === "detector_rules") return this.applyData(m.data, false);     // a macro's DetectorOn / DetectorOff
    if (m.t === "detector_test") {
      if (m.stopped) return;
      const lead = m.error ? "" : m.yes === true ? "✓ It would fire now. " : m.yes === false ? "✕ It would not fire now. " : "";
      return this.showTest(m.id, lead + m.text, m.yes === true ? "yes" : m.yes === false ? "no" : "");
    }
    if (m.t === "sound_recorded") {
      this.sounds = m.sounds || this.sounds;
      bat.toast(m.message, m.ok ? "ok" : "warn", 6000);
      if (m.ok && this.recordFor) { this.recordFor.obj[this.recordFor.key] = m.name; this.saveSoon(); }
      this.recordFor = null;
      this.render();
      return;
    }
    super.handle(m);
  }

  addLog(rows) {
    const frag = document.createDocumentFragment();
    for (const [, text] of rows) {
      const d = el('<div class="log-row"></div>');
      d.textContent = text;
      if (!text.startsWith(" ")) d.classList.add("fired");
      frag.append(d);
    }
    this.logEl.append(frag);
    while (this.logEl.childElementCount > 300) this.logEl.firstChild.remove();
    this.logEl.scrollTop = this.logEl.scrollHeight;
  }

  libraryChanged() { if (this.open) this.render(); }

  collect() { return {rules: JSON.parse(JSON.stringify(this.rules)), mode: "Toggle"}; }

  /* Only what this AutoKit knows, in the right form. */
  clean(rules) {
    const out = (Array.isArray(rules) ? rules : []).filter(r => r && r.trigger && this.schema.triggers[r.trigger.type]).slice(0, 40)
      .map(r => Object.assign({id: this.newId(), name: "Detector", on: true, actions: []}, r));
    for (const r of out) {
      r.name = String(r.name || "Detector").slice(0, 60);
      r.actions = (Array.isArray(r.actions) ? r.actions : []).filter(a => a && this.schema.actions[a.type]).slice(0, 10);
      if (r.trigger.type === "idle" && r.trigger.own === undefined) r.trigger.own = "count as yours";   // before version 2.1 AutoKit's own clicks counted
      r.trigger = Object.assign(this.defaults(this.schema.triggers[r.trigger.type].fields), r.trigger);
    }
    return out;
  }

  apply(d) {
    this.rules = this.clean(d.rules);
    this.render();
  }

  /* Detectors from a shared file: they come after yours, turned off. */
  addRules(rules) {
    const more = this.clean(rules).slice(0, 40 - this.rules.length);
    if (!more.length) return bat.toast("There is no room for more: at most 40 detectors.", "warn", 5000);
    for (const r of more) { r.id = this.newId(); r.on = false; }
    this.rules.push(...more);
    this.open = more.length === 1 ? more[0].id : null;
    this.render();
    this.saveNow();
    bat.toast(`Added ${more.length} detector${more.length === 1 ? "" : "s"}, turned off. Look at ${more.length === 1 ? "it" : "them"}, then turn ${more.length === 1 ? "it" : "them"} on.`, "ok", 6000);
  }
}

Object.assign(window, {DetectorPage});
