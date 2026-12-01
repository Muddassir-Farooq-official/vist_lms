// A timetable clash, explained: every clash (room, teacher, the batch's students, enrolled students) with the class it
// clashes with, and the nearest free periods as buttons. From the server's error.details.clashes / .suggestions.
//   VistClash.show(holderEl, responseBody, function (s) { /* use suggestion s: day_of_week, period_id, room */ })
(function () {
  "use strict";
  const VA = window.VistAdmin;
  const esc = function (v) { return VA.escapeHtml(v == null ? "" : String(v)); };
  const WORD = { room: "Room taken", teacher: "Teacher busy", students: "Students busy", enrolled: "Enrolled students busy", unavailable: "Teacher unavailable", limit: "Over a limit", sameday: "Twice in a day", lab: "Not a lab" };

  function show(holder, body, onPick) {
    const d = body && body.error && body.error.details;
    if (!holder || !d || (!d.clashes && !d.suggestions)) return false;
    const clashes = d.clashes || [], free = d.suggestions || [];
    let h = "";
    if (clashes.length) {
      h += '<p><strong>' + (clashes.length === 1 ? "Why it cannot go here" : clashes.length + " clashes at this time") + "</strong></p><ul class=\"clash-list\">" +
        clashes.map(function (c) { return '<li><span class="clash-kind">' + esc(WORD[c.kind] || c.kind) + "</span> " + esc(c.message) + "</li>"; }).join("") + "</ul>";
    }
    if (free.length) {
      h += "<p><strong>Free instead</strong> (room, teacher and students all free):</p><div class=\"clash-free\">" +
        free.map(function (s, i) { return '<button type="button" class="role-btn secondary-btn small-btn" data-i="' + i + '">Use ' + esc(s.label) + "</button>"; }).join("") + "</div>";
    } else if (clashes.length) {
      h += '<p class="cc-meta">No period this week is free in this room. Try another room, or move one of the classes named above.</p>';
    }
    holder.innerHTML = h;
    holder.hidden = false;
    holder.querySelectorAll("[data-i]").forEach(function (b) {
      b.addEventListener("click", function () { if (onPick) onPick(free[Number(b.getAttribute("data-i"))]); });
    });
    return true;
  }

  // A warning that may be overridden (the course twice in a day, the teacher's daily limit, a lab outside a lab):
  // ask for the reason. Resolves to the reason, or null when it was not a warning or they cancelled.
  async function reasonFor(body) {
    const d = body && body.error && body.error.details;
    if (!d || !d.needs_reason) return null;
    const text = (d.warnings || []).map(function (w) { return w.message; }).join(" ");
    const why = await VA.ask({ title: "Place it anyway?", intro: text, label: "Why (kept on record)", ok: "Place anyway", min: 5 });
    return why ? String(why).trim() : null;
  }

  window.VistClash = { show: show, reasonFor: reasonFor };
})();
