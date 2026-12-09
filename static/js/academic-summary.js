/* Principal / admin -> Academic summary (/api/v1/reports/academic-summary). Graphs are plain SVG built here. */
(function () {
  "use strict";
  const VA = window.VistAdmin;
  const esc = VA.escapeHtml;
  const $ = function (id) { return document.getElementById(id); };
  const API = "/api/v1/reports/academic-summary";
  const SVG = "http://www.w3.org/2000/svg";
  let MIN = 75;

  function pct(v) { return v == null ? "—" : v + "%"; }
  function kpis(id, items) {
    $(id).innerHTML = items.map(function (x) {
      return '<div class="kpi"><div class="kpi-label">' + esc(x[0]) + '</div><div class="kpi-value">' + esc(String(x[1])) + "</div></div>";
    }).join("");
  }
  function rows(id, list, cells, empty, firstNum, flagCol) {
    const tb = $(id).tBodies[0];
    const n = $(id).tHead.rows[0].cells.length;
    tb.innerHTML = list.length ? list.map(function (r) {
      return "<tr>" + cells(r).map(function (v, i) {
        const cls = [];
        if (i >= firstNum && !(Array.isArray(v))) cls.push("num");
        if (flagCol === i && v && v !== "0" && v !== 0) cls.push("as-flag");
        if (Array.isArray(v)) { cls.push("as-list"); v = v.join(", "); }
        return "<td" + (cls.length ? ' class="' + cls.join(" ") + '"' : "") + ">" + esc(String(v)) + "</td>";
      }).join("") + "</tr>";
    }).join("") : '<tr><td colspan="' + n + '">' + esc(empty) + "</td></tr>";
  }

  function el(name, attrs, text) {
    const e = document.createElementNS(SVG, name);
    Object.keys(attrs || {}).forEach(function (k) { e.setAttribute(k, attrs[k]); });
    if (text != null) e.textContent = text;
    return e;
  }
  // Horizontal bars: [{label, value}], scale to max; an optional dashed minimum line.
  function hbars(box, items, opts) {
    box.innerHTML = "";
    if (!items.length) return;
    const W = 760, left = 250, right = 50, rowH = 20, top = opts.limit != null ? 18 : 6;
    const H = top + rowH * items.length + 18, max = opts.max || 100, plot = W - left - right;
    const s = el("svg", { viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": opts.title });
    s.appendChild(el("title", {}, opts.title));
    items.forEach(function (it, i) {
      const y = top + i * rowH;
      s.appendChild(el("text", { x: left - 6, y: y + 14, "text-anchor": "end" }, it.label.length > 40 ? it.label.slice(0, 39) + "…" : it.label));
      const w = Math.max(0, plot * (it.value || 0) / max);
      s.appendChild(el("rect", { x: left, y: y + 3, width: w, height: rowH - 6, rx: 2, "class": "bar" + (it.warn ? " warn" : "") }));
      s.appendChild(el("text", { x: left + w + 4, y: y + 14 }, String(it.value) + (opts.suffix || "")));
    });
    if (opts.limit != null) {
      const x = left + plot * opts.limit / max;
      s.appendChild(el("line", { x1: x, x2: x, y1: top - 4, y2: H - 16, "class": "limit" }));
      s.appendChild(el("text", { x: x + 4, y: 12 }, opts.limit + "% minimum"));
    }
    box.appendChild(s);
  }
  function trend(box, weeks) {
    box.innerHTML = "";
    const pts = weeks.filter(function (w) { return w.average != null; });
    if (pts.length < 2) { box.innerHTML = '<p class="cc-meta">Not enough weeks yet for a trend.</p>'; return; }
    const W = 760, H = 220, l = 40, r = 16, t = 12, b = 30, pw = W - l - r, ph = H - t - b;
    const s = el("svg", { viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Attendance week by week" });
    s.appendChild(el("title", {}, "Attendance week by week"));
    [0, 25, 50, 75, 100].forEach(function (v) {
      const y = t + ph - ph * v / 100;
      s.appendChild(el("line", { x1: l, x2: W - r, y1: y, y2: y, "class": "axis" }));
      s.appendChild(el("text", { x: l - 6, y: y + 4, "text-anchor": "end" }, v + "%"));
    });
    const ym = t + ph - ph * MIN / 100;
    s.appendChild(el("line", { x1: l, x2: W - r, y1: ym, y2: ym, "class": "limit" }));
    const step = pts.length > 1 ? pw / (pts.length - 1) : 0;
    const d = pts.map(function (p, i) { return (i ? "L" : "M") + (l + i * step).toFixed(1) + " " + (t + ph - ph * p.average / 100).toFixed(1); }).join(" ");
    s.appendChild(el("path", { d: d, "class": "trend" }));
    const every = Math.max(1, Math.ceil(pts.length / 10));
    pts.forEach(function (p, i) {
      const x = l + i * step, y = t + ph - ph * p.average / 100;
      const c = el("circle", { cx: x, cy: y, r: 3, "class": "dot" });
      c.appendChild(el("title", {}, "Week of " + p.week + ": " + p.average + "% (" + p.classes + " classes)"));
      s.appendChild(c);
      if (i % every === 0) s.appendChild(el("text", { x: x, y: H - 10, "text-anchor": "middle" }, String(p.week).slice(5)));
    });
    box.appendChild(s);
  }

  function chosen() {
    return Array.prototype.slice.call(document.querySelectorAll("#as-terms input:checked")).map(function (i) { return i.value; });
  }
  async function loadTerms() {
    const r = await VA.fetchJson(API + "/terms");
    if (!r.ok) { $("as-error").textContent = "Could not load the terms."; $("as-error").hidden = false; return; }
    const box = $("as-terms");
    box.innerHTML = r.body.length ? r.body.map(function (t, i) {
      return '<label><input type="checkbox" value="' + esc(t.label) + '"' + (t.open ? " checked" : "") + ' data-i="' + i + '" /> ' + esc(t.label) +
        (t.open ? "" : ' <span class="muted">(closed)</span>') + "</label>";
    }).join("") : '<p class="cc-meta">No terms yet.</p>';
    if (chosen().length) load();
  }

  async function load() {
    const terms = chosen();
    if (!terms.length) { VA.toast("Choose at least one term.", "error"); return; }
    const q = "?terms=" + encodeURIComponent(terms.join("||"));
    $("as-pdf").href = API + "/pdf" + q;
    $("as-pdf").setAttribute("aria-disabled", "false");
    $("as-show").disabled = true;
    const r = await VA.fetchJson(API + q);
    $("as-show").disabled = false;
    if (!r.ok) { $("as-error").textContent = (r.body && r.body.error && r.body.error.message) || "Could not load the summary."; $("as-error").hidden = false; return; }
    $("as-error").hidden = true;
    const d = r.body;
    MIN = d.minimum;
    $("as-span").textContent = (d.from_date ? "From " + d.from_date + " to " : "Up to ") + d.to_date + " · " + d.courses + " course section(s).";
    $("as-report").hidden = false;
    const k = d.kpis;
    kpis("as-kpis", [["Classes held", k.classes_held], ["Marked on time", pct(k.marked_on_time)], ["Not marked", k.unmarked], ["Marked late", k.late],
      ["Average attendance", pct(k.average)], ["Students below " + MIN + "%", k.at_risk]]);

    const t = d.teachers.filter(function (x) { return x.held || x.results_due; });
    hbars($("as-t-chart"), t.filter(function (x) { return x.unmarked; }).slice(0, 18).map(function (x) { return { label: x.teacher, value: x.unmarked, warn: true }; }),
      { title: "Classes not marked, by teacher", max: Math.max(1, Math.max.apply(null, t.map(function (x) { return x.unmarked; }).concat([1]))) * 1.15 });
    rows("as-teachers", t, function (x) {
      return [x.teacher, x.held, x.on_time, x.late, x.unmarked, pct(x.marked_on_time), x.results_due, x.results_pending, x.office_pending,
        x.unmarked_classes.length ? x.unmarked_classes.concat(x.unmarked > x.unmarked_classes.length ? ["…"] : []) : ["—"]];
    }, "No classes held yet in these terms.", 1, 4);

    const res = d.results;
    kpis("as-r-kpis", [["Courses due", res.length], ["Published", res.filter(function (x) { return x.stage === "Published"; }).length],
      ["Waiting on teachers", res.filter(function (x) { return x.waiting_on === "teacher"; }).length],
      ["Waiting on the office", res.filter(function (x) { return x.waiting_on === "office"; }).length]]);
    rows("as-results", res.filter(function (x) { return x.stage !== "Published"; }), function (x) {
      return [x.course, x.section, x.term, x.teacher, x.students, pct(x.marks_entered), x.stage];
    }, res.length ? "Every result due is published." : "No course in these terms has ended yet.", 4);

    const cls = d.classes.filter(function (c) { return c.average != null; });
    hbars($("as-c-chart"), cls.slice(0, 25).map(function (c) { return { label: c.code + " " + c.section + " · " + c.teacher, value: c.average, warn: c.average < MIN }; }),
      { title: "Average attendance by class", limit: MIN, suffix: "%" });
    rows("as-classes", d.classes, function (c) { return [c.course, c.section, c.term, c.teacher, c.held, c.students, pct(c.average), c.below]; },
      "No classes yet.", 4, 7);

    trend($("as-w-chart"), d.trend);

    const pr = d.programs.filter(function (x) { return x.average != null; });
    hbars($("as-p-chart"), pr.map(function (x) { return { label: x.program + (x.semester ? " · sem " + x.semester : ""), value: x.average, warn: x.average < MIN }; }),
      { title: "Average attendance by program and semester", limit: MIN, suffix: "%" });
    rows("as-programs", pr, function (x) { return [x.name !== x.program ? x.program + " — " + x.name : x.program, x.semester || "—", x.students, pct(x.average)]; },
      "No attendance yet.", 1);

    rows("as-risk", d.at_risk, function (x) { return [x.name, x.roll_number, x.course, x.section, x.term, x.classes, x.missed, pct(x.percentage)]; },
      "Nobody is below " + MIN + "%.", 5);
  }

  $("as-show").addEventListener("click", load);
  loadTerms();
})();
