/* Keys everywhere: the names people see, the key picker (every key the app knows), naming
   a key the app does not know, and the Settings > Configure keys card. */

/* "ctrl+page_up" -> "Ctrl + Page Up" (with the user's own key names). */
function prettyCombo(combo) {
  const labels = (bat.data && bat.data.key_labels) || {};
  return String(combo).split("+").map(p => labels[p] || (p.length <= 3 ? p.toUpperCase()
    : p.replace(/_/g, " ").replace(/\b\w/g, c => c.toUpperCase()))).join(" + ");
}

/* A <select> with every key, in groups, and the user's combos. onPick(name) */
function keyPicker(title, onPick) {
  const sel = el('<select class="input key-picker"></select>');
  sel.dataset.nosave = "1";
  const fill = data => {
    const parts = [`<option value="">${esc(title)}</option>`];
    if (data.combos && data.combos.length) {
      parts.push('<optgroup label="Your combos">' + data.combos.map(c =>
        `<option value="${esc(c.label)}">${esc(c.label)}  (${esc(c.text)})</option>`).join("") + "</optgroup>");
    }
    for (const g of data.groups || []) {
      parts.push(`<optgroup label="${esc(g.name)}">` + g.keys.filter(k => !k.blocked).map(k =>
        `<option value="${esc(k.name)}">${esc(k.label)}</option>`).join("") + "</optgroup>");
    }
    sel.innerHTML = parts.join("");
  };
  sel.refresh = async () => fill(await bat.keysData());
  sel.refresh();
  sel.addEventListener("change", () => {
    const v = sel.value;
    sel.selectedIndex = 0;
    if (v) onPick(v);
  });
  return sel;
}

/* A key the app has no name for was pressed: ask for a name, save it as one of the
   user's keys. Returns its name, or null. */
async function nameNewKey(unknown) {
  const what = unknown.vk && unknown.vk !== 255 ? `key code ${unknown.vk}` : `scan code ${unknown.scan}`;
  for (;;) {
    const label = await dialog(`This key is new to the app (${what}). Give it a name, then it works in AutoPress and in macros:`,
      {input: "", okText: "Save the key"});
    if (!label) return null;
    const r = await bat.call("keys_update", {op: "add_custom", label, vk: unknown.vk, scan: unknown.scan, ext: unknown.ext});
    if (r.ok) {
      bat.toast(`Saved "${label}". In a macro: Press("${label}")`, "ok", 5000);
      return keyName(label);
    }
    bat.toast(r.message, "warn", 6000);
  }
}

const keyName = label => String(label).toLowerCase().replace(/[\s_\-]+/g, "");

/* ====================================================================== Configure keys */
class KeysCard {
  constructor() {
    this.el = card("Configure keys");
    this.el.classList.add("keys-card");
    this.el.dataset.minw = 520;
    this.data = null;
    this.rows = {};          // key name -> row element
    this.capturing = null;   // "custom" | "combo" | "block"
    this.pendingCombo = null;
    const intro = el(`<div class="keys-intro">
      <div class="key-test"><span class="kt-dot"></span><span class="kt-text">Press any key: its name lights up here.</span></div>
      <div class="hint">Rename a key (the new name works in AutoPress and in macros), add a key the app does not know,
      make combos, choose the game mode for games that ignore normal key presses, block keys the app must never press,
      and give a key its own hold time.</div></div>`);
    this.testText = intro.querySelector(".kt-text");
    this.testDot = intro.querySelector(".kt-dot");
    this.search = el('<input class="input key-search" placeholder="Search keys..." maxlength="30">');
    this.search.dataset.nosave = "1";
    this.search.addEventListener("input", () => this.filter());
    this.addKeyBtn = el('<button class="btn">+ Add unknown key</button>');
    this.addKeyBtn.title = "Press a key the app does not know (a special keyboard key), then name it.";
    this.addKeyBtn.onclick = () => this.capture("custom");
    this.addComboBtn = el('<button class="btn">+ Add combo</button>');
    this.addComboBtn.title = "A name for several keys pressed together, like Screenshot = Windows + Shift + S.";
    this.addComboBtn.onclick = () => this.newCombo();
    this.blockBtn = el('<button class="btn">Block a combo</button>');
    this.blockBtn.title = "A combo (like Alt + F4) that the app must never press.";
    this.blockBtn.onclick = () => this.howToGive("block");
    const tools = el('<div class="keys-tools"></div>');
    tools.append(this.search, this.addKeyBtn, this.addComboBtn, this.blockBtn);
    this.gameAll = switchRow("Game mode for every key", false, on => this.change({op: "game_all", on}));
    this.gameAll.classList.add("small");
    this.gameAll.title = "Send every key as a hardware scan code. Some games (DirectInput, raw input) only see keys sent this way.";
    this.list = el('<div class="keys-list"></div>');
    this.extra = el('<div class="keys-extra"></div>');
    this.el.append(intro, tools, this.gameAll, this.list, this.extra);
    this.load();
  }

  async load() {
    this.render(await bat.call("keys_data"));
  }

  async change(ch) {
    const r = await bat.call("keys_update", ch);
    if (!r.ok) { bat.toast(r.message, "warn", 6000); this.render(this.data); return false; }
    return true;    // the "keys" message from Python renders the new list
  }

  // -- the list ---------------------------------------------------------------------------
  render(data) {
    if (!data) return;
    this.data = data;
    this.gameAll.set(!!data.game_all);
    this.rows = {};
    const frag = document.createDocumentFragment();
    for (const g of data.groups) {
      const head = el(`<div class="keys-group">${esc(g.name)} <span>${g.keys.length}</span></div>`);
      frag.appendChild(head);
      for (const k of g.keys) {
        const row = this.row(k);
        row.dataset.group = g.name;
        this.rows[k.name] = row;
        frag.appendChild(row);
      }
    }
    this.list.replaceChildren(frag);
    this.renderExtra();
    this.filter();
  }

  row(k) {
    const row = el(`<div class="key-row${k.blocked ? " blocked" : ""}${k.custom ? " custom" : ""}">
      <i class="kdot"></i>
      <input class="input klabel" maxlength="24" spellcheck="false">
      <span class="kname"></span>
      <input class="input khold" maxlength="5" placeholder="30">
      <span class="kunit">ms</span>
      <button class="kbtn kgame" title="Game mode: send this key as a hardware scan code">🎮</button>
      <button class="kbtn kblock" title="Block: the app never presses this key">⛔</button>
      <button class="btn btn-sm ksend" title="Press this key once, 3 seconds from now">Send</button>
      ${k.custom ? '<button class="icon-btn kdel" title="Remove this key">✕</button>' : '<span class="kdel-space"></span>'}</div>`);
    row.key = k;
    const label = row.querySelector(".klabel");
    label.value = k.label;
    label.dataset.nosave = "1";
    label.title = k.renamed ? `Renamed. Its own name: ${k.original}. Empty it to get that name back.` : "Click to rename";
    const name = row.querySelector(".kname");
    name.textContent = k.renamed || k.custom ? k.original + (k.custom ? (k.vk && k.vk !== 255 ? ` · code ${k.vk}` : ` · scan ${k.scan}`) : "") : "";
    const commit = () => {
      const v = label.value.trim();
      if (v === k.label) return;
      this.change({op: "rename", name: k.name, label: v});
    };
    label.addEventListener("keydown", e => {
      if (e.key === "Enter") label.blur();
      if (e.key === "Escape") { label.value = k.label; label.blur(); }
    });
    label.addEventListener("blur", commit);
    const hold = row.querySelector(".khold");
    hold.value = k.hold ? String(k.hold) : "";
    hold.dataset.nosave = "1";
    hold.title = "How long this key is held when a macro presses it without a hold time (empty = 30 ms)";
    hold.addEventListener("input", () => { hold.value = hold.value.replace(/[^0-9]/g, ""); });
    hold.addEventListener("keydown", e => { if (e.key === "Enter") hold.blur(); });
    hold.addEventListener("blur", () => {
      const v = hold.value.trim();
      if ((v || null) === (k.hold ? String(k.hold) : null)) return;
      this.change({op: "hold", name: k.name, ms: v || null});
    });
    const game = row.querySelector(".kgame");
    game.classList.toggle("on", k.game);
    game.onclick = () => this.change({op: "game", name: k.name, on: !k.game});
    const block = row.querySelector(".kblock");
    block.classList.toggle("on", k.blocked);
    block.onclick = () => this.change({op: "block", name: k.name, on: !k.blocked});
    row.querySelector(".ksend").onclick = () => this.send(k.name);
    const del = row.querySelector(".kdel");
    if (del) del.onclick = async () => {
      if (await dialog(`Remove the key "${k.label}"? Macros that use it will show an error.`, {okText: "Remove", danger: true}))
        this.change({op: "remove_custom", name: k.name});
    };
    return row;
  }

  renderExtra() {
    const d = this.data;
    const frag = document.createDocumentFragment();
    frag.appendChild(el('<div class="keys-group">Your combos</div>'));
    if (!d.combos.length) frag.appendChild(hintEl('No combos yet. "+ Add combo" gives a name to keys pressed together.'));
    for (const c of d.combos) {
      const r = el(`<div class="combo-row"><span class="clabel">${esc(c.label)}</span><span class="ctext">= ${esc(c.text)}</span>
        <code class="ccode">Press("${esc(c.label)}")</code><button class="btn btn-sm">Send</button>
        <button class="icon-btn" title="Remove this combo">✕</button></div>`);
      r.querySelector(".btn").onclick = () => this.send(c.label);
      r.querySelector(".icon-btn").onclick = () => this.change({op: "remove_combo", label: c.label});
      frag.appendChild(r);
    }
    if (d.blocked_combos.length) {
      frag.appendChild(el('<div class="keys-group">Blocked combos</div>'));
      for (const b of d.blocked_combos) {
        const r = el(`<div class="combo-row"><span class="clabel">⛔ ${esc(b.text)}</span><span class="ctext">never pressed by the app</span>
          <button class="icon-btn" title="Unblock">✕</button></div>`);
        r.querySelector(".icon-btn").onclick = () => this.change({op: "block", combo: b.combo, on: false});
        frag.appendChild(r);
      }
    }
    this.extra.replaceChildren(frag);
  }

  filter() {
    const q = keyName(this.search.value);
    const shown = {};
    for (const row of Object.values(this.rows)) {
      const k = row.key;
      const hit = !q || keyName(k.label).includes(q) || keyName(k.original).includes(q) || keyName(k.name).includes(q);
      row.style.display = hit ? "" : "none";
      if (hit) shown[row.dataset.group] = (shown[row.dataset.group] || 0) + 1;
    }
    for (const head of this.list.querySelectorAll(".keys-group")) {
      const g = head.firstChild.textContent.trim();
      head.style.display = shown[g] ? "" : "none";
    }
  }

  // -- the key test -----------------------------------------------------------------------
  light(m) {
    const row = this.rows[m.name];
    if (row) {
      row.classList.toggle("lit", m.down);
      if (m.down && this.list.offsetParent) {
        const top = row.offsetTop - this.list.offsetTop, h = this.list.clientHeight;
        if (top < this.list.scrollTop || top > this.list.scrollTop + h - row.offsetHeight) this.list.scrollTop = top - h / 2;
      }
    }
    if (!m.down) { this.testDot.classList.remove("on"); return; }
    this.testDot.classList.add("on");
    this.testText.textContent = m.known ? `${m.label}   ·   in a macro: Press("${m.code || m.label}")`
      : `${m.label}: the app has no name for this key yet. Click "+ Add unknown key", then press it.`;
  }

  // -- pressing keys: new key, combo, blocked combo ----------------------------------------------
  /* Press the keys, or write them: some combos do something in Windows when you press them
     (Alt + F4 closes this window). */
  howToGive(what) {
    if (this.capturing) { bat.call("key_capture_cancel"); return; }
    popMenu(what === "block" ? this.blockBtn : this.addComboBtn, [
      {label: "Press the keys", hint: "the next keys you press together", value: "press"},
      {label: "Write the keys", hint: "for Alt + F4 and other combos that do something in Windows", value: "write"},
    ], how => how === "press" ? this.capture(what) : this.write(what));
  }

  async write(what) {
    const text = await dialog("Write the keys", {input: "", max: 60, placeholder: "alt+f4", okText: what === "block" ? "Block it" : "Save",
      text: "With a + between them, like alt+f4 or win+shift+s."});
    if (!text) { this.pendingCombo = null; return; }
    await this.use(what, text);
  }

  /* The keys of a combo: pressed or written. */
  async use(what, combo) {
    if (what === "combo") {
      const label = this.pendingCombo;
      this.pendingCombo = null;
      if (await this.change({op: "add_combo", label, combo}))
        bat.toast(`Saved: ${label} = ${prettyCombo(combo)}. In a macro: Press("${label}")`, "ok", 5000);
    } else if (await this.change({op: "block", combo, on: true}))
      bat.toast(`Blocked ${prettyCombo(combo)}: the app will never press it.`, "ok", 4000);
  }

  capture(what) {
    if (this.capturing) { bat.call("key_capture_cancel"); return; }
    this.capturing = what;
    const btn = {custom: this.addKeyBtn, combo: this.addComboBtn, block: this.blockBtn}[what];
    btn.textContent = what === "custom" ? "Press the key..." : "Press the keys...";
    btn.classList.add("waiting");
    bat.call("key_capture", "settings");
  }

  async captured(m) {
    const what = this.capturing;
    this.capturing = null;
    this.addKeyBtn.textContent = "+ Add unknown key";
    this.addComboBtn.textContent = "+ Add combo";
    this.blockBtn.textContent = "Block a combo";
    for (const b of [this.addKeyBtn, this.addComboBtn, this.blockBtn]) b.classList.remove("waiting");
    if (!what || (!m.combo && !m.unknown)) {
      if (m.problem) bat.toast(m.problem, "warn", 5000);
      return;
    }
    if (what === "custom") {
      if (m.unknown) return nameNewKey(m.unknown);
      const name = m.combo.split("+").pop();
      bat.toast(`The app already knows this key: ${m.known || prettyCombo(name)}. Click its name in the list to rename it.`, "info", 6000);
      this.search.value = "";
      this.filter();
      const row = this.rows[name];
      if (row) { row.scrollIntoView({block: "center"}); row.querySelector(".klabel").focus(); }
      return;
    }
    if (m.unknown) return bat.toast("Name this key first: + Add unknown key.", "warn", 5000);
    await this.use(what, m.combo);
  }

  async newCombo() {
    if (this.capturing) { bat.call("key_capture_cancel"); return; }
    const label = await dialog("Name of the combo", {input: "", okText: "Next", placeholder: "Screenshot",
      text: "Next: press its keys together, or write them."});
    if (!label) return;
    this.pendingCombo = label;
    this.howToGive("combo");
  }

  async send(name) {
    const r = await bat.call("keys_send_test", name);
    bat.toast(r.message, r.ok ? "info" : "warn", r.ok ? 3200 : 5000);
  }
}

Object.assign(window, {prettyCombo, keyPicker, nameNewKey, keyName, KeysCard});

// ======================================================================= Settings > Hotkeys
/* Every key the app listens to (from any window), in one list: change one by pressing the
   new key, give it no key, or put it back. Two hotkeys can never share a key. */
class HotkeysCard {
  constructor() {
    this.el = card("Hotkeys");
    this.el.classList.add("hotkeys-card");
    this.el.dataset.minw = 420;
    this.capturing = null;        // the row (name) waiting for its new key
    this.el.append(hintEl("They work from any window, games too. Click a key to change it, then press the new key " +
      "or combo (like Ctrl+F6). ✕ = no key, ↺ = its first key again."));
    this.list = el('<div class="hk-list"></div>');
    const foot = el('<div class="row" style="margin-top:10px"><button class="btn reset">Put all keys back</button></div>');
    foot.querySelector(".reset").onclick = async () => {
      if (!await dialog("Give every hotkey its first key again (F6, F7, F3, F4, F11, F2, F9, F10, Esc, F8 ...)?", {okText: "Put back"})) return;
      const r = await bat.call("hotkeys_reset");
      this.render(r.table);
      bat.toast("Every hotkey has its first key again.", "ok");
    };
    this.el.append(this.list, foot);
    this.render(bat.data.hotkey_table || []);
  }

  render(table) {
    this.table = table;
    this.list.replaceChildren();
    let group = null;
    for (const r of table) {
      if (r.group !== group) { group = r.group; this.list.append(el(`<div class="hk-group">${esc(group)}</div>`)); }
      const row = el(`<div class="hk-row"><div class="grow hk-label">${esc(r.label)}</div>
        <button class="btn hk-key" title="Change: click, then press the new key">${r.text ? esc(r.text) : '<span class="hk-none">no key</span>'}</button>
        <button class="icon-btn hk-clear" title="No key">✕</button>
        <button class="icon-btn hk-back" title="Its first key: ${esc(r.default_text)}">↺</button></div>`);
      row.dataset.name = r.name;
      const keyBtn = row.querySelector(".hk-key");
      if (this.capturing === r.name) { keyBtn.classList.add("waiting"); keyBtn.textContent = "Press the new key...  (click to cancel)"; }
      keyBtn.onclick = () => this.capture(r.name);
      const clear = row.querySelector(".hk-clear");
      clear.style.visibility = r.can_clear && r.combo ? "" : "hidden";
      clear.onclick = () => this.set(r.name, "");
      const back = row.querySelector(".hk-back");
      back.style.visibility = r.combo !== r.default ? "" : "hidden";
      back.onclick = () => this.set(r.name, r.default || "");
      this.list.append(row);
    }
  }

  capture(name) {
    if (this.capturing === name) { this.capturing = null; bat.call("key_capture_cancel"); return this.render(this.table); }
    if (this.capturing) bat.call("key_capture_cancel");
    this.capturing = name;
    this.render(this.table);
    bat.call("key_capture", "settings");
  }

  async captured(m) {
    const name = this.capturing;
    this.capturing = null;
    if (!name || !m.combo) { this.render(this.table); if (m.problem && !m.combo) bat.toast(m.problem, "warn", 5000); return; }
    await this.set(name, m.combo);
  }

  async set(name, combo) {
    const r = await bat.call("hotkey_set", name, combo);
    if (r.table) this.render(r.table); else this.render(this.table);
    if (!r.ok) bat.toast(r.message, "error", 6000);
    else if (r.message) bat.toast(r.message, "warn", 6000);
  }
}
