/* The Image Library page: the pictures macros look for on the screen.
   Add them from the screen or from files, give them names, test them, copy the code. */
"use strict";

class ImageLibraryPage extends FormPage {
  constructor(t) {
    super(t);
    this.items = [];
    this.results = {};                       // id -> the last "Find now" result
    // -- adding
    const add = card("Add pictures");
    const capture = el('<button class="btn btn-primary">Take from the screen</button>');
    capture.onclick = () => bat.call("library_capture", this.id, "add");
    this.file = el('<input type="file" accept=".png,.jpg,.jpeg,.bmp,.webp,image/*" multiple hidden>');
    this.file.dataset.nosave = "1";
    this.file.addEventListener("change", () => { this.addFiles([...this.file.files]); this.file.value = ""; });
    const pick = el('<button class="btn">Add picture files...</button>');
    pick.onclick = () => this.file.click();
    add.append(field("", capture, pick, this.file),
      hintEl("Take from the screen: drag a rectangle around the thing a macro should find. Small pictures of something " +
             "that looks the same every time work best. You can also drop picture files here."),
      el(`<div class="code-sample">Found = SearchForImage("Play button")<br>if Found:<br>&nbsp;&nbsp;&nbsp;&nbsp;MoveMouse(Found)<br>&nbsp;&nbsp;&nbsp;&nbsp;LeftClick()<br>end</div>`));
    if (!bat.data.finder_libs) {
      add.append(el('<p class="dim" style="margin:12px 0 0">Searching the screen needs three more libraries:</p>'),
                 el('<code class="cmd">pip install opencv-python numpy mss</code>'));
    }
    // -- the pictures
    const pics = card("Pictures", '<span class="grow"></span><span class="hint count"></span>');
    pics.dataset.minw = 320;
    this.search = el('<input class="input" placeholder="Search by name..." spellcheck="false" style="width:220px">');
    this.search.dataset.nosave = "1";
    this.search.addEventListener("input", () => this.render());
    pics.querySelector(".card-title").append(this.search);
    this.countEl = pics.querySelector(".count");
    this.grid = el('<div class="pic-grid"></div>');
    pics.append(this.grid);
    this.mount({v: [add, pics]});
    // files dropped on the page
    this.el.addEventListener("dragover", e => { e.preventDefault(); this.el.classList.add("dropping"); });
    this.el.addEventListener("dragleave", e => { if (e.target === this.el) this.el.classList.remove("dropping"); });
    this.el.addEventListener("drop", e => {
      e.preventDefault();
      this.el.classList.remove("dropping");
      this.addFiles([...(e.dataTransfer && e.dataTransfer.files || [])]);
    });
    this.reload();
  }

  show() { this.reload(); }

  async reload() {
    this.items = await bat.call("library_list");
    this.render();
  }

  addFiles(files) {
    for (const f of files) {
      if (f.size > 15 * 1024 * 1024) { bat.toast(`${f.name} is bigger than 15 MB.`, "error"); continue; }
      const reader = new FileReader();
      reader.onload = async () => {
        const r = await bat.call("library_add_file", "", reader.result, f.name);
        if (!r.ok) bat.toast(`${f.name}: ${r.message}`, "error", 6000);
        else bat.toast(`Added "${r.result.name}".`, "ok");
      };
      reader.readAsDataURL(f);
    }
  }

  usedInMacro(name) {
    const page = bat.pages.macro;
    const code = page ? page.editor.value : (bat.data.macro && bat.data.macro.code) || "";
    return code.toLowerCase().includes(`"${name.toLowerCase()}"`);
  }

  render() {
    const q = this.search.value.trim().toLowerCase();
    const list = this.items.filter(i => !q || i.name.toLowerCase().includes(q) || String(i.id) === q);
    this.countEl.textContent = this.items.length ? `${this.items.length} picture${this.items.length === 1 ? "" : "s"}` : "";
    if (!this.items.length) {
      this.grid.replaceChildren(el('<div class="empty-note">No pictures yet. Take one from the screen, or add a picture file.</div>'));
      return;
    }
    this.grid.replaceChildren(...list.map(i => this.tile(i)));
  }

  tile(i) {
    const t = el(`<div class="pic" data-id="${i.id}">
      <div class="pic-img">${i.preview ? `<img alt="" src="${i.preview}">` : '<span class="hint">(too big to show)</span>'}</div>
      <div class="pic-name" title="Click to rename">${esc(i.name)}</div>
      <div class="hint">#${i.id} · ${i.w} x ${i.h} px${this.usedInMacro(i.name) ? " · used in the macro" : ""}</div>
      <div class="pic-result hint"></div>
      <div class="pic-actions"><button class="btn find">Find now</button><button class="btn copy">Copy code</button>
      <button class="icon-btn del" title="Delete">✕</button></div></div>`);
    t.querySelector(".pic-name").onclick = () => this.rename(t, i);
    t.querySelector(".find").onclick = () => {
      t.querySelector(".pic-result").textContent = "Looking...";
      bat.call("library_test", i.id);
    };
    t.querySelector(".copy").onclick = () => copy(`SearchForImage(${JSON.stringify(i.name)})`);
    t.querySelector(".del").onclick = () => this.remove(i);
    const r = this.results[i.id];
    if (r) this.showResult(t, r);
    return t;
  }

  rename(tile, i) {
    const nameEl = tile.querySelector(".pic-name");
    const box = el(`<input class="input" maxlength="40" value="${esc(i.name)}">`);
    box.dataset.nosave = "1";
    nameEl.replaceWith(box);
    box.focus(); box.select();
    let done = false;
    const finish = async save => {
      if (done) return;
      done = true;
      const name = box.value.trim();
      if (save && name && name !== i.name) {
        const r = await bat.call("library_rename", i.id, name);
        if (!r.ok) { bat.toast(r.message, "error", 5000); this.render(); return; }
        bat.toast(`Renamed to "${name}".`, "ok");
        return;            // the "library" event redraws the page
      }
      this.render();
    };
    box.addEventListener("keydown", e => {
      if (e.key === "Enter") finish(true);
      if (e.key === "Escape") finish(false);
    });
    box.addEventListener("blur", () => finish(true));
  }

  async remove(i) {
    const used = this.usedInMacro(i.name);
    const text = used ? `Delete "${i.name}"? The macro uses it: it will not find it any more.` : `Delete the picture "${i.name}"?`;
    if (!await dialog(text, {okText: "Delete", danger: true})) return;
    const r = await bat.call("library_delete", i.id);
    if (r.ok) bat.toast(`Deleted "${i.name}".`, "ok");
  }

  showResult(tile, r) {
    const box = tile.querySelector(".pic-result");
    box.className = "pic-result hint " + (r.found ? "ok" : (r.message ? "error" : "warn"));
    box.textContent = r.message ? r.message : r.found ? `Found at ${r.x}x${r.y} (${r.score}% alike, ${r.ms} ms)`
      : `Not on the screen now (${r.ms} ms)`;
  }

  handle(m) {
    if (m.t === "library_test") {
      this.results[m.id] = m;
      const tile = this.grid.querySelector(`.pic[data-id="${m.id}"]`);
      if (tile) this.showResult(tile, m);
    } else if (m.t === "captured_image") {
      if (m.message) bat.toast(m.message, "error", 7000);
      else if (m.item) {
        bat.toast(`Added "${m.item.name}". Click its name to rename it.`, "ok", 5000);
        this.reload().then(() => {
          const tile = this.grid.querySelector(`.pic[data-id="${m.item.id}"]`);
          if (tile) { tile.scrollIntoView({block: "nearest"}); this.rename(tile, this.items.find(x => x.id === m.item.id)); }
        });
      }
    } else super.handle(m);
  }

  libraryChanged() {
    if (this.el.classList.contains("shown")) this.reload();
  }
}

window.ImageLibraryPage = ImageLibraryPage;
