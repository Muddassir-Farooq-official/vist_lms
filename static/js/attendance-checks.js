/* Attendance checks (principal and administration): changes to class registers that may favour a student, and
   registers teachers sent late with their penalty. API: /api/v1/attendance/checks (app/attendance/integrity.py). */
(function () {
  "use strict";
  const VA = window.VistAdmin;
  const API = "/api/v1/attendance/checks";
  const root = document.getElementById("ck-root");
  const esc = VA.escapeHtml;
  let show = "open";

  function money(v) { return "Rs. " + Number(v || 0).toLocaleString(undefined, { maximumFractionDigits: 0 }); }
  function cls(c) { return c ? esc(c.course) + "<small class=\"ac-meta\"> · " + esc(VA.formatDateLong ? VA.formatDateLong(c.date) : c.date) + "</small>" : "—"; }
  const PEN = { DUE: ["warn", "Next payslip"], ON_PAYSLIP: ["ok", "On payslip"], WAIVED: ["muted", "Waived"] };

  async function draw() {
    const r = await VA.fetchJson(API + "?show=" + show);
    if (!r.ok) { root.innerHTML = '<p class="dash-alert error">' + esc((r.body && r.body.error && r.body.error.message) || "Could not load the checks.") + "</p>"; return; }
    const d = r.body, open = d.items.filter(function (x) { return !x.checked_at; });
    const due = d.penalties.filter(function (p) { return p.status === "DUE"; });
    root.innerHTML =
      '<div class="ac-kpis">' +
        '<div class="ac-kpi' + (open.length ? " warn" : "") + '"><small>CHANGES TO CHECK</small><b>' + open.length + "</b></div>" +
        '<div class="ac-kpi"><small>TEACHERS</small><b>' + d.teachers.length + "</b></div>" +
        '<div class="ac-kpi"><small>LATE REGISTERS (6 MONTHS)</small><b>' + d.penalties.length + "</b></div>" +
        '<div class="ac-kpi"><small>PENALTIES ON NEXT PAYSLIPS</small><b>' + money(due.reduce(function (a, p) { return a + Number(p.amount); }, 0)) + "</b></div></div>" +
      '<section class="panel"><div class="ac-bar"><h2>Changes that may favour a student</h2><div class="ac-actions">' +
        '<label class="ac-check"><input type="checkbox" id="ck-all"' + (show === "all" ? " checked" : "") + "> Show checked ones too</label></div></div>" +
        '<p class="ac-meta">A teacher changed a student to present after first saving the register, did it for the same student again and again, changed a register more than a day after the class, or lifted a student over the attendance limit. Teachers see a note that changes are recorded.</p>' +
        (d.teachers.length ? '<p class="ac-meta">By teacher: ' + d.teachers.map(function (t) { return "<b>" + esc(t.teacher || "—") + "</b> " + t.flags + " change" + (t.flags === 1 ? "" : "s") + " (" + t.students + " student" + (t.students === 1 ? "" : "s") + ")"; }).join(" · ") + "</p>" : "") +
        (d.items.length ? '<div class="ac-table-wrap"><table class="dash-table"><thead><tr><th>When</th><th>Teacher</th><th>Student</th><th>Class</th><th>Change</th><th>Why it is flagged</th><th></th></tr></thead><tbody>' +
          d.items.map(function (x) {
            return "<tr><td>" + esc(VA.formatDateTime(x.created_at)) + "</td><td>" + esc(x.teacher || "—") + (x.applied_by && x.applied_by !== x.teacher ? '<small class="ac-meta">approved by ' + esc(x.applied_by) + "</small>" : "") +
              "</td><td>" + esc(x.student || "—") + (x.roll ? '<small class="ac-meta">' + esc(x.roll) + "</small>" : "") + "</td><td>" + cls(x["class"]) + "</td><td>" +
              esc(x.from.charAt(0) + x.from.slice(1).toLowerCase()) + " → " + esc(x.to.charAt(0) + x.to.slice(1).toLowerCase()) + "</td><td>" +
              x.kind_labels.map(function (k) { return '<span class="pill warn">' + esc(k) + "</span>"; }).join(" ") + (x.detail ? '<small class="ac-meta">' + esc(x.detail) + "</small>" : "") + "</td><td>" +
              (x.checked_at ? '<small class="ac-meta">Checked by ' + esc(x.checked_by || "—") + (x.check_note ? ": " + esc(x.check_note) : "") + "</small>"
                : '<button type="button" class="ac-link-btn" data-check="' + esc(x.id) + '">Mark checked</button>') + "</td></tr>";
          }).join("") + "</tbody></table></div>" : '<p class="empty-state">Nothing to check.</p>') + "</section>" +
      '<section class="panel"><h2>Late registers</h2><p class="ac-meta">Sent ' + d.settings.late_after_days + " or more days after the class" +
        (d.settings.late_after_days ? "" : " (switched off)") + ". Each approved one takes " + money(d.settings.late_penalty) + " from the teacher's next payslip. Change both in Settings → Attendance.</p>" +
        (d.penalties.length ? '<div class="ac-table-wrap"><table class="dash-table"><thead><tr><th>Approved</th><th>Teacher</th><th>Class</th><th class="num">Days late</th><th class="num">Penalty</th><th>Status</th><th></th></tr></thead><tbody>' +
          d.penalties.map(function (p) {
            const st = PEN[p.status] || ["muted", p.status];
            return "<tr><td>" + esc(p.on_date) + "</td><td>" + esc(p.teacher) + "</td><td>" + cls(p["class"]) + '</td><td class="num">' + p.days_late + '</td><td class="num">' + money(p.amount) +
              '</td><td><span class="pill ' + st[0] + '">' + st[1] + "</span>" + (p.waive_reason ? '<small class="ac-meta">' + esc(p.waived_by || "") + ": " + esc(p.waive_reason) + "</small>" : "") + "</td><td>" +
              (p.status === "DUE" ? '<button type="button" class="ac-link-btn" data-waive="' + esc(p.id) + '">Waive</button>' : "") + "</td></tr>";
          }).join("") + "</tbody></table></div>" : '<p class="empty-state">No late registers.</p>') + "</section>";
  }

  root.addEventListener("change", function (e) { if (e.target.id === "ck-all") { show = e.target.checked ? "all" : "open"; draw(); } });
  root.addEventListener("click", async function (e) {
    const c = e.target.closest("[data-check]"), w = e.target.closest("[data-waive]");
    if (c) {
      const note = await VA.ask({ title: "Mark as checked", intro: "Say what you found (optional), e.g. the student had a medical note.", label: "Note", input: "textarea", required: false, ok: "Mark checked" });
      if (note === null) return;
      const r = await VA.fetchJson(API + "/flags/" + c.getAttribute("data-check") + "/checked", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ note: note || null }) });
      if (r.ok) { VA.toast("Marked checked."); draw(); } else VA.toast("Could not save it.");
    }
    if (w) {
      const reason = await VA.ask({ title: "Waive the penalty", intro: "It will not be taken from the teacher's pay. The reason is kept.", label: "Reason", input: "textarea", min: 5, required: true, ok: "Waive" });
      if (reason === null) return;
      const r = await VA.fetchJson(API + "/penalties/" + w.getAttribute("data-waive") + "/waive", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason: reason }) });
      if (r.ok) { VA.toast("Waived."); draw(); } else VA.toast((r.body && r.body.error && r.body.error.message) || "Could not waive it.");
    }
  });
  draw();
})();
