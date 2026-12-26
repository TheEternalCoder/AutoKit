/* The form tools: AutoClicker and AutoPress (Screen Finder and Screen Info
   are in finder.js). They share FormPage: Start/Stop, saving, profiles, picking with F9. */
"use strict";


class FormPage {
  constructor(t) {
    this.tool = t;
    this.id = t.id;
    this.runbar = t.runnable ? new RunBar(t, () => this.toggle()) : null;
    const {el: page, body} = pageShell(t.id, t.name, t.summary, {runbar: this.runbar});
    this.el = page;
    this.body = body;
    this._applying = false;
    this._pick = null;          // {purpose, done, button, text} while waiting for F9
    const changed = e => {
      if (this._applying || e.target.closest("[data-nosave]")) return;
      this.sync();
      this.saveSoon();
    };
    page.addEventListener("input", changed);
    page.addEventListener("change", changed);
  }

  // -- what each page provides ------------------------------------------------------------
  collect() { return {}; }
  apply(_d) {}
  sync() {}

  // -- building -------------------------------------------------------------------------------
  mount(spec) {
    this.board = new Board("w_" + this.id, spec, {saved: bat.data.cards["w_" + this.id], onSave: (k, d) => bat.saveCards(k, d)});
    this.body.appendChild(this.board.el);
  }

  profileCard() {
    this.profiles = new ProfileCard(this.id, () => this.collect(), d => this.applyData(d, true));
    this.profiles.el.dataset.nosave = "1";
    return this.profiles.el;
  }

  // -- settings ---------------------------------------------------------------------------------
  applyData(d, save) {
    this._applying = true;
    try { this.apply(d && typeof d === "object" ? d : {}); } finally { this._applying = false; }
    this.sync();
    if (save) this.saveNow();
  }

  saveSoon() {
    clearTimeout(this._saveJob);
    this._saveJob = setTimeout(() => this.saveNow(), 250);
  }

  saveNow() {
    clearTimeout(this._saveJob);
    if (!this.tool.runnable) return Promise.resolve(true);
    return bat.call("tool_save", this.id, this.collect());
  }

  hide() {
    this.saveNow();
    this.cancelPick(true);
  }

  // -- running ----------------------------------------------------------------------------------
  toggle() {
    if (bat.tools[this.id].running) return bat.call("tool_stop", this.id);
    return this.start();
  }

  async start() {
    clearTimeout(this._saveJob);
    const r = await bat.call("tool_start", this.id, this.collect());
    if (!r.ok && this.runbar) this.runbar.setStatus(r.message, "error");
    return r;
  }

  running() { if (this.runbar) this.runbar.setRunning(!!bat.tools[this.id].running); }

  handle(m) {
    if ((m.t === "status" || m.t === "done") && this.runbar) this.runbar.setStatus(m.text, m.kind);
    else if (m.t === "picked") this.picked(m);
    else if (m.t === "mouse") this.mouse(m);
    else if (m.t === "captured" && this.captured) this.captured(m);
    else if (m.t === "overlay" && this.overlay) this.overlay(m);
  }

  // -- picking a spot with F9 ----------------------------------------------------------------------
  pickButton(text, purpose, done) {
    const b = keyLabel(el('<button class="btn pick"></button>'), text);
    b.onclick = () => {
      if (this._pick && this._pick.button === b) return this.cancelPick(true);
      this.cancelPick(true);
      if (noPickKey()) return;
      this._pick = {purpose, done, button: b};
      b.classList.add("waiting");
      b.textContent = `Move the mouse there, then press ${bat.data.pick_key}...`;
      bat.call("pick_start", this.id, purpose);
    };
    return b;
  }

  cancelPick(tellPython = false) {
    const p = this._pick;
    if (!p) return;
    this._pick = null;
    p.button.classList.remove("waiting");
    p.button.textContent = keyText(p.button.dataset.keytext);
    if (tellPython) bat.call("pick_cancel");
  }

  picked(m) {
    const p = this._pick;
    if (!p || m.for !== p.purpose) return;
    this.cancelPick(false);
    if (m.pos) { p.done(m.pos); this.saveSoon(); }
  }

  mouse(m) {
    const p = this._pick;
    if (p) p.button.textContent = `Press ${bat.data.pick_key} at (${m.x}, ${m.y})   ·   ${bat.data.emergency} cancels`;
  }
}

// ======================================================================= AutoClicker
class PointsList {
  constructor(page) {
    this.page = page;
    this.rows = [];
    this.el = el('<div class="points"><div class="list"></div></div>');
    this.list = this.el.querySelector(".list");
    this.empty = keyLabel(el('<div class="hint"></div>'), "No points yet. Click Add point, move the mouse to the spot you want, then press {pick}.",
      'No points yet. First choose a key for "Pick a spot" in Settings > Hotkeys.');
    this.addBtn = page.pickButton("Add point ({pick})", "point", pos => this.add({x: pos[0], y: pos[1]}));
    this.el.append(this.addBtn);
    this.render();
  }
  add(p) {
    if (this.rows.length >= 20) return;
    const row = el(`<div class="item-row"><span class="nr"></span><span class="xy">(${+p.x}, ${+p.y})</span></div>`);
    const r = {x: Math.round(+p.x), y: Math.round(+p.y), el: row};
    r.button = selectBox(["Left", "Right", "Middle"], p.button || "Left");
    r.interval = numField(p.interval ?? "100", {lo: 1, hi: 3600000, integer: true, width: 76, unit: "ms"});
    r.count = numField(p.count ?? "1", {lo: 1, hi: 100000, integer: true, width: 60, unit: "times"});
    const x = el('<button class="icon-btn" title="Remove">✕</button>');
    x.onclick = () => { this.rows.splice(this.rows.indexOf(r), 1); this.render(); this.page.saveSoon(); };
    row.append(r.button, r.interval, r.count, x);
    this.rows.push(r);
    this.render();
  }
  render() {
    setChildren(this.list, this.rows.length ? this.rows.map(r => r.el) : [this.empty]);
    this.rows.forEach((r, i) => { r.el.querySelector(".nr").textContent = i + 1; });
    this.addBtn.disabled = this.rows.length >= 20;
  }
  collect() {
    return this.rows.map(r => ({x: r.x, y: r.y, button: r.button.value, interval: r.interval.get(), count: r.count.get()}));
  }
  set(points) {
    this.rows = [];
    for (const p of (Array.isArray(points) ? points : []).slice(0, 20)) {
      if (p && Number.isFinite(+p.x) && Number.isFinite(+p.y)) this.add(p);
    }
    this.render();
  }
}

class AutoClickerPage extends FormPage {
  constructor(t) {
    super(t);
    const POS = ["Current position", "Fixed spot", "Point list"];
    // -- interval
    const iv = card("Click interval");
    this.interval = durationField(["0", "0", "0", "100"], () => this.rate());
    this.variation = numField("0", {lo: 0, hi: 100, width: 56, unit: "%"});
    this.rateLabel = el('<div class="hint rate"></div>');
    // the interval starts after a click ends: take that time away, so the rate is the one asked for
    this.calc = rateCalc("clicks", ms => { this.interval.setMs(Math.max(1, Math.round(ms - this.takesMs()))); this.rate(); this.saveSoon(); });
    iv.append(field("", this.interval), field("Random variation", this.variation), this.rateLabel, this.calc);
    iv.dataset.minw = 300;
    // -- click
    const ck = card("Click");
    this.button = seg(["Left", "Right", "Middle", "Left + Right"], "Left");
    // Left + Right: together, or one after another (like AutoPress keys)
    this.bothMode = seg(["Together", "One after another"], "Together");
    this.bothFirst = seg(["Left first", "Right first"], "Left first");
    this.bothGap = numField("50", {lo: 0, hi: 60000, integer: true, width: 64, unit: "ms"});
    this.bothOrderRow = field("", this.bothFirst);
    this.bothGapRow = field("Wait between the buttons", this.bothGap);
    this.bothBox = el('<div class="sub-options"></div>');
    this.bothBox.append(field("Both buttons", this.bothMode), this.bothOrderRow, this.bothGapRow);
    this.type = seg(["Single", "Double", "Triple"], "Single");
    this.hold = numField("0", {lo: 0, hi: 5000, integer: true, width: 64, unit: "ms"});
    this.gap = numField("15", {lo: 0, hi: 5000, integer: true, width: 64, unit: "ms"});
    this.gapRow = field("Delay between the clicks", this.gap);
    this.gapRow.title = "The time between the 2 (or 3) clicks of a double (or triple) click. The interval starts after the last one.";
    const pair = el('<div class="field-pair"></div>');
    pair.append(field("Hold each click for", this.hold), this.gapRow);
    this.mode = seg(["Toggle", "Hold"], "Toggle");
    ck.append(field("Mouse button", this.button), this.bothBox, field("Click type", this.type), pair,
      field("Hotkey mode", this.mode), hintEl("Toggle: press the hotkey to start, and again to stop. Hold: it clicks only while you hold the hotkey."));
    ck.dataset.minw = 280;
    // -- where
    const wh = card("Where to click");
    this.position = seg(POS, "Current position");
    this.spot = null;
    this.spotLabel = el('<span class="dim">No spot picked yet</span>');
    this.fixedRow = field("", this.pickButton("Pick spot ({pick})", "spot", pos => this.setSpot(pos)), this.spotLabel);
    this.points = new PointsList(this);
    this.currentNote = hintEl("It clicks wherever the mouse is.");
    this.offset = numField("0", {lo: 0, hi: 100, integer: true, width: 56, unit: "pixels around the click spot"});
    wh.append(field("", this.position), this.fixedRow, this.points.el, this.currentNote, field("Random offset", this.offset));
    // -- repeat and stop
    const rs = card("Repeat and stop");
    this.rules = new StopRules();
    this.burst = switchRow("Pause after a burst of clicks", false);
    this.burstClicks = numField("10", {lo: 1, hi: 100000, integer: true, width: 70, unit: "clicks, then pause"});
    this.burstPause = numField("500", {lo: 1, hi: 600000, integer: true, width: 76, unit: "ms"});
    this.burstRow = field("", this.burstClicks, this.burstPause);
    rs.append(this.rules.el, this.burst, this.burstRow);
    this.afk = new AfkCard("clicks");
    this.mount({v: [{h: [iv, ck]}, wh, {h: [rs, {v: [this.afk.el, this.profileCard()]}]}]});
    this.applyData(bat.data.settings[t.id], false);
  }

  sync() {
    const pos = this.position.value;
    show(this.fixedRow, pos === "Fixed spot");
    show(this.points.el, pos === "Point list");
    show(this.currentNote, pos === "Current position");
    show(this.burstRow, this.burst.get());
    show(this.gapRow, this.type.value !== "Single");
    const both = this.button.value === "Left + Right";
    show(this.bothBox, both);
    show(this.bothOrderRow, both && this.bothMode.value !== "Together");
    show(this.bothGapRow, both && this.bothMode.value !== "Together");
    this.rules.sync();
    this.rate();
  }

  /* What the settings add up to. A double / triple click (or a held click) takes some time,
     and the interval starts after it ends, so the cycle is longer than the interval. */
  takesMs() {
    const n = {Single: 1, Double: 2, Triple: 3}[this.type.value] || 1;
    const hold = +this.hold.get() || 0, gap = n > 1 ? (+this.gap.get() || 0) : 0;
    const apart = this.button.value === "Left + Right" && this.bothMode.value !== "Together";
    const one = apart ? 2 * hold + (+this.bothGap.get() || 0) : hold;      // one click of the button(s)
    return n * one + (n - 1) * gap;
  }

  rate() {
    const total = this.interval.totalMs();
    if (!total) { this.rateLabel.textContent = ""; return; }
    const n = {Single: 1, Double: 2, Triple: 3}[this.type.value] || 1;
    const takes = this.takesMs();
    const cycle = total + takes;
    const what = n === 1 ? "click" : (n === 2 ? "double click" : "triple click");
    const plural = n === 1 ? "clicks" : what + "s";
    let text = cycle >= 1000 ? `One ${what} every ${+(cycle / 1000).toFixed(3)} seconds.`
      : `About ${1000 / cycle >= 10 ? (1000 / cycle).toFixed(0) : (1000 / cycle).toFixed(1)} ${plural} per second.`;
    if (takes > 0) text += ` Each ${what} takes ${takes} ms; the interval starts after it ends.`;
    this.rateLabel.textContent = text;
  }

  setSpot(pos) {
    this.spot = pos ? [Math.round(pos[0]), Math.round(pos[1])] : null;
    this.spotLabel.textContent = this.spot ? `Spot: (${this.spot[0]}, ${this.spot[1]})` : "No spot picked yet";
  }

  collect() {
    return {interval: this.interval.get(), variation: this.variation.get(), button: this.button.value, type: this.type.value,
      hold: this.hold.get(), gap: this.gap.get(), mode: this.mode.value, position: this.position.value, spot: this.spot,
      both: {together: this.bothMode.value === "Together", first: this.bothFirst.value, gap: this.bothGap.get()},
      points: this.points.collect(), offset: this.offset.get(), rules: this.rules.collect(),
      burst: {on: this.burst.get(), clicks: this.burstClicks.get(), pause: this.burstPause.get()}, afk: this.afk.collect()};
  }

  apply(d) {
    this.interval.set(Array.isArray(d.interval) ? d.interval : ["0", "0", "0", "100"]);
    this.variation.set(d.variation ?? "0");
    this.button.set(oneOf(d.button, ["Left", "Right", "Middle", "Left + Right"], "Left"));
    const both = d.both && typeof d.both === "object" ? d.both : {};
    this.bothMode.set(both.together === false ? "One after another" : "Together");
    this.bothFirst.set(oneOf(both.first, ["Left first", "Right first"], "Left first"));
    this.bothGap.set(both.gap ?? "50");
    this.type.set(oneOf(d.type, ["Single", "Double", "Triple"], "Single"));
    this.hold.set(d.hold ?? "0");
    this.gap.set(d.gap ?? "15");
    this.mode.set(oneOf(d.mode, ["Toggle", "Hold"], "Toggle"));
    this.position.set(oneOf(d.position, ["Current position", "Fixed spot", "Point list"], "Current position"));
    this.setSpot(Array.isArray(d.spot) && d.spot.length === 2 ? d.spot : null);
    this.points.set(d.points);
    this.offset.set(d.offset ?? "0");
    this.rules.apply(d.rules);
    const b = d.burst && typeof d.burst === "object" ? d.burst : {};
    this.burst.set(!!b.on);
    this.burstClicks.set(b.clicks ?? "10");
    this.burstPause.set(b.pause ?? "500");
    this.afk.apply(d.afk);
  }
}

// ======================================================================= AutoPress
/* The keys of AutoPress, one row each (like the AutoClicker's point list): its own hold
   time and the wait after it. */
class KeyRows {
  constructor(page) {
    this.page = page;
    this.rows = [];
    this.el = el('<div class="points keyrows"><div class="kr-head"><span></span><span>Key</span><span>Hold</span><span>Then wait</span><span></span></div><div class="list"></div></div>');
    this.head = this.el.querySelector(".kr-head");
    this.list = this.el.querySelector(".list");
    this.empty = el('<div class="hint">No keys yet. Click Add key and press one, or choose it from the list.</div>');
    this.render();
  }
  add(k) {
    if (this.rows.length >= 20) return false;
    const last = this.rows[this.rows.length - 1];
    const r = {key: k.key, el: el('<div class="item-row keyrow"><span class="nr"></span><span class="keychip"><span></span></span></div>')};
    r.hold = numField(k.hold ?? (last ? last.hold.get() : "30"), {lo: 0, hi: 10000, integer: true, width: 64, unit: "ms"});
    r.wait = numField(k.wait ?? (last ? last.wait.get() : "20"), {lo: 0, hi: 60000, integer: true, width: 70, unit: "ms"});
    r.hold.title = "How long this key is held down";
    r.wait.title = "The wait after this key, before the next one";
    r.after = el('<span class="dim kr-last">then the interval</span>');
    const up = el('<button class="icon-btn" title="Move up">↑</button>');
    up.onclick = () => {
      const i = this.rows.indexOf(r);
      if (i > 0) { [this.rows[i - 1], this.rows[i]] = [this.rows[i], this.rows[i - 1]]; this.render(); this.page.saveSoon(); }
    };
    const x = el('<button class="icon-btn" title="Remove">✕</button>');
    x.onclick = () => { this.rows.splice(this.rows.indexOf(r), 1); this.render(); this.page.saveSoon(); };
    const tools = el('<span class="kr-tools"></span>');
    tools.append(up, x);
    r.el.append(r.hold, r.wait, r.after, tools);
    r.el.querySelector(".keychip span").textContent = prettyCombo(k.key);
    this.rows.push(r);
    this.render();
    return true;
  }
  render() {
    setChildren(this.list, this.rows.length ? this.rows.map(r => r.el) : [this.empty]);
    show(this.head, this.rows.length > 0);
    const together = this.page.together && this.page.together.get();
    this.rows.forEach((r, i) => {
      r.el.querySelector(".nr").textContent = i + 1;
      r.el.querySelector(".keychip span").textContent = prettyCombo(r.key);
      const last = i === this.rows.length - 1;
      show(r.wait, !last && !together);
      show(r.after, last && !together);
    });
    this.el.classList.toggle("together", !!together);
    if (this.page.addBtn) this.page.addBtn.disabled = this.rows.length >= 20 && !this.page._capturing;
    if (this.page.rate) this.page.rate();
  }
  collect() { return this.rows.map(r => ({key: r.key, hold: r.hold.get(), wait: r.wait.get()})); }
  set(keys, d) {
    this.rows = [];
    for (const k of (Array.isArray(keys) ? keys : []).slice(0, 20)) {
      if (typeof k === "string" && k) this.add({key: k, hold: d.hold ?? "30", wait: d.gap ?? "20"});   // old settings
      else if (k && typeof k.key === "string" && k.key) this.add(k);
    }
    this.render();
  }
}

class AutoPressPage extends FormPage {
  constructor(t) {
    super(t);
    // -- keys
    const kc = card("Keys");
    this.together = switchRow("Press all the keys together (as one combo)", false, () => { this.list.render(); this.saveSoon(); });
    this.list = new KeyRows(this);
    this.addBtn = el('<button class="btn">Add key</button>');
    this.addBtn.title = "Click, then press any key (or a combo like Ctrl+C). Keys the app does not know yet get a name.";
    this.addBtn.onclick = () => this.capture();
    this.special = keyPicker("Or choose from every key...", name => this.addCombo(name));
    kc.append(this.list.el, field("", this.addBtn, this.special), this.together,
      hintEl("Otherwise the keys are pressed one after another, in this order, each held for its own time. Keys used by hotkeys " +
        "(like Esc) cannot be added. Rename keys, make combos and more in Settings > Configure keys."));
    // -- timing
    const tm = card("Timing");
    this.interval = durationField(["0", "0", "0", "100"], () => this.rate());
    this.rateLabel = el('<div class="hint rate"></div>');
    this.calc = rateCalc("rounds", ms => { this.interval.setMs(Math.max(1, Math.round(ms - this.takesMs()))); this.rate(); this.saveSoon(); });
    this.variation = numField("0", {lo: 0, hi: 100, width: 56, unit: "%"});
    this.type = seg(["Single", "Double", "Triple"], "Single");
    this.multigap = numField("15", {lo: 0, hi: 5000, integer: true, width: 64, unit: "ms"});
    this.multigapRow = field("Delay between the presses", this.multigap);
    this.multigapRow.title = "Double / Triple: each key is pressed 2 (or 3) times quickly, with this time between.";
    const pair = el('<div class="field-pair"></div>');
    pair.append(field("Press type", this.type), this.multigapRow);
    tm.append(field("Interval (after each round)", this.interval), this.rateLabel, this.calc, field("Random variation", this.variation), pair);
    tm.dataset.minw = 300;
    // -- hotkey, repeat and stop
    const hs = card("Hotkey, repeat and stop");
    this.mode = seg(["Toggle", "Hold"], "Toggle");
    this.rules = new StopRules();
    this.burst = switchRow("Pause after a burst of rounds", false);
    this.burstRounds = numField("10", {lo: 1, hi: 100000, integer: true, width: 70, unit: "rounds, then pause"});
    this.burstPause = numField("500", {lo: 1, hi: 600000, integer: true, width: 76, unit: "ms"});
    this.burstRow = field("", this.burstRounds, this.burstPause);
    hs.append(field("Hotkey mode", this.mode),
      hintEl("Toggle: press the hotkey to start, and again to stop. Hold: it presses only while you hold the hotkey."),
      this.rules.el, this.burst, this.burstRow);
    this.afk = new AfkCard("presses");
    this.mount({v: [kc, {h: [tm, hs]}, {h: [this.afk.el, this.profileCard()]}]});
    this.applyData(bat.data.settings[t.id], false);
  }

  get keys() { return this.list.rows.map(r => r.key); }
  set keys(v) { this.list.set(v, {}); }

  renderChips() { this.list.render(); }

  capture() {
    if (this._capturing) return bat.call("key_capture_cancel");
    if (this.list.rows.length >= 20) return bat.toast("At most 20 keys.", "warn");
    this._capturing = true;
    this.addBtn.textContent = "Press a key...";
    this.addBtn.classList.add("waiting");
    bat.call("key_capture", this.id);
  }

  async captured(m) {
    this._capturing = false;
    this.addBtn.textContent = "Add key";
    this.addBtn.classList.remove("waiting");
    if (m.unknown) {                       // a key with no name yet: name it, then add it
      const name = await nameNewKey(m.unknown);
      if (name) this.addCombo(name);
    } else if (m.problem) bat.toast(m.problem, "warn", 5000);
    else if (m.combo) this.pushKey(m.combo);
    this.list.render();
  }

  keysChanged() {
    this.list.render();
    this.special.refresh();
  }

  async addCombo(combo) {
    const r = await bat.call("key_check", combo);
    if (!r.ok) return bat.toast(r.message, "warn", 5000);
    this.pushKey(r.combo);
  }

  pushKey(combo) {
    if (!this.list.add({key: combo})) return bat.toast("At most 20 keys.", "warn");
    this.saveSoon();
  }

  hide() {
    super.hide();
    if (this._capturing) bat.call("key_capture_cancel");
  }

  sync() {
    show(this.multigapRow, this.type.value !== "Single");
    show(this.burstRow, this.burst.get());
    this.rules.sync();
    this.list.render();
  }

  /* What it adds up to: one round = every key (with its hold and wait), then the interval. */
  takesMs() {
    const rows = this.list.rows;
    if (!rows.length) return 0;
    const n = {Single: 1, Double: 2, Triple: 3}[this.type.value] || 1;
    const mgap = n > 1 ? (+this.multigap.get() || 0) : 0;
    const holds = rows.map(r => +r.hold.get() || 0);
    if (this.together.get()) return n * Math.max(...holds) + (n - 1) * mgap;
    return holds.reduce((a, h) => a + n * h + (n - 1) * mgap, 0) + rows.slice(0, -1).reduce((a, r) => a + (+r.wait.get() || 0), 0);
  }

  rate() {
    if (!this.rateLabel) return;
    const total = this.interval.totalMs(), rows = this.list.rows;
    if (!total || !rows.length) { this.rateLabel.textContent = ""; return; }
    const n = {Single: 1, Double: 2, Triple: 3}[this.type.value] || 1;
    const takes = this.takesMs();
    const cycle = total + takes;
    const keysPerRound = (this.together.get() ? 1 : rows.length) * n;
    const per = x => x >= 10 ? x.toFixed(0) : x.toFixed(1);
    const round = rows.length > 1 || n > 1 ? "round" : "press";
    let text = cycle >= 1000 ? `One ${round} every ${+(cycle / 1000).toFixed(3)} seconds`
      : `About ${per(1000 / cycle)} ${round}s per second`;
    if (keysPerRound > 1) text += ` (${per(keysPerRound * 1000 / cycle)} key presses per second)`;
    text += ".";
    if (takes > 0) text += ` Each ${round} takes ${Math.round(takes)} ms; the interval starts after it ends.`;
    this.rateLabel.textContent = text;
  }

  collect() {
    return {keys: this.list.collect(), together: this.together.get(), interval: this.interval.get(),
      variation: this.variation.get(), type: this.type.value, multigap: this.multigap.get(), mode: this.mode.value,
      rules: this.rules.collect(), burst: {on: this.burst.get(), rounds: this.burstRounds.get(), pause: this.burstPause.get()},
      afk: this.afk.collect()};
  }

  apply(d) {
    this.together.set(!!d.together);
    this.list.set(d.keys, d);
    this.interval.set(Array.isArray(d.interval) ? d.interval : ["0", "0", "0", "100"]);
    this.variation.set(d.variation ?? "0");
    this.type.set(oneOf(d.type, ["Single", "Double", "Triple"], "Single"));
    this.multigap.set(d.multigap ?? "15");
    this.mode.set(oneOf(d.mode, ["Toggle", "Hold"], "Toggle"));
    this.rules.apply(d.rules);
    const b = d.burst && typeof d.burst === "object" ? d.burst : {};
    this.burst.set(!!b.on);
    this.burstRounds.set(b.rounds ?? "10");
    this.burstPause.set(b.pause ?? "500");
    this.afk.apply(d.afk);
    this.sync();
  }
}

Object.assign(window, {FormPage, AutoClickerPage, AutoPressPage, prettyCombo});
