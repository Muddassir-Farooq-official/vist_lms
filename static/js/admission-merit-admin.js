(function () {
  "use strict";

  // Admin → Admission bot → Tests & merit: who booked each test / interview time and their results, and merit lists
  // (seats, who is waiting for what, the next list, publishing it, and how each list's offers stand).
  // API: /api/v1/admission-bot/admin/exams, /exams/results, /merit
  const VA = window.VistAdmin, esc = VA.escapeHtml;
  const $ = function (id) { return document.getElementById(id); };
  const API = "/api/v1/admission-bot/admin";
  const OFFER = { OFFERED: ["Waiting", "warn"], ACCEPTED: ["Accepted", "ok"], DECLINED: ["Declined", "none"], EXPIRED: ["Ran out", "bad"] };
  let slots = [], open = null, merit = null;

  function msg(r, fallback) { return (r.body && r.body.error && r.body.error.message) || fallback; }
  function json(method, body) { return { method: method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }; }
  function pill(t, k) { return '<span class="ab-pill ' + k + '">' + esc(t) + "</span>"; }
  function pct(v) { return v == null ? "—" : (Math.round(v * 100) / 100) + "%"; }

  // ------------------------------------------------------------------ tests and interviews
  async function loadExams() {
    const r = await VA.fetchJson(API + "/exams");
    if (!r.ok) return;
    slots = r.body.slots;
    $("mt-empty").hidden = slots.length > 0;
    $("mt-slots").innerHTML = slots.map(function (x) {
      return '<li><button type="button" class="ab-chat-item' + (open === x.id ? " active" : "") + '" data-slot="' + esc(x.id) + '"><b>' + (x.kind === "test" ? "Entry test" : "Interview") +
        "</b> · " + esc(x.label) + '<br><small class="cc-meta">' + x.booked + " of " + x.capacity + " booked</small></button></li>";
    }).join("");
    if (open) drawPeople();
  }
  function drawPeople() {
    const x = slots.find(function (s) { return s.id === open; });
    if (!x) { $("mt-people").hidden = true; return; }
    $("mt-people").hidden = false;
    $("mt-slot-title").textContent = (x.kind === "test" ? "Entry test" : "Interview") + " · " + x.label;
    $("mt-col").textContent = x.kind === "test" ? "Score (or absent)" : "Result";
    $("mt-rows").innerHTML = x.people.length ? x.people.map(function (p) {
      const cell = x.kind === "test"
        ? '<input class="text-input small-num" data-score placeholder="65/100" value="' + esc(p.score == null ? "" : p.score + "%") + '"' + (p.absent ? " disabled" : "") + '> ' +
          '<label class="check-row inline"><input type="checkbox" data-absent' + (p.absent ? " checked" : "") + "> Absent</label>"
        : '<select class="select-input small-select" data-result><option value="">No result yet</option>' + [["PASS", "Passed"], ["FAIL", "Not passed"], ["ABSENT", "Absent"]].map(function (o) {
          return '<option value="' + o[0] + '"' + (p.result === o[0] ? " selected" : "") + ">" + o[1] + "</option>"; }).join("") + "</select>";
      return '<tr data-id="' + esc(p.id) + '"><td><b>' + esc(p.roll_no) + "</b></td><td>" + esc(p.name) + '<br><small class="cc-meta">' + esc(p.ref) + "</small></td><td>" +
        esc(p.program) + "</td><td>" + cell + "</td></tr>";
    }).join("") : '<tr><td colspan="4" class="cc-meta">Nobody has booked this time yet.</td></tr>';
  }
  $("mt-slots").addEventListener("click", function (e) {
    const b = e.target.closest("[data-slot]"); if (!b) return;
    open = b.getAttribute("data-slot"); loadExams();
  });
  $("mt-rows").addEventListener("change", function (e) {
    if (e.target.matches("[data-absent]")) { const s = e.target.closest("tr").querySelector("[data-score]"); s.disabled = e.target.checked; if (e.target.checked) s.value = ""; }
  });
  $("mt-save").addEventListener("click", async function () {
    const x = slots.find(function (s) { return s.id === open; }); if (!x) return;
    const results = Array.prototype.map.call($("mt-rows").querySelectorAll("tr[data-id]"), function (tr) {
      const id = tr.getAttribute("data-id");
      if (x.kind === "test") return { id: id, kind: "test", score: tr.querySelector("[data-score]").value.trim(), absent: tr.querySelector("[data-absent]").checked };
      return { id: id, kind: "interview", result: tr.querySelector("[data-result]").value };
    });
    const r = await VA.fetchJson(API + "/exams/results", json("PUT", { results: results }));
    if (!r.ok) return VA.toast(msg(r, "Could not save."), "error");
    VA.toast(r.body.changed ? r.body.changed + " saved. Each of them has been emailed their result." : "Nothing changed.");
    loadExams(); loadMerit();
  });

  // ------------------------------------------------------------------ merit lists
  async function loadMerit() {
    const prog = $("ml-program").value;
    const r = await VA.fetchJson(API + "/merit" + (prog ? "?program=" + encodeURIComponent(prog) : ""));
    if (!r.ok) return;
    merit = r.body;
    if (!$("ml-program").options.length || $("ml-program").options.length !== merit.programs.length + 1) {
      $("ml-program").innerHTML = '<option value="">Choose a program</option>' + merit.programs.map(function (p) {
        return '<option value="' + esc(p) + '"' + (p === prog ? " selected" : "") + ">" + esc(p) + "</option>"; }).join("");
    }
    drawMerit();
  }
  function drawMerit() {
    const m = merit, box = $("ml-body");
    if (!m.programs.length) { box.innerHTML = '<p class="empty-state">Tick programs under Admission portal → Merit and eligibility, and give them seats.</p>'; return; }
    if (!m.plan) { box.innerHTML = '<p class="cc-meta">Choose a program to see its seats and make a merit list.</p>'; return; }
    const names = Object.assign({ "": "Open merit" }, m.quotas || {});
    const seats = Object.keys(m.plan).map(function (k) {
      return "<li><b>" + esc(names[k] || k) + "</b>: " + (m.taken[k] || 0) + " of " + m.plan[k] + " taken or offered</li>";
    }).join("");
    const waiting = Object.keys(m.waiting || {}).map(function (k) { return "<li>" + m.waiting[k] + " · " + esc(k) + "</li>"; }).join("");
    const by = new Date(Date.now() + (m.offer_days || 3) * 86400000).toISOString().slice(0, 10);
    let html = '<div class="ab-merit-top"><div><h3 class="ab-h3 flat">Seats</h3><ul class="ab-plain">' + seats + "</ul></div>" +
      (waiting ? '<div><h3 class="ab-h3 flat">Not on the list yet</h3><ul class="ab-plain">' + waiting + "</ul></div>" : "") + "</div>";
    html += '<h3 class="ab-h3">Next merit list (' + (m.lists.length + 1) + ")</h3>";
    if (!m.next.length) {
      html += '<p class="cc-meta">' + (m.candidates ? "No seats are free right now." : "Nobody is eligible yet: they need a confirmed fee, test and interview results.") + "</p>";
    } else {
      html += '<div class="table-scroll"><table class="dash-table"><thead><tr><th>#</th><th>Roll no</th><th>Name</th><th>Seat</th><th>Matric</th><th>Inter</th><th>Test</th><th>Aggregate</th></tr></thead><tbody>' +
        m.next.map(function (x) {
          return "<tr><td>" + x.position + "</td><td>" + esc(x.roll_no || "—") + "</td><td>" + esc(x.name) + '<br><small class="cc-meta">' + esc(x.ref) + "</small></td><td>" +
            esc(names[x.quota] || x.quota) + "</td><td>" + pct(x.matric) + "</td><td>" + pct(x.inter) + "</td><td>" + pct(x.test) + "</td><td><b>" + pct(x.aggregate) + "</b></td></tr>";
        }).join("") + "</tbody></table></div>" +
        '<div class="ab-inline-form"><label for="ml-by">Accept the seat by</label><input id="ml-by" class="text-input" type="date" value="' + by + '">' +
        '<button type="button" class="role-btn" id="ml-publish">Publish merit list ' + (m.lists.length + 1) + " and email them</button></div>";
    }
    if (m.lists.length) {
      html += '<h3 class="ab-h3">Published</h3>' + m.lists.slice().reverse().map(function (l) {
        const c = l.counts;
        return '<details class="ab-list-details"><summary><b>Merit list ' + l.number + "</b> · accept by " + esc(l.accept_by) + " · " + c.ACCEPTED + " accepted, " + c.OFFERED + " waiting, " +
          c.DECLINED + " declined, " + c.EXPIRED + ' ran out</summary><div class="table-scroll"><table class="dash-table"><thead><tr><th>#</th><th>Roll no</th><th>Name</th><th>Seat</th><th>Aggregate</th><th>Answer</th></tr></thead><tbody>' +
          l.offers.map(function (o) {
            const s = OFFER[o.status] || [o.status, "none"];
            return "<tr><td>" + o.position + "</td><td>" + esc(o.roll_no || "—") + "</td><td>" + esc(o.name) + "</td><td>" + esc(names[o.quota] || o.quota) + "</td><td>" + pct(o.aggregate) +
              "</td><td>" + pill(s[0], s[1]) + "</td></tr>";
          }).join("") + "</tbody></table></div></details>";
      }).join("");
    }
    box.innerHTML = html;
  }
  $("ml-program").addEventListener("change", loadMerit);
  $("ml-body").addEventListener("click", async function (e) {
    if (!e.target.closest("#ml-publish")) return;
    const n = merit.next.length;
    const ok = await VA.ask({ title: "Publish merit list " + (merit.lists.length + 1) + "?", intro: n + " applicant" + (n === 1 ? "" : "s") +
      " will be emailed a seat offer for " + merit.program + ", to accept by " + $("ml-by").value + ". This can't be taken back.", input: "none", ok: "Publish" });
    if (!ok) return;
    const r = await VA.fetchJson(API + "/merit", json("POST", { program: merit.program, accept_by: $("ml-by").value }));
    if (!r.ok) return VA.toast(msg(r, "Could not publish."), "error");
    VA.toast("Merit list " + r.body.number + " published: " + r.body.offers + " offers emailed.");
    loadMerit();
    document.dispatchEvent(new CustomEvent("ab:apps-changed"));
  });

  loadExams(); loadMerit();
})();
