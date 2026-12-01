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

/* A small number box. opts: lo, hi, integer, width, unit, onChange */
function numField(value, opts = {}) {
  const {lo = 0, hi = 999999, integer = false, width = 64, unit = "", onChange = null} = opts;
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

/* A label above a control (or a row of controls). */
function field(label, ...controls) {
  const f = el(`<div class="field">${label ? `<div class="label">${esc(label)}</div>` : ""}<div class="row"></div></div>`);
  f.querySelector(".row").append(...controls);
  return f;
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

const oneOf = (v, list, dflt) => list.includes(v) ? v : dflt;

