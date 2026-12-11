(function () {
  "use strict";
  // Staff attendance -> Leave requests: approve (optionally as another kind) or refuse. API: /api/v1/staff-attendance/leave*
  const VA = window.VistAdmin, esc = VA.escapeHtml;
  const $ = function (id) { return document.getElementById(id); };
  if (!$("lv-panel")) return;
  const KIND = { CASUAL: "Casual", SICK: "Sick", UNPAID: "Unpaid", SHORT: "Short" };
  const partDay = function (x) { return x.kind === "SHORT" || x.part === "AM" || x.part === "PM" || x.part === "OVER"; };
  const STATUS = { REQUESTED: "Waiting", APPROVED: "Approved", REJECTED: "Refused", CANCELLED: "Withdrawn" };
  const day = function (iso) { return new Date(String(iso).slice(0, 10) + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }); };
  let rows = [];

  function message(body, fallback) {
    const e = body && (body.error || body);
    return (e && (e.message || (typeof e.detail === "string" ? e.detail : ""))) || fallback;
  }

  async function load() {
    const tab = document.querySelector('[data-tab="leave"]');
    if (tab && tab.hidden) return;                       // the tab is for those who decide on leave
    const st = $("lv-status").value;
    const r = await VA.fetchJson("/api/v1/staff-attendance/leave" + (st ? "?status=" + st : ""), { quiet: true });
    if (!r.ok) return;
    rows = r.body;
    if (st === "REQUESTED") $("lv-count").textContent = rows.length ? String(rows.length) : "";
    $("lv-empty").hidden = rows.length > 0;
    $("lv-body").innerHTML = rows.map(function (x) {
      const b = x.balances;
      const left = b ? (x.kind === "CASUAL" ? (b.probation_until ? "on probation until " + day(b.probation_until) : b.casual_left_month + " casual this month") : x.kind === "SICK" ? b.sick_left_year + " sick this year" : "—") : "";
      return "<tr><td><strong>" + esc(x.employee_name) + "</strong><div class=\"cc-meta\">" + esc(x.employee_code || "") + "</div></td><td>" + esc(KIND[x.kind] || x.kind) +
        "</td><td>" + (partDay(x) ? esc(x.description) : esc(day(x.first_day)) + (x.last_day !== x.first_day ? " – " + esc(day(x.last_day)) : "") + "<div class=\"cc-meta\">" + x.days + " working day(s)</div>") + "</td><td>" +
        esc(x.reason) + (x.note_url ? '<div><a class="link-btn" href="' + esc(x.note_url) + '" target="_blank" rel="noopener">Open medical note</a></div>'
          : x.kind === "SICK" ? '<div class="cc-meta">No medical note</div>' : "") + "</td><td>" + esc(left) + "</td><td>" + esc(STATUS[x.status] || x.status) + (x.decision_note ? "<div class=\"cc-meta\">" + esc(x.decision_note) + "</div>" : "") +
        "</td><td>" + (x.status === "REQUESTED" ? '<button type="button" class="role-btn small-btn" data-ok="' + esc(x.id) + '">Approve</button> ' +
          (x.kind === "SHORT" ? "" : '<button type="button" class="secondary-btn small-btn" data-other="' + esc(x.id) + '">Approve as…</button> ') +
          '<button type="button" class="danger-btn small-btn" data-no="' + esc(x.id) + '">Refuse</button>'
          : x.status === "APPROVED" && x.last_day >= todayIso() ? '<button type="button" class="secondary-btn small-btn" data-end="' + esc(x.id) + '">' + (partDay(x) ? "Take back…" : "End early…") + "</button>" : "") + "</td></tr>";
    }).join("");
  }

  function todayIso() { const d = new Date(); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10); }

  // "Approve as...": a small dialog with a dropdown of the kinds (e.g. casual beyond the allowance -> unpaid).
  function pickKind(x) {
    return new Promise(function (resolve) {
      const d = document.createElement("dialog");
      d.className = "modal ask-dialog";
      d.innerHTML = '<div class="modal-body"><h2>Approve as another kind</h2><p class="cc-meta">' + esc(x.employee_name) + " asked for " + esc((KIND[x.kind] || "").toLowerCase()) +
        " leave. For example, casual leave beyond this month's allowance can be approved as unpaid.</p>" +
        '<div class="form-field"><label for="lv-as">Approve as</label><select id="lv-as" class="select-input">' +
        Object.keys(KIND).filter(function (k) { return k !== x.kind && k !== "SHORT" && !((x.part === "AM" || x.part === "PM") && k === "SICK"); }).map(function (k) { return '<option value="' + k + '">' + KIND[k] + " leave</option>"; }).join("") +
        '</select></div><div class="form-actions"><button type="button" class="role-btn" data-v="yes">Approve</button></div>' +
        '<button type="button" class="back-link modal-close-btn" data-v="no">Cancel</button></div>';
      document.body.appendChild(d);
      function done(v) { if (d.open) d.close(); d.remove(); resolve(v); }
      d.querySelector('[data-v="yes"]').addEventListener("click", function () { done(d.querySelector("#lv-as").value); });
      d.querySelector('[data-v="no"]').addEventListener("click", function () { done(null); });
      d.addEventListener("cancel", function (ev) { ev.preventDefault(); done(null); });
      d.showModal();
    });
  }

  async function decide(id, body) {
    const r = await VA.fetchJson("/api/v1/staff-attendance/leave/" + id + "/decide", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r.ok) { VA.toast(message(r.body, "Could not save the decision."), "error"); return; }
    VA.toast(r.body.status === "APPROVED" ? "Approved: " + r.body.description + "." : "Refused; the applicant has been told.");
    load();
  }
  $("lv-body").addEventListener("click", async function (e) {
    const ok = e.target.closest("[data-ok]"), other = e.target.closest("[data-other]"), no = e.target.closest("[data-no]"), end = e.target.closest("[data-end]");
    if (end) {
      // back early, or approved by mistake: from a day on they are expected at work again
      const x = rows.find(function (r) { return r.id === end.getAttribute("data-end"); });
      if (partDay(x)) {
        const why = await VA.ask({ title: "Take back " + x.description, label: "Reason (the person is told)", input: "textarea", min: 5, ok: "Take back" });
        if (why == null) return;
        const t = await VA.fetchJson("/api/v1/staff-attendance/leave/" + x.id + "/end", { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ from_day: x.first_day, reason: why }) });
        if (!t.ok) { VA.toast(message(t.body, "Could not take it back."), "error"); return; }
        VA.toast("Taken back: the day counts as usual.");
        load();
        return;
      }
      const from = await VA.ask({ title: "End " + x.employee_name + "'s leave early", intro: "From this day on they are expected at work; their proposed substitutes are withdrawn.",
        label: "First day back at work", input: "date", value: todayIso(), ok: "Next" });
      if (!from) return;
      const why = await VA.ask({ title: "Why?", label: "Reason (the person is told)", input: "textarea", min: 5, ok: "End leave" });
      if (why == null) return;
      const r = await VA.fetchJson("/api/v1/staff-attendance/leave/" + x.id + "/end", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ from_day: from, reason: why }) });
      if (!r.ok) { VA.toast(message(r.body, "Could not end the leave."), "error"); return; }
      VA.toast(r.body.status === "CANCELLED" ? "Leave cancelled." : "Leave now ends on " + day(r.body.last_day) + ".");
      load();
      return;
    }
    if (ok) {
      const x = rows.find(function (r) { return r.id === ok.getAttribute("data-ok"); });
      if (await VA.confirm("Approve for " + x.employee_name + ": " + x.description + "?", "Approve")) decide(x.id, { approve: true });
    } else if (other) {
      const x = rows.find(function (r) { return r.id === other.getAttribute("data-other"); });
      const k = await pickKind(x);
      if (k) decide(x.id, { approve: true, as_kind: k });
    } else if (no) {
      const note = await VA.ask({ title: "Refuse leave", label: "Why (the applicant sees this)", input: "textarea", min: 5, ok: "Refuse", danger: true });
      if (note != null) decide(no.getAttribute("data-no"), { approve: false, note: note });
    }
  });
  $("lv-status").addEventListener("change", load);
  document.addEventListener("vistadmin:ready", load);

  // Record leave for someone (on the day): approved at once
  const rec = $("lv-record");
  async function people() {
    if (!rec || $("lr-emp").options.length) return;
    const r = await VA.fetchJson("/api/v1/staff-attendance/board?day=" + todayIso(), { quiet: true });
    if (!r.ok) { $("lv-record-panel").hidden = true; return; }
    // the board answers {day, people: [...]} (a plain list in an older version): the list of staff is "people"
    const staff = Array.isArray(r.body) ? r.body : ((r.body && r.body.people) || []);
    $("lr-emp").innerHTML = '<option value="">Choose…</option>' + staff.map(function (p) {
      return '<option value="' + esc(p.employee_id) + '">' + esc(p.name) + (p.employee_code ? " · " + esc(p.employee_code) : "") + "</option>";
    }).join("");
  }
  function recBoxes() {
    const k = $("lr-kind").value;
    $("lr-short-field").hidden = k !== "SHORT";
    $("lr-part-field").hidden = k === "SHORT";
  }
  if (rec) {
    $("lr-day").value = todayIso();
    $("lr-kind").addEventListener("change", recBoxes);
    recBoxes();
    document.addEventListener("vistadmin:ready", people);
    rec.addEventListener("submit", async function (e) {
      e.preventDefault();
      const err = $("lr-error"), k = $("lr-kind").value;
      err.hidden = true;
      const body = { employee_id: $("lr-emp").value, kind: k, first_day: $("lr-day").value, reason: $("lr-reason").value.trim() };
      if (!body.employee_id || !body.first_day) { err.textContent = "Choose who and the day."; err.hidden = false; return; }
      if (body.reason.length < 5) { err.textContent = "Write the reason (a few words)."; err.hidden = false; return; }
      if (k === "SHORT") { body.short_from = $("lr-sfrom").value; body.short_to = $("lr-sto").value;
        if (!body.short_from || !body.short_to) { err.textContent = "Give the time the short leave starts and ends."; err.hidden = false; return; } }
      else body.part = $("lr-part").value;
      $("lr-save").disabled = true;
      const r = await VA.fetchJson("/api/v1/staff-attendance/leave/record", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      $("lr-save").disabled = false;
      if (!r.ok) { err.textContent = message(r.body, "Could not record the leave."); err.hidden = false; return; }
      VA.toast("Recorded: " + r.body.description + (r.body.decision_note && r.body.decision_note.indexOf("Over the") === 0 ? " (over the free minutes: counts as a late mark)" : "") + ".");
      $("lr-reason").value = ""; $("lr-sfrom").value = ""; $("lr-sto").value = "";
      load();
    });
  }
})();
