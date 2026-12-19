/* The Timing page: stopwatch (laps, history), timer (with what happens at the end) and the
   screen overlays (what they show, how they look, where they are). The numbers count here
   on their own between two messages from Python, so a running stopwatch sends nothing. */
"use strict";

const fmt = {
  sw(ms, style = "full") {
    ms = Math.max(0, Math.floor(ms));
    const h = Math.floor(ms / 3600000), m = Math.floor(ms / 60000) % 60, s = Math.floor(ms / 1000) % 60, x = ms % 1000;
    const p = (n, w = 2) => String(n).padStart(w, "0");
    if (style === "short") return h ? `${h}:${p(m)}:${p(s)}.${Math.floor(x / 100)}` : `${m}:${p(s)}.${Math.floor(x / 100)}`;
    return `${p(h)}:${p(m)}:${p(s)}.${p(x, 3)}`;
  },
  timer(ms) {
    ms = Math.max(0, Math.floor(ms));
    if (ms > 0 && ms < 10000) return (ms / 1000).toFixed(1);
    const t = Math.ceil(ms / 1000), h = Math.floor(t / 3600), m = Math.floor(t / 60) % 60, s = t % 60;
    const p = n => String(n).padStart(2, "0");
    return h ? `${h}:${p(m)}:${p(s)}` : `${p(m)}:${p(s)}`;
  },
  clock(d = new Date()) { return d.toTimeString().slice(0, 8); },
};

const ITEM_KINDS = {
  stopwatch: "Stopwatch", status: "Stopwatch status", lap: "Last lap", timer: "Timer", clock: "Clock", date: "Date",
  tools: "Running tools", var: "Macro variable", text: "Your text",
};
const STATUS_COLORS = {Running: "#8BFF8B", Paused: "#FFD27F", Idle: "#BFBFBF"};
const FONTS = ["Consolas", "Segoe UI", "Arial", "Verdana", "Courier New", "Tahoma", "Impact"];
const ANCHORS = ["Top left", "Top center", "Top right", "Bottom left", "Bottom right", "Free"];
const ANCHOR_IDS = {"Top left": "top-left", "Top center": "top-center", "Top right": "top-right",
  "Bottom left": "bottom-left", "Bottom right": "bottom-right", "Free": "free"};

class TimingPage extends FormPage {
  constructor(t) {
    super(t);
    this.state = bat.data.timing || {sw: {ms: 0, running: false, status: "Idle", laps: []}, timer: {left: 0, total: 0, running: false},
      history: [], keys: {}};
    this.at = performance.now();
    this.overlays = [];
    this.editing = null;
    this.capturingKey = null;
    this.mount({v: [{h: [this.buildStopwatch(), this.buildTimer()]}, this.buildOverlays(), this.buildHistory()]});
    this.applyData(bat.data.settings.timing || {}, false);
    this.render();
  }

  // -- saving (this page has no Start button, but it keeps its settings) --------------------
  saveNow() {
    clearTimeout(this._saveJob);
    return bat.call("tool_save", this.id, this.collect());
  }

  // ======================================================================= stopwatch
  buildStopwatch() {
    const c = card("Stopwatch");
    c.dataset.minw = 320;
    this.swTime = el('<div class="big-time">00:00:00.000</div>');
    this.swStatus = el('<span class="pill">Idle</span>');
    const top = el('<div class="time-row"></div>');
    top.append(this.swTime, this.swStatus);
    this.swBtn = el('<button class="btn btn-primary">Start</button>');
    this.swBtn.onclick = () => this.cmd("sw_toggle");
    this.lapBtn = el('<button class="btn">Lap</button>');
    this.lapBtn.onclick = () => this.cmd("sw_lap");
    const reset = el('<button class="btn">Reset</button>');
    reset.onclick = () => this.cmd("sw_reset");
    this.swKeys = el('<div class="hotkeys-row"></div>');
    this.laps = el('<div class="laps"></div>');
    this.since = el('<div class="hint"></div>');
    c.append(top, field("", this.swBtn, this.lapBtn, reset), this.swKeys, this.since, this.laps);
    return c;
  }

  // ======================================================================= timer
  buildTimer() {
    const c = card("Timer");
    c.dataset.minw = 320;
    this.tmTime = el('<div class="big-time">05:00</div>');
    this.tmBar = el('<div class="bar"><i></i></div>');
    this.tmBtn = el('<button class="btn btn-primary">Start</button>');
    this.tmBtn.onclick = () => { this.saveNow().then(() => this.cmd("timer_toggle")); };
    const reset = el('<button class="btn">Reset</button>');
    reset.onclick = () => { this.saveNow().then(() => this.cmd("timer_reset")); };
    this.tmH = numField("0", {lo: 0, hi: 99, integer: true, width: 54, unit: "h"});
    this.tmM = numField("5", {lo: 0, hi: 59, integer: true, width: 54, unit: "min"});
    this.tmS = numField("0", {lo: 0, hi: 59, integer: true, width: 54, unit: "s"});
    const quick = el('<div class="quick"></div>');
    for (const [label, ms] of [["30 s", 30000], ["1 min", 60000], ["5 min", 300000], ["10 min", 600000], ["30 min", 1800000], ["1 h", 3600000]]) {
      const b = el(`<button class="btn btn-sm">${label}</button>`);
      b.title = "Set the timer to this and start it";
      b.onclick = () => this.cmd("timer_set", ms);
      quick.append(b);
    }
    this.tmSound = selectBox(["None", "Beep", "Chime", "Alarm"], "Chime");
    const test = el('<button class="btn btn-sm" title="Play it now">▶</button>');
    test.onclick = () => bat.call("timing_cmd", "test_sound", this.tmSound.value);
    this.tmFlash = switchRow("Flash a big message on the screen", true);
    this.tmAction = selectBox(["Nothing", "Start", "Stop", "Start or stop"], "Nothing");
    this.tmTool = selectBox(["AutoClicker", "AutoPress", "Macro", "Screen Finder", "Detector"], "AutoClicker");
    this.tmRepeat = numField("1", {lo: 0, hi: 10000, integer: true, width: 64, unit: "times (0 = again and again)"});
    this.tmKeys = el('<div class="hotkeys-row"></div>');
    c.append(el('<div class="time-row"></div>'), this.tmBar, field("", this.tmBtn, reset), field("Time", this.tmH, this.tmM, this.tmS), quick,
      el('<div class="sub-head">When it ends</div>'), field("Sound", this.tmSound, test), this.tmFlash,
      field("Then", this.tmAction, this.tmTool), field("Run the timer", this.tmRepeat), this.tmKeys);
    c.querySelector(".time-row").append(this.tmTime);
    this.tmAction.addEventListener("change", () => this.sync());
    return c;
  }

  // ======================================================================= overlays
  buildOverlays() {
    const c = card("Screen overlays");
    c.dataset.minw = 520;
    const add = el('<button class="btn">+ New overlay</button>');
    add.onclick = () => this.addOverlay();
    this.moveBtn = el('<button class="btn">Move overlays</button>');
    this.moveBtn.title = "Drag the overlays on the screen with the mouse, then click Done";
    this.moveBtn.onclick = () => this.toggleMove();
    c.append(hintEl("Small boxes that stay on top of every window, games too: the stopwatch, the timer, the clock, which tool runs, " +
      "a macro variable or your own text. Click-through overlays never get in the way of the mouse."),
      field("", add, this.moveBtn));
    this.ovList = el('<div class="ov-list"></div>');
    this.editor = el('<div class="ov-editor"></div>');
    c.append(this.ovList, this.editor);
    return c;
  }

  addOverlay() {
    if (this.overlays.length >= 6) return bat.toast("At most 6 overlays.", "warn");
    const n = this.overlays.length + 1;
    const ov = {id: "o" + Date.now().toString(36) + n, name: `Overlay ${n}`, on: true,
      items: [{kind: "stopwatch", label: false}, {kind: "status", label: false}],
      anchor: "top-right", x: 0, y: 0, margin: 12, font: "Consolas", size: 18, bold: true, color: "#FFFFFF",
      bg: "#3A3A3A", bg_on: true, opacity: 80, radius: 14, pad: 14, align: "center", click_through: true, window: ""};
    this.overlays.push(ov);
    this.editing = ov.id;
    this.renderOverlays();
    this.saveNow();
  }

  async toggleMove() {
    const on = !this.moving;
    const r = await bat.call("timing_cmd", "overlay_move", on);
    if (!r.ok) return bat.toast(r.message, "warn");
    this.moving = on;
    this.moveBtn.textContent = on ? "Done" : "Move overlays";
    this.moveBtn.classList.toggle("btn-primary", on);
    if (on) bat.toast("Drag the overlays where you want them, then click Done.", "info", 5000);
  }

  renderOverlays() {
    const frag = document.createDocumentFragment();
    if (!this.overlays.length) frag.append(hintEl("No overlays yet. \"+ New overlay\" makes one like the old stopwatch window."));
    for (const ov of this.overlays) {
      const row = el(`<div class="item-row ov-row${ov.id === this.editing ? " sel" : ""}"><span class="ov-name"></span><span class="dim ov-what"></span></div>`);
      const sw = switchRow("", ov.on, on => { ov.on = on; this.saveNow(); });
      sw.dataset.nosave = "1";
      sw.title = "Show it on the screen";
      row.prepend(sw);
      row.querySelector(".ov-name").textContent = ov.name;
      row.querySelector(".ov-what").textContent = ov.items.map(i => ITEM_KINDS[i.kind] || i.kind).join(", ") || "nothing yet";
      const edit = el(`<button class="btn btn-sm">${ov.id === this.editing ? "Close" : "Edit"}</button>`);
      edit.onclick = () => { this.editing = this.editing === ov.id ? null : ov.id; this.renderOverlays(); };
      const del = el('<button class="icon-btn" title="Delete">✕</button>');
      del.onclick = async () => {
        if (!await dialog(`Delete "${ov.name}"?`, {okText: "Delete", danger: true})) return;
        this.overlays = this.overlays.filter(o => o !== ov);
        if (this.editing === ov.id) this.editing = null;
        this.renderOverlays();
        this.saveNow();
      };
      row.append(edit, del);
      frag.append(row);
    }
    this.ovList.replaceChildren(frag);
    const ov = this.overlays.find(o => o.id === this.editing);
    this.editor.replaceChildren(...(ov ? [this.overlayEditor(ov)] : []));
    show(this.editor, !!ov);
  }

  overlayEditor(ov) {
    const box = el('<div class="ov-grid"><div class="ov-col"></div><div class="ov-col"></div><div class="ov-col ov-prev-col"></div></div>');
    box.dataset.nosave = "1";
    const [left, right, prevCol] = box.querySelectorAll(".ov-col");
    const save = () => { this.saveSoon(); this.preview(ov); };
    const redraw = () => { this.renderOverlays(); this.saveSoon(); };
    // what it shows
    const name = el('<input class="input" maxlength="30" style="width:180px">');
    name.value = ov.name;
    name.addEventListener("input", () => { ov.name = name.value.trim() || "Overlay"; this.saveSoon(); });
    name.addEventListener("change", redraw);
    left.append(field("Name", name), el('<div class="sub-head">What it shows (one line each)</div>'));
    ov.items.forEach((it, i) => {
      const row = el('<div class="ov-item"></div>');
      const kind = selectBox(Object.values(ITEM_KINDS), ITEM_KINDS[it.kind] || "Stopwatch", v => {
        it.kind = Object.keys(ITEM_KINDS).find(k => ITEM_KINDS[k] === v); redraw();
      });
      row.append(kind);
      if (it.kind === "var" || it.kind === "text") {
        const t = el(`<input class="input" maxlength="60" style="width:130px" placeholder="${it.kind === "var" ? "Variable name" : "Text"}">`);
        t.value = it.kind === "var" ? (it.name || "") : (it.text || "");
        t.addEventListener("input", () => { if (it.kind === "var") it.name = t.value.trim(); else it.text = t.value; save(); });
        row.append(t);
      }
      if (["stopwatch", "lap", "timer", "clock", "var"].includes(it.kind)) {
        const lab = el('<label class="mini-check"><input type="checkbox"> name</label>');
        lab.title = 'Write what it is before the value (like "Timer 05:00")';
        lab.querySelector("input").checked = !!it.label;
        lab.querySelector("input").addEventListener("change", e => { it.label = e.target.checked; save(); });
        row.append(lab);
      }
      if (it.kind === "stopwatch") {
        const st = selectBox(["00:00:00.000", "0:00.0"], it.style === "short" ? "0:00.0" : "00:00:00.000",
          v => { it.style = v === "0:00.0" ? "short" : "full"; save(); });
        row.append(st);
      }
      const size = selectBox(["Big", "Normal", "Small"], {big: "Big", small: "Small"}[it.size || (it.kind === "status" ? "small" : "normal")] || "Normal",
        v => { it.size = v.toLowerCase(); save(); });
      const up = el('<button class="icon-btn" title="Move up">↑</button>');
      up.onclick = () => { if (i > 0) { [ov.items[i - 1], ov.items[i]] = [ov.items[i], ov.items[i - 1]]; redraw(); } };
      const x = el('<button class="icon-btn" title="Remove">✕</button>');
      x.onclick = () => { ov.items.splice(i, 1); redraw(); };
      row.append(size, up, x);
      left.append(row);
    });
    const addItem = el('<button class="btn btn-sm">+ Add a line</button>');
    addItem.onclick = () => { if (ov.items.length < 8) { ov.items.push({kind: "clock", label: false}); redraw(); } };
    left.append(addItem);
    // how it looks
    const font = selectBox(FONTS, ov.font, v => { ov.font = v; save(); });
    const size = numField(String(ov.size), {lo: 8, hi: 96, integer: true, width: 54, unit: "pt", onChange: () => { ov.size = +size.get() || 18; save(); }});
    const bold = el('<label class="mini-check"><input type="checkbox"> bold</label>');
    bold.querySelector("input").checked = !!ov.bold;
    bold.querySelector("input").addEventListener("change", e => { ov.bold = e.target.checked; save(); });
    const color = el(`<input type="color" class="color-in" value="${ov.color}" title="Text color">`);
    color.addEventListener("input", () => { ov.color = color.value.toUpperCase(); save(); });
    const bg = el(`<input type="color" class="color-in" value="${ov.bg}" title="Background color">`);
    bg.addEventListener("input", () => { ov.bg = bg.value.toUpperCase(); save(); });
    const bgOn = el('<label class="mini-check"><input type="checkbox"> background</label>');
    bgOn.querySelector("input").checked = ov.bg_on !== false;
    bgOn.querySelector("input").addEventListener("change", e => { ov.bg_on = e.target.checked; save(); });
    const opacity = numField(String(ov.opacity), {lo: 15, hi: 100, integer: true, width: 54, unit: "% visible", onChange: () => { ov.opacity = +opacity.get() || 80; save(); }});
    const radius = numField(String(ov.radius), {lo: 0, hi: 60, integer: true, width: 54, unit: "px corners", onChange: () => { ov.radius = +radius.get() || 0; save(); }});
    const pad = numField(String(ov.pad), {lo: 0, hi: 60, integer: true, width: 54, unit: "px space", onChange: () => { ov.pad = +pad.get() || 0; save(); }});
    const align = seg(["Left", "Center", "Right"], {left: "Left", right: "Right"}[ov.align] || "Center", v => { ov.align = v.toLowerCase(); save(); });
    right.append(field("Font", font, size, bold), field("Colors", color, el('<span class="dim">text</span>'), bg, bgOn),
      field("", opacity, radius), field("", pad), field("Text", align));
    // where
    const anchor = seg(ANCHORS, Object.keys(ANCHOR_IDS).find(k => ANCHOR_IDS[k] === ov.anchor) || "Top right", v => {
      ov.anchor = ANCHOR_IDS[v]; xy.style.display = ov.anchor === "free" ? "" : "none"; save();
    });
    anchor.classList.add("wrap");
    const xf = numField(String(ov.x || 0), {lo: -10000, hi: 20000, integer: true, width: 64, unit: "x", onChange: () => { ov.x = +xf.get() || 0; save(); }});
    const yf = numField(String(ov.y || 0), {lo: -10000, hi: 20000, integer: true, width: 64, unit: "y", onChange: () => { ov.y = +yf.get() || 0; save(); }});
    const xy = field("", xf, yf);
    xy.style.display = ov.anchor === "free" ? "" : "none";
    const through = switchRow("Click-through (the mouse goes through it)", ov.click_through !== false, on => { ov.click_through = on; save(); });
    const win = windowField(ov.window || "", v => { ov.window = v; save(); });
    right.append(field("Where", anchor), xy, through, field("Only when this window is in front (part of its title)", win));
    // preview
    this.prev = el('<div class="ov-preview"></div>');
    const stage = el('<div class="ov-stage"></div>');
    stage.append(this.prev);
    prevCol.append(el('<div class="sub-head">Preview</div>'), stage, hintEl("It looks like this on the screen."));
    this.prevFor = ov;
    this.preview(ov);
    return box;
  }

  lines(ov) {
    const st = this.state, now = performance.now() - this.at;
    const swMs = st.sw.ms + (st.sw.running ? now : 0);
    const left = Math.max(0, st.timer.left - (st.timer.running ? now : 0));
    const out = [];
    for (const it of ov.items) {
      const size = {big: 1.35, small: 0.65}[it.size || (it.kind === "status" ? "small" : "normal")] || 1;
      const L = (name, v) => (it.label ? name + "  " : "") + v;
      let text, color = null;
      if (it.kind === "stopwatch") text = L("Stopwatch", fmt.sw(swMs, it.style));
      else if (it.kind === "status") { text = st.sw.status; color = STATUS_COLORS[text]; }
      else if (it.kind === "lap") text = L("Last lap", st.sw.laps && st.sw.laps[0] ? fmt.sw(st.sw.laps[0].lap_ms, "short") : "-");
      else if (it.kind === "timer") text = L("Timer", fmt.timer(left));
      else if (it.kind === "clock") text = L("Clock", fmt.clock());
      else if (it.kind === "date") text = new Date().toDateString().slice(0, 10);
      else if (it.kind === "tools") {
        const running = (bat.data.tools || []).filter(t => bat.tools[t.id] && bat.tools[t.id].running);
        if (!running.length) { text = "No tool running"; color = "#9AA0A6"; }
        else { for (const t of running) out.push({text: "● " + t.name, color: "#8BFF8B", size}); continue; }
      } else if (it.kind === "var") text = it.label || !it.name ? `${it.name || "?"} = …` : "…";
      else if (it.kind === "text") text = it.text || "";
      else continue;
      out.push({text, color, size});
    }
    return out;
  }

  preview(ov) {
    if (!this.prev || this.prevFor !== ov) return;
    const p = this.prev;
    p.style.fontFamily = `"${ov.font}", monospace`;
    p.style.fontWeight = ov.bold ? "700" : "400";
    p.style.color = ov.color;
    p.style.background = ov.bg_on !== false ? ov.bg : "transparent";
    p.style.textShadow = ov.bg_on !== false ? "none" : "1px 1px 0 #000";
    p.style.opacity = (ov.opacity || 80) / 100;
    p.style.borderRadius = (ov.radius || 0) + "px";
    p.style.padding = (ov.pad || 0) + "px";
    p.style.textAlign = ov.align || "center";
    p.replaceChildren(...this.lines(ov).map(l => {
      const d = el('<div></div>');
      d.textContent = l.text;
      d.style.fontSize = Math.round((ov.size || 18) * l.size * 1.333) + "px";   // points -> pixels
      if (l.color) d.style.color = l.color;
      return d;
    }));
  }

  // ======================================================================= history
  buildHistory() {
    const c = card("Stopwatch history");
    const exp = el('<button class="btn btn-sm">Export...</button>');
    exp.onclick = async () => {
      const text = await bat.call("timing_cmd", "history_text");
      if (!text) return bat.toast("The history is empty.", "info");
      const r = (await saveTextFile("Stopwatch history.txt", text)).how;
      if (r === "saved") bat.toast("The history is saved.", "ok");
      else if (r === "downloaded") bat.toast("The history is in your Downloads folder.", "ok", 5000);
    };
    const clear = el('<button class="btn btn-sm">Clear</button>');
    clear.onclick = async () => {
      if (await dialog("Delete the whole stopwatch history?", {okText: "Delete", danger: true})) this.cmd("history_clear");
    };
    c.querySelector(".card-title").append(el('<span class="grow"></span>'), exp, clear);
    c.append(hintEl("One line for each stopwatch session. A session's line is saved at every pause, so nothing is lost."));
    this.hist = el('<div class="hist"></div>');
    c.append(this.hist);
    return c;
  }

  // ======================================================================= hotkeys
  keyButtons(where, names) {
    const labels = {sw_toggle: "Start / pause", sw_lap: "Lap", sw_reset: "Reset", timer_toggle: "Start / pause"};
    where.replaceChildren(...names.map(n => {
      const k = (this.state.keys || {})[n];
      const b = el(`<span class="hk"><span class="dim">${labels[n]}</span><button class="btn btn-sm">${this.capturingKey === n ? "Press a key..." : esc(k || "no key")}</button></span>`);
      b.querySelector("button").title = "Click, then press the key you want (click again to cancel)";
      b.querySelector("button").onclick = () => this.captureKey(n);
      if (k) {
        const x = el('<button class="icon-btn" title="No key">✕</button>');
        x.onclick = () => this.setKey(n, "");
        b.append(x);
      }
      return b;
    }));
  }

  captureKey(name) {
    if (this.capturingKey) {
      bat.call("key_capture_cancel");
      this.capturingKey = null;
      return this.render();
    }
    this.capturingKey = name;
    bat.call("key_capture", "timing");
    this.render();
  }

  async setKey(name, combo) {
    const r = await bat.call("timing_hotkey", name, combo);
    if (!r.ok) bat.toast(r.message, "warn", 5000);
  }

  // ======================================================================= state
  async cmd(op, arg) {
    const st = await bat.call("timing_cmd", op, arg);
    if (st && st.sw) this.setState(st);
  }

  setState(st) {
    this.state = st;
    this.at = performance.now();
    this.render();
  }

  handle(m) {
    if (m.t === "timing") return this.setState(m.state);
    if (m.t === "timing_settings") return this.applyData(m.data, false);
    if (m.t === "captured") {
      const name = this.capturingKey;
      this.capturingKey = null;
      if (name && m.combo && !m.unknown) this.setKey(name, m.combo);
      else if (m.unknown) bat.toast("Name this key first (Settings > Configure keys).", "warn");
      this.render();
    }
  }

  render() {
    const st = this.state;
    this.swBtn.textContent = st.sw.running ? "Pause" : (st.sw.status === "Paused" ? "Continue" : "Start");
    this.swStatus.textContent = st.sw.status;
    this.swStatus.className = "pill " + st.sw.status.toLowerCase();
    this.since.textContent = st.sw.since ? `Started at ${st.sw.since}` + (st.sw.lap_count ? ` · ${st.sw.lap_count} lap${st.sw.lap_count === 1 ? "" : "s"}` : "") : "";
    this.laps.replaceChildren(...(st.sw.laps || []).map(l => el(
      `<div class="lap"><span>Lap ${l.n}</span><span>${fmt.sw(l.lap_ms)}</span><span class="dim">${fmt.sw(l.total_ms)}</span></div>`)));
    this.tmBtn.textContent = st.timer.running ? "Pause" : (st.timer.left > 0 && st.timer.left < st.timer.total ? "Continue" : "Start");
    this.keyButtons(this.swKeys, ["sw_toggle", "sw_lap", "sw_reset"]);
    this.keyButtons(this.tmKeys, ["timer_toggle"]);
    this.hist.replaceChildren(...(st.history || []).length ? st.history.map(h => {
      const r = el(`<div class="hist-row"><span>#${h.n}</span><span>${esc(h.start_text)}</span><span class="dim">→ ${esc(h.end_text.slice(11))}</span>` +
        `<b>${esc(h.duration)}</b><span class="dim">${h.laps ? h.laps + " laps" : ""}</span></div>`);
      const x = el('<button class="icon-btn" title="Delete this line">✕</button>');
      x.onclick = () => this.cmd("history_delete", h.n);
      r.append(x);
      return r;
    }) : [hintEl("No sessions yet.")]);
    this.tick();
  }

  tick() {
    const st = this.state, now = performance.now() - this.at;
    this.swTime.textContent = fmt.sw(st.sw.ms + (st.sw.running ? now : 0));
    const left = Math.max(0, st.timer.left - (st.timer.running ? now : 0));
    this.tmTime.textContent = fmt.timer(left);
    this.tmTime.classList.toggle("warn", st.timer.running && left < 10000);
    this.tmBar.firstChild.style.width = st.timer.total ? `${100 - Math.min(100, 100 * left / st.timer.total)}%` : "0%";
    if (this.prevFor) this.preview(this.prevFor);
    const live = st.sw.running || st.timer.running;
    if (live && this.visible && !this._raf) this._raf = requestAnimationFrame(() => { this._raf = null; this.tick(); });
  }

  show() { this.visible = true; this.tick(); this._clock = setInterval(() => { if (this.prevFor) this.preview(this.prevFor); }, 1000); }
  hide() { this.visible = false; clearInterval(this._clock); super.hide(); if (this.capturingKey) bat.call("key_capture_cancel"); }

  // ======================================================================= settings
  sync() { show(this.tmTool, this.tmAction.value !== "Nothing"); }

  collect() {
    return {timer: {h: this.tmH.get(), m: this.tmM.get(), s: this.tmS.get(), sound: this.tmSound.value, flash: this.tmFlash.get(),
      action: this.tmAction.value, tool: {"AutoClicker": "autoclicker", "AutoPress": "autopress", "Macro": "macro",
        "Screen Finder": "screenfinder", "Detector": "detector"}[this.tmTool.value], repeat: this.tmRepeat.get()},
      format: "full", overlays: this.overlays.map(o => JSON.parse(JSON.stringify(o)))};
  }

  apply(d) {
    const t = d.timer || {};
    this.tmH.set(t.h ?? "0"); this.tmM.set(t.m ?? "5"); this.tmS.set(t.s ?? "0");
    this.tmSound.value = ["None", "Beep", "Chime", "Alarm"].includes(t.sound) ? t.sound : "Chime";
    this.tmFlash.set(t.flash !== false);
    this.tmAction.value = ["Nothing", "Start", "Stop", "Start or stop"].includes(t.action) ? t.action : "Nothing";
    this.tmTool.value = {autoclicker: "AutoClicker", autopress: "AutoPress", macro: "Macro", screenfinder: "Screen Finder", detector: "Detector"}[t.tool] || "AutoClicker";
    this.tmRepeat.set(t.repeat ?? "1");
    this.overlays = (Array.isArray(d.overlays) ? d.overlays : []).filter(o => o && o.id).slice(0, 6)
      .map(o => Object.assign({items: [], anchor: "top-right", font: "Consolas", size: 18, color: "#FFFFFF", bg: "#3A3A3A", opacity: 80,
        radius: 14, pad: 14, align: "center", click_through: true}, o));
    if (this.ovList) this.renderOverlays();
  }
}

Object.assign(window, {TimingPage, fmtTime: fmt});
