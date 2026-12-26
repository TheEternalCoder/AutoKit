/* The Web page: AutoKit's hidden web browser (Microsoft Edge without a window). A small live picture
   of the website: click on it to click in the website, type to type into it, the wheel scrolls. It
   never touches your mouse or keyboard: all of it happens inside the hidden page. */
"use strict";

const WEB_W = 1280, WEB_H = 800;           // the hidden page's size (core/hiddenweb.py)
const WEB_KEYS = {Enter: "Enter", Tab: "Tab", Escape: "Escape", Backspace: "Backspace", Delete: "Delete", ArrowUp: "Up",
                  ArrowDown: "Down", ArrowLeft: "Left", ArrowRight: "Right", PageUp: "PageUp", PageDown: "PageDown", Home: "Home", End: "End"};

class WebPage extends FormPage {
  constructor(t) {
    super(t);
    this.visible = false;
    this.busy = false;
    this.typed = "";
    // -- the address
    const go = card("Website");
    this.url = el('<input class="input mono" spellcheck="false" placeholder="https://www.example.com" maxlength="2000">');
    this.url.dataset.nosave = "1";
    this.url.value = (bat.data.settings.web || {}).url || "";
    this.url.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); this.open(); } });
    const btn = (text, title, fn, cls = "btn") => { const b = el(`<button class="${cls}" title="${esc(title)}">${text}</button>`); b.onclick = fn; return b; };
    const bar = el('<div class="row web-bar"></div>');
    bar.append(btn("←", "Back", () => this.act("back")), btn("⟳", "Load it again", () => this.act("reload")), this.url,
               btn("Open", "Open this website in the hidden browser", () => this.open(), "btn btn-primary"),
               btn("Close", "Close the website (and the hidden browser: it forgets everything)", () => this.act("close")));
    this.status = el('<div class="hint web-status">The hidden browser is closed. Open a website to start it.</div>');
    go.append(bar, this.status);
    // -- what it shows
    const look = card("What the hidden browser shows", '<span class="grow"></span>');
    const tools = look.querySelector(".card-title");
    tools.append(btn("Copy its text", "Copies all the text of the website", () => this.copyText(), "btn btn-sm"),
                 btn("Copy as macro code", "Copies WebOpen(\"...\") with this address", () => this.copyCode(), "btn btn-sm"));
    this.view = el('<div class="web-view" tabindex="0"><img alt=""><div class="web-empty">Nothing is open yet.</div></div>');
    this.view.title = "Click to click in the website, then type to type into it. The wheel scrolls.";
    this.img = this.view.querySelector("img");
    look.append(this.view, hintEl("This browser is hidden: it never moves your mouse or uses your keyboard, and your own " +
      "browser is not touched. It has no sign-ins and no history, and it forgets everything when it closes: after 5 minutes " +
      "without use, or with Close."));
    // -- how to use it
    const use = card("Use it in a macro or a detector");
    use.append(el(`<div class="code-sample">WebOpen("https://www.example.com")<br>if WebHas("In stock"):<br>&nbsp;&nbsp;&nbsp;&nbsp;Notify("It is in stock!")<br>end</div>`),
      hintEl("Macro commands: WebOpen, WebHas, WaitForWebText, WebText, WebClick, WebType, WebPress, WebScroll, WebScreenshot, " +
             "WebFindImage, WebClose ... (all of them, with examples, in the Macro page's Language .txt). A detector: " +
             "\"A website shows a text\". A macro uses this same hidden page: you can watch it here."));
    this.mount({v: [go, look, use]});
    // -- clicks, keys and the wheel go into the hidden page
    this.view.addEventListener("click", e => {
      if (!this.img.src) return;
      const r = this.img.getBoundingClientRect();
      const x = (e.clientX - r.left) / r.width * WEB_W, y = (e.clientY - r.top) / r.height * WEB_H;
      if (x < 0 || y < 0 || x > WEB_W || y > WEB_H) return;
      this.act("click", [Math.round(x), Math.round(y)]);
    });
    let wheel = 0, wheelJob = null;
    this.view.addEventListener("wheel", e => {
      if (!this.img.src) return;
      e.preventDefault();
      wheel += e.deltaY;
      clearTimeout(wheelJob);
      wheelJob = setTimeout(() => { const dy = wheel; wheel = 0; this.act("scroll", dy); }, 120);
    }, {passive: false});
    this.view.addEventListener("keydown", e => {
      if (!this.img.src || e.ctrlKey || e.altKey || e.metaKey) return;
      if (WEB_KEYS[e.key]) { e.preventDefault(); this.flushTyped(); this.act("key", WEB_KEYS[e.key]); return; }
      if (e.key.length === 1) { e.preventDefault(); this.typed += e.key; clearTimeout(this.typeJob); this.typeJob = setTimeout(() => this.flushTyped(), 150); }
    });
    this.view.addEventListener("paste", e => {
      const text = e.clipboardData && e.clipboardData.getData("text");
      if (text && this.img.src) { e.preventDefault(); this.flushTyped(); this.act("type", text); }
    });
  }

  saveSoon() {}                 // (nothing to save: the address is kept when a website opens)

  show() {
    this.visible = true;
    this.refresh();
    clearInterval(this.timer);
    this.timer = setInterval(() => { if (!document.hidden) this.refresh(); }, 900);
  }

  hide() {
    this.visible = false;
    clearInterval(this.timer);
  }

  stateChanged(open) {
    if (!open) this.showPicture(null);
    if (this.visible) this.refresh();
  }

  async open() {
    const url = this.url.value.trim();
    if (!url) return bat.toast("Write the address of a website first.", "warn");
    this.status.textContent = "Opening " + url + " ...";
    const r = await bat.call("web_open", url).catch(e => ({ok: false, message: String(e.message || e)}));
    if (!r.ok) { this.status.textContent = r.message; return bat.toast(r.message, "warn", 7000); }
    this.url.value = r.url;
    this.refresh();
  }

  async act(what, value = null) {
    const r = await bat.call("web_do", what, value).catch(e => ({ok: false, message: String(e.message || e)}));
    if (!r.ok) bat.toast(r.message, "warn", 6000);
    else if (what === "back" && !r.back) bat.toast("There is no page to go back to.", "info", 3000);
    if (what === "close") {
      this.showPicture(null);
      if (r.ok) this.status.textContent = r.all ? "The hidden browser is closed. It forgot everything."
        : "The website is closed. (A detector still uses the hidden browser.)";
      return;
    }
    this.refresh();
  }

  flushTyped() {
    clearTimeout(this.typeJob);
    if (!this.typed) return;
    const text = this.typed;
    this.typed = "";
    this.act("type", text);
  }

  async refresh() {
    if (this.busy) return;
    this.busy = true;
    try {
      const r = await bat.call("web_view");
      if (!r.ok) { this.status.textContent = r.message; return; }
      if (!r.open) {
        this.showPicture(null);
        if (!/^Opening /.test(this.status.textContent)) this.status.textContent = "The hidden browser is closed. Open a website to start it.";
        return;
      }
      this.showPicture(r.image);
      this.status.textContent = (r.title ? r.title + "  ·  " : "") + r.url;
      if (document.activeElement !== this.url) this.url.value = r.url;
    } catch (e) {
      /* the app is busy: the next time */
    } finally {
      this.busy = false;
    }
  }

  showPicture(src) {
    if (src) this.img.src = src;
    else this.img.removeAttribute("src");
    this.view.classList.toggle("has", !!src);
  }

  async copyText() {
    const r = await bat.call("web_do", "text").catch(e => ({ok: false, message: String(e.message || e)}));
    if (!r.ok) return bat.toast(r.message, "warn", 5000);
    copy(r.text);
  }

  copyCode() {
    const url = this.url.value.trim();
    if (!url) return bat.toast("Open a website first.", "warn");
    copy(`WebOpen("${url.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}")`);
  }
}
