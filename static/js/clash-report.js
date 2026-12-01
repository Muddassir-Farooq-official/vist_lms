// Timetable -> Check clashes: every clash in the running timetable, why, and free periods to move a class to.
// "Move here" changes that class's weekly slot from today (the same as Change on the section's page).
(function () {
  "use strict";
  const VA = window.VistAdmin;
  const $ = function (id) { return document.getElementById(id); };
  const esc = function (v) { return VA.escapeHtml(v == null ? "" : String(v)); };
  const WORD = { room: "Room taken", teacher: "Teacher busy", students: "Students busy", enrolled: "Enrolled students busy", unavailable: "Teacher unavailable", limit: "Over a limit", sameday: "Twice in a day", lab: "Not a lab" };
  if (!$("tc-run")) return;
  let rows = [];

  async function run() {
    $("tc-sum").textContent = "Checking…";
    $("tc-list").innerHTML = "";
    const r = await VA.fetchJson("/api/v1/academics/timetable/clashes");
    if (!r.ok) { $("tc-sum").textContent = (r.body && r.body.error && r.body.error.message) || "Could not check."; return; }
    rows = r.body.clashes;
    $("tc-count").textContent = rows.length;
    $("tc-count").hidden = !rows.length;
    $("tc-sum").textContent = rows.length ? rows.length + " clash" + (rows.length === 1 ? "" : "es") + " found in " + r.body.checked + " weekly classes."
      : "No clashes: every room, teacher and class of students is in one place at a time (" + r.body.checked + " weekly classes checked).";
    const warns = r.body.warnings || [];
    if (warns.length) $("tc-sum").textContent += " Also " + warns.length + " thing(s) to check (not clashes) below.";
    $("tc-list").innerHTML = rows.map(function (c, i) {
      return '<div class="clash-help" data-row="' + i + '"><p><span class="clash-kind">' + esc(WORD[c.kind] || c.kind) + "</span> <strong>" + esc(c["class"]) +
        "</strong> · " + esc(c.when) + " · room " + esc(c.room) + "</p><p>" + esc(c.message) + "</p>" +
        (c.suggestions.length ? '<p class="cc-meta">Move ' + esc(c["class"]) + " to a free time (from today):</p><div class=\"clash-free\">" +
          c.suggestions.map(function (s, j) { return '<button type="button" class="role-btn secondary-btn small-btn" data-s="' + j + '">' + esc(s.label) + "</button>"; }).join("") + "</div>"
          : '<p class="cc-meta">No free time in this room this week: open the section and choose another room, or move ' + esc(c["with"]) + ".</p>") +
        '<p><a class="link-btn" href="/dashboard/admin/courses/offering/' + esc(c.offering_id) + '">Open the section</a></p></div>';
    }).join("") + (warns.length ? '<h3 class="ac-h3">To check (allowed, but usually avoided)</h3>' + warns.map(function (w) {
      return '<div class="clash-help"><p><span class="clash-kind">' + esc(WORD[w.kind] || w.kind) + "</span> <strong>" + esc(w["class"]) + "</strong> · " + esc(w.when) +
        " · room " + esc(w.room) + "</p><p>" + esc(w.message) + '</p><p><a class="link-btn" href="/dashboard/admin/courses/offering/' + esc(w.offering_id) + '">Open the section</a></p></div>';
    }).join("") : "");
  }

  $("tc-list").addEventListener("click", async function (e) {
    const b = e.target.closest("[data-s]");
    if (!b) return;
    const c = rows[Number(b.closest("[data-row]").getAttribute("data-row"))], s = c.suggestions[Number(b.getAttribute("data-s"))];
    if (!(await VA.confirm("Move " + c["class"] + " from " + c.when + " to " + s.label + ", from today? Classes already held stay as they are.", "Move"))) return;
    const today = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
    const mv = { from_date: today, day_of_week: s.day_of_week, period_id: s.period_id, room: s.room };
    const send = function () {
      return VA.fetchJson("/api/v1/academics/timetable-slots/" + c.slot_id + "/change", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(mv) });
    };
    let r = await send();
    if (!r.ok && window.VistClash) {
      const why = await window.VistClash.reasonFor(r.body);
      if (why) { mv.override_reason = why; r = await send(); }
    }
    if (!r.ok) { VA.toast((r.body && r.body.error && r.body.error.message) || "Could not move it.", "error"); return; }
    VA.toast("Moved: " + c["class"] + " is now " + s.label + ".", "success");
    run();
  });

  $("tc-run").addEventListener("click", run);
  document.querySelectorAll('[data-tab="clashes"]').forEach(function (t) { t.addEventListener("click", function () { if (!rows.length) run(); }); });
})();
