/* Macro code <-> blocks, without any drawing (that is blocks.js).

   The code is always the truth: a block is a line of the code (and the lines inside it), and
   changing a field changes only that piece of its line. Everything else - notes, spaces, lines
   this file does not understand - stays exactly as it was written: toCode(parse(code)) is
   the same text again. */
"use strict";

const BlockCode = (() => {
  const OPENERS = new Set(["if", "repeat", "while", "loop", "always", "together", "lock", "function"]);
  const NAME = "[\\p{L}_][\\p{L}\\p{N}_]*";
  let nextId = 1;

  // -- lines and the tree ------------------------------------------------------------------
  /* "    Wait(5)   # x" -> {indent: "    ", core: "Wait(5)", gap: "   ", note: "# x"} */
  function splitLine(text) {
    const indent = /^[ \t]*/.exec(text)[0], rest = text.slice(indent.length);
    const code = codePart(rest), core = code.trimEnd();
    return {indent, core, gap: code.slice(core.length), note: rest.slice(code.length)};
  }
  const joinLine = l => l.indent + l.core + l.gap + l.note;

  const firstWord = core => (/^[A-Za-z_]+(?![\p{L}\p{N}_])/u.exec(core) || [""])[0].toLowerCase();

  /* A tree: {kind: "root", body: [...]}. Nodes: "line", "note", "blank" ({line}) and "block"
     ({line, body, parts: [{line, body}] for else, end: line or null}). */
  function parse(code) {
    const root = {id: 0, kind: "root", body: []};
    const stack = [{node: root, body: root.body}];
    for (const text of String(code).split("\n")) {
      const line = splitLine(text), top = stack[stack.length - 1], word = firstWord(line.core);
      const make = (kind, more) => Object.assign({id: nextId++, kind, line}, more);
      if (!line.core) top.body.push(make(line.note ? "note" : "blank"));
      else if (word === "end" && /^end$/i.test(line.core) && stack.length > 1) { top.node.end = line; stack.pop(); }
      else if (word === "else" && top.node.kind === "block" && top.node.word === "if") {
        const part = {line, body: []};
        top.node.parts.push(part);
        top.body = part.body;
      } else if (OPENERS.has(word)) {
        const node = make("block", {word, body: [], parts: [], end: null});
        top.body.push(node);
        stack.push({node, body: node.body});
      } else top.body.push(make("line"));
    }
    return root;
  }

  /* Calls fn(line, node, where) for every line from top to bottom; where = "head", "else" (with
     its number) or "end". */
  function eachLine(node, fn) {
    if (node.kind === "root") { for (const n of node.body) eachLine(n, fn); return; }
    fn(node.line, node, "head", 0);
    if (node.kind !== "block") return;
    for (const n of node.body) eachLine(n, fn);
    node.parts.forEach((p, i) => { fn(p.line, node, "else", i); for (const n of p.body) eachLine(n, fn); });
    if (node.end) fn(node.end, node, "end", 0);
  }

  function toCode(node) {
    const out = [];
    eachLine(node, l => out.push(joinLine(l)));
    return out.join("\n");
  }

  const bodies = node => node.kind === "root" ? [node.body] : node.kind === "block" ? [node.body, ...node.parts.map(p => p.body)] : [];

  /* {node, body, index, owner} of the node with this id, or null. */
  function find(root, id) {
    for (const body of bodies(root)) {
      for (let i = 0; i < body.length; i++) {
        if (body[i].id === id) return {node: body[i], body, index: i, owner: root};
        const deep = find(body[i], id);
        if (deep) return deep;
      }
    }
    return null;
  }

  const contains = (node, other) => node === other || bodies(node).some(b => b.some(n => contains(n, other)));

  /* The step from one level to the next in this code: 4 spaces, unless it uses another. */
  function unit(root) {
    let found = null;
    const look = n => {
      if (found !== null) return;
      if (n.kind === "block") {
        const c = n.body.find(x => x.kind !== "blank");
        if (c && c.line.indent.length > n.line.indent.length && c.line.indent.startsWith(n.line.indent)) { found = c.line.indent.slice(n.line.indent.length); return; }
      }
      for (const b of bodies(n)) b.forEach(look);
    };
    look(root);
    return found || "    ";
  }

  /* Puts nodes into a body at `index`, with the indentation of their new neighbors. */
  function insert(root, owner, body, index, nodes) {
    const near = body.find(n => n.kind !== "blank");
    const base = near ? near.line.indent : owner.kind === "root" ? "" : owner.line.indent + unit(root);
    for (const node of nodes) {
      const old = node.line.indent;
      eachLine(node, l => {
        if (!l.core && !l.note) return;                                  // an empty line stays empty
        l.indent = base + (l.indent.startsWith(old) ? l.indent.slice(old.length) : "");
      });
    }
    body.splice(index, 0, ...nodes);
  }

  // -- reading one line ---------------------------------------------------------------------
  /* Walks over the characters outside of text and brackets: fn(char, index) -> true stops.
     Returns false when a text or a bracket is not closed. */
  function walk(s, fn, from = 0) {
    let depth = 0;
    for (let i = from; i < s.length; i++) {
      const ch = s[i];
      if (ch === '"') {
        if (depth === 0 && fn && fn(ch, i)) return true;
        for (i++; i < s.length && s[i] !== '"'; i++) if (s[i] === "\\") i++;
        if (i >= s.length) return false;
        continue;
      }
      if (ch === ")" && --depth < 0) return false;
      if (depth === 0 && fn && fn(ch, i)) return true;
      if (ch === "(") depth++;
    }
    return depth === 0;
  }

  /* The index of the ")" that closes the "(" at `open`, or -1. */
  function closing(s, open) {
    let depth = 0;
    for (let i = open; i < s.length; i++) {
      if (s[i] === '"') { for (i++; i < s.length && s[i] !== '"'; i++) if (s[i] === "\\") i++; }
      else if (s[i] === "(") depth++;
      else if (s[i] === ")" && --depth === 0) return i;
    }
    return -1;
  }

  /* Can this stand as a value in the code? ("" if yes, or what is wrong.) */
  function problem(raw) {
    if (!raw.trim()) return "Write a value.";
    if (/[\r\n]/.test(raw)) return "One line only.";
    let comma = false;
    if (!walk(raw, ch => { if (ch === ",") comma = true; })) return (raw.match(/"/g) || []).length % 2 ? 'A text needs a " at its end.' : "A bracket is not closed.";
    if (comma) return "No comma here.";
    if (codePart("X = " + raw).length !== ("X = " + raw).length) return "# starts a note. (A color is written like #FF8800.)";
    return "";
  }

  /* Name(a, b, c=1) -> {pre, name, gap, args: [{pre, key, eq, raw, post}], post}, or null. */
  function call(raw, params = null) {
    const m = new RegExp(`^(\\s*)(${NAME})([ \\t]*)\\(`, "u").exec(raw);
    if (!m || /^(and|or|not|if|between|contains|always)$/i.test(m[2])) return null;
    const open = m[0].length - 1, close = closing(raw, open);
    if (close < 0 || raw.slice(close + 1).trim()) return null;
    return {type: "call", pre: m[1], name: m[2], gap: m[3], args: splitArgs(raw.slice(open + 1, close), params), post: raw.slice(close + 1)};
  }

  function splitArgs(inside, params) {
    if (!inside.trim()) return [];
    const cuts = [];
    walk(inside, (ch, i) => { if (ch === ",") cuts.push(i); });
    const out = [];
    for (let a = 0, k = 0; k <= cuts.length; k++) {
      const b = k < cuts.length ? cuts[k] : inside.length;
      const text = inside.slice(a, b);
      a = b + 1;
      const m = new RegExp(`^(\\s*)(${NAME})(\\s*=(?!=)\\s*)`, "u").exec(text);
      const named = m && (!params || params.some(p => p.toLowerCase() === m[2].toLowerCase()));
      const rest = named ? text.slice(m[0].length) : text;
      const pre = named ? m[1] : /^\s*/.exec(rest)[0], raw = named ? rest.trimEnd() : rest.trim();
      out.push({pre, key: named ? m[2] : "", eq: named ? m[3] : "", raw, post: rest.slice((named ? 0 : pre.length) + raw.length)});
    }
    return out;
  }
  const joinArgs = args => args.map((a, i) => (i && !a.pre ? (a.fresh ? " " : "") : a.pre) + a.key + a.eq + a.raw + a.post).join(",");
  const joinCall = c => `${c.pre}${c.name}${c.gap}(${joinArgs(c.args)})${c.post}`;

  /* An expression in its parts, so each one gets its own field. `texts` are the parts, `seps`
     what is written between them (before, between, after).
       logic:   A and B and C      not: not A       compare: A > B
       between: A between B and C  paren: (A)       call: Name(...)      value: anything else */
  function expr(raw, params) {
    const words = [];       // the words and signs outside of text and brackets
    const fine = walk(raw, (ch, i) => {
      const before = raw[i - 1] || " ";
      if (/[\p{L}_]/u.test(ch) && !/[\p{L}\p{N}_.#]/u.test(before)) words.push({t: /^[\p{L}\p{N}_]+/u.exec(raw.slice(i))[0].toLowerCase(), a: i});
      else if (/[=<>!]/.test(ch) && !/[=<>!]/.test(before)) words.push({t: /^(==|!=|<=|>=|=|<|>)/.exec(raw.slice(i))?.[0] || ch, a: i});
    });
    const value = {type: "value", raw};
    if (!fine) return value;
    for (const w of words) w.b = w.a + w.t.length;
    const cut = (type, at, more = {}) => {       // at: [[a, b], ...] the places between the parts
      const texts = [], seps = [];
      let pos = 0, lead = /^\s*/.exec(raw)[0];
      at = at.map(([a, b]) => { while (a > 0 && /\s/.test(raw[a - 1])) a--; while (b < raw.length && /\s/.test(raw[b])) b++; return [a, b]; });
      pos = Math.min(lead.length, at.length ? Math.max(at[0][0], 0) : raw.length);
      lead = raw.slice(0, pos);
      for (const [a, b] of at) { texts.push(raw.slice(pos, Math.max(pos, a))); seps.push(raw.slice(Math.max(pos, a), b)); pos = b; }
      const end = raw.slice(pos).trimEnd();
      texts.push(end);
      return Object.assign({type, texts, seps, lead, tail: raw.slice(pos + end.length)}, more);
    };
    const ands = [];
    let between = 0;
    for (const w of words) {
      if (w.t === "between") between++;
      else if (w.t === "and") { if (between) between--; else ands.push(w); }
    }
    const ors = words.filter(w => w.t === "or");
    if (ors.length) return cut("logic", ors.map(w => [commaBefore(raw, w.a), w.b]), {op: "or"});
    if (ands.length) return cut("logic", ands.map(w => [commaBefore(raw, w.a), w.b]), {op: "and"});
    if (words.length && words[0].t === "not" && !raw.slice(0, words[0].a).trim()) {
      const at = words[0].b, sp = /^\s*/.exec(raw.slice(at))[0], rest = raw.slice(at + sp.length);
      return {type: "not", texts: [rest.trimEnd()], seps: [], lead: raw.slice(0, at + sp.length), tail: rest.slice(rest.trimEnd().length)};
    }
    const b = words.find(w => w.t === "between");
    if (b) {
      const and = words.find(w => w.t === "and" && w.a > b.a);
      if (and && raw.slice(0, b.a).trim()) return cut("between", [[b.a, b.b], [and.a, and.b]]);
      return value;
    }
    const signs = words.filter(w => /^(==|!=|<=|>=|=|<|>|contains)$/.test(w.t));
    if (signs.length === 1 && raw.slice(0, signs[0].a).trim() && raw.slice(signs[0].b).trim()) return cut("compare", [[signs[0].a, signs[0].b]], {op: signs[0].t});
    const inner = raw.trim();
    if (inner[0] === "(" && closing(inner, 0) === inner.length - 1 && inner.length > 2) {
      const lead = /^\s*/.exec(raw)[0] + "(", mid = inner.slice(1, -1), core = mid.trim();
      if (core) return {type: "paren", texts: [core], seps: [], lead: lead + /^\s*/.exec(mid)[0], tail: mid.slice(/^\s*/.exec(mid)[0].length + core.length) + ")" + raw.slice(raw.trimEnd().length)};
    }
    const c = call(raw, params ? params(raw) : null);
    return c || value;
  }
  function commaBefore(raw, at) {          // "A, and B": the comma belongs to the "and"
    const m = /,\s*$/.exec(raw.slice(0, at));
    return m ? at - m[0].length : at;
  }
  const joinExpr = e => e.type === "value" ? e.raw : e.type === "call" ? joinCall(e)
    : e.lead + e.texts.map((t, i) => t + (e.seps[i] ?? "")).join("") + e.tail;

  /* A new part under "and", "or", "not" ...: brackets when it would mean something else without. */
  const LEVEL = {logic_or: 1, logic_and: 2, not: 3, compare: 4, between: 4};
  function wrapped(raw, parent) {
    const e = expr(raw);
    const level = e.type === "logic" ? LEVEL["logic_" + e.op] : LEVEL[e.type] || 9;
    const need = parent.type === "logic" ? LEVEL["logic_" + parent.op] : parent.type === "not" ? 3 : parent.type === "paren" ? 0 : 5;
    return level < need || (level === need && parent.type !== "not" && parent.type !== "paren" && parent.type !== "logic") ? `(${raw.trim()})` : raw;
  }

  /* What kind of line it is. form: if, elseif, while, repeat, return (with an expr), loop,
     together, lock, else, break, continue, stop, always, function, set, call or code. */
  function statement(core) {
    let m;
    if ((m = /^(else\s+if|if|while|repeat)((?![\p{L}\p{N}_])\s*)([\s\S]*?)(\s*:)$/iu.exec(core)) && m[3].trim())
      return {form: m[1].toLowerCase().replace(/\s+/, ""), pre: m[1] + m[2], expr: m[3], post: m[4]};
    if ((m = /^(loop|together|lock|else)\s*:$/i.exec(core))) return {form: m[1].toLowerCase()};
    if ((m = /^(break|continue|stop)$/i.exec(core))) return {form: m[1].toLowerCase()};
    if ((m = /^(return)((?![\p{L}\p{N}_])\s*)([\s\S]*)$/iu.exec(core))) return {form: "return", pre: m[1] + (m[2] || (m[3] ? "" : "")), expr: m[3], post: ""};
    if ((m = new RegExp(`^(function\\s+)(${NAME})([\\s\\S]*?)(\\s*:)$`, "iu").exec(core))) {
      const p = m[3].trim();
      if (!p || (p[0] === "(" && closing(p, 0) === p.length - 1)) return {form: "function", pre: m[1], name: m[2], params: p ? p.slice(1, -1) : "", post: m[4]};
      return {form: "code"};
    }
    if (/^always(?![\p{L}\p{N}_])/iu.test(core)) return always(core) || {form: "code"};
    if ((m = new RegExp(`^(${NAME})(\\s*=(?!=)\\s*)([\\s\\S]+)$`, "u").exec(core)) && !/^(end|else|if|and|or|not|true|false)$/i.test(m[1]))
      return {form: "set", name: m[1], mid: m[2], expr: m[3]};
    if (call(core)) return {form: "call", expr: core};
    return {form: "code"};
  }

  /* always(100, once).if Cond: -> {every, words: ["once"], cond}, or null */
  function always(core) {
    const m = /^(always)(\s*)/i.exec(core);
    let i = m[0].length, args = [], had = false;
    if (core[i] === "(") {
      const close = closing(core, i);
      if (close < 0) return null;
      args = splitArgs(core.slice(i + 1, close), []);
      had = true;
      i = close + 1;
    }
    const rest = core.slice(i), c = /^(\s*\.\s*if(?![\p{L}\p{N}_])\s*)([\s\S]*?)(\s*:)$/iu.exec(rest);
    if (c && c[2].trim()) return {form: "always", pre: m[1], had, args, mid: c[1], cond: c[2], post: c[3]};
    if (/^\s*:$/.test(rest)) return {form: "always", pre: m[1], had, args, mid: "", cond: null, post: rest};
    return null;
  }

  function joinStatement(s) {
    switch (s.form) {
      case "if": case "elseif": case "while": case "repeat": case "return": return s.pre + (s.expr && !/[\s(]$/.test(s.pre) && !/^[\s("]/.test(s.expr) ? " " : "") + s.expr + s.post;
      case "set": return s.name + s.mid + s.expr;
      case "call": return s.expr;
      case "function": return `${s.pre}${s.name}${s.params.trim() ? `(${s.params})` : ""}${s.post}`;
      case "always": return s.pre + (s.args.length ? `(${joinArgs(s.args)})` : "") + (s.cond === null ? "" : s.mid + s.cond) + s.post;
      default: return null;
    }
  }

  /* The value of X = Always(200).Command(...): {pre, every, mid, raw}, or null */
  function alwaysValue(raw) {
    const m = /^(\s*always\s*\()/i.exec(raw);
    if (!m) return null;
    const close = closing(raw, m[0].length - 1), dot = close < 0 ? null : /^\s*\.\s*/.exec(raw.slice(close + 1));
    const inside = raw.slice(m[0].length, close);
    if (!dot || !inside.trim() || !call(raw.slice(close + 1 + dot[0].length))) return null;
    return {pre: m[0], every: inside, mid: ")" + dot[0], raw: raw.slice(close + 1 + dot[0].length)};
  }

  /* Changes the code of a line; its note stays in the same column when there is room. */
  function setCore(line, core) {
    if (line.note) line.gap = " ".repeat(Math.max(1, line.core.length + line.gap.length - core.length));
    else line.gap = "";
    line.core = core;
  }

  // -- text in quotes ---------------------------------------------------------------------------
  const isText = raw => /^\s*"(?:[^"\\]|\\.)*"\s*$/.test(raw);
  const textOf = raw => raw.trim().slice(1, -1).replace(/\\([\s\S])/g, (all, c) => ({n: "\n", t: "\t", '"': '"', "\\": "\\"}[c] ?? all));
  const quote = text => `"${String(text).replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\r?\n/g, "\\n").replace(/\t/g, "\\t")}"`;

  return {splitLine, joinLine, parse, toCode, eachLine, bodies, find, contains, unit, insert, problem, call, joinCall, splitArgs, joinArgs, expr, joinExpr,
    wrapped, statement, joinStatement, alwaysValue, setCore, isText, textOf, quote, closing, walk};
})();
globalThis.BlockCode = BlockCode;
