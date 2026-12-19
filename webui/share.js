/* Save as, Share, Copy file and Import: a profile, or the code of a macro, as one file for a friend
   or another PC. The file itself is made and checked in Python (webapp/share.py). */
"use strict";

/* A question with facts under it. parts: [{head, lines, kind}], buttons: [{label, value, primary}],
   code: text to look at (folded). Gives the chosen value, or null. */
function factsDialog(title, parts, buttons, {code = "", codeHead = "Show the code", check = ""} = {}) {
  return new Promise(resolve => {
    const back = el(`<div class="dialog-back"><div class="dialog facts" role="dialog"><h3>${esc(title)}</h3><div class="facts-body"></div><div class="row"></div></div></div>`);
    const body = back.querySelector(".facts-body"), row = back.querySelector(".row");
    for (const p of parts) {
      if (!p.lines || !p.lines.length) continue;
      const box = el(`<div class="fact ${p.kind || ""}"><div class="fact-head">${esc(p.head)}</div></div>`);
      for (const line of p.lines) box.append(el(`<div class="fact-line">${esc(line)}</div>`));
      body.append(box);
    }
    if (code) {
      const more = el(`<details class="fact-code"><summary>${esc(codeHead)}</summary><pre></pre></details>`);
      more.querySelector("pre").textContent = code;
      body.append(more);
    }
    const box = check ? switchRow(check, false) : null;            // (then the answer is {value, checked})
    if (box) body.append(box);
    const done = v => { back.remove(); resolve(box && v !== null ? {value: v, checked: box.get()} : v); };
    for (const b of buttons) {
      const btn = el(`<button class="btn ${b.primary ? "btn-primary" : ""}">${esc(b.label)}</button>`);
      btn.onclick = () => done(b.value);
      row.append(btn);
    }
    back.addEventListener("keydown", e => { if (e.key === "Escape") { e.stopPropagation(); done(null); } });
    back.addEventListener("pointerdown", e => { if (e.target === back) done(null); });
    trapTab(back);
    document.body.append(back);
    (row.querySelector(".btn:not(.btn-primary)") || row.querySelector(".btn")).focus();
  });
}

/* The kinds of files: .ak and a letter for the page, .akc = the code of a macro, .autokit = from V2.1. */
const FILE_ENDINGS = [".aka", ".akp", ".akf", ".akd", ".akm", ".akc", ".autokit"];

const share = {
  MAX: 20 * 1024 * 1024,

  isFile(name) { return FILE_ENDINGS.some(x => String(name).toLowerCase().endsWith(x)); },

  /* The settings of a tool (or with `code` only the code of a macro) as a file: {text, filename, ...}. */
  async pack(toolId, name, data, code) {
    const r = await bat.call("profile_share", toolId, name, data, !!code);
    if (r.ok) return r;
    bat.toast(r.message, "error", 6000);
    return null;
  },

  /* Save as: Windows asks where. Gives {file, name: the name you gave it}, or null. */
  async saveAs(toolId, name, data, code = false) {
    const f = await this.pack(toolId, name, data, code);
    if (!f) return null;
    const r = await saveTextFile(f.filename, f.text, {ext: f.ext, type: code ? "text/plain" : "application/json", about: f.about, raw: true});
    if (r.how === "cancelled") return null;
    return {file: r.name, name: r.name.replace(/\.(ak[a-z]|autokit)$/i, ""), where: r.how === "downloaded" ? "in your Downloads folder" : "where you chose"};
  },

  /* Share: Windows' own Share window, with the apps on this PC that can take files. */
  async out(toolId, name, data, code = false) {
    const f = await this.pack(toolId, name, data, code);
    if (!f) return;
    const first = f.special ? f.special + " " : "";
    bat.toast(first + "Windows' Share window opens...", "info", 12000);
    const r = await bat.call("share_window", f.filename, f.text);
    if (r.ok) return bat.toast(first + 'Choose an app. Yours is not there? "Copy file", then Ctrl+V in the chat works too.', "info", 12000);
    bat.toast("");
    const how = await factsDialog(`Share "${f.name}"`, [
      {head: "Windows' Share window did not open", lines: [r.message, r.need ? `AutoKit runs from its source files here. This adds the library:  pip install ${r.need}` : ""].filter(Boolean)},
      {head: "What you can do", lines: ["Copy the file, then press Ctrl+V in a chat or a mail. Or save it somewhere."]},
      {head: "In the file", lines: f.inside}],
      [{label: "Cancel", value: null}, {label: "Save as...", value: "save"}, {label: "Copy file", value: "copy", primary: true}]);
    if (how === "copy") return this.copyFile(toolId, name, data, code);
    if (how === "save") { const s = await this.saveAs(toolId, name, data, code); if (s) bat.toast(`Saved ${s.file} ${s.where}.`, "ok", 6000); }
  },

  /* Copy file: like Ctrl+C on a file in a folder. */
  async copyFile(toolId, name, data, code = false) {
    const f = await this.pack(toolId, name, data, code);
    if (!f) return;
    const r = await bat.call("share_copy", f.filename, f.text);
    if (!r.ok) return bat.toast(r.message, "error", 6000);
    bat.toast(`${f.special ? f.special + " " : ""}${f.filename} is copied. Press Ctrl+V in the chat (Discord, WhatsApp, a mail ...).`, "ok", 9000);
  },

  /* What happens in Windows' Share window. */
  event(m) {
    if (m.ev === "app") bat.toast(m.app ? `Shared with ${m.app}.` : "Shared.", "ok", 5000);
    else if (m.ev === "done") bat.toast("The file was shared.", "ok", 5000);
    else if (m.ev === "cancelled") bat.toast('Not shared. Is your app not in the list? Use "Copy file", then Ctrl+V in the chat.', "info", 8000);
  },

  /* Import: choose a file (or drop one anywhere on the window). */
  choose() {
    const input = el(`<input type="file" accept="${FILE_ENDINGS.join(",")}" style="display:none">`);
    input.dataset.nosave = "1";
    input.onchange = () => { if (input.files[0]) this.file(input.files[0]); input.remove(); };
    input.oncancel = () => input.remove();
    document.body.append(input);
    input.click();
    return input;
  },

  async file(f) {
    if (f.size > this.MAX) return bat.toast(`${f.name} is too big (more than 20 MB).`, "error", 5000);
    let text;
    try { text = await f.text(); } catch (e) { return bat.toast(`${f.name} could not be read.`, "error", 5000); }
    return this.take(text, f.name);
  },

  /* A file that was double-clicked in its folder. A question that is open already is answered first. */
  async opened(m) {
    while (document.querySelector(".dialog-back, .tour-back")) await new Promise(r => setTimeout(r, 300));
    return this.take(m.text, m.name);
  },

  /* First what is in it and what it can do; it is added only after a yes. Nothing starts. */
  async take(text, filename = "") {
    const r = await bat.call("share_look", text, filename);
    if (!r.ok) return bat.toast(r.message, "warn", 7000);
    const code = r.kind === "code";
    const open = {macro: code ? "Open in a new tab" : "Add and open in a new tab", detector: "Add to my detectors (turned off)"}[r.tool] || "Add and load it";
    const what = {macro: "", detector: ""}[r.tool] ?? `Loading it replaces what is on the ${r.tool_name} page now. (Your profiles stay.)`;
    const answer = await factsDialog(code ? `Open the macro "${r.name}"?` : `Import "${r.name}" for ${r.tool_name}?`, [
      {head: "In the file", lines: r.inside},
      {head: "What it can do when you start it", lines: r.does.length ? [r.does.join(", ")] : ["nothing with your mouse, keys or screen"]},
      {head: "Look at this first", lines: r.warn, kind: "warn"},
      {head: "Good to know", lines: ["Only import files from people you trust. Nothing in it starts by itself: you start it.", what].filter(Boolean)},
    ], [{label: "Cancel", value: null}, ...(code ? [] : [{label: "Only add to Profiles", value: "add"}]), {label: open, value: "open", primary: true}], {code: r.code});
    if (!answer) return;
    const a = await bat.call("share_add", text, filename);
    if (!a.ok) return bat.toast(a.message, "error", 7000);
    for (const p of a.problems.slice(0, 3)) bat.toast(p, "warn", 7000);
    bat.show(a.tool);
    const page = bat.pages[a.tool];
    if (code) {
      if (await page.newMacro(a.code, a.name)) bat.toast(`"${a.name}" is open in a new tab. Read it before you start it.`, "ok", 6000);
      return;
    }
    if (page.profiles) await page.profiles.refresh(answer === "open" && a.tool !== "macro" && a.tool !== "detector" ? a.name : page.profiles.select.value);
    if (answer === "add") return bat.toast(`Added to the profiles of ${a.tool_name}: "${a.name}". Choose it there to load it.`, "ok", 6000);
    if (a.tool !== "macro" && a.tool !== "detector") return page.profiles.load();
    const data = await bat.call("profile_load", a.tool, a.name);
    if (!data) return;
    if (a.tool === "macro") {
      if (await page.newMacro(data.code, a.name)) { page.apply(data, true, false); bat.toast(`"${a.name}" is open in a new tab. Read it before you start it.`, "ok", 6000); }
    } else page.addRules(data.rules);
  },
};

/* A dropped AutoKit file: anywhere on the window. */
document.addEventListener("drop", e => {
  const f = [...(e.dataTransfer && e.dataTransfer.files || [])].find(x => share.isFile(x.name));
  if (!f || document.querySelector(".dialog-back")) return;
  e.preventDefault();
  e.stopPropagation();
  for (const p of document.querySelectorAll(".page.dropping")) p.classList.remove("dropping");
  share.file(f).catch(reportError);
}, true);

Object.assign(window, {factsDialog, share});
