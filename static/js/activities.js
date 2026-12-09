/* Activity records (/api/v1/activities): list, one record, add / edit, settings. One page; the part after # picks the view:
   ""  the list · "a/<id>" one activity · "new" · "edit/<id>" · "settings" · "summary" (the year and the inspection pack). */
(function () {
  "use strict";
  const VA = window.VistAdmin;
  const esc = VA.escapeHtml;
  const API = "/api/v1/activities";
  const root = document.getElementById("ac-root");
  const errBox = document.getElementById("ac-error");
  const ROLES = [["PARTICIPANT", "Participant"], ["VOLUNTEER", "Volunteer"], ["ORGANISER", "Organiser"], ["PRESENTER", "Presenter"], ["WINNER", "Winner"]];
  let META = null;
  let mode = "cards";
  const filters = { q: "", year: "", type_id: "", department: "", status: "", missing: false, mine: false };

  function msg(r, fallback) { return (r && r.body && r.body.error && r.body.error.message) || fallback; }
  function day(d) { return d ? new Date(d + "T00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : ""; }
  function span(a) { return a.end_date && a.end_date !== a.start_date ? day(a.start_date) + " – " + day(a.end_date) : day(a.start_date); }
  function hm(t) { return t ? String(t).slice(0, 5) : ""; }
  function show(e) { errBox.textContent = e; errBox.hidden = !e; }
  function json(method, body) { return { method: method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) }; }
  function pill(text, cls) { return '<span class="ac-pill ' + (cls || "") + '">' + esc(text) + "</span>"; }
  function opt(v, label, sel) { return '<option value="' + esc(v) + '"' + (sel ? " selected" : "") + ">" + esc(label) + "</option>"; }

  async function meta() {
    if (META) return META;
    const r = await VA.fetchJson(API + "/meta");
    if (!r.ok) { show(msg(r, "You cannot open activity records.")); return null; }
    META = r.body;
    return META;
  }

  async function route() {
    show("");
    const m = await meta();
    if (!m) { root.innerHTML = ""; return; }
    const h = location.hash.replace(/^#/, "");
    if (h.indexOf("a/") === 0) return detail(h.slice(2));
    if (h === "new") return form(null);
    if (h.indexOf("edit/") === 0) return form(h.slice(5));
    if (h === "settings" && m.can.verify) return settings();
    if (h === "summary") return summary();
    if (h === "missing") { filters.missing = true; history.replaceState(null, "", location.pathname + location.search); }
    return list();
  }

  // ------------------------------------------------------------------ the list
  async function list() {
    const qs = new URLSearchParams();
    Object.keys(filters).forEach(function (k) { if (filters[k]) qs.set(k, filters[k] === true ? "true" : filters[k]); });
    const r = await VA.fetchJson(API + "?" + qs.toString());
    if (!r.ok) { show(msg(r, "Could not load the activities.")); return; }
    const d = r.body, k = d.kpis;
    const yearNow = new Date().getMonth() >= 6 ? new Date().getFullYear() : new Date().getFullYear() - 1;
    const years = Array.from(new Set([yearNow].concat(META.years))).sort().reverse();
    root.innerHTML =
      '<div class="ac-bar"><div class="ac-actions">' +
        (META.can.record ? '<a class="role-btn" href="#new">+ New activity</a>' : "") +
        '<a class="role-btn secondary-btn" href="#summary">Year summary &amp; inspection pack</a>' +
        (META.can.verify ? '<a class="role-btn secondary-btn" href="#settings">Settings</a>' : "") +
      '</div><div class="ac-actions" role="group" aria-label="View">' +
        '<button type="button" class="role-btn small-btn' + (mode === "cards" ? "" : " secondary-btn") + '" data-mode="cards" aria-pressed="' + (mode === "cards") + '">Cards</button>' +
        '<button type="button" class="role-btn small-btn' + (mode === "table" ? "" : " secondary-btn") + '" data-mode="table" aria-pressed="' + (mode === "table") + '">Table</button></div></div>' +
      '<div class="ac-kpis">' +
        '<div class="ac-kpi"><small>RECORDED</small><b>' + k.total + "</b></div>" +
        '<div class="ac-kpi good"><small>VERIFIED</small><b>' + k.verified + "</b></div>" +
        '<div class="ac-kpi' + (k.missing ? " warn" : "") + '"><small>EVIDENCE MISSING</small><b>' + k.missing + "</b></div>" +
        '<div class="ac-kpi"><small>WAITING APPROVAL</small><b>' + k.waiting + "</b></div>" +
        '<div class="ac-kpi"><small>STUDENTS REACHED</small><b>' + k.students.toLocaleString() + "</b></div></div>" +
      '<section class="panel"><form class="ac-filters" id="ac-filter" role="search">' +
        '<div class="form-field wide"><label for="f-q">Search</label><input id="f-q" class="text-input" type="search" placeholder="Title, speaker, venue, number" value="' + esc(filters.q) + '"></div>' +
        '<div class="form-field"><label for="f-year">Year (Jul–Jun)</label><select id="f-year" class="select-input">' + opt("", "All years", !filters.year) +
          years.map(function (y) { return opt(String(y), y + "–" + String(y + 1).slice(2), filters.year === String(y)); }).join("") + "</select></div>" +
        '<div class="form-field"><label for="f-type">Type</label><select id="f-type" class="select-input">' + opt("", "All types", !filters.type_id) +
          META.types.map(function (t) { return opt(t.id, t.name, filters.type_id === t.id); }).join("") + "</select></div>" +
        '<div class="form-field"><label for="f-dept">Department</label><select id="f-dept" class="select-input">' + opt("", "All", !filters.department) +
          META.departments.map(function (x) { return opt(x, x, filters.department === x); }).join("") + "</select></div>" +
        '<div class="form-field"><label for="f-status">Status</label><select id="f-status" class="select-input">' + opt("", "Any (not archived)", !filters.status) +
          Object.keys(META.statuses).map(function (s) { return opt(s, META.statuses[s], filters.status === s); }).join("") + "</select></div>" +
        '<label class="ac-check"><input type="checkbox" id="f-missing"' + (filters.missing ? " checked" : "") + "> Evidence missing only</label>" +
        '<label class="ac-check"><input type="checkbox" id="f-mine"' + (filters.mine ? " checked" : "") + "> Mine only</label></form></section>" +
      (d.items.length ? (mode === "cards" ? cards(d.items) : table(d.items)) : '<p class="empty-state">No activities match. ' + (META.can.record ? '<a href="#new">Add one</a>.' : "") + "</p>");
    root.querySelectorAll("[data-mode]").forEach(function (b) { b.addEventListener("click", function () { mode = b.getAttribute("data-mode"); list(); }); });
    let t = null;
    root.querySelector("#f-q").addEventListener("input", function (e) { clearTimeout(t); t = setTimeout(function () { filters.q = e.target.value.trim(); list(); }, 350); });
    [["f-year", "year"], ["f-type", "type_id"], ["f-dept", "department"], ["f-status", "status"]].forEach(function (p) {
      root.querySelector("#" + p[0]).addEventListener("change", function (e) { filters[p[1]] = e.target.value; list(); });
    });
    root.querySelector("#f-missing").addEventListener("change", function (e) { filters.missing = e.target.checked; list(); });
    root.querySelector("#f-mine").addEventListener("change", function (e) { filters.mine = e.target.checked; list(); });
    root.querySelector("#ac-filter").addEventListener("submit", function (e) { e.preventDefault(); });
  }
  function evLine(a) {
    if (a.status === "VERIFIED" || a.status === "HELD") {
      return a.evidence.complete ? '<span class="ac-ev-ok">Evidence complete · ' + a.photos + " photo(s)</span>"
        : '<span class="ac-ev-miss">Missing: ' + esc(a.evidence.missing.slice(0, 3).join(", ")) + (a.evidence.missing.length > 3 ? "…" : "") + "</span>";
    }
    return '<span class="ac-meta">' + esc(a.status_label) + "</span>";
  }
  function cards(items) {
    return '<div class="ac-cards">' + items.map(function (a) {
      return '<a class="ac-card" href="#a/' + esc(a.id) + '">' +
        (a.cover_photo_id ? '<img class="ac-cover" alt="" loading="lazy" src="' + API + "/photos/" + esc(a.cover_photo_id) + '">' : '<div class="ac-cover">No photo yet</div>') +
        '<div class="ac-card-body"><div class="ac-pills">' + pill(a.type, "type") + pill(a.status_label, "s-" + a.status) + "</div>" +
        "<h3>" + esc(a.title) + '</h3><div class="ac-meta">' + esc(span(a)) + (a.venue ? " · " + esc(a.venue) : "") + (a.department ? " · " + esc(a.department) : "") + "</div>" +
        evLine(a) + "</div></a>";
    }).join("") + "</div>";
  }
  function table(items) {
    return '<div class="ac-table-wrap"><table class="dash-table"><thead><tr><th>No.</th><th>Activity</th><th>Type</th><th>Date</th><th>Venue</th><th>Department</th><th>Status</th><th>Evidence</th><th class="num">Students</th></tr></thead><tbody>' +
      items.map(function (a) {
        return "<tr><td>" + esc(a.number) + '</td><td><a href="#a/' + esc(a.id) + '">' + esc(a.title) + "</a></td><td>" + esc(a.type) + "</td><td>" + esc(span(a)) +
          "</td><td>" + esc(a.venue || "") + "</td><td>" + esc(a.department || "") + "</td><td>" + esc(a.status_label) + "</td><td>" +
          esc(a.evidence.done + " of " + a.evidence.total) + '</td><td class="num">' + esc(String(a.students || 0)) + "</td></tr>";
      }).join("") + "</tbody></table></div>";
  }

  // ------------------------------------------------------------------ the year and the inspection pack
  let sumYear = "";
  async function summary() {
    const r = await VA.fetchJson(API + "/summary" + (sumYear ? "?year=" + sumYear : ""));
    if (!r.ok) { show(msg(r, "Could not load the summary.")); return; }
    const s = r.body, t = s.totals;
    sumYear = String(s.year);
    const years = Array.from(new Set([s.year].concat(META.years))).sort().reverse();
    const top = Math.max.apply(null, s.by_month.map(function (m) { return m.activities; }).concat([1]));
    root.innerHTML =
      '<p><a href="#">← Activity records</a></p>' +
      '<div class="ac-bar"><div class="form-field"><label for="s-year">Year (Jul–Jun)</label><select id="s-year" class="select-input">' +
        years.map(function (y) { return opt(String(y), y + "–" + String(y + 1).slice(2), y === s.year); }).join("") + "</select></div>" +
        '<div class="ac-actions"><a class="role-btn secondary-btn" href="' + API + "/summary?format=csv&year=" + s.year + '" download>Download CSV</a></div></div>' +
      '<div class="ac-kpis">' +
        '<div class="ac-kpi"><small>ACTIVITIES</small><b>' + t.activities + "</b></div>" +
        '<div class="ac-kpi good"><small>VERIFIED</small><b>' + t.verified + "</b></div>" +
        '<div class="ac-kpi' + (t.missing ? " warn" : "") + '"><small>EVIDENCE MISSING</small><b>' + t.missing + "</b></div>" +
        '<div class="ac-kpi"><small>STUDENTS REACHED</small><b>' + t.students.toLocaleString() + "</b></div>" +
        '<div class="ac-kpi"><small>OFF CAMPUS</small><b>' + t.off_campus + "</b></div></div>" +
      '<div class="ac-two">' +
        '<section class="panel"><h2>By type</h2>' + (s.by_type.length ? '<div class="ac-table-wrap"><table class="dash-table"><thead><tr><th>Type</th><th class="num">Activities</th><th class="num">Held</th><th class="num">Verified</th><th class="num">Evidence complete</th><th class="num">Students</th></tr></thead><tbody>' +
          s.by_type.map(function (x) {
            return "<tr><td>" + esc(x.type) + '</td><td class="num">' + x.activities + '</td><td class="num">' + x.held + '</td><td class="num">' + x.verified +
              '</td><td class="num">' + x.complete + '</td><td class="num">' + x.students.toLocaleString() + "</td></tr>";
          }).join("") + "</tbody></table></div>" : '<p class="empty-state">Nothing recorded for this year yet.</p>') + "</section>" +
        '<section class="panel"><h2>By month</h2><div class="ac-months" role="img" aria-label="Activities by month">' +
          s.by_month.map(function (m) {
            return '<div class="ac-month"><span class="ac-month-n">' + (m.activities || "") + '</span><span class="ac-month-bar" data-h="' +
              Math.round(m.activities / top * 100) + '"></span><small>' + esc(m.month) + "</small></div>";
          }).join("") + "</div>" +
          (s.by_department.length ? '<h3 class="ac-h3">By department</h3><ul class="ac-dept">' + s.by_department.map(function (d) {
            return "<li><span>" + esc(d.department) + "</span><b>" + d.activities + "</b></li>";
          }).join("") + "</ul>" : "") + "</section></div>" +
      '<section class="panel"><h2>Inspection pack</h2><p class="ac-meta">A PDF with the year at a glance, an index and one page per held activity with its report, evidence checklist and photos. ' +
        "The ZIP adds every photo and file, one folder per activity.</p>" +
        '<form class="ac-filters" id="p-form">' +
          '<div class="form-field"><label for="p-type">Type</label><select id="p-type" class="select-input">' + opt("", "All types", true) +
            META.types.map(function (x) { return opt(x.id, x.name, false); }).join("") + "</select></div>" +
          '<div class="form-field"><label for="p-dept">Department</label><select id="p-dept" class="select-input">' + opt("", "All", true) +
            META.departments.map(function (x) { return opt(x, x, false); }).join("") + "</select></div>" +
          '<div class="form-field"><label for="p-photos">Photos per activity in the PDF</label><select id="p-photos" class="select-input">' +
            [0, 2, 4, 6, 8, 12].map(function (n) { return opt(String(n), n ? String(n) : "None", n === 4); }).join("") + "</select></div>" +
          '<label class="ac-check"><input type="checkbox" id="p-verified"> Verified only</label></form>' +
        '<div class="ac-actions"><a class="role-btn" id="p-pdf" href="#">Download PDF</a><a class="role-btn secondary-btn" id="p-zip" href="#">Download ZIP (PDF + all files)</a></div>' +
        '<p class="ac-meta" id="p-note">' + (t.held ? t.held + " held activit" + (t.held === 1 ? "y" : "ies") + " this year." : "No held activities this year yet.") + "</p></section>";
    function packQuery() {
      const q = new URLSearchParams({ year: String(s.year), photos: root.querySelector("#p-photos").value });
      const ty = root.querySelector("#p-type").value, de = root.querySelector("#p-dept").value;
      if (ty) q.set("type_id", ty);
      if (de) q.set("department", de);
      if (root.querySelector("#p-verified").checked) q.set("verified_only", "true");
      return q.toString();
    }
    function links() {
      root.querySelector("#p-pdf").href = API + "/inspection.pdf?" + packQuery();
      root.querySelector("#p-zip").href = API + "/inspection.zip?" + packQuery();
    }
    root.querySelectorAll(".ac-month-bar").forEach(function (b) { b.style.height = b.getAttribute("data-h") + "%"; });
    links();
    root.querySelector("#p-form").addEventListener("change", links);
    root.querySelector("#p-form").addEventListener("submit", function (e) { e.preventDefault(); });
    root.querySelector("#p-zip").addEventListener("click", function () { VA.toast("Preparing the ZIP. Large years can take a minute."); });
    root.querySelector("#s-year").addEventListener("change", function (e) { sumYear = e.target.value; summary(); });
  }

  // ------------------------------------------------------------------ one activity
  let CUR = null;
  async function reasonIfLocked() {
    if (!CUR || !CUR.can.locked) return "";
    const r = await VA.ask({ title: "This record is verified", intro: "Changes to a verified record are kept in its history.", label: "Reason for the change", min: 5 });
    return r;
  }
  async function detail(id) {
    const r = await VA.fetchJson(API + "/" + encodeURIComponent(id));
    if (!r.ok) { show(msg(r, "Could not open the activity.")); root.innerHTML = '<p><a href="#">← Activity records</a></p>'; return; }
    const a = CUR = r.body, c = a.can, ev = a.evidence;
    const steps = [["DRAFT", "Added"], ["PROPOSED", "Approved"], ["HELD", "Held"], ["REPORT", "Report complete"], ["VERIFIED", "Verified"]];
    const order = ["DRAFT", "RETURNED", "PROPOSED", "PLANNED", "HELD", "VERIFIED"];
    const at = order.indexOf(a.status);
    function stepDone(s) {
      if (s === "DRAFT") return true;
      if (s === "PROPOSED") return at >= order.indexOf("PLANNED");
      if (s === "HELD") return at >= order.indexOf("HELD");
      if (s === "REPORT") return at >= order.indexOf("HELD") && ev.complete;
      return a.status === "VERIFIED";
    }
    const prog = (META.programs || []).reduce(function (m, p) { m[p.id] = p.code || p.name; return m; }, {});
    const aud = a.audience && a.audience.length ? a.audience.map(function (x) { return (prog[x.program_id] || "Program") + (x.semester ? " sem " + x.semester : ""); }).join(", ") : "All programs";
    const btn = function (key, label, cls) { return '<button type="button" class="role-btn' + (cls ? " " + cls : "") + '" data-act="' + key + '">' + esc(label) + "</button>"; };
    root.innerHTML =
      '<p><a href="#">← Activity records</a></p>' +
      '<div class="ac-bar"><div><div class="ac-pills">' + pill(a.type, "type") + pill(a.status_label, "s-" + a.status) + pill(a.number) + "</div>" +
        '<h2 style="margin:6px 0 2px">' + esc(a.title) + '</h2><div class="ac-meta">' + esc(span(a)) + (a.start_time ? ", " + esc(hm(a.start_time)) + (a.end_time ? "–" + esc(hm(a.end_time)) : "") : "") +
        (a.venue ? " · " + esc(a.venue) : "") + (a.department ? " · " + esc(a.department) : "") + "</div></div>" +
        '<div class="ac-actions">' + (c.edit ? '<a class="role-btn secondary-btn" href="#edit/' + esc(a.id) + '">Edit</a>' : "") +
          (c.submit ? btn("submit", a.status === "RETURNED" ? "Send again" : "Send on") : "") +
          (c.approve ? btn("approve", "Approve") + btn("return", "Return", "secondary-btn") : "") +
          (c.mark_held ? btn("held", "Mark as held", "secondary-btn") : "") +
          (c.verify ? btn("verify", "Verify and lock") : "") +
          (c.archive ? btn("archive", "Archive", "secondary-btn") : "") + "</div></div>" +
      (a.status === "RETURNED" && a.decision_note ? '<p class="dash-alert">Returned: ' + esc(a.decision_note) + "</p>" : "") +
      (a.status === "ARCHIVED" ? '<p class="dash-alert">Archived: ' + esc(a.archived_reason || "") + "</p>" : "") +
      '<ol class="ac-steps" aria-label="Progress">' + steps.map(function (s) { return '<li class="' + (stepDone(s[0]) ? "done" : "") + '"><b>' + esc(s[1]) + "</b></li>"; }).join("") + "</ol>" +
      '<div class="ac-layout"><div class="ac-main">' +
        '<section class="panel"><h3 class="panel-title">Details</h3><dl class="ac-dl">' +
          "<div><dt>For</dt><dd>" + esc(aud) + "</dd></div>" +
          "<div><dt>Took part</dt><dd>" + esc([a.students_count != null ? a.students_count + " students" : "", a.staff_count != null ? a.staff_count + " staff" : "", a.guests_count != null ? a.guests_count + " guests" : ""].filter(Boolean).join(" · ") || "—") + "</dd></div>" +
          "<div><dt>Coordinators</dt><dd>" + esc(a.coordinators.map(function (x) { return x.name; }).join(", ") || "—") + "</dd></div>" +
          "<div><dt>Resource persons</dt><dd>" + esc(a.guests.map(function (g) { return g.name + (g.designation ? ", " + g.designation : "") + (g.organisation ? ", " + g.organisation : ""); }).join("; ") || "—") + "</dd></div>" +
          (a.budget != null || a.spent != null ? "<div><dt>Budget / spent</dt><dd>" + esc((a.budget != null ? "Rs. " + Number(a.budget).toLocaleString() : "—") + " / " + (a.spent != null ? "Rs. " + Number(a.spent).toLocaleString() : "—") + (a.expense_ref ? " (" + a.expense_ref + ")" : "")) + "</dd></div>" : "") +
          (a.off_campus ? "<div><dt>Trip</dt><dd>" + esc([a.transport, a.timings, a.emergency_contact ? "Emergency: " + a.emergency_contact : "", a.parents_consent ? "Parents' consent needed" : ""].filter(Boolean).join(" · ") || "Off campus") + "</dd></div>" : "") +
        "</dl></section>" +
        '<section class="panel"><h3 class="panel-title">About</h3><p class="ac-text">' + esc(a.about || "—") + '</p><h3 class="panel-title">Report</h3><p class="ac-text">' +
          esc(a.report || (c.edit ? "Not written yet: use Edit, or add a file marked Report." : "Not written yet.")) + "</p></section>" +
        '<section class="panel"><div class="ac-bar"><h3 class="panel-title" style="margin:0">Photos (' + a.photos.length + ")</h3>" +
          (c.edit ? '<label class="role-btn secondary-btn small-btn">+ Add photos<input type="file" id="ac-photo-in" accept="image/jpeg,image/png,image/webp" multiple hidden></label>' : "") + "</div>" +
          (a.photos.length ? '<div class="ac-photos">' + a.photos.map(function (p) {
            return '<figure><a href="' + API + "/photos/" + esc(p.id) + '" target="_blank" rel="noopener"><img alt="' + esc(p.caption || "Activity photo") + '" loading="lazy" src="' + API + "/photos/" + esc(p.id) + '"></a>' +
              "<figcaption>" + (p.is_cover ? "<b>Cover</b>" : "") + esc(p.caption || "") +
              (c.edit ? ' <button type="button" class="ac-link-btn" data-cap="' + esc(p.id) + '">Caption</button>' + (p.is_cover ? "" : ' <button type="button" class="ac-link-btn" data-cover="' + esc(p.id) + '">Make cover</button>') +
                ' <button type="button" class="ac-link-btn" data-delphoto="' + esc(p.id) + '">Remove</button>' : "") + "</figcaption></figure>";
          }).join("") + "</div>" : '<p class="ac-meta">No photos yet.</p>') + "</section>" +
        '<section class="panel"><h3 class="panel-title">Files and links</h3>' +
          (a.files.length || a.links.length ? '<div class="ac-table-wrap"><table class="dash-table"><thead><tr><th>File</th><th>What it is</th><th>Added</th><th><span class="sr-only">Actions</span></th></tr></thead><tbody>' +
            a.files.map(function (f) {
              return '<tr><td><a href="' + API + "/files/" + esc(f.id) + '" target="_blank" rel="noopener">' + esc(f.file_name) + "</a></td><td>" + esc(f.kind_label) + "</td><td>" + esc(day(String(f.created_at).slice(0, 10))) + "</td><td>" +
                (c.edit ? '<button type="button" class="ac-link-btn" data-delfile="' + esc(f.id) + '">Remove</button>' : "") + "</td></tr>";
            }).join("") + a.links.map(function (l) {
              return '<tr><td><a href="' + esc(l.url) + '" target="_blank" rel="noopener noreferrer">' + esc(l.label || l.url) + "</a></td><td>Video / album link</td><td></td><td>" +
                (c.edit ? '<button type="button" class="ac-link-btn" data-dellink="' + esc(l.id) + '">Remove</button>' : "") + "</td></tr>";
            }).join("") + "</tbody></table></div>" : '<p class="ac-meta">No files yet.</p>') +
          (c.edit ? '<form class="ac-filters" id="ac-file-form" style="margin-top:10px"><div class="form-field"><label for="ac-kind">What it is</label><select id="ac-kind" class="select-input">' +
            META.kinds.filter(function (k) { return ["RESOURCE_PERSON", "STUDENTS"].indexOf(k.code) === -1; }).map(function (k) { return opt(k.code, k.label); }).join("") + "</select></div>" +
            '<div class="form-field wide"><label for="ac-file">File (PDF, Word, Excel, PowerPoint or picture, up to 15 MB)</label><input id="ac-file" type="file" class="text-input"></div>' +
            '<button type="submit" class="role-btn secondary-btn">Add file</button></form>' +
            '<form class="ac-filters" id="ac-link-form" style="margin-top:10px"><div class="form-field wide"><label for="ac-link">Video or album link</label><input id="ac-link" class="text-input" type="url" placeholder="https://"></div>' +
            '<div class="form-field"><label for="ac-link-label">Name (optional)</label><input id="ac-link-label" class="text-input" maxlength="150"></div><button type="submit" class="role-btn secondary-btn">Add link</button></form>' : "") +
        "</section>" +
        (a.record_students ? participants(a) : "") +
      '</div><aside class="ac-side">' +
        '<section class="panel"><h3 class="panel-title">Evidence checklist</h3><p class="' + (ev.complete ? "ac-ev-ok" : "ac-ev-miss") + '">' + (ev.complete ? "Complete: " : "") + ev.done + " of " + ev.total + " for a " + esc(a.type) + "</p>" +
          '<ul class="ac-checklist">' + ev.items.map(function (i) { return "<li><span class=\"" + (i.done ? "yes" : "no") + '" aria-hidden="true">' + (i.done ? "✓" : "✗") + '</span><span>' + esc(i.label) + '<span class="sr-only">' + (i.done ? " (done)" : " (missing)") + "</span></span></li>"; }).join("") + "</ul></section>" +
        '<section class="panel"><h3 class="panel-title">Shown on portals</h3><p class="ac-meta">' + (a.show_on_portal ? "Yes, once verified: cover photo, title, date and a short summary." : "No: kept internal.") + "</p></section>" +
        '<section class="panel"><h3 class="panel-title">History</h3><ul class="ac-history">' + (a.history.map(function (h) {
          return "<li>" + esc(VA.formatDateTime ? VA.formatDateTime(h.at) : h.at) + " · " + esc(h.who) + " " + esc(h.what) + (h.detail ? ": " + esc(h.detail) : "") + "</li>";
        }).join("") || "<li>Nothing yet.</li>") + "</ul></section>" +
      "</aside></div>";
    wireDetail(a);
  }
  function participants(a) {
    const c = a.can;
    return '<section class="panel"><h3 class="panel-title">Students who took part (' + a.participants.length + ")</h3>" +
      '<p class="ac-meta">They get this on their co-curricular record.</p>' +
      (a.participants.length ? '<div class="ac-chips" id="ac-parts">' + a.participants.map(function (p) {
        return '<span class="ac-chip">' + esc(p.name + " (" + p.roll_number + ")") +
          (c.edit ? ' <select aria-label="Role of ' + esc(p.name) + '" data-role="' + esc(p.id) + '">' + ROLES.map(function (r) { return opt(r[0], r[1], r[0] === p.role); }).join("") + "</select>" +
            '<button type="button" aria-label="Remove ' + esc(p.name) + '" data-unpart="' + esc(p.id) + '">×</button>' : " · " + esc((ROLES.find(function (r) { return r[0] === p.role; }) || ["", ""])[1])) + "</span>";
      }).join("") + "</div>" : '<p class="ac-meta">None picked yet.</p>') +
      (c.edit ? '<div class="ac-filters" style="margin-top:10px"><div class="form-field wide"><label for="ac-stu-q">Add a student (name or roll number)</label><input id="ac-stu-q" class="text-input" autocomplete="off"><ul class="ac-suggest" id="ac-stu-list" hidden></ul></div>' +
        '<button type="button" class="role-btn secondary-btn" id="ac-paste">Paste roll numbers</button></div>' : "") + "</section>";
  }
  function wireDetail(a) {
    const id = a.id;
    async function act(path, body, okText) {
      const r = await VA.fetchJson(API + "/" + id + path, json("POST", body));
      if (!r.ok) return VA.toast(msg(r, "Could not do that."), "error");
      VA.toast(okText); detail(id);
    }
    root.querySelectorAll("[data-act]").forEach(function (b) {
      b.addEventListener("click", async function () {
        const k = b.getAttribute("data-act");
        if (k === "submit") return act("/submit", {}, "Sent on.");
        if (k === "approve") return act("/decide", { approve: true }, "Approved.");
        if (k === "return") { const n = await VA.ask({ title: "Return to the coordinator", label: "What should change?", min: 5 }); if (n) act("/decide", { approve: false, note: n }, "Returned."); return; }
        if (k === "held") return act("/held", {}, "Marked as held.");
        if (k === "verify") {
          let reason = null;
          if (!a.evidence.complete) {
            reason = await VA.ask({ title: "Evidence is missing", intro: "Missing: " + a.evidence.missing.join(", ") + ". Add it first, or verify anyway with a reason.", label: "Reason to verify anyway", min: 10 });
            if (!reason) return;
          } else if (!(await VA.confirm("Verify and lock it? After this only someone who verifies activities can change it, with a reason.", "Verify and lock"))) return;
          return act("/verify", { reason: reason }, "Verified and locked.");
        }
        if (k === "archive") { const n = await VA.ask({ title: "Archive this activity?", intro: "It is kept, but leaves the list and the reports.", label: "Reason", min: 5, danger: true, ok: "Archive" }); if (n) act("/archive", { reason: n }, "Archived."); }
      });
    });
    const pin = root.querySelector("#ac-photo-in");
    if (pin) pin.addEventListener("change", async function () {
      const reason = await reasonIfLocked(); if (reason === null) return;
      let added = 0;
      for (const f of Array.from(pin.files || [])) {
        const fd = new FormData(); fd.append("file", f); if (reason) fd.append("reason", reason);
        const r = await VA.fetchJson(API + "/" + id + "/photos", { method: "POST", body: fd });
        if (!r.ok) { VA.toast(f.name + ": " + msg(r, "could not be added."), "error"); } else added++;
      }
      if (added) VA.toast(added + " photo(s) added.");
      detail(id);
    });
    root.querySelectorAll("[data-cap]").forEach(function (b) {
      b.addEventListener("click", async function () {
        const pid = b.getAttribute("data-cap"), p = a.photos.find(function (x) { return x.id === pid; });
        const v = await VA.ask({ title: "Caption", label: "Caption", value: p.caption || "", min: 0, required: false });
        if (v === null) return;
        const r = await VA.fetchJson(API + "/photos/" + pid, json("PATCH", { caption: v }));
        if (!r.ok) return VA.toast(msg(r, "Could not save."), "error");
        detail(id);
      });
    });
    root.querySelectorAll("[data-cover]").forEach(function (b) {
      b.addEventListener("click", async function () {
        const r = await VA.fetchJson(API + "/photos/" + b.getAttribute("data-cover"), json("PATCH", { cover: true }));
        if (!r.ok) return VA.toast(msg(r, "Could not save."), "error");
        detail(id);
      });
    });
    async function del(url, what) {
      const reason = a.can.locked ? await reasonIfLocked() : ((await VA.confirm("Remove this " + what + "? It is kept in the archive, not deleted.", "Remove")) ? "" : null);
      if (reason === null) return;
      const r = await VA.fetchJson(url + (reason ? "?reason=" + encodeURIComponent(reason) : ""), { method: "DELETE" });
      if (!r.ok) return VA.toast(msg(r, "Could not remove it."), "error");
      detail(id);
    }
    root.querySelectorAll("[data-delphoto]").forEach(function (b) { b.addEventListener("click", function () { del(API + "/photos/" + b.getAttribute("data-delphoto"), "photo"); }); });
    root.querySelectorAll("[data-delfile]").forEach(function (b) { b.addEventListener("click", function () { del(API + "/files/" + b.getAttribute("data-delfile"), "file"); }); });
    root.querySelectorAll("[data-dellink]").forEach(function (b) { b.addEventListener("click", function () { del(API + "/links/" + b.getAttribute("data-dellink"), "link"); }); });
    const ff = root.querySelector("#ac-file-form");
    if (ff) ff.addEventListener("submit", async function (e) {
      e.preventDefault();
      const f = root.querySelector("#ac-file").files[0];
      if (!f) return VA.toast("Choose a file first.", "error");
      const reason = await reasonIfLocked(); if (reason === null) return;
      const fd = new FormData(); fd.append("kind", root.querySelector("#ac-kind").value); fd.append("file", f); if (reason) fd.append("reason", reason);
      const r = await VA.fetchJson(API + "/" + id + "/files", { method: "POST", body: fd });
      if (!r.ok) return VA.toast(msg(r, "Could not add the file."), "error");
      VA.toast("File added."); detail(id);
    });
    const lf = root.querySelector("#ac-link-form");
    if (lf) lf.addEventListener("submit", async function (e) {
      e.preventDefault();
      const reason = await reasonIfLocked(); if (reason === null) return;
      const r = await VA.fetchJson(API + "/" + id + "/links", json("POST", { url: root.querySelector("#ac-link").value.trim(), label: root.querySelector("#ac-link-label").value.trim() || null, reason: reason || null }));
      if (!r.ok) return VA.toast(msg(r, "Could not add the link."), "error");
      detail(id);
    });
    // students who took part
    let parts = a.participants.map(function (p) { return { student_id: p.id, role: p.role }; });
    async function saveParts() {
      const reason = await reasonIfLocked(); if (reason === null) return;
      const r = await VA.fetchJson(API + "/" + id + "/participants", json("PUT", { rows: parts, reason: reason || null }));
      if (!r.ok) return VA.toast(msg(r, "Could not save the students."), "error");
      detail(id);
    }
    root.querySelectorAll("[data-role]").forEach(function (s) {
      s.addEventListener("change", function () { const p = parts.find(function (x) { return x.student_id === s.getAttribute("data-role"); }); if (p) p.role = s.value; saveParts(); });
    });
    root.querySelectorAll("[data-unpart]").forEach(function (b) {
      b.addEventListener("click", function () { parts = parts.filter(function (x) { return x.student_id !== b.getAttribute("data-unpart"); }); saveParts(); });
    });
    const sq = root.querySelector("#ac-stu-q"), sl = root.querySelector("#ac-stu-list");
    if (sq) {
      let t = null;
      sq.addEventListener("input", function () {
        clearTimeout(t);
        t = setTimeout(async function () {
          if (sq.value.trim().length < 2) { sl.hidden = true; return; }
          const r = await VA.fetchJson(API + "/students?q=" + encodeURIComponent(sq.value.trim()), { quiet: true });
          if (!r.ok) return;
          sl.innerHTML = r.body.map(function (s) { return '<li><button type="button" data-addstu="' + esc(s.id) + '">' + esc(s.name + " (" + s.roll_number + ")") + "</button></li>"; }).join("") || "<li><span class=\"ac-meta\">No student found.</span></li>";
          sl.hidden = false;
          sl.querySelectorAll("[data-addstu]").forEach(function (b) {
            b.addEventListener("click", function () {
              const sid = b.getAttribute("data-addstu");
              if (!parts.some(function (x) { return x.student_id === sid; })) parts.push({ student_id: sid, role: "PARTICIPANT" });
              saveParts();
            });
          });
        }, 300);
      });
    }
    const paste = root.querySelector("#ac-paste");
    if (paste) paste.addEventListener("click", async function () {
      const text = await VA.ask({ title: "Paste roll numbers", intro: "From the attendance sheet: one per line, or separated by commas or spaces.", input: "textarea", label: "Roll numbers", min: 2 });
      if (!text) return;
      const r = await VA.fetchJson(API + "/match-rolls", json("POST", { text: text }));
      if (!r.ok) return VA.toast(msg(r, "Could not read them."), "error");
      r.body.students.forEach(function (s) { if (!parts.some(function (x) { return x.student_id === s.id; })) parts.push({ student_id: s.id, role: "PARTICIPANT" }); });
      if (r.body.not_found.length) VA.toast("Not found: " + r.body.not_found.slice(0, 10).join(", ") + (r.body.not_found.length > 10 ? "…" : ""), "error");
      saveParts();
    });
  }

  // ------------------------------------------------------------------ add / edit
  async function form(id) {
    let a = null;
    if (id) {
      const r = await VA.fetchJson(API + "/" + encodeURIComponent(id));
      if (!r.ok) { show(msg(r, "Could not open the activity.")); return; }
      a = r.body;
      if (!a.can.edit) { show("You cannot change this activity."); location.hash = "a/" + id; return; }
    } else if (!META.can.record) { show("You cannot add activities. Ask the administration for the right to record activities."); return; }
    const v = a || { off_campus: false, record_students: true, show_on_portal: true, audience: [], coordinators: [], guests: [], parents_consent: false };
    const types = META.types.filter(function (t) { return t.active || (a && t.id === a.type_id); });
    let coords = (v.coordinators || []).slice();
    let audience = (v.audience || []).slice();
    const progName = (META.programs || []).reduce(function (m, p) { m[p.id] = p.name; return m; }, {});
    const field = function (fid, label, input, cls) { return '<div class="form-field' + (cls ? " " + cls : "") + '"><label for="' + fid + '">' + esc(label) + "</label>" + input + "</div>"; };
    const inp = function (fid, val, extra) { return '<input id="' + fid + '" class="text-input" value="' + esc(val == null ? "" : String(val)) + '"' + (extra || "") + ">"; };
    root.innerHTML = '<p><a href="' + (a ? "#a/" + esc(a.id) : "#") + '">← Back</a></p><h2>' + (a ? "Edit " + esc(a.number) : "New activity") + "</h2>" +
      (a ? "" : '<p class="ac-meta">Fill what you know now. Photos, files and the report can be added after the event: the checklist shows what is still missing.</p>') +
      '<form class="ac-form" id="ac-form" novalidate>' +
      '<fieldset><legend>1. The activity</legend><div class="ac-grid">' +
        field("fa-title", "Title", inp("fa-title", v.title, ' maxlength="200" required'), "full") +
        field("fa-type", "Type", '<select id="fa-type" class="select-input">' + types.map(function (t) { return opt(t.id, t.name, a && t.id === a.type_id); }).join("") + "</select>") +
        field("fa-from", "From", inp("fa-from", v.start_date, ' type="date" required')) +
        field("fa-to", "To (several days)", inp("fa-to", v.end_date, ' type="date"')) +
        field("fa-st", "Start time", inp("fa-st", hm(v.start_time), ' type="time"')) +
        field("fa-et", "End time", inp("fa-et", hm(v.end_time), ' type="time"')) +
        '<div class="full ac-where" role="radiogroup" aria-label="Where"><b>Where</b> <label class="ac-check"><input type="radio" name="fa-where" value="in"' + (v.off_campus ? "" : " checked") + "> On campus</label> " +
          '<label class="ac-check"><input type="radio" name="fa-where" value="off"' + (v.off_campus ? " checked" : "") + "> Off campus / tour</label></div>" +
        field("fa-venue", "Venue (or destination, for a tour)", inp("fa-venue", v.venue, ' maxlength="200"'), "full") +
      "</div></fieldset>" +
      '<fieldset><legend>2. Organised by</legend><div class="ac-grid">' +
        field("fa-dept", "Department / program", inp("fa-dept", v.department, ' maxlength="100" list="fa-depts"') + '<datalist id="fa-depts">' + META.departments.map(function (x) { return '<option value="' + esc(x) + '">'; }).join("") + "</datalist>") +
        field("fa-com", "Committee (optional)", '<select id="fa-com" class="select-input">' + opt("", "None", !v.committee_id) + META.committees.map(function (x) { return opt(x.id, x.name, v.committee_id === x.id); }).join("") + "</select>") +
        '<div class="form-field full"><label for="fa-coq">Coordinators</label><div class="ac-chips" id="fa-coords"></div><input id="fa-coq" class="text-input" placeholder="Type a staff member\'s name" autocomplete="off"><ul class="ac-suggest" id="fa-colist" hidden></ul></div>' +
        field("fa-budget", "Budget (Rs., optional)", inp("fa-budget", v.budget, ' type="number" min="0" step="1" inputmode="numeric"')) +
        field("fa-spent", "Spent (Rs., optional)", inp("fa-spent", v.spent, ' type="number" min="0" step="1" inputmode="numeric"')) +
        field("fa-exp", "Expense / voucher no. (optional)", inp("fa-exp", v.expense_ref, ' maxlength="60"')) +
      "</div></fieldset>" +
      '<fieldset><legend>3. Who it is for</legend><div class="ac-grid">' +
        '<div class="form-field full"><span>Programs and semesters (none = all programs)</span><div class="ac-chips" id="fa-aud"></div>' +
          '<div class="ac-filters" style="margin-top:6px"><div class="form-field"><label for="fa-prog">Program</label><select id="fa-prog" class="select-input">' + META.programs.map(function (p) { return opt(p.id, p.name); }).join("") + "</select></div>" +
          '<div class="form-field"><label for="fa-sem">Semester</label><select id="fa-sem" class="select-input">' + opt("", "All semesters", true) + [1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map(function (n) { return opt(String(n), "Semester " + n); }).join("") + "</select></div>" +
          '<button type="button" class="role-btn secondary-btn" id="fa-addaud">Add</button></div></div>' +
        field("fa-sc", "Students", inp("fa-sc", v.students_count, ' type="number" min="0" inputmode="numeric"')) +
        field("fa-tc", "Staff", inp("fa-tc", v.staff_count, ' type="number" min="0" inputmode="numeric"')) +
        field("fa-gc", "Guests", inp("fa-gc", v.guests_count, ' type="number" min="0" inputmode="numeric"')) +
        '<div class="form-field full"><span>Guest speakers / resource persons</span><div id="fa-guests"></div><div><button type="button" class="role-btn secondary-btn small-btn" id="fa-addguest">+ Add a person</button></div></div>' +
      "</div></fieldset>" +
      '<fieldset><legend>4. About and report</legend>' +
        field("fa-about", "About: what is planned and why", '<textarea id="fa-about" class="text-input" rows="3" maxlength="5000">' + esc(v.about || "") + "</textarea>") +
        field("fa-report", "Report: what happened, results, recommendations (after the event)", '<textarea id="fa-report" class="text-input" rows="5" maxlength="20000" placeholder="Write it here, or add a file marked Report after saving.">' + esc(v.report || "") + "</textarea>") +
      "</fieldset>" +
      '<fieldset><legend>5. Options</legend>' +
        '<label class="ac-opt"><input type="checkbox" id="fa-rs"' + (v.record_students ? " checked" : "") + '><span><b>Record which students took part</b><small>Goes on each student\'s co-curricular record.</small></span></label>' +
        '<label class="ac-opt"><input type="checkbox" id="fa-portal"' + (v.show_on_portal ? " checked" : "") + '><span><b>Show on the student and parent portals once verified</b><small>Only the cover photo, title, date and a short summary.</small></span></label>' +
        '<label class="ac-opt"><input type="checkbox" id="fa-cal"' + (v.calendar_event_id ? " checked" : "") + '><span><b>Put it on the academic calendar</b><small>Students and staff see it before it happens.</small></span></label>' +
        '<div id="fa-trip"' + (v.off_campus ? "" : " hidden") + '><p class="ac-meta"><b>For a tour or trip</b></p><div class="ac-grid">' +
          field("fa-tr", "Transport", inp("fa-tr", v.transport, ' maxlength="150"')) + field("fa-tm", "Leaves / returns", inp("fa-tm", v.timings, ' maxlength="100"')) +
          field("fa-em", "Emergency contact on the trip", inp("fa-em", v.emergency_contact, ' maxlength="150"')) + "</div>" +
          '<label class="ac-opt"><input type="checkbox" id="fa-pc"' + (v.parents_consent ? " checked" : "") + '><span><b>Parents\' consent needed</b><small>Upload the signed forms as "Parents\' consent".</small></span></label></div>' +
      "</fieldset>" +
      '<div class="form-actions"><a class="back-link" href="' + (a ? "#a/" + esc(a.id) : "#") + '">Cancel</a>' +
        (a ? '<button type="submit" class="role-btn">Save</button>' : '<button type="submit" class="role-btn secondary-btn" data-submit="0">Save as draft</button><button type="submit" class="role-btn" data-submit="1">Save and send on</button>') +
      "</div></form>";

    function drawCoords() {
      root.querySelector("#fa-coords").innerHTML = coords.map(function (c, i) { return '<span class="ac-chip">' + esc(c.name) + '<button type="button" aria-label="Remove ' + esc(c.name) + '" data-uncoord="' + i + '">×</button></span>'; }).join("") || '<span class="ac-meta">You, unless you add others.</span>';
      root.querySelectorAll("[data-uncoord]").forEach(function (b) { b.addEventListener("click", function () { coords.splice(+b.getAttribute("data-uncoord"), 1); drawCoords(); }); });
    }
    function drawAud() {
      root.querySelector("#fa-aud").innerHTML = audience.map(function (x, i) { return '<span class="ac-chip">' + esc((progName[x.program_id] || "Program") + (x.semester ? " · sem " + x.semester : " · all")) + '<button type="button" aria-label="Remove" data-unaud="' + i + '">×</button></span>'; }).join("") || '<span class="ac-meta">All programs</span>';
      root.querySelectorAll("[data-unaud]").forEach(function (b) { b.addEventListener("click", function () { audience.splice(+b.getAttribute("data-unaud"), 1); drawAud(); }); });
    }
    function guestRow(g) {
      const d = document.createElement("div");
      d.className = "ac-guest";
      d.innerHTML = '<input class="text-input" aria-label="Name" placeholder="Name" maxlength="120" value="' + esc(g.name || "") + '" data-g="name">' +
        '<input class="text-input" aria-label="Designation" placeholder="Designation" maxlength="120" value="' + esc(g.designation || "") + '" data-g="designation">' +
        '<input class="text-input" aria-label="Organisation" placeholder="Organisation" maxlength="150" value="' + esc(g.organisation || "") + '" data-g="organisation">' +
        '<input class="text-input" aria-label="Phone (optional)" placeholder="Phone (optional)" maxlength="30" value="' + esc(g.phone || "") + '" data-g="phone">' +
        '<button type="button" class="back-link" aria-label="Remove this person">Remove</button>';
      d.querySelector("button").addEventListener("click", function () { d.remove(); });
      root.querySelector("#fa-guests").appendChild(d);
    }
    drawCoords(); drawAud(); (v.guests || []).forEach(guestRow);
    root.querySelector("#fa-addguest").addEventListener("click", function () { guestRow({}); });
    root.querySelector("#fa-addaud").addEventListener("click", function () {
      const pid = root.querySelector("#fa-prog").value, sem = root.querySelector("#fa-sem").value;
      if (!pid) return;
      if (!audience.some(function (x) { return x.program_id === pid && String(x.semester || "") === sem; })) audience.push({ program_id: pid, semester: sem ? +sem : null });
      drawAud();
    });
    root.querySelectorAll('[name="fa-where"]').forEach(function (r) { r.addEventListener("change", function () { root.querySelector("#fa-trip").hidden = r.value !== "off" || !r.checked; }); });
    const cq = root.querySelector("#fa-coq"), cl = root.querySelector("#fa-colist");
    let ct = null;
    cq.addEventListener("input", function () {
      clearTimeout(ct);
      ct = setTimeout(async function () {
        if (cq.value.trim().length < 2) { cl.hidden = true; return; }
        const r = await VA.fetchJson(API + "/staff?q=" + encodeURIComponent(cq.value.trim()), { quiet: true });
        if (!r.ok) return;
        cl.innerHTML = r.body.map(function (e) { return '<li><button type="button" data-co="' + esc(e.id) + '" data-name="' + esc(e.name) + '">' + esc(e.name + (e.department ? " · " + e.department : "")) + "</button></li>"; }).join("") || '<li><span class="ac-meta">Nobody found.</span></li>';
        cl.hidden = false;
        cl.querySelectorAll("[data-co]").forEach(function (b) {
          b.addEventListener("click", function () {
            const eid = b.getAttribute("data-co");
            if (!coords.some(function (c) { return c.id === eid; })) coords.push({ id: eid, name: b.getAttribute("data-name") });
            cq.value = ""; cl.hidden = true; drawCoords();
          });
        });
      }, 300);
    });

    let sendOn = false;
    root.querySelectorAll("[data-submit]").forEach(function (b) { b.addEventListener("click", function () { sendOn = b.getAttribute("data-submit") === "1"; }); });
    root.querySelector("#ac-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      const val = function (fid) { const x = root.querySelector("#" + fid).value.trim(); return x === "" ? null : x; };
      const num = function (fid) { const x = val(fid); return x === null ? null : Number(x); };
      const guests = Array.from(root.querySelectorAll(".ac-guest")).map(function (row) {
        const g = {}; row.querySelectorAll("[data-g]").forEach(function (i) { g[i.getAttribute("data-g")] = i.value.trim() || null; }); return g;
      }).filter(function (g) { return g.name; });
      const body = {
        title: val("fa-title"), type_id: val("fa-type"), start_date: val("fa-from"), end_date: val("fa-to") || val("fa-from"),
        start_time: val("fa-st"), end_time: val("fa-et"), off_campus: root.querySelector('[name="fa-where"]:checked').value === "off",
        venue: val("fa-venue"), department: val("fa-dept"), committee_id: val("fa-com"), budget: num("fa-budget"), spent: num("fa-spent"), expense_ref: val("fa-exp"),
        audience: audience, students_count: num("fa-sc"), staff_count: num("fa-tc"), guests_count: num("fa-gc"),
        about: val("fa-about"), report: val("fa-report"), record_students: root.querySelector("#fa-rs").checked, show_on_portal: root.querySelector("#fa-portal").checked,
        transport: val("fa-tr"), timings: val("fa-tm"), emergency_contact: val("fa-em"), parents_consent: root.querySelector("#fa-pc").checked,
        coordinator_ids: coords.map(function (c) { return c.id; }), guests: guests, on_calendar: root.querySelector("#fa-cal").checked,
      };
      if (!body.title || !body.start_date) return VA.toast("Give the activity a title and its date.", "error");
      let r;
      if (a) {
        if (a.can.locked) { const reason = await reasonIfLocked(); if (reason === null) return; body.reason = reason; }
        r = await VA.fetchJson(API + "/" + a.id, json("PATCH", body));
      } else {
        body.submit = sendOn;
        r = await VA.fetchJson(API, json("POST", body));
      }
      if (!r.ok) return VA.toast(msg(r, "Could not save."), "error");
      VA.toast(a ? "Saved." : (sendOn ? (r.body.status === "PROPOSED" ? "Sent for approval." : r.body.status === "HELD" ? "Saved as held: add the photos, files and report." : "Saved as planned.") : "Saved as a draft."));
      location.hash = "a/" + (a ? a.id : r.body.id);
    });
  }

  // ------------------------------------------------------------------ settings
  async function settings() {
    META = null; await meta();
    const kinds = META.kinds.filter(function (k) { return k.code !== "OTHER"; });
    const label = kinds.reduce(function (m, k) { m[k.code] = k.label; return m; }, {});
    root.innerHTML = '<p><a href="#">← Activity records</a></p><h2>Settings</h2>' +
      '<section class="panel"><div class="ac-bar"><h3 class="panel-title" style="margin:0">Activity types and their evidence checklist</h3><button type="button" class="role-btn secondary-btn" data-type="">+ Add a type</button></div>' +
      '<div class="ac-table-wrap"><table class="dash-table ac-types"><thead><tr><th>Type</th><th>Evidence needed</th><th class="num">Min. photos</th><th>Approval first</th><th>On portals</th><th>In use</th><th><span class="sr-only">Edit</span></th></tr></thead><tbody>' +
      META.types.map(function (t) {
        return "<tr><td><b>" + esc(t.name) + "</b></td><td>" + esc(t.checklist.map(function (c) { return label[c] || c; }).join(" · ") || "—") + '</td><td class="num">' + t.min_photos +
          "</td><td>" + (t.needs_approval ? "Yes" : "No") + "</td><td>" + (t.on_portal ? "Yes" : "No") + "</td><td>" + (t.active ? "On" : "Off") +
          '</td><td><button type="button" class="ac-link-btn" data-type="' + esc(t.id) + '">Edit</button></td></tr>';
      }).join("") + "</tbody></table></div>" +
      '<p class="ac-meta">A type that has records can be switched off, never deleted.</p></section>' +
      '<section class="panel"><h3 class="panel-title">Checklist items you can use</h3><div class="ac-chips">' + kinds.map(function (k) { return '<span class="ac-chip" style="padding-right:10px">' + esc(k.label) + "</span>"; }).join("") + "</div>" +
      '<form class="ac-filters" id="ac-kind-form" style="margin-top:10px"><div class="form-field wide"><label for="ac-kind-new">Add your own item (a kind of file)</label><input id="ac-kind-new" class="text-input" maxlength="80"></div><button type="submit" class="role-btn secondary-btn">Add</button></form></section>' +
      '<section class="panel"><h3 class="panel-title">Who can do what</h3><p class="ac-meta">Given in Access control → People, like any other right (or use the ready-made role "Activity coordinator"): ' +
      "Record activities · Approve proposed activities · Verify and lock activity records (and these settings) · See every activity record.</p></section>";
    root.querySelectorAll("[data-type]").forEach(function (b) { b.addEventListener("click", function () { editType(b.getAttribute("data-type"), kinds); }); });
    root.querySelector("#ac-kind-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      const r = await VA.fetchJson(API + "/kinds", json("POST", { label: root.querySelector("#ac-kind-new").value.trim() }));
      if (!r.ok) return VA.toast(msg(r, "Could not add it."), "error");
      VA.toast("Added."); settings();
    });
  }
  function editType(id, kinds) {
    const t = META.types.find(function (x) { return x.id === id; }) || { name: "", checklist: ["REPORT"], min_photos: 3, needs_approval: true, on_portal: true, active: true };
    const d = document.createElement("dialog");
    d.className = "modal";
    d.setAttribute("aria-labelledby", "ac-type-h");
    d.innerHTML = '<form class="modal-body" method="dialog"><h2 id="ac-type-h">' + (id ? "Edit " + esc(t.name) : "New activity type") + "</h2>" +
      '<div class="form-field"><label for="tt-name">Name</label><input id="tt-name" class="text-input" maxlength="60" value="' + esc(t.name) + '"></div>' +
      '<fieldset class="form-field" style="border:0;padding:0"><legend>Evidence needed</legend><div class="ac-kind-list">' + kinds.map(function (k) {
        return '<label><input type="checkbox" value="' + esc(k.code) + '"' + (t.checklist.indexOf(k.code) !== -1 ? " checked" : "") + "> " + esc(k.label) + "</label>";
      }).join("") + "</div></fieldset>" +
      '<div class="form-field"><label for="tt-min">Minimum photos</label><input id="tt-min" class="text-input" type="number" min="0" max="60" value="' + t.min_photos + '"></div>' +
      '<label class="ac-opt"><input type="checkbox" id="tt-appr"' + (t.needs_approval ? " checked" : "") + "><span>Needs the principal's approval before it is held</span></label>" +
      '<label class="ac-opt"><input type="checkbox" id="tt-portal"' + (t.on_portal ? " checked" : "") + "><span>Shown on the portals by default once verified</span></label>" +
      '<label class="ac-opt"><input type="checkbox" id="tt-active"' + (t.active ? " checked" : "") + "><span>In use (offered when adding an activity)</span></label>" +
      '<p class="dash-alert error" role="alert" hidden></p><div class="form-actions"><button type="button" class="role-btn" id="tt-save">Save</button></div>' +
      '<button type="button" class="back-link modal-close-btn" id="tt-cancel">Cancel</button></form>';
    document.body.appendChild(d);
    const close = function () { if (d.open) d.close(); d.remove(); };
    d.querySelector("#tt-cancel").addEventListener("click", close);
    d.addEventListener("cancel", function (e) { e.preventDefault(); close(); });
    d.querySelector("#tt-save").addEventListener("click", async function () {
      const body = { name: d.querySelector("#tt-name").value.trim(), checklist: Array.from(d.querySelectorAll(".ac-kind-list input:checked")).map(function (i) { return i.value; }),
        min_photos: Number(d.querySelector("#tt-min").value || 0), needs_approval: d.querySelector("#tt-appr").checked, on_portal: d.querySelector("#tt-portal").checked,
        active: d.querySelector("#tt-active").checked };
      const r = await VA.fetchJson(API + "/types" + (id ? "/" + id : ""), json(id ? "PUT" : "POST", body));
      if (!r.ok) { const e = d.querySelector(".dash-alert"); e.textContent = msg(r, "Could not save."); e.hidden = false; return; }
      close(); VA.toast("Saved."); settings();
    });
    d.showModal();
    d.querySelector("#tt-name").focus();
  }

  window.addEventListener("hashchange", route);
  route();
})();
