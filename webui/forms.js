/* Form parts shared by the tool pages: number boxes, the h/min/s/ms interval, the rate
   calculator, switches, menus and the Repeat / Stop rules.

   Every value is kept as TEXT, exactly like the classic window saved it, so settings
   and profiles work in both windows. Python checks the values when a tool starts (with
   the same messages as before); the page only stops impossible keys and snaps a box
   into range when you leave it. */
"use strict";

const fmtNum = n => Number.isInteger(n) ? String(n) : String(+n.toFixed(6));

function isPartialNumber(text, negative) {
  if (negative && text.startsWith("-")) text = text.slice(1);
  if (text === "") return true;
  if ((text.match(/\./g) || []).length > 1) return false;
  return /^[0-9.]*$/.test(text);
}

function clampText(text, lo, hi, integer) {
  const raw = String(text || "").trim().replace(",", ".");
  let v = raw === "" || raw === "-" || raw === "." ? lo : parseFloat(raw);
  if (Number.isNaN(v)) v = lo;
  v = Math.max(lo, Math.min(hi, v));
  if (integer) v = Math.round(v);
  return fmtNum(v);
}

/* A small number box. opts: lo, hi, integer, width, unit, onChange, empty (the box may stay
   empty: then the usual value is used, shown in grey) */
function numField(value, opts = {}) {
  const {lo = 0, hi = 999999, integer = false, width = 64, unit = "", onChange = null, empty = false} = opts;
  const wrap = el(`<span class="num"><input class="input" spellcheck="false" style="width:${width}px">${unit ? `<span class="unit">${esc(unit)}</span>` : ""}</span>`);
  const box = wrap.querySelector("input");
  const ok = t => isPartialNumber(t, lo < 0) && !(integer && t.includes("."));
  let last = String(value);
  box.value = last;
  box.inputMode = integer && lo >= 0 ? "numeric" : "decimal";
  box.addEventListener("input", () => {
    if (ok(box.value)) { last = box.value; if (onChange) onChange(); }
    else { const pos = Math.max(0, box.selectionStart - 1); box.value = last; box.setSelectionRange(pos, pos); }
  });
  const snap = () => {
    if (empty && !box.value.trim()) { if (box.value) { box.value = last = ""; if (onChange) onChange(); } return; }
    const t = clampText(box.value, lo, hi, integer);
    if (t !== box.value) { box.value = last = t; box.dispatchEvent(new Event("change", {bubbles: true})); if (onChange) onChange(); }
  };
  box.addEventListener("blur", snap);
  box.addEventListener("keydown", e => { if (e.key === "Enter") { snap(); box.blur(); } });
  wrap.input = box;
  wrap.get = () => box.value;
  wrap.set = v => {   // damaged values (an old or hand-edited file) become the lowest allowed value
    let t = v === undefined || v === null ? "" : String(v);
    if (!ok(t)) t = clampText("", lo, hi, integer);
    box.value = last = t;
  };
  wrap.number = () => {   // the value, or null while it is not a valid number in range
    const v = parseFloat(String(box.value).replace(",", "."));
    return Number.isFinite(v) && v >= lo && v <= hi && (!integer || Number.isInteger(v)) ? v : null;
  };
  wrap.setEnabled = on => { box.disabled = !on; };
  return wrap;
}

/* Hours, minutes, seconds and milliseconds, like OP Auto Clicker. */
function durationField(values, onChange) {
  const wrap = el('<span class="duration"></span>');
  const units = [["h", 0, 99], ["min", 0, 59], ["s", 0, 59], ["ms", 0, 999]];
  const fields = units.map(([unit, lo, hi]) => numField("0", {lo, hi, integer: true, width: 54, unit, onChange}));
  wrap.append(...fields);
  wrap.get = () => fields.map(f => f.get());
  wrap.set = vals => { if (Array.isArray(vals)) vals.slice(0, 4).forEach((v, i) => fields[i].set(v)); };
  wrap.totalMs = () => {
    const n = fields.map(f => f.get().trim() === "" ? 0 : f.number());
    if (n.some(v => v === null)) return null;
    return ((n[0] * 60 + n[1]) * 60 + n[2]) * 1000 + n[3];
  };
  wrap.setMs = total => {
    total = Math.max(0, Math.round(total));
    const ms = total % 1000, s = Math.floor(total / 1000) % 60, m = Math.floor(total / 60000) % 60, h = Math.floor(total / 3600000);
    wrap.set([h, m, s, ms].map(String));
  };
  wrap.set(values);
  return wrap;
}

function describeMs(total) {
  const ms = total % 1000, s = Math.floor(total / 1000) % 60, m = Math.floor(total / 60000) % 60, h = Math.floor(total / 3600000);
  const parts = [[h, "h"], [m, "min"], [s, "s"], [ms, "ms"]].filter(([v]) => v).map(([v, n]) => `${v} ${n}`);
  return parts.join(" ") || "0 ms";
}

/* Type "10 per second" (or per minute / hour) and get the interval time. */
function rateCalc(noun, onApply) {
  const wrap = el(`<div class="calc"><div class="label">Calculator: how many ${esc(noun)} do you want?</div><div class="row"></div><div class="hint"></div></div>`);
  const result = wrap.querySelector(".hint");
  const units = {"per second": 1000, "per minute": 60000, "per hour": 3600000};
  let ms = null;
  const update = () => {
    const rate = parseFloat(rateBox.get() || "0");
    ms = null;
    if (!(rate > 0)) { result.textContent = "Type a number bigger than 0"; return; }
    const v = units[unit.value] / rate;
    if (v < 1) { result.textContent = "Too fast: the shortest interval is 1 ms (1000 per second)"; return; }
    if (v > 86400000) { result.textContent = "Too slow: the longest interval is 24 hours"; return; }
    ms = Math.max(1, Math.round(v));
    result.textContent = "That is one every " + describeMs(ms) + ".";
  };
  const rateBox = numField("10", {lo: 0, hi: 1000000, width: 70, onChange: update});
  const unit = selectBox(Object.keys(units), "per second", update);
  const use = el('<button class="btn">Use it</button>');
  use.onclick = () => { if (ms !== null) onApply(ms); };
  wrap.querySelector(".row").append(rateBox, unit, use);
  rateBox.input.addEventListener("input", e => e.stopPropagation());   // the calculator is not a setting
  unit.addEventListener("change", e => e.stopPropagation());
  update();
  return wrap;
}

function selectBox(options, value, onChange) {
  const s = el('<select class="input"></select>');
  for (const o of options) s.appendChild(el(`<option>${esc(o)}</option>`));
  s.value = options.includes(value) ? value : options[0];
  if (onChange) s.addEventListener("change", () => onChange(s.value));
  return s;
}

function switchRow(text, value, onChange) {
  const row = el(`<label class="switch-row"><span class="switch"><input type="checkbox"><i></i></span><span>${esc(text)}</span></label>`);
  const box = row.querySelector("input");
  box.checked = !!value;
  box.addEventListener("change", () => onChange && onChange(box.checked));
  row.get = () => box.checked;
  row.set = v => { box.checked = !!v; };
  return row;
}

/* A button that stays pressed: on or off. */
function toggleButton(text, onChange, title = "") {
  const b = el(`<button class="btn toggle" aria-pressed="false">${esc(text)}</button>`);
  b.title = title;
  b.get = () => b.classList.contains("on");
  b.set = v => { b.classList.toggle("on", !!v); b.setAttribute("aria-pressed", !!v); };
  b.onclick = () => { b.set(!b.get()); onChange(b.get()); };
  return b;
}

/* A small window under a button, with any content. It stays in the page while it is closed
   (what is in it keeps its values). */
class Popover {
  constructor(button, title, content) {
    this.button = button;
    this.el = el('<div class="insert-menu popover" data-nosave="1" hidden></div>');
    if (title) this.el.append(el(`<div class="im-group" style="padding-top:2px">${esc(title)}</div>`));
    this.el.append(...content);
    button.setAttribute("aria-haspopup", "true");
    button.onclick = () => (this.el.hidden ? this.open() : this.close());
    document.addEventListener("pointerdown", e => {
      if (!this.el.hidden && !this.el.contains(e.target) && !button.contains(e.target) && !e.target.closest(".dialog-back, .pop-menu")) this.close();
    }, true);
    document.addEventListener("keydown", e => {
      if (e.key !== "Escape" || this.el.hidden || document.querySelector(".dialog-back, .pop-menu")) return;
      e.stopPropagation();
      this.close();
      if (this.el.contains(document.activeElement) || document.activeElement === document.body) button.focus();
    }, true);
    window.addEventListener("resize", () => this.close());
    document.body.append(this.el);
  }
  open() {
    this.el.hidden = false;
    const r = this.button.getBoundingClientRect(), w = this.el.offsetWidth;
    this.el.style.left = Math.max(8, Math.min(r.right - w, innerWidth - w - 8)) + "px";
    this.el.style.top = r.bottom + 6 + "px";
    this.el.style.maxHeight = Math.max(160, innerHeight - r.bottom - 20) + "px";
    this.button.classList.add("open");
  }
  close() {
    this.el.hidden = true;
    this.button.classList.remove("open");
  }
}

/* A label above a control (or a row of controls). */
function field(label, ...controls) {
  const f = el(`<div class="field">${label ? `<div class="label">${esc(label)}</div>` : ""}<div class="row"></div></div>`);
  f.querySelector(".row").append(...controls);
  return f;
}

/* Puts `nodes` into `parent`, but touches nothing when they are there already: a box you are
   typing in keeps the focus. */
function setChildren(parent, nodes) {
  const now = parent.children;
  if (now.length === nodes.length && nodes.every((n, i) => now[i] === n)) return;
  parent.replaceChildren(...nodes);
}

/* A small list under a button. items: [{label, hint, value}]; onPick(value). */
function popMenu(button, items, onPick, {empty = "Nothing to choose from.", title = ""} = {}) {
  document.querySelectorAll(".pop-menu").forEach(m => m.close());
  const menu = el('<div class="insert-menu pop-menu" data-nosave="1"></div>');
  if (title) menu.append(el(`<div class="im-group" style="padding-top:2px">${esc(title)}</div>`));
  const list = el('<div class="im-list"></div>');
  if (!items.length) list.append(hintEl(empty));
  for (const it of items) {
    const row = el(`<button class="im-row pop-row"><span class="im-name">${esc(it.label)}</span>${it.hint ? `<span class="im-help">${esc(it.hint)}</span>` : ""}</button>`);
    row.onclick = () => { menu.close(); onPick(it.value); };
    list.append(row);
  }
  menu.append(list);
  const outside = e => { if (!menu.contains(e.target) && !button.contains(e.target)) menu.close(); };
  const key = e => {
    const rows = [...menu.querySelectorAll(".pop-row")], i = rows.indexOf(document.activeElement);
    if (e.key === "Escape") { menu.close(); button.focus(); }
    else if (e.key === "ArrowDown") (rows[i + 1] || rows[0] || menu).focus();
    else if (e.key === "ArrowUp") (rows[i - 1] || rows[rows.length - 1] || menu).focus();
    else return;
    e.preventDefault(); e.stopPropagation();
  };
  menu.close = () => { menu.remove(); document.removeEventListener("pointerdown", outside, true); window.removeEventListener("resize", menu.close); };
  document.body.append(menu);
  const r = button.getBoundingClientRect(), w = menu.offsetWidth, h = menu.offsetHeight;
  const below = innerHeight - r.bottom - 14;
  menu.style.left = Math.max(8, Math.min(r.left, innerWidth - w - 8)) + "px";
  if (below >= Math.min(h, 260)) { menu.style.top = r.bottom + 6 + "px"; menu.style.maxHeight = below + "px"; }
  else { const up = Math.min(h, r.top - 14); menu.style.top = r.top - 6 - up + "px"; menu.style.maxHeight = up + "px"; }
  document.addEventListener("pointerdown", outside, true);
  window.addEventListener("resize", menu.close);
  menu.addEventListener("keydown", key);
  const first = menu.querySelector(".pop-row");
  if (first) first.focus();
  return menu;
}

/* A window, by a part of its title: write it, or choose one of the windows that are open. */
function windowField(value, onChange, {placeholder = "any window", width = 190} = {}) {
  const wrap = el(`<span class="inline win-field"><input class="input" maxlength="120" spellcheck="false" style="width:${width}px" placeholder="${esc(placeholder)}">` +
    '<button class="btn btn-sm" title="Choose one of the windows that are open now">Choose...</button></span>');
  const box = wrap.querySelector("input"), b = wrap.querySelector("button");
  box.value = value || "";
  box.title = "A part of the window's title is enough, like Roblox";
  box.addEventListener("input", () => onChange && onChange(box.value.trim()));
  b.onclick = async () => {
    const list = await bat.call("windows_list").catch(() => []);
    popMenu(b, (list || []).map(w => ({label: w.title, hint: w.program, value: w.title})), v => {
      box.value = v;
      box.dispatchEvent(new Event("input", {bubbles: true}));
    }, {title: "Windows that are open", empty: "No open windows were found. Open the game first."});
  };
  wrap.get = () => box.value.trim();
  wrap.set = v => { box.value = v || ""; };
  return wrap;
}

const hintEl = text => el(`<div class="hint">${esc(text)}</div>`);
const show = (node, on) => { node.style.display = on ? "" : "none"; };

/* Repeat count, stop-after time and start countdown (shared by the tools). */
class StopRules {
  constructor({repeat = true, countdown = true} = {}) {
    this.hasRepeat = repeat; this.hasCountdown = countdown;
    this.el = el('<div class="stack"></div>');
    if (repeat) {
      this.mode = seg(["Until stopped", "Number of times"], "Until stopped", () => this.sync());
      this.count = numField("10", {lo: 1, hi: 1000000, integer: true, width: 84, unit: "times"});
      this.el.append(field("Repeat", this.mode), field("", this.count));
      this.countRow = this.count.parentElement.parentElement;
    }
    this.minutes = numField("0", {lo: 0, hi: 1440, width: 72, unit: "minutes (0 = never)"});
    this.el.append(field("Stop after", this.minutes));
    if (countdown) {
      this.delay = numField("0", {lo: 0, hi: 60, integer: true, width: 72, unit: "seconds (0 = start at once)"});
      this.el.append(field("Start countdown", this.delay));
    }
    this.sync();
  }
  sync() { if (this.hasRepeat) show(this.countRow, this.mode.value === "Number of times"); }
  collect() {
    const d = {minutes: this.minutes.get()};
    if (this.hasRepeat) Object.assign(d, {mode: this.mode.value, count: this.count.get()});
    if (this.hasCountdown) d.delay = this.delay.get();
    return d;
  }
  apply(d) {
    d = d && typeof d === "object" ? d : {};
    this.minutes.set(d.minutes ?? "0");
    if (this.hasRepeat) {
      this.count.set(d.count ?? "10");
      this.mode.set(["Until stopped", "Number of times"].includes(d.mode) ? d.mode : "Until stopped");
    }
    if (this.hasCountdown) this.delay.set(d.delay ?? "0");
    this.sync();
  }
}

/* The AFK mode card of the AutoClicker and AutoPress: for when you leave the computer. */
class AfkCard {
  constructor(verb) {
    this.el = card("AFK mode");
    this.el.dataset.minw = 260;
    this.on = switchRow("For when you leave the computer", false, () => this.sync());
    this.window = windowField("", null, {placeholder: "any window", width: 170});
    this.awake = switchRow("Keep the computer and the screen awake", true);
    this.tell = switchRow("Tell me what it did when I come back", true);
    this.awake.classList.add("small");
    this.tell.classList.add("small");
    this.box = el('<div class="stack"></div>');
    const only = field(`It ${verb} only while this window is in front`, this.window);
    only.title = "Choose your game. When something else comes to the front (a message, an update), it waits until the game is back.";
    this.box.append(only, this.awake, this.tell);
    this.el.append(this.on, this.box);
    this.sync();
  }
  sync() { show(this.box, this.on.get()); }
  collect() { return {on: this.on.get(), window: this.window.get(), awake: this.awake.get(), tell: this.tell.get()}; }
  apply(d) {
    d = d && typeof d === "object" ? d : {};
    this.on.set(!!d.on);
    this.window.set(typeof d.window === "string" ? d.window : "");
    this.awake.set(d.awake !== false);
    this.tell.set(d.tell !== false);
    this.sync();
  }
}

const oneOf = (v, list, dflt) => list.includes(v) ? v : dflt;

