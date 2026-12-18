/* The macro code editor.

   You type in a normal <textarea> (so undo, selection, copy/paste and Hebrew text all
   work like everywhere else). Its text is invisible; under it the same text is drawn
   with colors, and behind that the line marks (errors, warnings, the running line).
   Both layers have the same font and line height, so they match exactly.

   Only the lines on the screen are drawn (plus some above and below), so typing in a
   macro of 10,000 lines is as fast as in a short one. */
"use strict";

/* The code of a line, without its note ("# ..."). "#FF8800" is a color where a value can
   stand (after "(", ",", "=" ...), and the start of a note anywhere else - the same rule
   as in Python (core/macro/lexer.py). */
function codePart(line) {
  if (!line.includes("#")) return line;
  let last = "";                              // "" = nothing yet, "v" = a value ended here, "o" = a value must follow
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (ch === " " || ch === "\t") continue;
    if (ch === '"') {
      for (i++; i < line.length && line[i] !== '"'; i++) if (line[i] === "\\") i++;
      last = "v";
    } else if (ch === "#") {
      if (last !== "o" || !/^#[0-9A-Fa-f]{6}(?![0-9A-Za-z_])/.test(line.slice(i, i + 8))) return line.slice(0, i);
      i += 6;
      last = "v";
    } else if (/[\p{L}\p{N}_]/u.test(ch)) {
      const w = /^[\p{L}\p{N}_]+/u.exec(line.slice(i))[0];
      i += w.length - 1;
      last = /^(and|or|not|if|while|contains|between|return|repeat)$/i.test(w) ? "o" : "v";
    } else last = ch === ")" || ch === ":" ? "v" : "o";
  }
  return line;
}

class CodeEditor {
  constructor(words, opts = {}) {
    this.words = words;                       // {keywords, commands, builtins}
    this.onChange = opts.onChange || (() => {});
    this.onSave = opts.onSave || (() => {});
    this.onCheck = opts.onCheck || (() => {});
    this.onCaret = opts.onCaret || (() => {});   // (line text before the caret) -> for the signature help
    this.complete = opts.complete || null;       // (word) -> [{label, insert, kind, detail}]
    this.marks = new Map();                   // line -> "error" | "warning"
    this.runLine = 0;
    this.curLine = 1;
    this._frame = 0;
    this._lineCount = 0;

    const el = this.el = document.createElement("div");
    el.className = "editor";
    el.innerHTML = `
      <div class="ed-gutter"><div class="ed-lines"></div></div>
      <div class="ed-scroll"><div class="ed-inner">
        <div class="ed-marks"></div><pre class="ed-hl" aria-hidden="true"></pre>
        <textarea class="ed-input" spellcheck="false" autocapitalize="off" autocomplete="off" wrap="off"></textarea>
      </div></div>`;
    this.gutter = el.querySelector(".ed-gutter");
    this.lines = el.querySelector(".ed-lines");
    this.scroll = el.querySelector(".ed-scroll");
    this.inner = el.querySelector(".ed-inner");
    this.markLayer = el.querySelector(".ed-marks");
    this.hl = el.querySelector(".ed-hl");
    this.ta = el.querySelector(".ed-input");

    this.ta.addEventListener("input", e => {
      this._schedule(); this._follow = true; this.onChange();
      if (e.inputType && e.inputType.startsWith("insert") && e.inputType !== "insertLineBreak" && !this._quiet) this._suggest();
      else this._closeSuggest();
    });
    this.ta.addEventListener("blur", () => setTimeout(() => this._closeSuggest(), 120));
    this.ta.addEventListener("keydown", e => this._key(e));
    this.ta.addEventListener("keyup", e => { if (!e.ctrlKey || e.key !== "Control") this._follow = true; this._caret(); });
    this.ta.addEventListener("pointerup", () => this._caret());
    this.ta.addEventListener("focus", () => this._caret());
    this.scroll.addEventListener("scroll", () => { this._draw(); this._placeNumbers(); }, {passive: true});
    if (window.ResizeObserver) new ResizeObserver(() => { if (this._textLines) this._draw(); }).observe(this.scroll);
    // a click in the empty part of the editor (below the last line) still starts typing
    this.scroll.addEventListener("pointerdown", e => {
      if (e.target === this.ta || e.button !== 0) return;
      e.preventDefault();
      this.ta.focus({preventScroll: true});
      const end = this.ta.value.length;
      this.ta.setSelectionRange(end, end);
      this._caret();
    });
    this.lines.addEventListener("pointerdown", e => {
      const ln = e.target.closest(".ed-ln");
      if (ln) { e.preventDefault(); this.goto(+ln.dataset.n, true); }
    });
  }

  // -- text ------------------------------------------------------------------------------
  get value() { return this.ta.value; }

  set value(text) {                           // loading code: also clears the undo history
    this.ta.value = text;
    if (this.other) return this.other.load(text);      // the blocks are open (blocks.js): they show it
    this.ta.setSelectionRange(0, 0);
    this.scroll.scrollTop = 0;
    this.render();
  }

  // -- drawing -----------------------------------------------------------------------------
  _schedule() {
    if (!this._frame) this._frame = requestAnimationFrame(() => { this._frame = 0; this.render(); });
  }

  render() {
    const text = this.ta.value;
    if (text !== this._text) {
      this._text = text;
      this._textLines = text.split("\n");
      this._longest = this._textLines.reduce((m, l) => Math.max(m, l.length), 0);
      this._drawn = null;
    }
    const lines = this._textLines;
    // the textarea is as big as its text, so only the outer box scrolls (both layers move together)
    const lh = this._lh(), cw = this._cw();
    this.ta.style.height = (lines.length * lh + 16 + 40) + "px";
    this.ta.style.width = Math.max(this.scroll.clientWidth, this._longest * cw + 28 + 40) + "px";
    this.inner.style.height = this.ta.style.height;
    this.inner.style.width = this.ta.style.width;
    this.ta.scrollTop = this.ta.scrollLeft = 0;   // the textarea itself never scrolls
    if (lines.length !== this._lineCount) {
      this._lineCount = lines.length;
      this.gutter.style.width = (String(lines.length).length * cw + 34) + "px";
    }
    this._draw();
    this._caret();
  }

  /* Draws the colored text and the line numbers of the lines on the screen. */
  _draw() {
    const n = this._textLines.length, lh = this._lh();
    const top = this.scroll.scrollTop, first = Math.floor(top / lh), last = Math.ceil((top + (this.scroll.clientHeight || 900)) / lh);
    const d = this._drawn;
    if (d && (n <= 300 || (d.a <= Math.max(0, first) && d.b >= Math.min(n, last)))) return;
    const a = n <= 300 ? 0 : Math.max(0, Math.min(first, n) - 60), b = n <= 300 ? n : Math.min(n, last + 60);
    this._drawn = {a, b};
    this.hl.innerHTML = this._textLines.slice(a, b).map(l => this._highlight(l)).join("\n") + "\n";
    this.hl.style.transform = a ? `translateY(${a * lh}px)` : "";
    const frag = document.createDocumentFragment();
    for (let i = a + 1; i <= b; i++) {
      const ln = document.createElement("div");
      ln.className = "ed-ln";
      ln.dataset.n = i;
      ln.textContent = i;
      frag.appendChild(ln);
    }
    this.lines.replaceChildren(frag);
    this._placeNumbers();
    this._paintMarks();
  }

  _placeNumbers() {
    this.lines.style.transform = `translateY(${(this._drawn ? this._drawn.a : 0) * this._lh() - this.scroll.scrollTop}px)`;
  }

  /* After typing or moving with the keys: keep the caret in view (the textarea does not
     scroll by itself, the box around it does). */
  _keepCaretVisible() {
    const ta = this.ta, s = this.scroll, lh = this._lh(), cw = this._cw();
    const before = ta.value.slice(0, ta.selectionEnd);
    const line = before.split("\n").length;
    const col = before.length - (before.lastIndexOf("\n") + 1);
    const y = 8 + (line - 1) * lh, x = 14 + col * cw;
    if (y < s.scrollTop) s.scrollTop = y - 4;
    else if (y + lh > s.scrollTop + s.clientHeight) s.scrollTop = y + lh - s.clientHeight + 4;
    if (x < s.scrollLeft + 20) s.scrollLeft = Math.max(0, x - 60);
    else if (x > s.scrollLeft + s.clientWidth - 30) s.scrollLeft = x - s.clientWidth + 60;
  }

  _lh() {
    if (!this._lhv) this._lhv = parseFloat(getComputedStyle(this.el).getPropertyValue("--lh")) || 21;
    return this._lhv;
  }

  _cw() {
    if (!this._cwv) {
      const probe = document.createElement("span");
      probe.style.cssText = "position:absolute;visibility:hidden;white-space:pre;font:inherit";
      probe.textContent = "0".repeat(50);
      this.el.appendChild(probe);
      this._cwv = probe.getBoundingClientRect().width / 50 || 8;
      probe.remove();
    }
    return this._cwv;
  }

  _highlight(line) {
    const esc = s => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    const trimmed = line.trimStart();
    if (trimmed.startsWith("#")) {
      const lead = line.length - trimmed.length;
      return esc(line.slice(0, lead)) + `<span class="t-com">${esc(trimmed)}</span>`;
    }
    const note = line.slice(codePart(line).length);
    if (note) return this._highlight(line.slice(0, line.length - note.length)) + `<span class="t-com">${esc(note)}</span>`;
    const re = /("(?:\\.|[^"\\])*"?)|(#[0-9A-Fa-f]{6}(?![0-9A-Za-z_]))|(#.*)|(-?\d+(?:\.\d+)?(?:[xX]-?\d+|ms|s|m|h)?(?![A-Za-z_]))|([A-Za-z_]\w*)/g;
    let out = "", pos = 0, m;
    const w = this.words;
    while ((m = re.exec(line))) {
      let cls = null;
      if (m[1] !== undefined) cls = "t-str";
      else if (m[2] !== undefined || m[4] !== undefined) cls = "t-num";
      else if (m[3] !== undefined) cls = "t-com";
      else {
        const word = m[5].toLowerCase();
        if (w.keywords.has(word)) cls = "t-kw";
        else if (w.commands.has(word) && line[re.lastIndex] === "(") cls = "t-cmd";
        else if (w.builtins.has(word)) cls = "t-builtin";
      }
      if (!cls) continue;
      out += esc(line.slice(pos, m.index)) + `<span class="${cls}">${esc(m[0])}</span>`;
      pos = re.lastIndex;
    }
    return out + esc(line.slice(pos));
  }

  // -- marks -------------------------------------------------------------------------------
  setProblems(problems) {
    if (this.other) this.other.setProblems(problems);
    this.marks = new Map();
    for (const p of problems) {
      if (this.marks.get(p.line) !== "error") this.marks.set(p.line, p.level);
    }
    this._paintMarks();
  }

  setRunLine(line, follow = true) {
    if (this.other) this.other.setRunLine(line);
    if (line === this.runLine) return;
    this.runLine = line;
    this._paintMarks();
    if (line && follow && document.activeElement !== this.ta) this._reveal(line);
  }

  _paintMarks() {
    const lh = this._lh(), top = 8;
    const frag = document.createDocumentFragment();
    const add = (line, cls) => {
      const d = document.createElement("div");
      d.className = "ed-mark " + cls;
      d.style.top = (top + (line - 1) * lh) + "px";
      frag.appendChild(d);
    };
    if (document.activeElement === this.ta) add(this.curLine, "cur");
    for (const [line, level] of this.marks) add(line, level);
    if (this.runLine) add(this.runLine, "run");
    this.markLayer.replaceChildren(frag);
    for (const ln of this.lines.children) {
      const n = +ln.dataset.n;
      ln.className = "ed-ln" + (n === this.runLine ? " run" : (this.marks.has(n) ? " " + this.marks.get(n) : ""))
        + (n === this.curLine ? " cur" : "");
    }
  }

  _caret() {
    const ta = this.ta;
    const lineStartPos = ta.value.lastIndexOf("\n", ta.selectionStart - 1) + 1;
    this.onCaret(ta.value.slice(lineStartPos, ta.selectionStart));
    if (this._follow) { this._follow = false; this._keepCaretVisible(); }
    const line = ta.value.slice(0, ta.selectionStart).split("\n").length;
    if (line !== this.curLine || !this._caretShown) {
      this.curLine = line;
      this._caretShown = true;
      this._paintMarks();
    }
  }

  // -- moving around ----------------------------------------------------------------------
  goto(line, select = false) {
    if (this.other) return this.other.goto(line);
    const lines = this.ta.value.split("\n");
    line = Math.max(1, Math.min(line, lines.length));
    let pos = 0;
    for (let i = 0; i < line - 1; i++) pos += lines[i].length + 1;
    this.ta.focus({preventScroll: true});
    this.ta.setSelectionRange(pos, select ? pos + lines[line - 1].length : pos);
    this._reveal(line);
    this._caret();
  }

  _reveal(line) {
    const lh = this._lh(), y = 8 + (line - 1) * lh, s = this.scroll;
    if (y < s.scrollTop + lh) s.scrollTop = Math.max(0, y - 2 * lh);
    else if (y + lh > s.scrollTop + s.clientHeight - lh) s.scrollTop = y - s.clientHeight + 3 * lh;
    s.scrollLeft = 0;
  }

  // -- inserting from the Insert menu, the recorder and the picks ------------------------------
  /* Replace everything (Ctrl+Z still brings the old code back). */
  replaceAll(text) {
    // Only the part that differs is replaced: replacing everything confused Chrome's redo
    // when the old and the new code started the same way (Ctrl+Y lost the first line).
    if (this.other) return this.other.external(text);
    const old = this.ta.value;
    let a = 0, b = 0;
    while (a < old.length && a < text.length && old[a] === text[a]) a++;
    while (b < old.length - a && b < text.length - a && old[old.length - 1 - b] === text[text.length - 1 - b]) b++;
    this.ta.focus({preventScroll: true});
    if (old === text) return;
    this.ta.setSelectionRange(a, old.length - b);
    this._insert(text.slice(a, text.length - b));
    this.ta.setSelectionRange(0, 0);
    this.scroll.scrollTop = 0;
    this._caret();
  }

  appendText(text) {
    const v = this.ta.value;
    if (this.other) return this.other.external(v + (v && !v.endsWith("\n") ? "\n" : "") + (v.trim() ? "\n" : "") + text);
    this.ta.focus({preventScroll: true});
    this.ta.setSelectionRange(v.length, v.length);
    this._insert((v && !v.endsWith("\n") ? "\n" : "") + (v.trim() ? "\n" : "") + text);
    this._follow = true; this._caret();
  }

  /* Insert a snippet. "|" marks the caret; "(|...)" selects the values so typing replaces
     them. mode "inline" puts it at the caret (a value: 750x550, Random(1, 5)); "line" puts
     a statement on its own line, with the indentation of the line it goes to. */
  insertSnippet(snippet, mode = "line", at = null) {
    if (this.other) return this.other.insertSnippet(snippet, mode);
    const ta = this.ta, v = ta.value;
    let s = at ? at[0] : ta.selectionStart, e = at ? at[1] : ta.selectionEnd;
    ta.focus({preventScroll: true});
    let text = snippet;
    if (mode === "line") {
      const lineStart = v.lastIndexOf("\n", s - 1) + 1;
      let lineEnd = v.indexOf("\n", s); if (lineEnd < 0) lineEnd = v.length;
      const line = v.slice(lineStart, lineEnd);
      const indent = line.match(/^[ \t]*/)[0];
      const lines = snippet.split("\n");
      if (line.trim() === "") {            // an empty line: use it
        s = lineStart; e = lineEnd;
        text = lines.map(l => indent + l).join("\n");
      } else {                             // below the current line
        const opens = codePart(line).trimEnd().endsWith(":");
        const ind = opens ? indent + "    " : indent;
        s = e = lineEnd;
        text = "\n" + lines.map(l => ind + l).join("\n");
      }
    }
    const mark = text.indexOf("|");
    const clean = text.replace("|", "");
    ta.setSelectionRange(s, e);
    this._insert(clean);
    if (mark >= 0) {
      let end = mark;
      if (clean[mark - 1] === "(") {       // select the values inside the brackets
        let depth = 1, inText = false;
        while (end < clean.length) {
          const ch = clean[end];
          if (ch === '"') inText = !inText;
          else if (!inText && ch === "(") depth++;
          else if (!inText && ch === ")" && --depth === 0) break;
          end++;
        }
      }
      ta.setSelectionRange(s + mark, s + end);
    }
    this._follow = true;
    this._caret();
  }

  // -- autocomplete ----------------------------------------------------------------------------
  _wordBefore() {
    const ta = this.ta, pos = ta.selectionStart;
    if (pos !== ta.selectionEnd) return null;
    const before = ta.value.slice(ta.value.lastIndexOf("\n", pos - 1) + 1, pos);
    if ((before.match(/"/g) || []).length % 2 === 1) return null;     // inside text
    if (codePart(before).length < before.length && !/#[0-9A-Fa-f]{0,6}$/.test(before)) return null;  // a note
    const m = /([A-Za-z_][\w]*(?:\.[A-Za-z_]?\w*)?)$/.exec(before);
    if (!m || /\d$/.test(before.slice(0, before.length - m[1].length))) return null;
    return {word: m[1], start: pos - m[1].length, end: pos};
  }

  _suggest() {
    if (!this.complete) return;
    const w = this._wordBefore();
    if (!w || w.word.length < 2) return this._closeSuggest();
    const items = this.complete(w.word).slice(0, 8);
    if (!items.length || (items.length === 1 && items[0].label.toLowerCase() === w.word.toLowerCase())) return this._closeSuggest();
    if (!this.pop) {
      this.pop = document.createElement("div");
      this.pop.className = "ed-suggest";
      this.pop.addEventListener("pointerdown", ev => {
        const row = ev.target.closest(".sg-row");
        if (row) { ev.preventDefault(); this._accept(+row.dataset.i); }
      });
      this.el.appendChild(this.pop);
    }
    this._sg = {items, at: w, index: 0};
    this.pop.innerHTML = items.map((it, i) => `<div class="sg-row${i ? "" : " on"}" data-i="${i}"><span class="sg-kind ${it.kind}">${it.kind[0].toUpperCase()}</span>` +
      `<span class="sg-label">${escHtml(it.label)}</span><span class="sg-detail">${escHtml(it.detail || "")}</span></div>`).join("");
    // under the word, inside the editor
    const lh = this._lh(), cw = this._cw();
    const lineNo = this.ta.value.slice(0, w.start).split("\n").length;
    const col = w.start - (this.ta.value.lastIndexOf("\n", w.start - 1) + 1);
    const box = this.el.getBoundingClientRect(), sc = this.scroll.getBoundingClientRect();
    let x = sc.left - box.left + 14 + col * cw - this.scroll.scrollLeft;
    let y = sc.top - box.top + 8 + lineNo * lh - this.scroll.scrollTop + 2;
    this.pop.style.display = "block";
    const pw = this.pop.offsetWidth, ph = this.pop.offsetHeight;
    if (x + pw > box.width - 4) x = Math.max(4, box.width - pw - 4);
    if (y + ph > box.height - 4) y = Math.max(4, y - ph - lh - 4);
    this.pop.style.left = x + "px";
    this.pop.style.top = y + "px";
  }

  _closeSuggest() {
    this._sg = null;
    if (this.pop) this.pop.style.display = "none";
  }

  _moveSuggest(d) {
    const sg = this._sg;
    sg.index = (sg.index + d + sg.items.length) % sg.items.length;
    this.pop.querySelectorAll(".sg-row").forEach((r, i) => r.classList.toggle("on", i === sg.index));
  }

  _accept(i) {
    const sg = this._sg;
    if (!sg) return;
    const it = sg.items[i ?? sg.index];
    this._closeSuggest();
    this.ta.setSelectionRange(sg.at.start, sg.at.end);
    const text = it.insert || it.label;
    const mark = text.indexOf("|");
    this._quiet = true;                       // the word is complete: no new list for it
    this._insert(text.replace("|", ""));
    this._quiet = false;
    if (mark >= 0) {
      const p = sg.at.start + mark;
      this.ta.setSelectionRange(p, p);
    }
    this._caret();
  }

  // -- line tools: Ctrl+/ note, Ctrl+D copy line, Alt+Up / Alt+Down move lines ---------------------
  _toggleNote() {
    const ta = this.ta;
    const [start, end] = this._lineRange();
    const lines = ta.value.slice(start, end).split("\n");
    const all = lines.filter(l => l.trim()).every(l => l.trimStart().startsWith("#"));
    const out = lines.map(l => {
      if (!l.trim()) return l;
      const ind = l.match(/^[ \t]*/)[0];
      return all ? ind + l.slice(ind.length).replace(/^# ?/, "") : ind + "# " + l.slice(ind.length);
    }).join("\n");
    ta.setSelectionRange(start, end);
    this._insert(out);
    ta.setSelectionRange(start, start + out.length);
  }

  _duplicate() {
    const ta = this.ta;
    const [start, end] = this._lineRange();
    const block = ta.value.slice(start, end);
    const caret = ta.selectionStart - start;
    ta.setSelectionRange(end, end);
    this._insert("\n" + block);
    const p = end + 1 + Math.min(caret, block.length);
    ta.setSelectionRange(p, p);
  }

  _moveLines(dir) {
    const ta = this.ta, v = ta.value;
    const [start, end] = this._lineRange();
    const block = v.slice(start, end);
    const sel = [ta.selectionStart - start, ta.selectionEnd - start];
    if (dir < 0) {
      if (start === 0) return;
      const prevStart = v.lastIndexOf("\n", start - 2) + 1;
      const prev = v.slice(prevStart, start - 1);
      ta.setSelectionRange(prevStart, end);
      this._insert(block + "\n" + prev);
      ta.setSelectionRange(prevStart + sel[0], prevStart + sel[1]);
    } else {
      if (end >= v.length) return;
      let nextEnd = v.indexOf("\n", end + 1); if (nextEnd < 0) nextEnd = v.length;
      const next = v.slice(end + 1, nextEnd);
      ta.setSelectionRange(start, nextEnd);
      this._insert(next + "\n" + block);
      const ns = start + next.length + 1;
      ta.setSelectionRange(ns + sel[0], ns + sel[1]);
    }
    this._follow = true;
  }

  // -- keys ---------------------------------------------------------------------------------
  _insert(text) {
    // execCommand keeps the browser's own undo history (Ctrl+Z / Ctrl+Y)
    if (!document.execCommand("insertText", false, text)) {
      this.ta.setRangeText(text, this.ta.selectionStart, this.ta.selectionEnd, "end");
      this.ta.dispatchEvent(new Event("input"));
    }
  }

  _lineRange() {
    const v = this.ta.value, s = this.ta.selectionStart;
    let e = this.ta.selectionEnd;
    if (e > s && v[e - 1] === "\n") e -= 1;
    const start = v.lastIndexOf("\n", s - 1) + 1;
    let end = v.indexOf("\n", e);
    if (end < 0) end = v.length;
    return [start, end];
  }

  _key(e) {
    const ta = this.ta;
    if (this._sg) {                         // the suggestion list is open
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); return this._moveSuggest(e.key === "ArrowDown" ? 1 : -1); }
      if (e.key === "Enter" || e.key === "Tab") {
        const it = this._sg.items[this._sg.index];
        const complete = (it.insert || it.label).toLowerCase() === this._sg.at.word.toLowerCase();
        if (e.key === "Tab" || !complete) { e.preventDefault(); return this._accept(); }
        this._closeSuggest();                 // nothing left to complete ("stop"): Enter makes a new line
      }
      if (e.key === "Escape") { e.preventDefault(); return this._closeSuggest(); }
      if (e.key === "ArrowLeft" || e.key === "ArrowRight" || e.key === "Home" || e.key === "End") this._closeSuggest();
    }
    if (e.ctrlKey && !e.altKey && (e.key === "/" || e.code === "Slash")) { e.preventDefault(); return this._toggleNote(); }
    if (e.ctrlKey && !e.altKey && !e.shiftKey && (e.key === "d" || e.key === "D")) { e.preventDefault(); return this._duplicate(); }
    if (e.altKey && !e.ctrlKey && (e.key === "ArrowUp" || e.key === "ArrowDown")) { e.preventDefault(); return this._moveLines(e.key === "ArrowUp" ? -1 : 1); }
    if (e.ctrlKey && e.key === " ") { e.preventDefault(); return this._suggest(); }
    if (e.ctrlKey && !e.shiftKey && !e.altKey && (e.key === "s" || e.key === "S")) {
      e.preventDefault(); this.onSave(); return;
    }
    if (e.ctrlKey && e.key === "Enter") { e.preventDefault(); this.onCheck(); return; }
    if (e.key === "Tab") {
      e.preventDefault();
      const multi = ta.value.slice(ta.selectionStart, ta.selectionEnd).includes("\n");
      if (!e.shiftKey && !multi) {
        const col = ta.selectionStart - (ta.value.lastIndexOf("\n", ta.selectionStart - 1) + 1);
        this._insert(" ".repeat(4 - (col % 4)));
        return;
      }
      const [start, end] = this._lineRange();
      const block = ta.value.slice(start, end).split("\n");
      const out = block.map(l => e.shiftKey ? l.replace(/^ {1,4}|^\t/, "") : "    " + l).join("\n");
      ta.setSelectionRange(start, end);
      this._insert(out);
      if (multi) ta.setSelectionRange(start, start + out.length);
      return;
    }
    if (e.key === "Enter" && !e.ctrlKey && !e.altKey) {
      e.preventDefault();
      const v = ta.value, s = ta.selectionStart;
      const before = v.slice(v.lastIndexOf("\n", s - 1) + 1, s);
      let indent = before.match(/^[ \t]*/)[0];
      if (codePart(before).trimEnd().endsWith(":")) indent += "    ";
      this._insert("\n" + indent);
    }
  }
}
const escHtml = s => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
window.CodeEditor = CodeEditor;
window.codePart = codePart;
