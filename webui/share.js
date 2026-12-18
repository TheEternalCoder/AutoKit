/* Share and Import: a profile as one file (Name.autokit) for a friend or another PC.
   The file itself is made and checked in Python (webapp/share.py). */
"use strict";

/* A question with facts under it. parts: [{head, lines, kind}], buttons: [{label, value, primary}],
   code: text to look at (folded). Gives the chosen value, or null. */
function factsDialog(title, parts, buttons, {code = "", codeHead = "Show the code"} = {}) {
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
    const done = v => { back.remove(); resolve(v); };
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

const share = {
  MAX: 20 * 1024 * 1024,

  /* The settings of a tool -> a file, where you choose. */
  async out(toolId, name, data) {
    const r = await bat.call("profile_share", toolId, name, data);
    if (!r.ok) return bat.toast(r.message, "error", 6000);
    const size = r.text.length > 900 * 1024 ? `${(r.text.length / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(r.text.length / 1024))} KB`;
    const go = await factsDialog(`Share "${r.name}"`, [{head: "In the file", lines: r.inside}, {head: "Good to know", lines: r.notes}],
      [{label: "Cancel", value: null}, {label: `Save the file (${size})...`, value: "save", primary: true}]);
    if (go !== "save") return;
    const done = await saveTextFile(r.filename, r.text, {ext: ".autokit", type: "application/json", about: "AutoKit profile", raw: true});
    if (done === "cancelled") return;
    bat.toast(`${done === "downloaded" ? `${r.filename} is in your Downloads folder.` : `Saved ${r.filename}.`} Send it to a friend: the Import button in their AutoKit opens it.`, "ok", 8000);
  },

  /* Import: choose a file (or drop one anywhere on the window). */
  choose() {
    const input = el('<input type="file" accept=".autokit,application/json" style="display:none">');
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
    return this.take(text);
  },

  /* First what is in it and what it can do; it is added only after a yes. Nothing starts. */
  async take(text) {
    const r = await bat.call("share_look", text);
    if (!r.ok) return bat.toast(r.message, "warn", 7000);
    const open = {macro: "Add and open in a new tab", detector: "Add to my detectors (turned off)"}[r.tool] || "Add and load it";
    const what = {macro: "", detector: ""}[r.tool] ?? `Loading it replaces what is on the ${r.tool_name} page now. (Your profiles stay.)`;
    const answer = await factsDialog(`Import "${r.name}" for ${r.tool_name}?`, [
      {head: "In the file", lines: r.inside},
      {head: "What it can do when you start it", lines: r.does.length ? [r.does.join(", ")] : ["nothing with your mouse, keys or screen"]},
      {head: "Look at this first", lines: r.warn, kind: "warn"},
      {head: "Good to know", lines: ["Only import files from people you trust. Nothing in it starts by itself: you start it.", what].filter(Boolean)},
    ], [{label: "Cancel", value: null}, {label: "Only add to Profiles", value: "add"}, {label: open, value: "open", primary: true}], {code: r.code});
    if (!answer) return;
    const a = await bat.call("share_add", text);
    if (!a.ok) return bat.toast(a.message, "error", 7000);
    for (const p of a.problems.slice(0, 3)) bat.toast(p, "warn", 7000);
    bat.show(a.tool);
    const page = bat.pages[a.tool];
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

/* A dropped .autokit file: anywhere on the window. */
document.addEventListener("drop", e => {
  const f = [...(e.dataTransfer && e.dataTransfer.files || [])].find(x => /\.autokit$/i.test(x.name));
  if (!f || document.querySelector(".dialog-back")) return;
  e.preventDefault();
  e.stopPropagation();
  for (const p of document.querySelectorAll(".page.dropping")) p.classList.remove("dropping");
  share.file(f).catch(reportError);
}, true);

Object.assign(window, {factsDialog, share});
