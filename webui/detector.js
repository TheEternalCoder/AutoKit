/* The Detector page: a list of detectors ("when this happens -> do that"), each with its
   own editor, and a log of what happened. What can be watched and done comes from Python
   (bat.data.detector_schema), so the page and the engine always agree. */
"use strict";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const TOOL_LABELS = {any: "Any tool", autoclicker: "AutoClicker", autopress: "AutoPress", macro: "Macro", screenfinder: "Screen Finder"};
const REPEAT = ["Once when it starts", "Again and again while it is true"];
const REPEAT_IDS = {"Once when it starts": "once when it starts", "Again and again while it is true": "again and again while it is true"};

/* V2.5.0: a field with "show" is there only while another field has one of its values. */
function shown(fields, f, obj) {
  if (!f.show) return true;
  return Object.entries(f.show).every(([k, vals]) => {
    const other = fields.find(x => x.key === k);
    return vals.includes(obj[k] ?? (other ? other.default : undefined));
  });
}

function site(url) {
  let s = String(url || "?").replace(/^https?:\/\//i, "").replace(/\/$/, "");
  return s.length > 40 ? s.slice(0, 39) + "…" : s;
}

class DetectorPage extends FormPage {
  constructor(t) {
    super(t);
    this.schema = bat.data.detector_schema || {triggers: {}, actions: {}, groups: []};
    this.rules = [];
    this.open = null;
    this.sounds = [];
    this.tests = {};           // what the Test button said: rule id -> {text, cls}
    this.discord = bat.data.discord || {set: false, hidden: ""};
    this.bot = bat.data.discord_bot || {set: false};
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
      discord: () => {
        const chans = String(t.channels || "").split(/[,;]/).map(c => c.trim().replace(/^#/, "")).filter(Boolean);
        const where = chans.length ? chans.map(c => "#" + c).join(", ") : t.server || "Discord";
        const what = t.text ? ` that ${t.match === "is" ? "is" : t.match || "has"} "${t.text}"` : "";
        const pic = t.needs && t.needs !== "anything" ? ` with ${t.needs.replace(/^an? /, "a ")}` : "";
        return `A message in ${where}${what}${pic}` + (t.names ? ` from ${t.names}` : "");
      },
      text: () => `"${t.text || "?"}" ${t.mode === "goes away" ? "goes away" : "shows up"}${where(t.area) || " on the screen"}`,
      web_number: () => `The number on ${site(t.url)}${t.part ? " (" + t.part + ")" : ""} ${t.mode === "changes" ? "changes" : t.mode + " " + t.value} (every ${t.minutes} min)`,
      web_image: () => `Picture "${t.image || "?"}" ${t.mode === "goes away" ? "goes away from" : "shows up on"} ${site(t.url)} (every ${t.minutes} min)`,
      web: () => {
        let site = String(t.url || "?").replace(/^https?:\/\//i, "").replace(/\/$/, "");
        if (site.length > 40) site = site.slice(0, 39) + "…";
        const often = ` (every ${t.minutes} min)`;
        if (t.mode === "changes") return `${site} changes${often}`;
        return `${site} ${t.mode === "no longer shows this text" ? "no longer shows" : "shows"} "${t.text || "?"}"${often}`;
      },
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
    const redraw = r.trigger.type === "idle" || s.fields.some(f => f.show) ? () => this.render() : null;
    for (const f of s.fields) {
      if (r.trigger.type === "idle" && f.key === "own" && r.trigger.mode === "you come back") continue;
      if (!shown(s.fields, f, r.trigger)) continue;
      when.append(this.widget(f, r.trigger, save, r, "t", redraw));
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
        if (!shown(as.fields, f, a)) continue;
        if (a.type === "click" && f.key === "point" && a.where !== "at a point") continue;
        if (a.type === "click" && f.key === "move" && a.where === "where the mouse is") continue;
        row.append(this.widget(f, a, save, r, "a" + i, () => this.render()));
      }
      if (r.trigger.type === "discord" && ["notify", "discord", "discord_reply", "type"].includes(a.type))
        row.append(hintEl("{message} is the message's text, {author} who wrote it, {channel} its channel, {server} the server, " +
          "{link} a link to it and {picture} its first picture."));
      else if (a.type === "notify" || a.type === "discord") row.append(hintEl("{rule} is the detector's name, {detail} what it saw."));
      if (a.type === "discord_reply" && r.trigger.type !== "discord") row.append(el('<div class="hint problem">This works only in a detector for Discord messages.</div>'));
      const webRule = ["web", "web_number", "web_image"].includes(r.trigger.type);
      if ((a.shot === "the website" || a.of === "the website" || a.type === "web") && !webRule)
        row.append(hintEl("In the hidden page of the Web page (open a website there, or with \"Use the hidden browser\")."));
      else if (a.type === "web") row.append(hintEl("In this detector's own website (the one it checks)."));
      if (a.type === "web" && a.do === "click where the picture was found" && r.trigger.type !== "web_image")
        row.append(el('<div class="hint problem">This works only in a detector for a picture on a website.</div>'));
      if (a.type === "screenshot" && a.to && a.to !== "in the screenshots folder")
        row.append(hintEl("It is in the Image Library at once: Screen Finder, detectors and macros can look for it."));
      if (a.type === "discord_reply" && a.shot && a.shot !== "nothing") row.append(hintEl("The picture shows everything that is on it, also private things. Anyone in the channel can see it."));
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

  /* The Discord bot that reads the messages: AutoKit keeps its token on this computer; the page only
     knows its name and how it is. */
  botField() {
    const b = this.bot = bat.data.discord_bot || {set: false};
    const w = el('<span class="inline det-bot"></span>');
    const how = {online: "connected", connecting: "connecting...", waiting: "not connected, trying again", error: "a problem"}[b.status] || "";
    w.append(el(`<span class="det-val">${b.set ? esc(b.name || "your bot") + (how ? ` · ${esc(how)}` : "") : "not set up yet"}</span>`));
    const act = (text, title, fn) => { const x = el(`<button class="btn btn-sm" title="${esc(title)}">${esc(text)}</button>`); x.onclick = fn; w.append(x); };
    act(b.set ? "Change..." : "Set up the bot...", "Your own Discord bot reads the messages for AutoKit (free, about 5 minutes)", () => this.botSetup());
    if (b.set) {
      act("Add it to a server", "Opens Discord's page where you choose your server", async () => {
        const r = await bat.call("open_place", "discord_invite");
        if (!r.ok) bat.toast("Set up the bot again (Change...): AutoKit does not know its ID.", "warn", 6000);
      });
      act("Remove", "AutoKit forgets the bot", async () => {
        if (await dialog("Remove the Discord bot from AutoKit?", {okText: "Remove", danger: true,
          text: "AutoKit forgets its token. The bot stays in Discord: delete it in the Developer Portal if you do not need it any more."})) this.botSave("");
      });
    }
    if (b.set && (b.status === "error" || b.status === "waiting") && b.text) w.append(el(`<div class="hint problem">${esc(b.text)}</div>`));
    return w;
  }

  async botSetup() {
    const token = await dialog("Set up your Discord bot", {input: "", max: 200, okText: "Save", secret: true, placeholder: "Paste the bot's token here",
      text: (this.bot.how || "") + "\n\nThe token is like a password: AutoKit keeps it only on this computer, and never puts it into a profile, a backup or the log.",
      extra: [{label: "Open the Developer Portal", onClick: () => bat.call("open_place", "discord_portal")}]});
    if (token) this.botSave(token);
  }

  async botSave(token) {
    if (token) bat.toast("Asking Discord about the bot...", "info", 3000);
    const r = await bat.call("discord_bot_set", token).catch(e => ({ok: false, message: String(e.message || e)}));
    if (!r.ok) return bat.toast(r.message, "warn", 10000);
    bat.data.discord_bot = r.state;
    this.botChanged();
    if (!token) return bat.toast(r.message, "ok", 6000);
    // the next step, right here: the bot must be in your server
    await dialog(`"${r.state.name || "Your bot"}" is set up. Now add it to your server`, {okText: "Done",
      text: "Click \"Add it to a server\": Discord's page opens in your browser. Choose your server there and confirm.\n\n" +
            "(This button is also next to the bot's name, for later.)",
      extra: [{label: "Add it to a server", onClick: () => bat.call("open_place", "discord_invite")}]});
  }

  /* The bot's state changed (Python tells): only its fields are drawn again (not what you type). */
  botChanged() {
    this.bot = bat.data.discord_bot || {set: false};
    for (const old of this.list.querySelectorAll(".det-bot")) old.replaceWith(this.botField());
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
      case "point": {      // (a position can be typed or pasted: 750x550, 750, 550, X 750 Y 550 ...)
        const box = xyField(v, set);
        const b = this.pickButton("Pick ({pick})", purpose, pos => { obj[f.key] = pos; box.set(pos); save(); });
        w = el('<span class="inline"></span>'); w.append(box, b);
        break;
      }
      case "area": {       // (... and an area: 100x200 → 500x600; empty: the whole screen)
        const box = xyField(v, set, {area: true});
        const b = el('<button class="btn btn-sm">Choose an area</button>');
        b.onclick = () => { this.waiting = {purpose, done: val => { obj[f.key] = val; box.set(val); save(); }}; bat.call("overlay_pick", this.id, "area", purpose); };
        const all = el('<button class="btn btn-sm">Whole screen</button>');
        all.onclick = () => { obj[f.key] = null; box.set(null); save(); };
        w = el('<span class="inline"></span>'); w.append(box, b, all);
        break;
      }
      case "color":        // (a color can be typed or pasted in any form: #FF8800, rgb(255, 136, 0) ...)
        w = colorField(v || f.default, set, {pick: done => {
          this.waiting = {purpose, done: (val, color) => { if (color) done(color); }};
          bat.call("overlay_pick", this.id, "pixel", purpose);
        }});
        break;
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
      case "discord_bot":
        w = this.botField();
        break;
      case "discord_server": {           // a server's name (any server: empty)
        w = el('<span class="inline"></span>');
        const box = el('<input class="input" maxlength="100" style="width:200px" placeholder="any server">');
        box.value = v || "";
        box.addEventListener("input", () => set(box.value.trim()));
        const b = el('<button class="btn btn-sm" title="The servers your bot is in">Choose...</button>');
        b.onclick = async () => {
          const r = await bat.call("discord_bot_servers").catch(e => ({ok: false, message: String(e.message || e)}));
          if (!r.ok) return bat.toast(r.message, "warn", 8000);
          popMenu(b, [{label: "Any server", value: ""}, ...r.servers.map(s => ({label: s.name, value: s.name})),
                      {label: "Direct messages to the bot", value: "Direct messages"}],
            val => { box.value = val; set(val); }, {title: "Servers of your bot"});
        };
        w.append(box, b);
        break;
      }
      case "discord_channels": {         // channel names, with commas (all channels: empty)
        w = el('<span class="inline"></span>');
        const box = el('<input class="input" maxlength="300" style="width:240px" placeholder="all channels">');
        box.value = v || "";
        box.title = "Channel names with commas between them, like general, alerts. A thread counts for its channel.";
        box.addEventListener("input", () => set(box.value));
        const b = el('<button class="btn btn-sm" title="Add one of the server\'s channels">Add...</button>');
        b.onclick = async () => {
          const server = String(obj.server || "").trim();
          if (!server) return bat.toast("Choose the server first: the channels belong to it.", "warn", 5000);
          if (/^direct/i.test(server)) return bat.toast("Direct messages have no channels.", "warn", 5000);
          const r = await bat.call("discord_bot_channels", server).catch(e => ({ok: false, message: String(e.message || e)}));
          if (!r.ok) return bat.toast(r.message, "warn", 8000);
          popMenu(b, r.channels.map(c => ({label: "#" + c.name, hint: c.group || c.kind, value: c.name})), val => {
            const have = box.value.split(/[,;]/).map(x => x.trim()).filter(Boolean);
            if (!have.some(x => x.replace(/^#/, "").toLowerCase() === val.toLowerCase())) have.push(val);
            box.value = have.join(", ");
            set(box.value);
          }, {title: `Channels of ${server}`, empty: "The bot sees no channels there. Does it have the permission to see them?"});
        };
        w.append(box, b);
        break;
      }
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
        const url = f.key === "url";            // (a website's address can be long)
        w = el(`<input class="input${url ? " mono" : ""}" maxlength="${url ? 2000 : 200}" spellcheck="false" style="width:${url ? 440 : f.kind === "folder" ? 320 : 220}px">`);
        if (f.kind === "folder") w.placeholder = "C:\\Users\\you\\Downloads";
        if (f.placeholder) w.placeholder = f.placeholder;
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
