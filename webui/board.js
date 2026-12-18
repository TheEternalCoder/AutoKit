/* Cards that resize like windows.

   A page describes its cards as a tree:
       {v: [ {h: [cardA, cardB]}, cardC, {h: [cardD, cardE]} ]}
   v = stacked top to bottom, h = side by side. Between two neighbors there is a gap
   ("gutter"). Dragging a gutter changes ONLY the two cards next to it. Where a side
   gutter meets a gap above or below, a small corner area drags both at once.
   Double-click a gutter to reset those two cards.

   The browser does all the layout (flexbox), so dragging is smooth: we only change two
   sizes per mouse move. A card can never get smaller than its content (the browser's
   flex minimum), nor narrower than its minimum width.

   Options:
     fill:  the board fills the page height (no scrolling) - the Macro page.
            In a v-split, the child with {fill: true} takes the space that is left.
     key:   where the sizes are saved (settings "cards.<key>").
*/
"use strict";

class Board {
  constructor(key, spec, opts = {}) {
    this.key = key;
    this.fill = !!opts.fill;
    this.onSave = opts.onSave || (() => {});
    this.saved = opts.saved || {};
    this.el = document.createElement("div");
    this.el.className = "board" + (this.fill ? " fill" : "");
    this.nodes = {};
    this.root = this._build(spec, "r", null, 0);
    this.el.appendChild(this.root.el);
    this._corners(this.root);
    this._load();
    this._applyAll(this.root);
    if (window.ResizeObserver) {
      let waiting = 0;                                 // once per frame (and outside the browser's own layout step)
      new ResizeObserver(() => { waiting = waiting || requestAnimationFrame(() => { waiting = 0; this._fit(); }); }).observe(this.el);
    }
  }

  /* A window that is too narrow for cards side by side: those cards go under each other
     (nothing is cut off or needs scrolling to the side). The sizes you chose stay. */
  _fit() {
    const width = this.el.clientWidth;
    if (!width) return;                                // the page is not on screen
    let any = false;
    const walk = (node, room) => {
      if (node.type === "leaf") return;
      if (node.type === "h") {
        const on = node.minW > room;
        if (on !== !!node.stacked) {
          node.stacked = on;
          node.el.classList.toggle("stacked", on);
          node.children.forEach((c, i) => this._applyChild(node, i));
        }
        any = any || on;
        node.children.forEach((c, i) => walk(c, on ? room : (room - 16 * (node.children.length - 1)) * node.sizes[i]));
      } else node.children.forEach(c => walk(c, room));
    };
    walk(this.root, width - 16);
    this.el.classList.toggle("has-stacked", any);
  }

  // -- building the tree --------------------------------------------------------------
  _build(spec, id, parent, index) {
    if (spec instanceof HTMLElement) {
      return {type: "leaf", el: spec, id, parent, index, minW: +(spec.dataset.minw || 220), fill: spec.dataset.fill === "1"};
    }
    const type = spec.h ? "h" : "v";
    const list = spec.h || spec.v;
    const node = {type, id, parent, index, children: [], gutters: [], fill: !!spec.fill, el: document.createElement("div")};
    node.el.className = "split " + type;
    node.el.dataset.id = id;
    list.forEach((child, i) => {
      if (i > 0) node.gutters.push(this._gutter(node, i - 1));
      const c = this._build(child, `${id}.${i}`, node, i);
      node.children.push(c);
      if (i > 0) node.el.appendChild(node.gutters[i - 1]);
      node.el.appendChild(c.el);
    });
    if (type === "h") {
      const w = spec.weights || list.map(() => 1);
      const total = w.reduce((a, b) => a + b, 0);
      node.defaults = w.map(x => x / total);
    } else {
      node.defaults = list.map(() => null);   // null = as tall as its content
    }
    node.sizes = node.defaults.slice();
    node.minW = type === "h"
      ? node.children.reduce((s, c) => s + c.minW, 0) + 16 * (node.children.length - 1)
      : Math.max(...node.children.map(c => c.minW));
    node.fillIndex = type === "v" ? Math.max(0, node.children.findIndex(c => c.fill)) : -1;
    if (type === "v" && !node.children.some(c => c.fill)) node.fillIndex = -1;
    if (type === "v" && !this.fill && !parent) {           // the bottom edge of the last card
      const g = this._gutter(node, node.children.length - 1, true);
      node.gutters.push(g);
      node.el.appendChild(g);
    }
    this.nodes[id] = node;
    return node;
  }

  _gutter(node, i, trailing = false) {
    const g = document.createElement("div");
    g.className = "gutter " + (node.type === "h" ? "gx" : "gy") + (trailing ? " trail" : "");
    g.title = "Drag to resize. Double-click to reset.";
    g.addEventListener("pointerdown", e => this._down(e, g, [[node, i]]));
    g.addEventListener("dblclick", () => this.reset([[node, i]]));
    return g;
  }

  /* Corners: a side gutter in a row touches the gaps above and below that row. */
  _corners(node) {
    if (node.type === "leaf") return;
    node.children.forEach(c => this._corners(c));
    if (node.type !== "h" || !node.parent || node.parent.type !== "v") return;
    const parent = node.parent, k = node.index;
    node.gutters.forEach((g, i) => {
      if (parent.gutters[k]) this._corner(g, "bottom", [[node, i], [parent, k]]);
      if (k > 0 && parent.gutters[k - 1]) this._corner(g, "top", [[node, i], [parent, k - 1]]);
    });
  }

  _corner(gutter, side, pairs) {
    const c = document.createElement("div");
    c.className = "corner " + side;
    c.title = "Drag to resize both ways. Double-click to reset.";
    c._pairs = pairs;
    c.addEventListener("pointerdown", e => { e.stopPropagation(); this._down(e, c, this._cornerPairs(c)); });
    c.addEventListener("dblclick", e => { e.stopPropagation(); this.reset(this._cornerPairs(c)); });
    gutter.appendChild(c);
  }

  /* Where the gaps of two rows are in line, the bottom corner of one row and the top
     corner of the next are at the same spot: a crossing. Grabbing it moves both rows. */
  _cornerPairs(c) {
    const r = c.getBoundingClientRect();
    const pairs = [];
    for (const other of this.el.querySelectorAll(".corner")) {
      const o = other.getBoundingClientRect();
      if (Math.abs(o.x - r.x) > 3 || Math.abs(o.y - r.y) > 3) continue;
      for (const p of other._pairs) {
        if (!pairs.some(q => q[0] === p[0] && q[1] === p[1])) pairs.push(p);
      }
    }
    return pairs;
  }

  // -- sizes ----------------------------------------------------------------------------
  _applyAll(node) {
    if (node.type === "leaf") return;
    node.children.forEach((c, i) => this._applyChild(node, i));
    node.children.forEach(c => this._applyAll(c));
  }

  _applyChild(node, i) {
    const c = node.children[i], s = c.el.style;
    if (node.type === "h" && node.stacked) {
      s.flex = "none";
      s.minWidth = "";
      return;
    }
    if (node.type === "h") {
      // an exact share of the room left after the gaps (flex-grow is not exact once a
      // card has a minimum width, so the gap would not follow the mouse)
      const gaps = 16 * (node.children.length - 1);
      s.flex = `0 1 calc((100% - ${gaps}px) * ${node.sizes[i]})`;
      s.minWidth = c.minW + "px";
      return;
    }
    const h = node.sizes[i];
    if (this.fill && i === node.fillIndex) {
      s.flex = "1 1 0px";
      s.height = "";
      s.minHeight = "100px";
    } else {
      s.flex = "none";
      s.height = h ? h + "px" : "";
      s.minHeight = "";
    }
  }

  _load() {
    const saved = this.saved;
    if (!saved || typeof saved !== "object") return;
    for (const [id, sizes] of Object.entries(saved)) {
      const node = this.nodes[id];
      if (!node || !Array.isArray(sizes)) continue;
      if (node.type === "v" && sizes.length < node.children.length) {     // a newer AutoKit has one more card at the end
        while (sizes.length < node.children.length) sizes.push(null);
      }
      if (sizes.length !== node.children.length) continue;
      if (node.type === "h") {
        if (sizes.every(v => typeof v === "number" && v > 0)) {
          const total = sizes.reduce((a, b) => a + b, 0);
          node.sizes = sizes.map(v => v / total);
        }
      } else if (sizes.every(v => v === null || (typeof v === "number" && v >= 0 && v < 10000))) {
        node.sizes = sizes.slice();
      }
    }
  }

  /* Other sizes for a row for now, unless you chose your own (nothing is saved). */
  prefer(id, sizes) {
    const node = this.nodes[id];
    if (!node) return;
    const own = node.sizes.some((v, i) => Math.abs(v - (node.now || node.defaults)[i]) > 1e-4);
    if (own) return;
    node.now = sizes || node.defaults;
    node.sizes = node.now.slice();
    this._applyAll(node);
  }

  data() {
    const out = {};
    for (const node of Object.values(this.nodes)) {
      const usual = node.now || node.defaults;
      const same = node.sizes.every((v, i) => v === usual[i] ||
        (typeof v === "number" && typeof usual[i] === "number" && Math.abs(v - usual[i]) < 1e-4));
      if (!same) out[node.id] = node.sizes.map(v => typeof v === "number" ? Math.round(v * 10000) / 10000 : v);
    }
    return out;
  }

  reset(pairs) {
    for (const [node, i] of pairs) {
      for (const k of [i, i + 1]) {
        if (k >= node.children.length) continue;
        node.sizes[k] = (node.now || node.defaults)[k];
      }
      if (node.type === "h") {   // keep the fractions summing to 1
        const total = node.sizes.reduce((a, b) => a + b, 0);
        node.sizes = node.sizes.map(v => v / total);
      }
      node.children.forEach((c, k) => this._applyChild(node, k));
    }
    this.onSave(this.key, this.data());
  }

  resetAll() {
    for (const node of Object.values(this.nodes)) node.sizes = (node.now || node.defaults).slice();
    this._applyAll(this.root);
    this.onSave(this.key, this.data());
  }

  // -- dragging ---------------------------------------------------------------------------
  _down(e, handle, pairs) {
    if (e.button !== 0) return;
    e.preventDefault();
    handle.setPointerCapture(e.pointerId);   // every move and the release come here, always
    const starts = pairs.map(([node, i]) => {
      const a = node.children[i].el.getBoundingClientRect();
      const b = node.children[i + 1] ? node.children[i + 1].el.getBoundingClientRect() : null;
      return {node, i, sizes: node.sizes.slice(),
              a: node.type === "h" ? a.width : a.height,
              b: b ? (node.type === "h" ? b.width : b.height) : null};
    });
    const axes = new Set(pairs.map(([n]) => n.type));
    const kind = axes.size === 2 ? "xy" : (axes.has("h") ? "x" : "y");
    document.body.classList.add("dragging", "dragging-" + kind);
    handle.classList.add("drag");
    const x0 = e.clientX, y0 = e.clientY;
    let frame = 0, last = e;
    const move = ev => {
      last = ev;
      if (!frame) frame = requestAnimationFrame(() => { frame = 0; this._drag(starts, last.clientX - x0, last.clientY - y0); });
    };
    const up = ev => {
      if (frame) cancelAnimationFrame(frame);
      this._drag(starts, ev.clientX - x0, ev.clientY - y0);
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", up);
      handle.removeEventListener("pointercancel", up);
      document.body.classList.remove("dragging", "dragging-" + kind);
      handle.classList.remove("drag");
      this.onSave(this.key, this.data());
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up);
    handle.addEventListener("pointercancel", up);
  }

  _drag(starts, dx, dy) {
    for (const st of starts) {
      const {node, i} = st;
      if (node.type === "h") {
        const minA = node.children[i].minW, minB = node.children[i + 1].minW;
        const total = st.a + st.b;
        const a2 = Math.min(Math.max(st.a + dx, minA), total - minB);
        const pair = st.sizes[i] + st.sizes[i + 1];
        node.sizes[i] = pair * a2 / total;
        node.sizes[i + 1] = pair - node.sizes[i];
        this._applyChild(node, i);
        this._applyChild(node, i + 1);
        continue;
      }
      const A = node.children[i], B = node.children[i + 1];
      if (!B) {                                   // the bottom edge of the last card
        node.sizes[i] = Math.max(40, Math.round(st.a + dy));
        this._applyChild(node, i);
        continue;
      }
      if (this.fill) {
        const minFill = 120;
        if (node.fillIndex === i + 1) {           // the card below fills: only A changes
          node.sizes[i] = Math.round(Math.max(40, Math.min(st.a + dy, st.a + st.b - minFill)));
        } else if (node.fillIndex === i) {        // the card above fills: only B changes
          node.sizes[i + 1] = Math.round(Math.max(40, Math.min(st.b - dy, st.a + st.b - minFill)));
        } else {
          const a2 = Math.max(40, Math.min(st.a + dy, st.a + st.b - 40));
          node.sizes[i] = Math.round(a2);
          node.sizes[i + 1] = Math.round(st.a + st.b - a2);
        }
        this._applyChild(node, i);
        this._applyChild(node, i + 1);
        continue;
      }
      // a page that scrolls: A grows and pushes the rest down; if A shrinks, B gets the room
      node.sizes[i] = Math.max(40, Math.round(st.a + dy));
      this._applyChild(node, i);
      const realA = A.el.getBoundingClientRect().height;    // A cannot get smaller than its content
      node.sizes[i + 1] = realA < st.a ? Math.round(st.b + (st.a - realA)) : st.sizes[i + 1];
      this._applyChild(node, i + 1);
    }
  }
}
window.Board = Board;
