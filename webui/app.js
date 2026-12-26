/* AutoKit - the page. Talks to Python through `pywebview.api` and receives
   events in `bat.receive([...])`. All the real work happens in Python. */
"use strict";

// ------------------------------------------------------------------ small helpers
const ICONS = {
  brand: '<path d="M13 2 4.5 13.5h6L9.5 22 19 9.5h-6z" fill="currentColor" stroke="none"/>',
  home: '<path d="M3.5 10.5 12 3.5l8.5 7V19a1.5 1.5 0 0 1-1.5 1.5h-4v-6h-6v6H5A1.5 1.5 0 0 1 3.5 19z"/>',
  autoclicker: '<path d="M9 9.5 19.5 14l-4.6 1.6-1.7 4.6z"/><path d="M4.5 4.5l2 2M10 3v2.8M3 10h2.8"/>',
  macro: '<path d="M8 7 3 12l5 5M16 7l5 5-5 5M13.5 4.5l-3 15"/>',
  autopress: '<rect x="2.5" y="6" width="19" height="12" rx="2.5"/><path d="M6 10h.01M9.5 10h.01M13 10h.01M16.5 10h.01M7.5 14h9"/>',
  screenfinder: '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5M11 8v6M8 11h6"/>',
  screeninfo: '<circle cx="12" cy="12" r="8.5"/><path d="M12 2v5M12 17v5M2 12h5M17 12h5"/>',
  detector: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  timing: '<circle cx="12" cy="13.5" r="7.5"/><path d="M12 13.5V9.5M9.5 2.5h5M18.5 6.5l1.5-1.5"/>',
  web: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.6 2.6 3.8 5.6 3.8 9s-1.2 6.4-3.8 9c-2.6-2.6-3.8-5.6-3.8-9s1.2-6.4 3.8-9z"/>',
  imagelibrary: '<rect x="3" y="4" width="18" height="16" rx="2.5"/><circle cx="9" cy="9.5" r="1.8"/><path d="m4 18 5.5-5.5 4 4 2.5-2.5 4.5 4.5"/>',
  settings: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2.2"/><circle cx="9" cy="17" r="2.2"/>',
};
const icon = name => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${ICONS[name] || ICONS.home}</svg>`;
const esc = s => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

/* Which key was pressed together with Ctrl: "s" for Ctrl+S, in every keyboard language. (With a Russian, Greek or other
   keyboard e.key is a letter of that language, also with Ctrl. keyCode is the key as Windows sees it: A to Z are 65 to 90.) */
const ctrlKeyOf = e => e.keyCode >= 65 && e.keyCode <= 90 ? String.fromCharCode(e.keyCode + 32) : e.key.toLowerCase();

function el(html) {
  const t = document.createElement("template");
  t.innerHTML = html.trim();
  return t.content.firstElementChild;
}

function seg(options, value, onPick) {
  const s = el('<div class="seg"></div>');
  s.value = value;
  for (const o of options) {
    const b = el(`<button type="button">${esc(o)}</button>`);
    b.dataset.v = o;
    b.classList.toggle("on", o === value);
    b.addEventListener("click", () => {
      if (s.value === o) return;
      s.set(o);
      if (onPick) onPick(o);
      s.dispatchEvent(new Event("change", {bubbles: true}));   // the page saves its settings
    });
    s.appendChild(b);
  }
  s.set = v => { s.value = v; for (const b of s.children) b.classList.toggle("on", b.dataset.v === v); };
  return s;
}

/* Tab stays inside a question window (it must not reach the page behind it). */
function trapTab(back) {
  back.addEventListener("keydown", e => {
    if (e.key !== "Tab") return;
    const all = [...back.querySelectorAll("button, input, select, textarea, a[href]")].filter(x => !x.disabled && x.offsetParent);
    if (!all.length) return;
    const i = all.indexOf(document.activeElement);
    const next = e.shiftKey ? (i <= 0 ? all.length - 1 : i - 1) : (i < 0 || i === all.length - 1 ? 0 : i + 1);
    e.preventDefault();
    all[next].focus();
  });
}

/* A question. input: a text box with this text in it; text: a small explanation under the title. */
/* secret: the box hides what is typed (a token). extra: more buttons, [{label, onClick}] (they do not close it). */
function dialog(title, {input = null, okText = "OK", danger = false, max = 60, text = "", placeholder = "", secret = false, extra = []} = {}) {
  return new Promise(resolve => {
    const back = el(`<div class="dialog-back"><div class="dialog"><h3>${esc(title)}</h3>
      ${text ? `<p class="dim" style="white-space:pre-line">${esc(text)}</p>` : ""}
      ${input !== null ? `<input class="input" type="${secret ? "password" : "text"}" value="${esc(input)}" maxlength="${max}" placeholder="${esc(placeholder)}" spellcheck="false" autocomplete="off">` : ""}
      <div class="row">${extra.map((x, i) => `<button class="btn extra" data-i="${i}">${esc(x.label)}</button>`).join("")}<span class="grow"></span><button class="btn cancel">Cancel</button>
      <button class="btn ${danger ? "btn-danger" : "btn-primary"} ok">${esc(okText)}</button></div></div></div>`);
    const box = back.querySelector("input");
    const done = v => { back.remove(); resolve(v); };
    back.querySelector(".cancel").onclick = () => done(null);
    back.querySelector(".ok").onclick = () => done(box ? box.value.trim() : true);
    for (const b of back.querySelectorAll(".extra")) b.onclick = () => extra[+b.dataset.i].onClick();
    back.addEventListener("keydown", e => {
      if (e.key === "Escape") done(null);
      if (e.key === "Enter") {                 // Enter = the button with the focus ("Cancel" stays Cancel)
        e.preventDefault();
        if (document.activeElement && document.activeElement.classList.contains("extra")) document.activeElement.click();
        else if (document.activeElement && document.activeElement.classList.contains("cancel")) done(null);
        else done(box ? box.value.trim() : true);
      }
    });
    trapTab(back);
    back.addEventListener("pointerdown", e => { if (e.target === back) done(null); });
    document.body.appendChild(back);
    (box || back.querySelector(".ok")).focus();
    if (box) box.select();
  });
}

// ------------------------------------------------------------------ the app
const bat = {
  api: null, data: null, tools: {}, pages: {}, current: null, preview: false,
  _early: [],            // events that arrived before the page had its data

  async start() {
    this.api = (await connect()).api;
    const data = await this.call("init");
    this.data = data;
    for (const t of this.data.tools) this.tools[t.id] = t;
    this.applyTheme(this.data.theme);
    this.applyAccent(this.data.accent);
    this.applyNav();
    window.addEventListener("resize", () => this.applyNav());
    document.getElementById("nav-size").onclick = () => this.toggleNav();
    document.getElementById("brand-version").textContent = this.data.version.replace(/^2\.0 dev /, "v2 ").replace(/^(\d+\.\d+\.\d+)$/, "v$1");
    document.getElementById("hint").textContent = `${this.data.emergency} stops everything`;
    this.buildNav();
    this.show(this.data.tour ? "home" : this.data.page || "home");      // where you were the last time
    this.renderNews();
    this.updateRunning();
    for (const m of this._early.splice(0)) if (!(m._n <= data.seq)) this.receive([m]);   // newer than `data`
    this.call("page_ready", {ms: Math.round(performance.now())});
    if (this.data.tour) setTimeout(() => new Tour().start(), 500);     // the first start: a short tour
    if (data.notice) factsDialog("About your settings", [{head: "What happened", lines: [data.notice]}], [{label: "OK", value: true, primary: true}]);
  },

  call(name, ...args) {
    const fn = this.api && this.api[name];
    if (!fn) return Promise.reject(new Error("No such function: " + name));
    return Promise.resolve(fn.apply(this.api, args));
  },

  // events from Python, in batches
  receive(batch) {
    if (!this.data) { this._early.push(...batch); return; }
    for (const m of batch) {
      try { this.handle(m); } catch (err) { reportError(err); }
    }
  },

  handle(m) {
    if (m.t === "toast") return this.toast(m.text, m.kind, m.ms);
    if (m.t === "eval") return this.testEval(m);
    if (m.t === "hotkey_start") {        // F4 etc.: start with what is on screen right now
      const page = this.page(m.tool);
      this.letGo();
      return Promise.resolve(page.start ? page.start() : this.call("tool_start", m.tool)).then(r => {
        if (r && !r.ok && this.current !== m.tool) this.toast(`${this.tools[m.tool].name}: ${r.message}`, "error", 6000);
      });
    }
    if (m.t === "library") {             // the Image Library changed: every page that shows it follows
      this.data.library = m.items;
      for (const p of Object.values(this.pages)) if (p.libraryChanged) p.libraryChanged();
      return;
    }
    if (m.t === "timing" || m.t === "timing_settings") {     // the stopwatch, the timer, the overlays
      if (m.t === "timing") this.data.timing = m.state; else this.data.settings.timing = m.data;
      if (this.pages.timing) this.pages.timing.handle(m);
      if (this.pages.home && this.current === "home") this.pages.home.live("timing");
      return;
    }
    if (m.t === "detector_rules") this.data.settings.detector = m.data;     // (also when its page was not opened yet)
    if (m.t === "tool_data") {           // a macro loaded a profile: the tool's page shows it
      this.data.settings[m.tool] = m.data;
      if (this.pages[m.tool] && this.pages[m.tool].applyData) this.pages[m.tool].applyData(m.data, false);
      return;
    }
    if (m.t === "web_state") {           // the hidden web browser opened or closed
      if (this.pages.web) this.pages.web.stateChanged(m.open);
      return;
    }
    if (m.t === "discord_bot") {         // the Discord bot: set up, connected, a problem
      this.data.discord_bot = m.state;
      if (this.pages.detector) this.pages.detector.botChanged();
      return;
    }
    if (m.t === "share") return share.event(m);       // Windows' Share window
    if (m.t === "open_file") return share.opened(m);  // a file was double-clicked
    if (m.t === "update") {              // is there a newer AutoKit?
      this.data.update = m.state;
      return this.renderNews();
    }
    if (m.t === "stats") {               // a tool ended: the Home page's stats and recent runs
      this.data.stats = m.stats;
      if (this.pages.home) this.pages.home.renderStats();
      return;
    }
    if (m.t === "hotkeys") {             // Settings > Hotkeys changed a key: buttons and hints follow
      Object.assign(this.data, {pick_key: m.keys.pick_key, record_key: m.keys.record_key, pause_key: m.keys.pause_key,
                                emergency: m.keys.emergency, hotkey_table: m.table});
      for (const [id, k] of Object.entries(m.keys.tool_keys || {})) if (this.tools[id]) this.tools[id].hotkey = k;
      document.getElementById("hint").textContent = `${this.data.emergency} stops everything`;
      for (const p of Object.values(this.pages)) {
        if (p.runbar && this.tools[p.id]) p.runbar.setRunning(!!this.tools[p.id].running);
        if (p.hotkeysChanged) p.hotkeysChanged(m);
      }
      refreshKeyTexts();
      return;
    }
    if (m.t === "keys") {                // Configure keys changed: every page that shows keys follows
      this.data.key_labels = m.labels;
      this._keysData = Promise.resolve(m.data);
      for (const p of Object.values(this.pages)) if (p.keysChanged) p.keysChanged(m.data);
      return;
    }
    if (m.t === "mouse") {               // picking with F9, and Screen Info
      for (const p of Object.values(this.pages)) if (p.mouse) p.mouse(m);
      return;
    }
    if (m.t === "running") {
      const t = this.tools[m.tool];
      if (t) { t.running = m.value; t.live = null; }
      if (m.value) this.letGo(); else this.takeBack();
      return this.updateRunning();
    }
    if ((m.t === "status" || m.t === "done") && this.tools[m.tool]) {     // the Home page shows it too
      this.tools[m.tool].live = m.t === "status" && m.kind === "running" ? m : null;
      if (this.pages.home && this.current === "home") this.pages.home.live(m.tool);
    }
    // a renamed or deleted picture: the macro code follows, even if its page was not opened yet
    if ((m.t === "library_renamed" || m.t === "library_renumbered") && !this.pages.macro) {
      if (this.data.macro && typeof this.data.macro.code === "string") this.data.macro.code = pictureCodeChange(this.data.macro.code, m);
      return;
    }
    // a recording made from another page (F2) still reaches the Macro page
    const page = m.t === "recorded" && this.tools[m.tool] ? this.page(m.tool) : this.pages[m.tool];
    if (page && page.handle) page.handle(m);
  },

  /* Every key and combo (Settings > Configure keys), asked once and kept until it changes. */
  keysData() {
    if (!this._keysData) this._keysData = this.call("keys_data").catch(e => { this._keysData = null; throw e; });
    return this._keysData;
  },

  // -- pages -------------------------------------------------------------------------
  buildNav() {
    const nav = document.getElementById("nav-tools");
    nav.replaceChildren();
    for (const t of this.data.tools) {
      const b = el(`<button class="nav-item" data-page="${t.id}" aria-label="${esc(t.name)}">${icon(t.id)}<span class="nav-label">${esc(t.name)}</span><i class="run-dot"></i></button>`);
      nav.appendChild(b);
    }
    for (const b of document.querySelectorAll(".nav-item")) b.addEventListener("click", () => this.show(b.dataset.page));
    this.buildTags();
  },

  /* Only the icons are shown: the name of the one under the mouse (and its hotkey) is next to it at once. */
  buildTags() {
    if (this.tag) return;
    const tag = this.tag = el('<div class="nav-tag" hidden><span></span><kbd></kbd></div>'), side = document.getElementById("sidebar");
    document.body.append(tag);
    let on = null, at = side.scrollTop;
    let clicked = null;                                 // (you know what you clicked: its name comes back when the mouse was somewhere else)
    const hide = () => { on = null; tag.classList.remove("on"); tag.hidden = true; };
    const show = b => {
      if (b !== clicked) clicked = null;
      if (b && b === on) return;
      if (!b || b === clicked || !this.navSmall || document.querySelector(".tour-back")) return hide();
      const t = this.tools[b.dataset.page], key = t && t.runnable && t.hotkey !== NO_KEY ? t.hotkey : "";
      const r = b.getBoundingClientRect();
      tag.firstChild.textContent = b.querySelector(".nav-label").textContent;
      tag.lastChild.textContent = key;
      tag.lastChild.hidden = !key;
      tag.hidden = false;
      tag.style.left = side.getBoundingClientRect().right + 6 + "px";
      tag.style.top = r.top + r.height / 2 + "px";
      if (!on) tag.getBoundingClientRect();          // (the first one fades in; from one icon to the next it just moves)
      on = b;
      tag.classList.add("on");
    };
    side.addEventListener("pointermove", e => show(e.target.closest(".nav-item")));
    side.addEventListener("pointerleave", () => { clicked = null; hide(); });
    side.addEventListener("pointerdown", e => { hide(); clicked = e.target.closest(".nav-item"); });
    side.addEventListener("scroll", () => {
      if (side.scrollLeft) side.scrollLeft = 0;         // (only up and down: the hidden names are wider than the list)
      if (side.scrollTop !== at) { at = side.scrollTop; hide(); }
    });
    side.addEventListener("focusin", e => { const b = e.target.closest(".nav-item"); if (b && b.matches(":focus-visible")) show(b); });
    side.addEventListener("focusout", hide);
    window.addEventListener("blur", hide);
    this.hideTag = hide;
  },

  page(id) {
    if (!this.pages[id]) {
      const t = this.tools[id];
      let page;
      if (id === "home") page = new HomePage();
      else if (id === "settings") page = new SettingsPage();
      else if (!t.available || !t.web) page = new PlaceholderPage(t);
      else {
        const Page = {macro: MacroPage, autoclicker: AutoClickerPage, autopress: AutoPressPage,
                      screenfinder: ScreenFinderPage, screeninfo: ScreenInfoPage, imagelibrary: ImageLibraryPage,
                      timing: TimingPage, detector: DetectorPage, web: WebPage}[id] || PlaceholderPage;
        page = new Page(t);
      }
      this.pages[id] = page;
      document.getElementById("pages").appendChild(page.el);
    }
    return this.pages[id];
  },

  show(id) {
    if (id === this.current) return;
    const old = this.pages[this.current];
    if (old) { old.el.classList.remove("shown"); old.hide && old.hide(); }
    const page = this.page(id);
    page.el.classList.add("shown");
    page.show && page.show();
    this.current = id;
    this.call("page_shown", id).catch(() => {});
    for (const b of document.querySelectorAll(".nav-item")) b.classList.toggle("active", b.dataset.page === id);
  },

  /* The notes above every page: a newer AutoKit, "AutoKit is now ...", a backup that was loaded. Each one stays until you close it. */
  renderNews() {
    const place = document.getElementById("news"), d = this.data, u = d.update || {}, rows = [];
    const load = row => {                         // (the download goes on: only the number and the bar change, so a click on Cancel always works)
      const step = {load: "Downloading", check: "Checking", start: "Starting the setup of"}[u.now.step] || "Downloading", part = Math.round(u.now.part * 100) + "%";
      row.firstChild.textContent = `${step} AutoKit ${u.new}...${u.now.step === "load" ? " " + part : ""}`;
      row.querySelector(".news-bar i").style.width = part;
    };
    const same = JSON.stringify([d.loaded, d.updated, u.new, u.now && u.now.step]);
    if (u.now && this._news === same) return load(place.lastElementChild);
    this._news = same;
    const note = (text, buttons, close, title, kind = "") => {
      const row = el(`<div class="news ${kind}"><span class="news-text"></span><span class="grow"></span></div>`);
      row.firstChild.textContent = text;
      for (const [label, act, main] of buttons) {
        const b = el(`<button class="btn btn-sm ${main ? "btn-primary" : ""}">${esc(label)}</button>`);
        b.onclick = act;
        row.append(b);
      }
      if (close) {
        const x = el(`<button class="icon-btn" title="${esc(title)}">✕</button>`);
        x.onclick = close;
        row.append(x);
      }
      rows.push(row);
      return row;
    };
    const l = d.loaded, seen = () => { d.loaded = null; this.call("backup_seen"); this.renderNews(); };
    if (l && l.ok) {
      note(l.what === "undo" ? "Everything is as it was before the backup." : `Your backup is loaded: ${l.words}.${ZIP_WORDS[l.zip] || ""}`,
        d.undo_until ? [["Undo", () => this.undoBackup().catch(reportError)]] : [], seen, "Close (Settings > Backup still has Undo, for one day)", "ok");
    } else if (l) {
      note(`${l.what === "undo" ? "Undo did not work." : "The backup was not loaded."} ${l.problem}`, [], seen, "Close", "error");
    }
    if (u.now) {
      const cancel = e => { e.target.disabled = true; this.call("update_cancel").catch(reportError); };
      const row = note("", u.now.step === "start" ? [] : [["Cancel", cancel]], null, "");
      row.children[1].replaceWith(el('<span class="news-bar"><i></i></span>'));
      load(row);
    } else if (u.on !== false && u.new && !u.hidden || u.asked && u.new) {
      note(`AutoKit ${u.new} is out. You have ${d.version}.`,
        [["See what is new", () => this.call("open_place", "release")], ...(u.can ? [["Update now", () => this.updateNow().catch(reportError), true]] : [])],
        async () => { d.update = await this.call("update_hide"); this.renderNews(); }, "Not now (the next version shows up again)");
    } else if (d.updated) {
      const done = () => { d.updated = false; this.renderNews(); };
      note(`AutoKit is now ${d.version}.`, [["See what is new", () => { this.call("open_place", "this"); done(); }]], done, "Close", "ok");
    }
    place.replaceChildren(...rows);
  },

  async updateNow() {
    const running = Object.values(this.tools).filter(t => t.running).map(t => t.name);
    if (running.length && !await dialog(`Stop ${running.join(" and ")} and update?`, {okText: "Update", text: "AutoKit closes for a few seconds."})) return;
    await this.saveAll();
    const r = await this.call("update_now");
    if (!r.ok) this.toast(r.message, "error", 7000);
  },

  async undoBackup() {
    if (!await dialog("Undo the backup?", {okText: "Undo", text: "What was in AutoKit before it comes back, and what you changed since then goes away. AutoKit closes and opens again."})) return;
    const r = await this.call("backup_undo");
    if (!r.ok) this.toast(r.message, "error", 7000);
  },

  /* What you typed in the last moment, on every page. */
  saveAll() { return Promise.all(Object.values(this.pages).filter(p => p.saveNow).map(p => p.saveNow(false))); },

  updateRunning() {
    const running = Object.values(this.tools).filter(t => t.running);
    for (const b of document.querySelectorAll(".nav-item")) {
      const t = this.tools[b.dataset.page];
      b.classList.toggle("running", !!(t && t.running));
    }
    document.getElementById("status-dot").className = "dot" + (running.length ? " running" : "");
    document.getElementById("status-text").textContent = running.length ? "Running: " + running.map(t => t.name).join(", ") : "Idle";
    for (const p of Object.values(this.pages)) p.running && p.running();
  },

  // -- the keyboard focus while a tool runs -------------------------------------------------
  /* A tool may press Space or Enter while this window is in front. A button with the focus
     would take that as a click: the tool stopped itself. A text box would get the letters.
     So while a tool runs nothing has the focus; the code editor gets it back at the end. */
  letGo() {
    const a = document.activeElement;
    if (!a || a === document.body || a.closest(".dialog-back, .tour-back")) return;
    if (a.matches("textarea.ed-input")) this._focusWas = a;
    a.blur();
  },

  takeBack() {
    const a = this._focusWas;
    if (Object.values(this.tools).some(t => t.running)) return;
    this._focusWas = null;
    if (a && a.isConnected && a.offsetParent && document.activeElement === document.body) a.focus({preventScroll: true});
  },

  // -- start / stop any tool (Home switches) ----------------------------------------------
  async setRunning(id, value) {
    const page = this.pages[id];
    if (value && page && page.start) return page.start();
    const r = await this.call(value ? "tool_start" : "tool_stop", id);
    if (r && !r.ok && r.message) this.toast(r.message, "error", 6000);
    return r;
  },

  // -- look --------------------------------------------------------------------------------
  applyTheme(theme) {
    this.theme = theme;
    let mode = theme;
    const light = matchMedia("(prefers-color-scheme: light)");
    if (theme === "system") mode = light.matches ? "light" : "dark";
    if (!this._lightQuery) {          // "Same as Windows" follows Windows while AutoKit is open, too
      this._lightQuery = light;
      light.addEventListener("change", () => { if (this.theme === "system") this.applyTheme("system"); });
    }
    document.documentElement.dataset.theme = mode;
  },

  applyAccent(name) {
    document.documentElement.dataset.accent = name || "turquoise";
  },

  /* The list of the pages: icons and names, or only the icons. The button at the top left chooses.
     Without a choice ("") a narrow window shows only the icons; in a very narrow one there is
     never room for the names. */
  applyNav() {
    const tight = innerWidth < 760, root = document.documentElement;
    this.navSmall = navSmall(this.data.sidebar);
    const now = this.navSmall ? "small" : "full";
    if (this.hideTag) this.hideTag();
    if (root.dataset.nav !== now) {              // it glides there (app.css): the rules for that are on only for this moment
      root.toggleAttribute("data-nav-move", true);
      clearTimeout(this._navMove);
      this._navMove = setTimeout(() => root.toggleAttribute("data-nav-move", false), 400);
      root.dataset.nav = now;
    }
    const b = document.getElementById("nav-size");
    b.title = this.navSmall ? (tight ? "Make the window wider to see the names of the pages" : "Show the names of the pages") : "Show only the icons";
    b.setAttribute("aria-label", b.title);
    b.setAttribute("aria-expanded", !this.navSmall);
  },

  toggleNav() {
    if (innerWidth < 760) return this.toast("The window is too narrow for the names of the pages. Make it wider.", "info", 4000);
    this.data.sidebar = !this.navSmall ? "icons" : (innerWidth < 980 ? "names" : "");
    this.applyNav();
    this.call("set_setting", "ui.sidebar", this.data.sidebar);
  },

  saveCards(key, data) {
    this.data.cards[key] = data;
    this.call("set_setting", "cards." + key, data);
  },

  // -- closing: save what was typed in the last moment, then let Python close the window
  async prepareClose() {
    try {
      await Promise.all(Object.values(this.pages).filter(p => p.saveNow).map(p => p.saveNow(false)));
    } finally {
      this.call("close_now").catch(() => {});
    }
  },

  // -- the self-test (Edge app mode only, and only when started by selftest_web.py) ---------
  testEval(m) {
    if (!new URLSearchParams(location.search).get("test")) return;
    let value, error = null;
    try { value = (0, eval)(m.code); } catch (e) { error = String(e && e.stack || e); }
    Promise.resolve(value).then(v => this.call("test_result", m.id, v === undefined ? null : v, error),
                                e => this.call("test_result", m.id, null, String(e)));
  },

  // -- the status bar message ---------------------------------------------------------------
  toast(text, kind = "info", ms = 3500) {
    const box = document.getElementById("status-msg");
    box.textContent = text;
    box.className = kind;
    box.style.opacity = 1;
    clearTimeout(this._toast);
    this._toast = setTimeout(() => { box.style.opacity = 0; }, ms);
  },
};
window.bat = bat;

/* What happened to the .zip file of a backup (webapp/backup.py: delete_zip). */
const ZIP_WORDS = {bin: " The .zip file is in the recycle bin.", deleted: " The .zip file is deleted.", "not deleted": " The .zip file could not be deleted."};

// ------------------------------------------------------------------ connecting to Python
function connect() {
  // (the api is wrapped in {api}: a promise must never be resolved with the api object itself)
  const key = new URLSearchParams(location.search).get("k");
  if (location.protocol.startsWith("http") && key) return Promise.resolve({api: localServerApi(key)});
  return new Promise(resolve => {
    const ready = () => window.pywebview && window.pywebview.api && window.pywebview.api.init;
    if (ready()) return resolve({api: window.pywebview.api});
    const done = () => { if (ready()) resolve({api: window.pywebview.api}); };
    window.addEventListener("pywebviewready", done);
    // opened in a normal browser (to look at the design): a small pretend backend
    setTimeout(() => { if (!ready()) { bat.preview = true; resolve({api: previewApi()}); } }, 3000);
  });
}

/* Edge app mode: the page talks to Python over a private local connection (see
   webapp/server.py). Calls are POST /api/<name>; Python's events come as a stream. */
function localServerApi(key) {
  bat.http = true;
  const call = name => async (...args) => {
    const r = await fetch("/api/" + name, {method: "POST", headers: {"X-BAT-Key": key, "Content-Type": "application/json"},
                                          body: JSON.stringify(args)});
    const out = await r.json();
    if (!out.ok) throw new Error(out.error || "failed");
    return out.result;
  };
  const events = new EventSource("/events?k=" + encodeURIComponent(key));
  events.onmessage = e => bat.receive(JSON.parse(e.data));
  // the window is closing: save the code typed in the last moment (a beacon still gets out)
  window.addEventListener("pagehide", () => {
    for (const [id, page] of Object.entries(bat.pages)) {
      if (!page.collect || !bat.tools[id] || !bat.tools[id].runnable) continue;
      navigator.sendBeacon("/api/tool_save?k=" + encodeURIComponent(key),
                           new Blob([JSON.stringify([id, page.collect()])], {type: "application/json"}));
    }
  });
  return new Proxy({}, {get: (_, name) => name === "then" ? undefined : call(String(name))});
}

function previewApi() {
  const words = {keywords: ["if", "else", "end", "repeat", "while", "loop", "break", "continue", "stop", "and", "or", "not", "true", "false", "between", "contains"],
                 commands: ["leftclick", "rightclick", "movemouse", "wait", "random", "jitter", "log", "press", "type"], builtins: ["mouse", "screen"]};
  const tool = (id, name, stage, web, hotkey, summary) => ({id, name, stage, web, hotkey, summary, features: [], runnable: !["screeninfo", "imagelibrary"].includes(id), home: id !== "imagelibrary", available: stage <= 4, running: false});
  const finder = {actions: ["Press key", "Type text", "Move to found spot", "Move to X,Y", "Left click on spot", "Right click on spot",
    "Left click here", "Right click here", "Wait (ms)", "Beep"], needs_value: ["Move to X,Y", "Press key", "Type text", "Wait (ms)"],
    max_actions: 8, default_action: "Left click on spot", hints: {"Press key": "enter, f5, ctrl+shift+s", "Type text": "text to type", "Move to X,Y": "500,300", "Wait (ms)": "milliseconds"}};
  const ok = async () => true;
  return {
    init: async () => ({version: "2.0 dev (preview)", theme: "dark", accent: "turquoise", cards: {}, emergency: "Esc", screen: [1920, 1080],
      macro_words: words, macro: {code: "Count = 0\nrepeat 5:\n    LeftClick()\n    Wait(200)\nend\n", repeat: "Once", count: "10"},
      settings: {}, special_keys: ["shift", "ctrl", "alt", "space", "enter", "tab"], finder, finder_libs: true, monitors: [], pick_key: "F9",
      tools: [tool("autoclicker", "AutoClicker", 2, true, "F6", "Click on a timer, at the cursor or at fixed points."),
              tool("macro", "Macro", 4, true, "F4", "Write the steps as simple code and run them with one key."),
              tool("autopress", "AutoPress", 2, true, "F7", "Press keys or key combos on a timer."),
              tool("screenfinder", "Screen Finder", 3, true, "F3", "Find an image or a color on the screen."),
              tool("screeninfo", "Screen Info", 3, true, "", "See the mouse position and pixel color live."),
              tool("imagelibrary", "Image Library", 6, false, "", "Keep the pictures your macros look for.")]}),
    macro_check: async () => [], tool_save: async () => true, tool_start: async () => ({ok: true}), tool_stop: async () => ({ok: true}),
    set_setting: async () => true, page_ready: async () => true, page_error: async () => true,
    profile_list: async () => [], profile_save: async (t, n) => ({ok: true, name: n, list: [n]}), profile_load: async () => null,
    profile_delete: async () => [], emergency_stop: async () => true,
    macro_watch: ok, macro_pause: ok, macro_resume: ok, macro_step: ok, keys_watch: ok,
    keys_data: async () => ({groups: [{name: "Letters", keys: [{name: "a", label: "A", original: "A", custom: false, renamed: false,
      vk: 65, scan: 0, ext: false, game: false, blocked: false, hold: null}]}], combos: [], blocked_combos: [], game_all: false, count: 1}),
    keys_update: async () => ({ok: true}), keys_send_test: async () => ({ok: true, message: "Sent."}),
    detector_sounds: async () => [],
    page_shown: ok, pick_start: ok, pick_cancel: ok, overlay_pick: ok, key_capture: ok, key_capture_cancel: ok,
    key_check: async c => ({ok: true, combo: c}), copy_text: async () => ({ok: false, message: "preview"}),
    finder_image_save: async () => ({ok: false, message: "Not in the preview."}), finder_image_info: async () => ({ok: false, message: ""}),
  };
}

function reportError(err) {
  const text = (err && (err.stack || err.message)) || String(err);
  console.error(text);
  (window.__pageErrors = window.__pageErrors || []).push(text.slice(0, 500));
  try { bat.call("page_error", text); } catch (e) { /* nothing more we can do */ }
}
window.addEventListener("error", e => {
  if (String(e.message).startsWith("ResizeObserver loop")) return;     // the browser's note about layout, not an error
  reportError(e.error || e.message);
});
window.addEventListener("unhandledrejection", e => reportError(e.reason));

// ------------------------------------------------------------------ browser keys that must not work here
document.addEventListener("keydown", e => {
  const k = e.key;
  const fkey = /^F\d{1,2}$/.test(k);          // F5 reload, F7 caret browsing, F3 find...
  const ctrl = e.ctrlKey && !e.altKey && ["r", "p", "f", "g", "u", "j", "s", "+", "-", "=", "0"].includes(ctrlKeyOf(e));      // (Ctrl+S: the Macro page has its own)
  const nav = e.altKey && (k === "ArrowLeft" || k === "ArrowRight");
  if (fkey || ctrl || nav) e.preventDefault();
}, true);
document.addEventListener("wheel", e => { if (e.ctrlKey) e.preventDefault(); }, {passive: false});
document.addEventListener("contextmenu", e => { if (!e.target.closest("textarea, input")) e.preventDefault(); });
/* A right click in a text box. Edge's own window has its menu there; the window of pywebview has none, so this is one. */
document.addEventListener("contextmenu", e => {
  const box = e.target.closest("textarea, input");
  if (!box || bat.http || bat.preview || !window.pywebview || ["checkbox", "radio", "range", "color", "file"].includes(box.type)) return;
  e.preventDefault();
  box.focus({preventScroll: true});
  const some = box.selectionStart !== box.selectionEnd, text = () => box.value.slice(box.selectionStart, box.selectionEnd);
  const at = document.createElement("span");                // (the menu opens where the mouse is)
  at.style.cssText = `position:fixed;left:${e.clientX}px;top:${e.clientY}px;width:0;height:0`;
  document.body.append(at);
  const items = [...(some && !box.readOnly ? [{label: "Cut", value: "cut"}] : []), ...(some ? [{label: "Copy", value: "copy"}] : []),
                 ...(box.readOnly ? [] : [{label: "Paste", value: "paste"}]), {label: "Select all", value: "all"}];
  popMenu(at, items, async v => {
    box.focus({preventScroll: true});
    if (v === "all") return box.select();
    if (v === "paste") {
      const r = await bat.call("clipboard_text");
      if (!r.ok) return bat.toast(r.message, "error");
      if (r.text) document.execCommand("insertText", false, box.tagName === "INPUT" ? r.text.replace(/[\r\n]+/g, " ") : r.text.replace(/\r\n?/g, "\n"));
      return;
    }
    const r = await bat.call("copy_text", text(), true);
    if (!r.ok) return bat.toast(r.message, "error");
    if (v === "cut") document.execCommand("delete");
  }).classList.add("text-menu");
  at.remove();
}, true);
document.addEventListener("dragover", e => e.preventDefault());
document.addEventListener("drop", e => e.preventDefault());

// ------------------------------------------------------------------ parts of a tool page
class RunBar {
  constructor(tool, onToggle) {
    this.tool = tool;
    this.el = el(`<div class="runbar"><div class="status"><i class="dot"></i><span>Ready</span></div>
      <button class="btn btn-big btn-primary"></button></div>`);
    this.statusEl = this.el.querySelector(".status");
    this.textEl = this.el.querySelector(".status span");
    this.dot = this.el.querySelector(".dot");
    this.button = this.el.querySelector("button");
    this.button.addEventListener("click", e => {
      this.button.blur();
      if (this.on && e.detail === 0) return;      // a Space or Enter key (maybe the tool's own) never stops it
      onToggle(e);
    });
    this.setRunning(false);
  }
  setRunning(on) {
    this.on = on;
    const key = this.tool.hotkey ? `  (${this.tool.hotkey})` : "";
    this.button.textContent = (on ? "Stop" : "Start") + key;
    this.button.className = "btn btn-big " + (on ? "btn-danger" : "btn-primary");
  }
  setStatus(text, kind = "info") {
    this.textEl.textContent = text;
    this.textEl.title = text;
    this.statusEl.className = "status " + kind;
    this.dot.className = "dot " + (kind === "info" ? "" : kind);
  }
}

function pageShell(id, title, subtitle, {runbar = null, scroll = true} = {}) {
  const p = el(`<section class="page" data-page="${id}">
    <div class="page-head"><div class="page-title"><h1>${esc(title)}</h1><p>${esc(subtitle)}</p></div></div>
    <div class="page-body ${scroll ? "scroll" : ""}"></div></section>`);
  if (runbar) p.querySelector(".page-head").appendChild(runbar.el);
  return {el: p, body: p.querySelector(".page-body")};
}

function card(title, extra = "") {
  return el(`<div class="card"><div class="card-title"><span>${esc(title)}</span>${extra}</div></div>`);
}

class ProfileCard {
  constructor(toolId, collect, apply) {
    this.toolId = toolId; this.collect = collect; this.apply = apply;
    this.el = card("Profiles");
    this.el.dataset.minw = 260;
    this.select = el('<select class="input" style="width:100%;max-width:280px"></select>');
    const buttons = el('<div class="row" style="margin-top:10px"><button class="btn save" title="Saves the settings as a profile here in AutoKit">Save</button><button class="btn saveas" title="Saves them as a file where you want (and as a profile here)">Save as...</button>' +
      '<button class="btn again" title="Load the chosen profile again (undo what you changed since)">Load again</button><button class="btn del">Delete</button></div>');
    const files = el('<div class="row profile-files"><button class="btn btn-sm out" title="Send these settings as one file, with their pictures and sounds, with an app of this PC (WhatsApp, mail ...): Windows\' Share window opens">Share...</button>' +
      '<button class="btn btn-sm copyfile" title="Copies these settings as one file. Press Ctrl+V in a chat (Discord, WhatsApp, a mail ...) to send it.">Copy file</button>' +
      '<button class="btn btn-sm in" title="Open a file that somebody shared. You can also drop it on this window, or double-click it in its folder.">Import...</button></div>');
    files.querySelector(".out").onclick = () => this.send("out");
    files.querySelector(".copyfile").onclick = () => this.send("copyFile");
    files.querySelector(".in").onclick = () => share.choose();
    this.el.append(this.select, buttons, files);
    this.select.addEventListener("change", () => this.load());
    buttons.querySelector(".save").onclick = () => this.save();
    buttons.querySelector(".saveas").onclick = () => this.saveAs();
    this.againBtn = buttons.querySelector(".again");
    this.againBtn.onclick = () => this.load();
    buttons.querySelector(".del").onclick = () => this.remove();
    this.refresh();
  }
  async refresh(selected = "") {
    const names = this.names = await bat.call("profile_list", this.toolId);
    this.select.replaceChildren(el('<option value="">(none)</option>'), ...names.map(n => el(`<option>${esc(n)}</option>`)));
    this.select.value = names.includes(selected) ? selected : "";
    this.againBtn.style.display = this.select.value ? "" : "none";
  }
  async load() {
    const name = this.select.value;
    this.againBtn.style.display = name ? "" : "none";
    if (!name) return;
    const data = await bat.call("profile_load", this.toolId, name);
    if (data) { this.apply(data); bat.toast(`Loaded profile "${name}".`, "ok"); }
  }
  async save() {
    let name = this.select.value;
    if (!name) {
      name = await dialog("Save the settings as a profile", {input: this.nameNow ? this.nameNow() : "", okText: "Save"});
      if (!name) return;
      const same = this.listed(name);
      if (same && !await dialog(`There is already a profile "${same}". Replace it?`, {okText: "Replace", danger: true})) return;
      if (same) name = same;
    }
    const r = await bat.call("profile_save", this.toolId, name, this.collect());
    if (!r.ok) return bat.toast(r.message, "error");
    await this.refresh(r.name);
    bat.toast(`Saved profile "${r.name}".`, "ok");
  }
  listed(name) { return (this.names || []).find(n => n.toLowerCase() === name.toLowerCase()); }      // (Windows: one file for both)
  get name() { return this.select.value || (this.nameNow ? this.nameNow() : "") || `My ${bat.tools[this.toolId].name}`; }

  /* Save as: a file where you want. The same settings are in the list here then, too. */
  async saveAs() {
    const data = this.collect(), r = await share.saveAs(this.toolId, this.name, data);
    if (!r) return;
    const same = this.listed(r.name);
    let here = null;
    if (!same || same === this.select.value || await dialog(`Saved ${r.file}. There is also a profile "${same}" here in AutoKit. Replace it with these settings?`, {okText: "Replace", danger: true}))
      here = await bat.call("profile_save", this.toolId, same || r.name, data);
    if (here && here.ok) await this.refresh(here.name);
    bat.toast(`Saved ${r.file} ${r.where}` + (here && here.ok ? ", and as a profile here." : "."), "ok", 6000);
  }
  async send(how) { await share[how](this.toolId, this.name, this.collect()); }
  async remove() {
    const name = this.select.value;
    if (!name) return bat.toast("Choose a profile first.", "info");
    if (!await dialog(`Delete the profile "${name}"?`, {okText: "Delete", danger: true})) return;
    await bat.call("profile_delete", this.toolId, name);
    await this.refresh();
    bat.toast(`Deleted profile "${name}".`, "ok");
  }
}

// ------------------------------------------------------------------ Home
/* A text with the app's keys in it, like "Pick spot ({pick})": it follows Settings > Hotkeys. */
/* 45 s, 12 min, 3 h 20 min */
function fmtSpan(sec) {
  sec = Math.round(sec || 0);
  if (sec < 60) return `${sec} s`;
  const m = Math.round(sec / 60);
  if (m < 60) return `${m} min`;
  return `${Math.floor(m / 60)} h` + (m % 60 ? ` ${m % 60} min` : "");
}

/* 14:05 (today), Yesterday 14:05, Nov 28 14:05 */
function fmtWhen(t, now) {
  if (!t) return "never";
  const d = new Date(t * 1000), n = new Date((now || Date.now() / 1000) * 1000);
  const hm = d.toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"});
  const day = x => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(n) - day(d)) / 86400000);
  if (diff === 0) return hm;
  if (diff === 1) return "Yesterday " + hm;
  return d.toLocaleDateString("en-US", {month: "short", day: "numeric"}) + " " + hm;
}

const NO_KEY = "no key";                 // what Python calls a hotkey that the user cleared

function keyText(tpl) {
  const d = bat.data;
  return tpl.replace(/\{pick\}/g, d.pick_key).replace(/\{record\}/g, d.record_key).replace(/\{pause\}/g, d.pause_key || "F10")
    .replace(/\{emergency\}/g, d.emergency).replace(/\{tool:(\w+)\}/g, (_, id) => (bat.tools[id] && bat.tools[id].hotkey) || "");
}

/* none: what to say instead when the text's hotkey has no key ("press no key" helps nobody). */
function keyLabel(node, tpl, none) {
  node.dataset.keytext = tpl;
  if (none) node.dataset.nokeytext = none;
  node.textContent = labelText(node);
  return node;
}

function labelText(node) {
  const {keytext, nokeytext} = node.dataset, d = bat.data;
  const keys = {pick: d.pick_key, record: d.record_key, pause: d.pause_key};
  const none = m => (m[1] ? !(bat.tools[m[1]] || {}).hotkey : keys[m[0].slice(1, -1)] === NO_KEY);
  const cleared = nokeytext !== undefined && [...keytext.matchAll(/\{(?:tool:(\w+)|\w+)\}/g)].some(none);
  return keyText(cleared ? nokeytext : keytext);
}

/* Picking a spot needs its key. True = it has none now, and a message says where to choose one. */
function noPickKey() {
  if (bat.data.pick_key !== NO_KEY) return false;
  bat.toast('First choose a key for "Pick a spot" in Settings > Hotkeys.', "error", 6000);
  return true;
}

function refreshKeyTexts() {
  for (const n of document.querySelectorAll("[data-keytext]")) {
    if (!n.classList.contains("waiting")) n.textContent = labelText(n);
  }
}

/* The first-run tour: a few steps that point at the main parts of the app. */
class Tour {
  constructor() {
    this.steps = [
      {title: "Welcome to AutoKit", text: "It clicks, presses keys, watches the screen and runs macros for you. A short tour: 8 steps. (Esc or Skip ends it.)"},
      {sel: "#nav-tools", title: "Your tools", text: "Each tool has its own page. Start one with its big button, or with its hotkey from any window, games too. The small button above them shows only the icons, or the names too."},
      {sel: '.nav-item[data-page="home"]', title: "Home", text: "Everything at a glance: what runs, a switch for every tool, your stats and the last runs."},
      {sel: '.nav-item[data-page="macro"]', title: "Macro", text: "Drag blocks, or write simple code. Or record the steps ({record}), or start from a ready example (the Examples button)."},
      {sel: '.nav-item[data-page="detector"]', title: "Detector", text: "When something happens - a picture, a sound, a window, a key, a time - it does what you choose."},
      {sel: '.nav-item[data-page="timing"]', title: "Timing", text: "A stopwatch, a timer, and overlays that stay on top of games."},
      {sel: "#hint", title: "Stop everything", text: "{emergency} stops every tool at once, from any window."},
      {sel: '.nav-item[data-page="settings"]', title: "Settings", text: "Change any hotkey, name your keys, choose the theme and colors, save a backup. You can see this tour again there."},
    ];
    this.i = 0;
  }

  start() {
    if (document.querySelector(".tour-back")) return;
    this.back = el(`<div class="tour-back"><div class="tour-spot"></div><div class="tour-box"><div class="tour-step"></div><h3></h3><p></p>
      <div class="row"><button class="btn skip">Skip</button><span class="grow"></span><button class="btn prev">Back</button>
      <button class="btn btn-primary next">Next</button></div></div></div>`);
    this.spot = this.back.querySelector(".tour-spot");
    this.box = this.back.querySelector(".tour-box");
    this.back.querySelector(".skip").onclick = () => this.end();
    this.back.querySelector(".prev").onclick = () => this.go(this.i - 1);
    this.back.querySelector(".next").onclick = () => this.go(this.i + 1);
    this.onKey = e => {
      if (e.key === "Escape") this.end();
      else if (e.key === "Enter" || e.key === "ArrowRight") this.go(this.i + 1);
      else if (e.key === "ArrowLeft") this.go(this.i - 1);
      else return;
      e.preventDefault();
    };
    document.addEventListener("keydown", this.onKey, true);
    this.onResize = () => this.go(this.i);
    window.addEventListener("resize", this.onResize);
    document.body.appendChild(this.back);
    this.go(0);
  }

  go(i) {
    if (i >= this.steps.length) return this.end();
    this.i = Math.max(0, i);
    const st = this.steps[this.i];
    this.box.querySelector(".tour-step").textContent = `${this.i + 1} of ${this.steps.length}`;
    this.box.querySelector("h3").textContent = st.title;
    this.box.querySelector("p").textContent = keyText(st.text);
    this.back.querySelector(".prev").style.visibility = this.i ? "" : "hidden";
    this.back.querySelector(".next").textContent = this.i === this.steps.length - 1 ? "Done" : "Next";
    const target = st.sel && document.querySelector(st.sel);
    const W = innerWidth, H = innerHeight, bw = Math.min(340, W - 32);
    this.box.style.width = bw + "px";
    if (!target) {               // no target: the box in the middle, everything dimmed
      Object.assign(this.spot.style, {left: W / 2 + "px", top: H / 2 + "px", width: "0px", height: "0px"});
      const bh = this.box.offsetHeight;
      Object.assign(this.box.style, {left: (W - bw) / 2 + "px", top: Math.max(16, (H - bh) / 2) + "px"});
      return;
    }
    const r = target.getBoundingClientRect(), pad = 6;
    Object.assign(this.spot.style, {left: r.left - pad + "px", top: r.top - pad + "px", width: r.width + 2 * pad + "px", height: r.height + 2 * pad + "px"});
    const bh = this.box.offsetHeight;
    let left = r.right + 18, top = r.top;
    if (left + bw > W - 16) { left = Math.max(16, Math.min(r.left, W - bw - 16)); top = r.top - bh - 18 >= 16 ? r.top - bh - 18 : r.bottom + 18; }
    top = Math.max(16, Math.min(top, H - bh - 16));
    Object.assign(this.box.style, {left: left + "px", top: top + "px"});
  }

  end() {
    document.removeEventListener("keydown", this.onKey, true);
    window.removeEventListener("resize", this.onResize);
    this.back.remove();
    if (bat.data.tour) bat.call("set_setting", "ui.tour_done", true);
    bat.data.tour = false;
  }
}

class HomePage {
  constructor() {
    const {el: page, body} = pageShell("home", "Home", "Start, stop and tune every tool from one place.");
    this.el = page;
    const run = el(`<div class="card home-run"><i class="dot"></i><div class="grow"><h3>Nothing is running</h3>
      <div class="hint">Start a tool here or with its hotkey.</div></div><button class="btn">Stop all</button></div>`);
    run.querySelector("button").onclick = () => bat.call("emergency_stop");
    this.run = run;
    this.cards = {};
    const cards = Object.values(bat.tools).filter(t => t.home).map(t => this.toolCard(t));
    const rows = [];
    for (let i = 0; i < cards.length; i += 2) rows.push(cards[i + 1] ? {h: [cards[i], cards[i + 1]]} : cards[i]);
    // -- history and stats
    this.statsCard = card("Your stats", '<span class="grow"></span><button class="btn btn-sm clear" title="Start counting from 0 again">Clear</button>');
    this.statsCard.dataset.minw = 340;
    this.statsCard.querySelector(".clear").onclick = async () => {
      if (!await dialog("Clear the stats and the list of recent runs? (Start counting from 0.)", {okText: "Clear", danger: true})) return;
      bat.data.stats = await bat.call("stats_clear");
      this.renderStats();
    };
    this.statsBody = el('<div class="stats"></div>');
    this.statsCard.append(this.statsBody);
    this.recentCard = card("Recent runs");
    this.recentCard.dataset.minw = 300;
    this.recentBody = el('<div class="recent"></div>');
    this.recentCard.append(this.recentBody);
    this.chart = new DayChart();
    this.board = new Board("home", {v: [run, ...rows, {h: [this.statsCard, this.recentCard]}, this.chart.el]}, {saved: bat.data.cards.home, onSave: (k, d) => bat.saveCards(k, d)});
    body.append(this.board.el);
    this.running();
    this.renderStats();
  }

  toolCard(t) {
    const where = !t.available ? `<span class="chip">Ready in Stage ${t.stage}</span>` : "";
    const c = el(`<div class="card tool-card"><div class="tool-head"><div class="tool-icon">${icon(t.id)}</div>
      <div class="tool-name">${esc(t.name)}</div><div class="tool-state"><i class="dot"></i><span></span></div></div>
      <div class="tool-desc">${esc(t.summary)}</div>
      <div class="tool-foot">${t.runnable ? `<span class="chip hk-chip" data-keytext="{tool:${t.id}}">${esc(t.hotkey)}</span>` : ""}${where}<span class="grow"></span>
      ${t.runnable && t.web ? '<label class="switch"><input type="checkbox"><i></i></label>' : ""}</div></div>`);
    c.dataset.minw = 260;
    c.addEventListener("click", e => { if (!e.target.closest(".switch")) bat.show(t.id); });
    const box = c.querySelector(".switch input");
    if (box) box.addEventListener("change", () => bat.setRunning(t.id, box.checked));
    this.cards[t.id] = c;
    return c;
  }
  renderStats() {
    const st = bat.data.stats;
    if (!st) return;
    const n = v => Number(v || 0).toLocaleString("en-US");
    const head = el('<div class="st-row st-head"><span>Tool</span><span>Today</span><span>In all</span><span>Time</span></div>');
    const rows = st.rows.map(r => {
      const t = bat.tools[r.tool] || {name: r.tool};
      const unit = (c) => `${n(c)} ${c === 1 ? r.one : r.many}`;
      const row = el(`<div class="st-row"><span class="st-tool">${icon(r.tool)}${esc(t.name)}</span><span>${r.today_runs ? unit(r.today) : "-"}</span>
        <span>${r.runs ? unit(r.count) : "-"}</span><span>${r.runs ? esc(fmtSpan(r.seconds)) : "-"}</span></div>`);
      row.title = r.runs ? `${n(r.runs)} start${r.runs === 1 ? "" : "s"} in all; last used ${fmtWhen(r.last, st.now)}` : "Not used yet";
      return row;
    });
    const since = st.since ? `Counting since ${fmtWhen(st.since, st.now)}.` : "";
    this.statsBody.replaceChildren(head, ...rows, hintEl(since));
    this.chart.render(st);
    if (!st.recent.length) { this.recentBody.replaceChildren(hintEl("Nothing yet: what each tool did shows up here.")); return; }
    this.recentBody.replaceChildren(...st.recent.map(r => {
      const t = bat.tools[r.tool] || {name: r.tool};
      return el(`<div class="rc-row ${esc(r.kind)}"><span class="rc-when">${esc(fmtWhen(r.t, st.now))}</span><span class="rc-tool">${icon(r.tool)}${esc(t.name)}</span>
        <span class="rc-text" title="${esc(r.text)}">${esc(r.text)}</span><span class="rc-dur">${esc(fmtSpan(r.seconds))}</span></div>`);
    }));
  }

  show() { for (const id of Object.keys(this.cards)) this.live(id); }

  /* While a tool runs, its card says what it is doing right now. */
  live(id) {
    const c = this.cards[id], t = bat.tools[id];
    if (!c || !t) return;
    let on = !!t.running, text = on && t.live ? t.live.text : "";
    if (id === "timing") {
      const s = bat.data.timing || {}, sw = s.sw && s.sw.running, tm = s.timer && s.timer.running;
      on = !!(sw || tm);
      text = sw && tm ? "The stopwatch and the timer are running." : sw ? "The stopwatch is running." : tm ? "The timer is running." : "";
    }
    const desc = c.querySelector(".tool-desc");
    desc.textContent = text || t.summary;
    desc.title = text;
    desc.classList.toggle("live", !!text);
    c.querySelector(".tool-state span").textContent = on ? "Running" : (t.available ? "Idle" : "Planned");
    c.querySelector(".tool-state .dot").className = "dot" + (on ? " running" : "");
  }

  running() {
    const list = Object.values(bat.tools).filter(t => t.running);
    this.run.querySelector("h3").textContent = list.length ? "Running: " + list.map(t => t.name).join(", ") : "Nothing is running";
    this.run.querySelector(".hint").textContent = list.length ? `Press ${bat.data.emergency} or "Stop all" to stop everything.` : "Start a tool here or with its hotkey.";
    this.run.querySelector(".dot").className = "dot" + (list.length ? " running" : "");
    for (const [id, c] of Object.entries(this.cards)) {
      const box = c.querySelector(".switch input");
      if (box) box.checked = !!bat.tools[id].running;
      this.live(id);
    }
  }
}

// ------------------------------------------------------------------ tools not moved yet
class PlaceholderPage {
  constructor(t) {
    const {el: page, body} = pageShell(t.id, t.name, t.summary);
    this.el = page;
    const msg = `${esc(t.name)} is planned for Stage ${t.stage}.`;
    const c = card("Planned");
    c.append(el(`<p class="dim" style="margin:0 0 6px;line-height:1.5">${msg}</p>`));
    if (t.features && t.features.length) {
      c.append(el(`<ul class="features">${t.features.map(f => `<li>${esc(f)}</li>`).join("")}</ul>`));
    }
    body.appendChild(new Board(t.id, {v: [c]}, {saved: bat.data.cards[t.id], onSave: (k, d) => bat.saveCards(k, d)}).el);
  }
}

// ------------------------------------------------------------------ Settings
/* Games where AutoKit stays off (webapp/guard.py): the names the user puts here. */
class GamesCard {
  constructor() {
    this.el = card("Games where AutoKit stays off");
    this.names = (bat.data.blocked_games || []).slice();
    const name = windowField("", null, {placeholder: "Fortnite", width: 170});
    name.querySelector("input").title = "The name of the game, like in the title of its window";
    const add = el('<button class="btn">Add</button>');
    const put = async () => {
      const text = name.get();
      if (!text) return name.querySelector("input").focus();
      if (await this.set([...this.names, text])) name.set("");
    };
    add.onclick = put;
    name.querySelector("input").addEventListener("keydown", e => { if (e.key === "Enter") put(); });
    const row = el('<div class="row" style="margin-top:10px"></div>');
    row.append(name, add);
    this.list = el('<div class="chips games" style="margin-top:10px"></div>');
    this.el.append(hintEl("Some games do not allow macros and can ban your account for them. Put such a game on this list: while its window is in front, no tool starts, and the tools that run stop at once."),
      row, this.list);
    this.render();
  }

  async set(names) {
    const r = await bat.call("games_set", names);
    if (!r.ok) { bat.toast(r.message, "warn", 5000); return false; }
    this.names = bat.data.blocked_games = r.games;
    this.render();
    return true;
  }

  render() {
    this.list.replaceChildren(...this.names.map((g, i) => {
      const chip = el(`<span class="keychip"><span>${esc(g)}</span><button class="icon-btn" title="Take it off the list">✕</button></span>`);
      chip.querySelector("button").onclick = () => this.set(this.names.filter((_, k) => k !== i));
      return chip;
    }));
    if (!this.names.length) this.list.append(hintEl("No games yet."));
  }
}

class SettingsPage {
  constructor() {
    const {el: page, body} = pageShell("settings", "Settings", "How AutoKit looks and works.");
    this.el = page;
    this.scroller = body;
    const look = card("Appearance");
    const themes = [["dark", "Dark"], ["midnight", "Midnight"], ["nord", "Nord"], ["light", "Light"], ["sand", "Sand"], ["system", "Same as Windows"]];
    const row1 = el('<div><div class="label">Theme</div><div class="hint">How the whole app looks. "Same as Windows" follows Windows\' dark or light mode.</div><div class="themes"></div></div>');
    const mini = t => `<div class="tt-half" data-theme="${t}"><span class="tt-side"></span><span class="tt-main"><span class="tt-card"><span class="tt-dot"></span><span class="tt-line"></span></span><span class="tt-card"><span class="tt-line"></span></span></span></div>`;
    for (const [id, name] of themes) {
      const tile = el(`<button class="theme-tile" data-pick="${id}"><div class="tt-prev">${id === "system" ? mini("dark") + mini("light") : mini(id)}</div><span class="tt-name">${esc(name)}</span></button>`);
      tile.classList.toggle("on", id === (bat.theme || "dark"));
      tile.onclick = () => {
        bat.applyTheme(id); bat.call("set_setting", "appearance.theme", id);
        for (const x of row1.querySelectorAll(".theme-tile")) x.classList.toggle("on", x === tile);
      };
      row1.querySelector(".themes").appendChild(tile);
    }
    const row2 = el('<div class="set-row"><div class="grow"><div class="label">Accent color</div><div class="hint">Marks what is active or running.</div></div><div class="swatches"></div></div>');
    const colors = {turquoise: "#14B8A6", blue: "#3B82F6", purple: "#8B5CF6", green: "#22C55E", orange: "#F59E0B", pink: "#EC4899", red: "#EF4444"};
    for (const [name, color] of Object.entries(colors)) {
      const b = el(`<button class="swatch" title="${name}" style="background:${color}"></button>`);
      b.classList.toggle("on", name === (bat.data.accent || "turquoise"));
      b.onclick = () => {
        bat.applyAccent(name); bat.call("set_setting", "appearance.accent", name);
        for (const s of row2.querySelectorAll(".swatch")) s.classList.toggle("on", s === b);
      };
      row2.querySelector(".swatches").appendChild(b);
    }
    const trayRow = switchRow("Icon in the taskbar corner (tray): a click shows this window, a right-click starts and stops the tools",
      bat.data.tray !== false, on => { bat.data.tray = on; bat.call("set_setting", "ui.tray", on); });
    trayRow.classList.add("tray-row");
    look.append(row1, row2);
    // -- AutoKit and Windows
    const win = card("Start and sounds"), st = bat.data.start_with_windows || {};
    this.startRow = switchRow("Start with Windows", st.on, async on => {
      const r = await bat.call("start_with_windows", on);
      bat.data.start_with_windows = r;
      this.startRow.set(r.on);
      bat.toast(!r.ok ? r.message : r.on ? "AutoKit starts with Windows now." : "AutoKit does not start with Windows any more.", r.ok ? "ok" : "error", 5000);
    });
    this.startRow.classList.add("start-row");
    if (!st.can) { this.startRow.querySelector("input").disabled = true; this.startRow.classList.add("off"); }
    const soundRow = switchRow("A short sound when a tool starts and when it stops", bat.data.sounds, on => { bat.data.sounds = on; bat.call("set_setting", "ui.sounds", on); });
    soundRow.classList.add("sound-row");
    win.append(this.startRow, hintEl(st.can ? "It then waits as the small icon next to the clock: the hotkeys work at once, and a click on the icon opens this window. (The X of the window still closes AutoKit completely.)"
      : "Only the installed AutoKit can do this, not the one that runs with Python."), trayRow, soundRow, hintEl("Good for games in full screen, where you cannot see if your hotkey worked."));
    const cards = card("Cards");
    const row3 = el('<div class="set-row"><div class="grow"><div class="label">Card sizes</div><div class="hint">Drag the gap between two cards to resize them, or a corner to resize both ways. Double-click a gap to reset it.</div></div><button class="btn">Reset all pages</button></div>');
    row3.querySelector("button").onclick = async () => {
      if (!await dialog("Put every card on every page back to its default size?", {okText: "Reset"})) return;
      for (const p of Object.values(bat.pages)) p.board && p.board.resetAll();
      for (const key of Object.keys(bat.data.cards)) bat.saveCards(key, {});
      bat.toast("All card sizes are back to the default.", "ok");
    };
    cards.append(row3);
    this.keys = new KeysCard();
    this.hotkeys = new HotkeysCard();
    const mons = bat.data.monitors || [];
    const screensCard = card("Screens");
    const where = {"main": "The main screen", "all": "All screens"};
    const srow = el(`<div class="set-row"><div class="grow"><div class="label">"The whole screen" is</div><div class="hint">Where Screen Finder, the Detector and the macro commands look when no area is chosen.
      ${mons.length > 1 ? `You have ${mons.length} screens; all of them is a little slower to search.` : "You have one screen, so both are the same."}</div></div></div>`);
    srow.appendChild(seg(Object.values(where), where[bat.data.whole_screen] || where.main, v => {
      const key = v === where.all ? "all" : "main";
      bat.data.whole_screen = key; bat.call("set_setting", "ui.whole_screen", key);
    }));
    screensCard.append(srow, hintEl(mons.length ? mons.map((m, i) => `Screen ${i + 1}${m.primary ? " (main)" : ""}: ${m.right - m.left} x ${m.bottom - m.top} at (${m.left}, ${m.top}), ${Math.round(m.scale * 100)}%`).join("  ·  ") : ""));
    const about = card("About");
    const ab = bat.data.about || {};
    about.append(el(`<div class="about-text hint" style="line-height:1.6"><b class="about-name">AutoKit ${esc(bat.data.version)}</b><br>
      <span class="about-by">Made by ${esc(ab.author || "")}</span> &middot; <a href="#" class="about-link" data-place="project">${esc((ab.project || "").replace(/^https:\/\//, ""))}</a><br>
      <span class="about-license">Free to use, share and change for non-commercial use, with credit (<a href="#" class="about-link" data-place="license">${esc(ab.license || "")}</a>).
      Selling it, or an app made from it, needs the author's permission.</span><br>
      This window is drawn by Microsoft Edge (the Chromium engine), in its app mode.<br>
      Your settings, profiles, pictures and stats are in: <span class="about-data">${esc(ab.data_dir || "")}</span></div>`));
    for (const a of about.querySelectorAll(".about-link")) a.onclick = e => { e.preventDefault(); bat.call("open_place", a.dataset.place); };
    const aboutRow = el('<div class="about-btns" style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px"></div>');
    const tourBtn = el('<button class="btn">Show the tour again</button>');
    tourBtn.onclick = () => { bat.show("home"); setTimeout(() => new Tour().start(), 200); };
    const dataBtn = el('<button class="btn open-data">Open the data folder</button>');
    dataBtn.onclick = () => bat.call("open_place", "data");
    const askBtn = el('<button class="btn ask-new">Is there a new version?</button>');
    askBtn.onclick = () => bat.call("update_ask");
    const goneBtn = el('<button class="btn uninstall" title="Opens a small window. It asks if you want to save something first.">Uninstall AutoKit...</button>');
    goneBtn.onclick = () => this.uninstall().catch(reportError);
    aboutRow.append(tourBtn, dataBtn, askBtn, goneBtn);
    const news = switchRow("Tell me when a new version is out (AutoKit asks GitHub once a day; it sends nothing about you, and it downloads nothing by itself)",
      (bat.data.update || {}).on !== false, async on => { bat.data.update = await bat.call("update_set", on); bat.renderNews(); });
    news.classList.add("news-row");
    about.append(aboutRow, news);
    // -- backups
    const backup = card("Backup");
    const row = (name, label, hint, text, act) => {
      const r = el(`<div class="set-row ${name}"><div class="grow"><div class="label">${label}</div><div class="hint">${hint}</div></div><button class="btn">${text}</button></div>`);
      const b = r.querySelector("button");
      b.onclick = () => { b.disabled = true; act().catch(reportError).finally(() => { b.disabled = false; }); };
      return r;
    };
    backup.append(row("save", "Save a backup", "Everything in one .zip file: your settings, macros, profiles, pictures and statistics.", "Save a backup...", () => this.saveBackup()),
      row("load", "Load a backup", "Puts everything from such a file back, also on another PC. You can let AutoKit delete the .zip file after it.", "Load a backup...", () => this.loadBackup()));
    if (bat.data.undo_until) {
      const d = new Date(bat.data.undo_until * 1000), day = d.toDateString() === new Date().toDateString() ? "today" : "tomorrow";
      backup.append(row("undo", "Undo the last backup", `What was in AutoKit before it comes back. This is here until ${day}, ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}.`,
        "Undo...", () => bat.undoBackup()));
    }
    this.games = new GamesCard();
    this.board = new Board("settings", {v: [{h: [{v: [look, win]}, {v: [cards, screensCard, this.games.el]}]}, this.hotkeys.el, this.keys.el, backup, about]},
      {saved: bat.data.cards.settings, onSave: (k, d) => bat.saveCards(k, d)});
    body.appendChild(this.board.el);
    // -- the links at the top
    const links = el('<nav class="jump" aria-label="Parts of this page"></nav>');
    for (const [name, where] of [["Appearance", look], ["Start and sounds", win], ["Hotkeys", this.hotkeys.el], ["Keys", this.keys.el], ["Backup", backup], ["About", about]]) {
      const b = el(`<button class="btn btn-sm">${esc(name)}</button>`);
      b.onclick = () => this.jump(where);
      links.append(b);
    }
    page.querySelector(".page-head").append(links);
  }

  /* Glides to a card and lets it light up for a moment. */
  jump(where) {
    const box = this.scroller, from = box.scrollTop, t0 = performance.now();
    const to = Math.min(box.scrollHeight - box.clientHeight, Math.max(0, from + where.getBoundingClientRect().top - box.getBoundingClientRect().top - 8));
    const time = matchMedia("(prefers-reduced-motion: reduce)").matches || document.hidden ? 0 : 260;
    const step = now => {
      const part = time ? Math.min(1, (now - t0) / time) : 1;
      box.scrollTop = from + (to - from) * (1 - (1 - part) ** 3);
      if (part < 1) requestAnimationFrame(step);
    };
    time ? requestAnimationFrame(step) : step(t0);
    where.classList.remove("lit");
    where.getBoundingClientRect();
    where.classList.add("lit");
    setTimeout(() => where.classList.remove("lit"), 1200);
  }

  async saveBackup() {
    await bat.saveAll();
    const r = await bat.call("backup_save");
    if (r.ok) bat.toast(`Saved: ${r.name} (${r.words}).`, "ok", 9000);
    else if (!r.cancelled) bat.toast(r.message, "error", 9000);
  }

  async loadBackup() {
    await bat.saveAll();
    const f = await bat.call("backup_open");
    if (!f.ok) return f.cancelled ? null : bat.toast(f.message, "error", 9000);
    const size = f.size > 99999 ? `${(f.size / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(f.size / 1000))} KB`;
    const from = f.day ? `saved on ${f.day}${f.version ? " with AutoKit " + f.version : ""}, ${size}` : size;
    const a = await factsDialog(f.all ? "Load this backup?" : "Add what is in this backup?", [
      {head: "The file", lines: [`${f.name} (${from})`]},
      {head: "In it", lines: [f.words[0].toUpperCase() + f.words.slice(1)]},
      ...(f.newer ? [{head: "Good to know", kind: "warn", lines: [`This file is from a newer AutoKit (${f.version}). Better update AutoKit first.`]}] : []),
      f.all ? {head: "What happens", kind: "warn", lines: [f.now ? `It replaces everything that is in AutoKit now: ${f.now}.` : "It replaces everything that is in AutoKit now.",
        "AutoKit closes and opens again. For one day you can undo it."]}
        : {head: "What happens", lines: ["This backup has only macros and profiles. They are added to what you have, and nothing is replaced."]}],
      [{label: "Cancel", value: null}, {label: f.all ? "Load it" : "Add them", value: true, primary: true}], {check: f.bin ? "Then delete the .zip file (it goes to the recycle bin)" : "Then delete the .zip file (for good: its drive has no recycle bin)"});
    if (!a || !a.value) return;
    bat.toast("Loading the backup...", "info", 20000);
    const r = await bat.call("backup_load", a.checked);
    if (!r.ok) return bat.toast(r.message, "error", 9000);
    if (r.again) return bat.toast("AutoKit opens again in a moment...", "info", 20000);
    bat.toast(`Added: ${r.count} ${r.count === 1 ? "file" : "files"}.${r.problems.length ? " Not added: " + r.problems.join(", ") + "." : ""}${ZIP_WORDS[r.zip] || ""}`,
      r.problems.length ? "warn" : "ok", 9000);
  }

  /* The uninstall window is a program of its own (it can delete AutoKit, AutoKit cannot delete itself). */
  async uninstall() {
    await bat.saveAll();
    const r = await bat.call("uninstall");
    if (r.ok) return bat.toast("The uninstall window opens...", "info", 5000);
    if (r.message) return bat.toast(r.message, "error", 7000);
    const go = await factsDialog("Uninstall AutoKit", [
      {head: "This AutoKit is not installed", lines: ["It runs from its source files (with Python), so Windows does not know it as an app."]},
      {head: "How to remove it", lines: ["Close AutoKit and delete its folder: " + r.folder, r.data.startsWith(r.folder) ? "Your settings and profiles are in that folder too (data)." : "Your settings and profiles are in: " + r.data]}],
      [{label: "Open the data folder", value: "data"}, {label: "OK", value: null, primary: true}]);
    if (go) bat.call("open_place", "data");
  }

  show() { bat.call("keys_watch", true).catch(() => {}); }

  hide() {
    bat.call("keys_watch", false).catch(() => {});
    if (this.keys.capturing || this.hotkeys.capturing) bat.call("key_capture_cancel");
    if (this.hotkeys.capturing) { this.hotkeys.capturing = null; this.hotkeys.render(this.hotkeys.table); }
  }

  hotkeysChanged(m) { this.hotkeys.render(m.table); }

  keysChanged(data) { this.keys.render(data); }

  handle(m) {
    if (m.t === "captured") return this.hotkeys.capturing ? this.hotkeys.captured(m) : this.keys.captured(m);
    if (m.t === "keylight") return this.keys.light(m);
  }
}

document.addEventListener("visibilitychange", () => {
  if (bat.api && bat.data) bat.call("page_shown", document.hidden ? null : bat.current).catch(() => {});
});
document.addEventListener("DOMContentLoaded", () => bat.start().catch(reportError));
