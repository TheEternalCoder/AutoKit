/* Screen Finder (watch the screen for an image or a color, then run actions) and
   Screen Info (the mouse position and pixel color, live). */
"use strict";


class ActionList {
  constructor(page) {
    this.page = page;
    this.f = bat.data.finder;
    this.rows = [];
    this.el = el('<div class="actions"><div class="list"></div></div>');
    this.list = this.el.querySelector(".list");
    this.addBtn = el('<button class="btn">+ Add action</button>');
    this.addBtn.onclick = () => { this.add(this.f.actions[0], ""); this.page.saveSoon(); };
    this.el.append(this.addBtn);
  }
  add(kind, value) {
    if (this.rows.length >= this.f.max_actions) return;
    const row = el('<div class="item-row"><span class="nr"></span></div>');
    const r = {el: row};
    r.kind = selectBox(this.f.actions, this.f.actions.includes(kind) ? kind : this.f.actions[0], () => this.kindChanged(r));
    r.value = el('<input class="input value" spellcheck="false" style="width:200px">');
    r.value.value = value || "";
    const x = el('<button class="icon-btn" title="Remove">✕</button>');
    x.onclick = () => { this.rows.splice(this.rows.indexOf(r), 1); this.render(); this.page.saveSoon(); };
    row.append(r.kind, r.value, x);
    this.rows.push(r);
    this.kindChanged(r);
    this.render();
  }
  kindChanged(r) {   // only the actions that need a value have a value box
    const needs = this.f.needs_value.includes(r.kind.value);
    r.value.disabled = !needs;
    if (!needs) r.value.value = "";
    r.value.placeholder = this.f.hints[r.kind.value] || "";
  }
  render() {
    this.list.replaceChildren(...this.rows.map(r => r.el));
    this.rows.forEach((r, i) => { r.el.querySelector(".nr").textContent = i + 1; });
    this.addBtn.disabled = this.rows.length >= this.f.max_actions;
  }
  collect() { return this.rows.map(r => ({kind: r.kind.value, value: r.value.value})); }
  set(actions) {
    this.rows = [];
    if (!Array.isArray(actions)) actions = [{kind: this.f.default_action, value: ""}];
    for (const a of actions.slice(0, this.f.max_actions)) if (a && typeof a === "object") this.add(a.kind, String(a.value ?? ""));
    this.render();
  }
}

class ScreenFinderPage extends FormPage {
  constructor(t) {
    super(t);
    const n = (v, lo, hi, unit, w = 60, integer = true) => numField(v, {lo, hi, integer, width: w, unit});
    // -- what to find
    const wf = card("What to find");
    wf.dataset.minw = 320;
    this.mode = seg(["An image", "A pixel color", "A text"], "An image");
    // image
    this.image = "";
    this.file = el('<input type="file" accept=".png,.jpg,.jpeg,.bmp,.webp,image/*" hidden>');
    this.file.dataset.nosave = "1";
    this.file.addEventListener("change", () => this.fileChosen());
    const choose = el('<button class="btn">Choose image...</button>');
    choose.onclick = () => { this.file.value = ""; this.file.click(); };
    this.preview = el('<div class="img-preview"><img alt=""><div><div class="img-name">No image chosen</div><div class="hint img-size"></div></div></div>');
    this.sizeMode = seg(["Original", "Custom", "All sizes"], "Original");
    this.sizeCustom = n("100", 10, 400, "%");
    this.sizeMin = n("50", 10, 400, "%"); this.sizeMax = n("200", 10, 400, "%"); this.sizeStep = n("10", 1, 100, "%");
    this.sizeCustomRow = field("", this.sizeCustom);
    this.sizeAllRow = field("", el('<span class="dim">from</span>'), this.sizeMin, el('<span class="dim">to</span>'), this.sizeMax,
      el('<span class="dim">step</span>'), this.sizeStep);
    this.rotMode = seg(["Original", "Custom", "All rotations"], "Original");
    this.rotCustom = n("0", -360, 360, "degrees", 64);
    this.rotStep = n("15", 1, 90, "degrees");
    this.rotCustomRow = field("", this.rotCustom);
    this.rotAllRow = field("", el('<span class="dim">step</span>'), this.rotStep);
    this.accuracy = n("85", 50, 100, "%  (higher = stricter)", 56, false);
    this.imageBox = el('<div class="stack"></div>');
    this.imageBox.append(field("", choose, this.file), this.preview, field("Size to search", this.sizeMode), this.sizeCustomRow,
      this.sizeAllRow, field("Rotation to search", this.rotMode), this.rotCustomRow, this.rotAllRow, field("Match accuracy", this.accuracy));
    // pixel
    this.swatch = el('<span class="color-swatch"></span>');
    this.color = el('<input class="input mono" spellcheck="false" style="width:110px" maxlength="60" placeholder="#FF8800">');
    this.color.title = "Type or paste a color: #FF8800, rgb(255, 136, 0) or 255, 136, 0";
    this.color.addEventListener("input", () => this.colorTyped());
    this.color.addEventListener("paste", e => {        // a pasted color, in any form, replaces what is there
      const c = parseColor(e.clipboardData && e.clipboardData.getData("text"));
      if (c) { e.preventDefault(); this.color.value = c; this.colorTyped(); this.saveSoon(); }
    });
    this.color.addEventListener("change", () => {
      const c = parseColor(this.color.value);
      if (c) this.color.value = c;
      else if (this.color.value.trim()) bat.toast("A color looks like #FF8800, rgb(255, 136, 0) or 255, 136, 0.", "warn", 5000);
      this.colorTyped();
    });
    this.colorPicker = el('<input type="color" class="color-input" title="Choose a color">');
    this.colorPicker.addEventListener("input", () => { this.color.value = this.colorPicker.value; this.colorTyped(); });
    const pickPixel = el('<button class="btn">Pick from screen</button>');
    pickPixel.onclick = () => bat.call("overlay_pick", this.id, "pixel", "color");
    this.tolerance = n("10", 0, 100, "(0 = exact)", 56);
    this.pixelBox = el('<div class="stack"></div>');
    this.pixelBox.append(field("Color", this.swatch, this.color, this.colorPicker), field("", pickPixel), field("Tolerance", this.tolerance));
    // text (V2.5.0): Windows' own text reader
    this.text = el('<input class="input" spellcheck="false" style="width:260px" maxlength="200" placeholder="like Play now">');
    this.textBox = el('<div class="stack"></div>');
    this.textBox.append(field("Text", this.text),
      hintEl("Windows' own text reader finds it on the screen (no internet needed). Upper and lower case do not matter, small " +
             "reading mistakes are fine, and AutoKit's own window is not read."));
    wf.append(field("", this.mode), this.imageBox, this.pixelBox, this.textBox);
    // -- where and how often
    const ws = card("Where to search");
    ws.dataset.minw = 300;
    this.areaMode = seg(["Whole screen", "Custom area"], "Whole screen");
    const pickArea = el('<button class="btn">Select area on screen</button>');
    pickArea.onclick = () => bat.call("overlay_pick", this.id, "area", "area");
    this.area = ["Left", "Top", "Right", "Bottom"].map(() => n("0", -20000, 20000, "", 72));   // (a screen on the left of the main one has negative positions)
    const grid = el('<div class="area-grid"></div>');
    ["Left", "Top", "Right", "Bottom"].forEach((name, i) => grid.append(el(`<span class="dim">${name}</span>`), this.area[i]));
    this.areaBox = el('<div class="stack"></div>');
    this.areaBox.append(field("", pickArea), grid);
    this.gap = n("500", 50, 60000, "ms", 72);
    this.minimize = switchRow("Minimize this window while watching", true);
    ws.append(field("", this.areaMode), this.areaBox, field("Check the screen every", this.gap), this.minimize,
      hintEl("The app hides itself so the tool cannot see its own window."));
    // -- actions
    const ac = card("What to do when found");
    this.actions = new ActionList(this);
    this.stopAfter = switchRow("Stop watching after the first match", true);
    ac.append(this.actions.el, this.stopAfter, hintEl("Actions run in this order. 'on spot' means the found position (the centre " +
      "of the image, of the text, or of the biggest group of matching pixels). 'here' means where the mouse already is."));
    // -- mouse movement
    const mm = card("Mouse movement");
    mm.dataset.minw = 320;
    this.moveMode = seg(["Teleport (instant)", "Smooth", "By pixels (FPS)"], "Teleport (instant)");
    this.speed = n("3000", 100, 30000, "pixels per second", 72);
    this.smoothBox = el('<div class="stack"></div>');
    this.smoothBox.append(field("Speed", this.speed), hintEl("Smooth = real mouse movements, for games that ignore a mouse jump. Higher = faster (like a DPI setting)."));
    this.step = n("40", 1, 500, "pixels per move", 64);
    this.gain = n("1", 0.05, 20, "(usually leave at 1)", 64, false);
    this.touch = n("3", 0, 50, "pixels", 64);
    this.timeout = n("3000", 200, 30000, "ms", 64);
    this.ref = seg(["Screen center", "Mouse position", "Custom X,Y"], "Screen center");
    this.refX = n("960", -20000, 20000, "", 64); this.refY = n("540", -20000, 20000, "", 64);
    this.refRow = field("", el('<span class="dim">X</span>'), this.refX, el('<span class="dim">Y</span>'), this.refY);
    this.pixelsBox = el('<div class="stack"></div>');
    this.pixelsBox.append(field("Step", this.step), field("Gain", this.gain), field("Touch distance", this.touch), field("Timeout", this.timeout),
      field("Reference point (the crosshair)", this.ref), this.refRow,
      hintEl("Moves the mouse by pixels, with real mouse movements, until the reference point touches the target. For FPS games. " +
        "It measures how fast your mouse and your game really turn, and corrects itself, so Gain is only for fine tuning. Step is the most it may move at once."));
    this.hold = n("0", 0, 500, "ms", 56);
    mm.append(field("", this.moveMode), this.smoothBox, this.pixelsBox, field("Click holds the button for", this.hold));

    const rows = [{h: [wf, ws]}, ac, {h: [mm, this.profileCard()]}];
    if (!bat.data.finder_libs) {
      const need = card("Three more libraries are needed");
      need.append(el('<p class="dim" style="margin:0;line-height:1.5">Screen Finder needs OpenCV, NumPy and MSS. Install them with this command, then start the app again:</p>'),
        el('<code class="cmd">pip install opencv-python numpy mss</code>'));
      rows.unshift(need);
    }
    this.mount({v: rows});
    this.applyData(bat.data.settings[t.id], false);
  }

  sync() {
    const image = this.mode.value === "An image";
    show(this.imageBox, image); show(this.pixelBox, this.mode.value === "A pixel color"); show(this.textBox, this.mode.value === "A text");
    show(this.sizeCustomRow, this.sizeMode.value === "Custom"); show(this.sizeAllRow, this.sizeMode.value === "All sizes");
    show(this.rotCustomRow, this.rotMode.value === "Custom"); show(this.rotAllRow, this.rotMode.value === "All rotations");
    show(this.areaBox, this.areaMode.value === "Custom area");
    show(this.smoothBox, this.moveMode.value === "Smooth"); show(this.pixelsBox, this.moveMode.value === "By pixels (FPS)");
    show(this.refRow, this.ref.value === "Custom X,Y");
  }

  colorTyped() {
    const v = parseColor(this.color.value);
    this.color.classList.toggle("bad", !v && this.color.value.trim() !== "");
    if (v) { this.swatch.style.background = v; this.colorPicker.value = v.toLowerCase(); }
  }

  // -- the image ---------------------------------------------------------------------------
  fileChosen() {
    const f = this.file.files && this.file.files[0];
    if (!f) return;
    if (f.size > 15 * 1024 * 1024) return bat.toast("The image must be smaller than 15 MB.", "error");
    const reader = new FileReader();
    reader.onload = async () => {
      const info = await bat.call("finder_image_save", f.name, reader.result);
      if (!info.ok) return bat.toast(info.message || "Could not read that image file.", "error", 6000);
      this.showImage(info);
      this.saveSoon();
    };
    reader.readAsDataURL(f);
  }

  showImage(info) {
    const img = this.preview.querySelector("img");
    this.image = info && info.ok ? info.path : (info && info.keep) || "";
    img.src = info && info.preview ? info.preview : "";
    this.preview.classList.toggle("has-img", !!(info && info.preview));
    this.preview.querySelector(".img-name").textContent = info && info.ok ? info.name : (info && info.message) || "No image chosen";
    this.preview.querySelector(".img-size").textContent = info && info.ok ? `${info.w} x ${info.h} px` : "";
  }

  async loadImage(path) {
    if (!path) return this.showImage(null);
    this.image = path;
    const info = await bat.call("finder_image_info", path);
    if (this.image !== path) return;   // another image was chosen meanwhile
    this.showImage(info.ok ? info : Object.assign({keep: path}, info));
  }

  overlay(m) {
    if (!m.value) return;
    if (m.kind === "pixel" && m.color) {
      this.color.value = m.color;
      this.colorTyped();
    } else if (m.kind === "area") {
      m.value.forEach((v, i) => this.area[i].set(String(v)));
      this.areaMode.set("Custom area");
      this.sync();
    }
    this.saveSoon();
  }

  // -- settings ---------------------------------------------------------------------------------
  collect() {
    return {mode: this.mode.value, image: this.image, text: this.text.value, size_mode: this.sizeMode.value, size_custom: this.sizeCustom.get(),
      size_min: this.sizeMin.get(), size_max: this.sizeMax.get(), size_step: this.sizeStep.get(), rot_mode: this.rotMode.value,
      rot_custom: this.rotCustom.get(), rot_step: this.rotStep.get(), accuracy: this.accuracy.get(), color: parseColor(this.color.value) || this.color.value.trim(),
      tolerance: this.tolerance.get(), area_mode: this.areaMode.value, area: this.area.map(f => f.get()), gap: this.gap.get(),
      minimize: this.minimize.get(), actions: this.actions.collect(), stop_after: this.stopAfter.get(), move_mode: this.moveMode.value,
      speed: this.speed.get(), step: this.step.get(), gain: this.gain.get(), touch: this.touch.get(), timeout: this.timeout.get(),
      ref: this.ref.value, ref_x: this.refX.get(), ref_y: this.refY.get(), hold: this.hold.get()};
  }

  apply(d) {
    this.mode.set(oneOf(d.mode, ["An image", "A pixel color", "A text"], "An image"));
    this.text.value = typeof d.text === "string" ? d.text : "";
    this.sizeMode.set(oneOf(d.size_mode, ["Original", "Custom", "All sizes"], "Original"));
    this.rotMode.set(oneOf(d.rot_mode, ["Original", "Custom", "All rotations"], "Original"));
    this.areaMode.set(oneOf(d.area_mode, ["Whole screen", "Custom area"], "Whole screen"));
    this.moveMode.set(oneOf(d.move_mode, ["Teleport (instant)", "Smooth", "By pixels (FPS)"], "Teleport (instant)"));
    this.ref.set(oneOf(d.ref, ["Screen center", "Mouse position", "Custom X,Y"], "Screen center"));
    const nums = [["sizeCustom", "size_custom", "100"], ["sizeMin", "size_min", "50"], ["sizeMax", "size_max", "200"],
      ["sizeStep", "size_step", "10"], ["rotCustom", "rot_custom", "0"], ["rotStep", "rot_step", "15"], ["accuracy", "accuracy", "85"],
      ["tolerance", "tolerance", "10"], ["gap", "gap", "500"], ["speed", "speed", "3000"], ["step", "step", "40"], ["gain", "gain", "1"],
      ["touch", "touch", "3"], ["timeout", "timeout", "3000"], ["refX", "ref_x", "960"], ["refY", "ref_y", "540"], ["hold", "hold", "0"]];
    for (const [f, key, dflt] of nums) this[f].set(d[key] ?? dflt);
    const area = Array.isArray(d.area) ? d.area : [];
    this.area.forEach((f, i) => f.set(area[i] ?? "0"));
    const color = parseColor(d.color) || "#FF0000";
    this.color.value = color;
    this.colorTyped();
    this.minimize.set(d.minimize ?? true);
    this.stopAfter.set(d.stop_after ?? true);
    this.actions.set(d.actions);
    this.loadImage(typeof d.image === "string" ? d.image : "");
  }
}

// ======================================================================= Screen Info
class ScreenInfoPage extends FormPage {
  constructor(t) {
    super(t);
    const live = card("Under the mouse, right now");
    this.pos = el('<div class="big-pos">X –    Y –</div>');
    this.swatch = el('<span class="color-swatch"></span>');
    this.colorText = el('<span>–</span>');
    const screens = (bat.data.monitors || []).map(m => `${m.right - m.left} x ${m.bottom - m.top} at (${m.left}, ${m.top}), ` +
      `${Math.round(m.scale * 100)}%` + (m.primary ? " main" : ""));
    const scr = bat.data.screen;
    live.append(this.pos, field("", this.swatch, this.colorText),
      hintEl(screens.length ? "Screens: " + screens.join(";  ") : `Screen: ${scr[0]} x ${scr[1]}`),
      keyLabel(hintEl(""), "Press {pick} to save the position and color, and copy the position.",
        'Choose a key for "Pick a spot" in Settings > Hotkeys: it saves the position and color.'));
    const saved = card("Saved");
    keyLabel(saved.querySelector(".card-title span"), "Saved with {pick}", "Saved");
    this.saved = null;
    this.savedText = el('<div class="dim">Nothing saved yet.</div>');
    const copyPos = el('<button class="btn">Copy position</button>');
    copyPos.onclick = () => this.saved && copy(`${this.saved.x}x${this.saved.y}`);
    const copyColor = el('<button class="btn">Copy color</button>');
    copyColor.onclick = () => this.saved && this.saved.color && copy(this.saved.color);
    saved.append(this.savedText, field("", copyPos, copyColor));
    const ar = card("Pick an area");
    const pick = el('<button class="btn">Select area on screen</button>');
    pick.onclick = () => bat.call("overlay_pick", this.id, "area", "area");
    this.area = null;
    this.areaText = el('<div class="dim" style="white-space:pre-line">No area picked yet.</div>');
    this.copyArea = el('<button class="btn" disabled>Copy area</button>');
    this.copyArea.onclick = () => this.area && copy(areaCode(this.area));
    ar.append(field("", pick), this.areaText, field("", this.copyArea));
    this.mount({v: [{h: [live, saved]}, ar]});
  }

  mouse(m) {
    this.pos.textContent = `X ${m.x}    Y ${m.y}`;
    if (m.color) { this.swatch.style.background = m.color; this.colorText.textContent = `${m.color}   ·   RGB ${rgbOf(m.color)}`; }
    else this.colorText.textContent = "(cannot read)";
  }

  handle(m) {
    if (m.t === "saved") {
      this.saved = m;
      this.savedText.textContent = `Position ${m.x}x${m.y}` + (m.color ? `   ·   Color ${m.color}` : "");
    } else super.handle(m);
  }

  overlay(m) {
    if (!m.value || m.kind !== "area") return;
    const [l, t, r, b] = m.value;
    this.area = m.value;
    this.areaText.textContent = `Left ${l} · Top ${t} · Right ${r} · Bottom ${b}   (${r - l} x ${b - t} pixels)\nIn macro code: ${areaCode(m.value)}`;
    this.copyArea.disabled = false;
  }
}

const areaCode = a => `${a[0]}x${a[1]}, ${a[2]}x${a[3]}`;
const rgbOf = hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16)).join(", ");

async function copy(text) {
  const r = await bat.call("copy_text", text);
  if (r && r.ok) return;
  try {   // not on Windows (the design preview): the browser's own clipboard
    await navigator.clipboard.writeText(text);
    bat.toast(`Copied: ${text}`, "ok");
  } catch (e) {
    bat.toast("Could not copy: " + ((r && r.message) || e), "error");
  }
}

Object.assign(window, {ScreenFinderPage, ScreenInfoPage});
