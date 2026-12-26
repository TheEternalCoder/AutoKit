/* "The last 31 days" on Home: one column for each day, as tall as the time the tools ran.
   Point at a day (or use the arrow keys) to read it; "Table" shows the same numbers as text. */
"use strict";

class DayChart {
  constructor() {
    this.el = card("The last 31 days", '<span class="grow"></span><button class="btn btn-sm as-table">Table</button>');
    this.el.dataset.minw = 320;
    this.sum = hintEl("");
    this.body = el('<div></div>');
    this.el.append(this.sum, this.body);
    this.button = this.el.querySelector(".as-table");
    this.button.onclick = () => { this.table = !this.table; this.render(this.st); };
    this.table = false;
    this.at = null;            // the day that is read now (0 = 30 days ago, 30 = today)
  }

  /* 0, 15 min, 30 min ... : at most 4 steps, always a round time */
  static ticks(most) {
    const steps = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400];
    const step = steps.find(s => most / s <= 4) || Math.ceil(most / 4 / 86400) * 86400;
    const n = Math.max(1, Math.ceil(most / step));
    return Array.from({length: n + 1}, (_, i) => i * step);
  }

  days(st) {
    const [y, m, d] = String(st.today || "").split("-").map(Number);
    return Array.from({length: 31}, (_, i) => {
      const date = new Date(y, m - 1, d - 30 + i);
      const key = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
      const tools = (st.days || {})[key] || {};
      const rows = st.rows.filter(r => tools[r.tool]).map(r => ({r, name: (bat.tools[r.tool] || {name: r.tool}).name, ...tools[r.tool]}));
      return {date, rows, today: i === 30, seconds: rows.reduce((s, r) => s + r.seconds, 0), runs: rows.reduce((s, r) => s + r.runs, 0)};
    });
  }

  static dayName(d, long = false) {
    if (d.today) return "Today";
    return d.date.toLocaleDateString("en-US", long ? {weekday: "short", month: "short", day: "numeric"} : {month: "short", day: "numeric"});
  }

  static did(r) {
    return `${Number(r.count).toLocaleString("en-US")} ${r.count === 1 ? r.r.one : r.r.many}`;
  }

  render(st) {
    if (!st || !st.today) return;
    this.st = st;
    const days = this.list = this.days(st), used = days.filter(d => d.runs);
    this.button.style.display = used.length ? "" : "none";
    this.button.textContent = this.table ? "Chart" : "Table";
    if (!used.length) {
      this.sum.textContent = "Each day you use AutoKit gets a column here: how long the tools ran.";
      this.body.replaceChildren();
      return;
    }
    const total = used.reduce((s, d) => s + d.seconds, 0);
    this.sum.textContent = `The tools ran for ${fmtSpan(total)} on ${used.length} day${used.length === 1 ? "" : "s"}.`;
    this.body.replaceChildren(this.table ? this.asTable(used) : this.asChart(days));
  }

  asTable(used) {
    const box = el('<div class="dc-table"><div class="dc-row st-head"><span>Day</span><span>Time</span><span>What</span></div></div>');
    for (const d of used.slice().reverse()) {
      const row = el('<div class="dc-row"><span></span><span></span><span class="dim"></span></div>');
      row.children[0].textContent = DayChart.dayName(d, true);
      row.children[1].textContent = fmtSpan(d.seconds);
      row.children[2].textContent = d.rows.map(r => `${r.name}: ${DayChart.did(r)}`).join(", ");
      box.append(row);
    }
    return box;
  }

  asChart(days) {
    const ticks = DayChart.ticks(Math.max(...days.map(d => d.seconds))), top = ticks[ticks.length - 1];
    const box = el('<div class="dc" tabindex="0" role="group"><div class="dc-plot"><div class="dc-cols"></div></div><div class="dc-x"></div><div class="dc-tip" hidden></div></div>');
    box.dataset.nosave = "1";
    box.setAttribute("aria-label", `How long the tools ran on each of the last 31 days. ${this.sum.textContent} Use the left and right arrow keys to read each day.`);
    const plot = box.querySelector(".dc-plot"), cols = box.querySelector(".dc-cols"), x = box.querySelector(".dc-x"), tip = box.querySelector(".dc-tip");
    for (const t of ticks) {
      const line = el('<div class="dc-line"><span></span></div>');
      line.style.bottom = t / top * 100 + "%";
      line.firstChild.textContent = t ? fmtSpan(t) : "0";
      plot.prepend(line);
    }
    days.forEach((d, i) => {
      const col = el('<div class="dc-col"><i></i></div>');
      const bar = col.firstChild;
      if (d.runs) bar.style.height = `max(2px, ${(d.seconds / top * 100).toFixed(2)}%)`; else bar.remove();
      cols.append(col);
      if ((30 - i) % 7 === 0) {
        const name = el("<span></span>");
        name.textContent = DayChart.dayName(d);
        name.style.left = (i + .5) / 31 * 100 + "%";
        x.append(name);
      }
    });
    const read = i => {
      for (const c of cols.querySelectorAll(".on")) c.classList.remove("on");
      this.at = i;
      tip.hidden = i === null;
      if (i === null) return;
      const d = days[i];
      cols.children[i].classList.add("on");
      const head = el('<div class="dc-head"><b></b><span></span></div>');
      head.children[0].textContent = d.runs ? fmtSpan(d.seconds) : "Not used";
      head.children[1].textContent = DayChart.dayName(d, true);
      tip.replaceChildren(head, ...d.rows.map(r => {
        const row = el('<div class="dc-item"><b></b><span></span></div>');
        row.children[0].textContent = fmtSpan(r.seconds);
        row.children[1].textContent = `${r.name} · ${DayChart.did(r)}`;
        return row;
      }));
      const c = cols.getBoundingClientRect(), b = box.getBoundingClientRect(), one = c.width / 31;      // beside its column
      const left = c.left - b.left + i * one, right = left + one + 8, w = tip.offsetWidth;
      tip.style.left = Math.max(0, right + w <= box.clientWidth ? right : left - 8 - w) + "px";
      tip.style.top = `${Math.max(0, 128 - tip.offsetHeight)}px`;
    };
    plot.addEventListener("pointermove", e => {
      const r = cols.getBoundingClientRect();
      const i = Math.floor((e.clientX - r.left) / r.width * 31);
      read(i >= 0 && i < 31 ? i : null);
    });
    plot.addEventListener("pointerleave", () => read(document.activeElement === box ? this.at : null));
    box.addEventListener("focus", () => { if (box.matches(":focus-visible")) read(this.at ?? 30); });
    box.addEventListener("blur", () => read(null));
    box.addEventListener("keydown", e => {
      const step = {ArrowLeft: -1, ArrowRight: 1, Home: -31, End: 31}[e.key];
      if (e.key === "Escape") return read(null);
      if (!step) return;
      e.preventDefault();
      read(Math.max(0, Math.min(30, (this.at ?? 30) + step)));
    });
    return box;
  }
}

Object.assign(window, {DayChart});
