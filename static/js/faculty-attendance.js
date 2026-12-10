(function () {
  "use strict";

  const VA = window.VistAdmin;

  function extractErrorMessage(body, fallback) {
    if (body && body.error && body.error.message) return body.error.message;
    return fallback;
  }

  const termSelect = document.getElementById("term-label-input");
  const offeringSelect = document.getElementById("offering-select");
  const sessionPickerArea = document.getElementById("session-picker-area");
  const sessionSelect = document.getElementById("session-select");
  const sessionDetails = document.getElementById("session-details");
  const windowNotice = document.getElementById("window-notice");
  const rosterTable = document.getElementById("roster-table");
  const rosterTbody = document.getElementById("roster-tbody");
  const topicCompletedField = document.getElementById("topic-completed-field");
  const topicCompletedCheckbox = document.getElementById("topic-completed-checkbox");
  const saveActions = document.getElementById("save-actions");
  const saveBtn = document.getElementById("save-attendance-btn");
  const attendanceError = document.getElementById("attendance-error");
  const attendanceSuccess = document.getElementById("attendance-success");

  let offeringsCache = [];
  let sessionsCache = [];
  let enrolledStudents = [];
  let mode = "mark"; // "mark" = save directly, "request" = window closed -> ask the admin
  let lateNow = null; // {days, penalty} when this class's register would be late (Settings -> Attendance)
  const AU = window.AttendanceUI;
  const rosterTools = document.getElementById("roster-tools");
  const reasonField = document.getElementById("correction-reason-field");
  const reasonInput = document.getElementById("correction-reason-input");
  const csvLink = document.getElementById("register-csv-link");

  function isCombined() {
    const o = offeringsCache.find(function (x) { return x.id === offeringSelect.value; });
    return !!(o && (o.combined_with || []).length);
  }

  async function loadMyOfferings() {
    const result = await VA.fetchJson("/api/v1/academics/offerings/me");
    if (!result.ok) return;
    offeringsCache = result.body;

    const terms = Array.from(new Set(offeringsCache.map(function (o) { return o.term_label; })));
    termSelect.innerHTML = '<option value="">All terms</option>';
    terms.forEach(function (t) {
      const opt = document.createElement("option");
      opt.value = t;
      opt.textContent = t;
      termSelect.appendChild(opt);
    });

    renderOfferingOptions();
  }

  function renderOfferingOptions() {
    const termFilter = termSelect.value;
    const seen = {};
    // A combined class (several sections taught together) is ONE entry: its first section opens the whole class.
    const filtered = offeringsCache.filter(function (o) {
      if (termFilter && o.term_label !== termFilter) return false;
      if (!(o.combined_with || []).length) return true;
      const key = o.combined_group_id || (o.course_id + "|" + o.term_label + "|" + [o.section_label].concat(o.combined_with).sort().join(","));
      if (seen[key]) return false;
      seen[key] = true;
      return true;
    });
    offeringSelect.innerHTML = '<option value="">Choose a course…</option>';
    filtered.forEach(function (o) {
      const opt = document.createElement("option");
      opt.value = o.id;
      opt.textContent = o.course_code + " \u2014 " + o.course_title + " (" + o.term_label + ")" +
        ((o.combined_with || []).length ? " \u00b7 " + (o.combined_label || "combined class: sections " + [o.section_label].concat(o.combined_with).sort().join(" + ")) : "");
      offeringSelect.appendChild(opt);
    });
  }

  termSelect.addEventListener("change", renderOfferingOptions);

  offeringSelect.addEventListener("change", async function () {
    if (!offeringSelect.value) {
      sessionPickerArea.hidden = true;
      return;
    }
    csvLink.href = "/api/v1/attendance/offerings/" + offeringSelect.value + "/report.csv";
    csvLink.hidden = false;
    const [sessionsResult, rosterResult] = await Promise.all([
      VA.fetchJson("/api/v1/academics/offerings/" + offeringSelect.value + "/class-sessions"),
      VA.fetchJson("/api/v1/academics/offerings/" + offeringSelect.value + "/roster" + (isCombined() ? "?combined=true" : "")),
    ]);
    sessionsCache = sessionsResult.ok ? sessionsResult.body.filter(function (s) { return s.status !== "CANCELLED"; }) : [];
    sessionsCache.sort(function (a, b) { return a.session_date.localeCompare(b.session_date); });
    enrolledStudents = rosterResult.ok ? rosterResult.body.filter(function (e) { return e.status === "ENROLLED"; }) : [];

    sessionSelect.innerHTML = '<option value="">Choose a class…</option>';
    sessionsCache.forEach(function (s) {
      const opt = document.createElement("option");
      opt.value = s.id;
      opt.textContent = VA.formatDateLong(s.session_date) + " \u00b7 " + VA.formatTimeShort(s.start_time) + (s.title ? " \u2014 " + s.title : "");
      sessionSelect.appendChild(opt);
    });
    sessionPickerArea.hidden = false;
    resetSessionArea();
  });

  function resetSessionArea() {
    sessionDetails.hidden = true;
    windowNotice.hidden = true;
    rosterTable.hidden = true;
    rosterTools.hidden = true;
    reasonField.hidden = true;
    reasonInput.value = "";
    topicCompletedField.hidden = true;
    saveActions.hidden = true;
    document.getElementById("changes-recorded").hidden = true;
    lateNow = null;
    windowNotice.className = "dash-alert";
    attendanceError.hidden = true;
    attendanceSuccess.hidden = true;
    mode = "mark";
    saveBtn.textContent = "Save Attendance";
  }

  sessionSelect.addEventListener("change", async function () {
    resetSessionArea();
    if (!sessionSelect.value) return;
    const session = sessionsCache.find(function (s) { return s.id === sessionSelect.value; });
    if (!session) return;
    const clock = await AU.loadClock();
    const windowMinutes = clock.config.marking_window_minutes;

    sessionDetails.innerHTML = "Room: " + VA.escapeHtml(session.room) + " &nbsp;|&nbsp; Time: " +
      VA.formatTimeShort(session.start_time) + " \u2013 " + VA.formatTimeShort(session.end_time);
    sessionDetails.hidden = false;

    topicCompletedField.hidden = false;
    topicCompletedCheckbox.checked = !!session.topic_completed;

    const start = clock.start(session);
    if (clock.now() < start) {
      windowNotice.textContent = "This session hasn't started yet \u2014 attendance can only be marked from its start time onward.";
      windowNotice.hidden = false;
      topicCompletedField.hidden = true;
      return;
    }
    const windowClosed = clock.now() > clock.closes(session);

    const existingResult = await VA.fetchJson("/api/v1/attendance/sessions/" + session.id + (isCombined() ? "?combined=true" : ""));
    const existingByStudent = {};
    if (existingResult.ok) {
      existingResult.body.forEach(function (r) { existingByStudent[r.student_id] = r.status; });
    }
    if (enrolledStudents.length === 0) {
      windowNotice.textContent = "No student is currently enrolled in this course, so there is nothing to mark. " +
        "(Once a course's results are published its attendance can no longer be changed.)";
      windowNotice.hidden = false;
      return;
    }
    AU.renderRoster(rosterTbody, enrolledStudents, Object.keys(existingByStudent).length ? existingByStudent : null);
    rosterTable.hidden = enrolledStudents.length === 0;
    rosterTools.hidden = enrolledStudents.length === 0;
    saveActions.hidden = false;
    document.getElementById("changes-recorded").hidden = !Object.keys(existingByStudent).length;

    if (windowClosed) {
      mode = "request";
      const lateDays = clock.config.late_after_days || 0;
      const daysAfter = Math.floor((clock.now() - clock.closes(session)) / 86400000 + (windowMinutes / 1440));
      lateNow = lateDays && daysAfter >= lateDays ? { days: daysAfter, penalty: clock.config.late_penalty || 0 } : null;
      windowNotice.textContent = "The time to mark this session ended " + windowMinutes + " minutes after the class. You can still send the register to the admin for approval." +
        (lateNow ? " This register is late (" + lateNow.days + " days after the class)" + (lateNow.penalty ? ": once approved, Rs. " + Number(lateNow.penalty).toLocaleString() + " will be taken from your next payslip." : ".") : "");
      windowNotice.className = lateNow ? "dash-alert error" : "dash-alert";
      windowNotice.hidden = false;
      reasonField.hidden = false;
      topicCompletedField.hidden = true;
      saveBtn.textContent = "Send to admin for approval";
    }
  });

  document.getElementById("mark-all-present-btn").addEventListener("click", function () { AU.markAll(rosterTbody, "PRESENT"); });
  document.getElementById("mark-all-absent-btn").addEventListener("click", function () { AU.markAll(rosterTbody, "ABSENT"); });

  saveBtn.addEventListener("click", async function () {
    if (!sessionSelect.value) return;
    attendanceError.hidden = true;
    attendanceSuccess.hidden = true;
    saveBtn.disabled = true;

    const register = AU.collect(rosterTbody);

    if (mode === "request") {
      const reqResult = await VA.fetchJson("/api/v1/attendance/sessions/" + sessionSelect.value + "/correction-request", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.assign({ reason: reasonInput.value.trim(), combined: isCombined() }, register)),
      });
      saveBtn.disabled = false;
      if (!reqResult.ok) {
        attendanceError.textContent = extractErrorMessage(reqResult.body, "Could not send the request.");
        attendanceError.hidden = false;
        return;
      }
      attendanceSuccess.textContent = "Request sent to the admin. You will be notified when it is decided.";
      attendanceSuccess.hidden = false;
      loadMyRequests();
      if (reqResult.body && reqResult.body.is_late) {
        await VA.ask({ title: "This attendance is too late", input: "none", ok: "I understand",
          intro: "You sent this register more than " + (clock_late_days()) + " days after the class. " +
            (reqResult.body.late_penalty ? "Once it is approved, a penalty of Rs. " + Number(reqResult.body.late_penalty).toLocaleString() + " for this class will be taken from your next payslip. " : "") +
            "Please mark attendance on time: within " + (await AU.loadClock()).config.marking_window_minutes + " minutes after each class." });
      }
      return;
    }

    const markResult = await VA.fetchJson("/api/v1/attendance/sessions/" + sessionSelect.value + "/mark", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(Object.assign({ combined: isCombined() }, register)),
    });

    if (!markResult.ok) {
      saveBtn.disabled = false;
      attendanceError.textContent = extractErrorMessage(markResult.body, "Could not save attendance.");
      attendanceError.hidden = false;
      return;
    }

    // Topic-completed is a separate signal from attendance itself (see
    // ClassSession.topic_completed's own docstring) -- save it too,
    // in the same action, since that's when the teacher is looking at it.
    const topicResult = await VA.fetchJson("/api/v1/academics/class-sessions/" + sessionSelect.value + "/topic-completed", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ completed: topicCompletedCheckbox.checked }),
    });

    saveBtn.disabled = false;

    if (!topicResult.ok) {
      attendanceError.textContent = "Attendance saved, but could not save topic-completed status.";
      attendanceError.hidden = false;
      return;
    }

    attendanceSuccess.textContent = "Attendance saved.";
    attendanceSuccess.hidden = false;
    const saved = sessionsCache.find(function (s) { return s.id === sessionSelect.value; });
    if (saved && (!(saved.title || "").trim() || !(saved.resources || []).length)) topicAndNotes(saved);
  });

  // ---- after saving: ask for the class's topic and notes (both can be skipped) -------------------------
  function topicAndNotes(s) {
    const d = document.createElement("dialog");
    d.className = "modal";
    d.setAttribute("aria-labelledby", "tn-title");
    const hasNotes = (s.resources || []).length > 0;
    d.innerHTML = '<form class="modal-body" method="dialog"><h2 id="tn-title">Add this class\'s topic and notes</h2>' +
      '<p class="field-hint">Students see them under the course, and they count towards your course progress.</p>' +
      '<div class="form-field"><label for="tn-topic">Topic taught today</label><input id="tn-topic" class="text-input" maxlength="200" value="' + VA.escapeHtml(s.title || "") + '" placeholder="e.g. Hand hygiene and PPE" /></div>' +
      (hasNotes ? '<p class="field-hint">Notes or slides are already attached to this class.</p>'
        : '<div class="form-field"><label for="tn-file">Notes or slides (PDF)</label><input id="tn-file" type="file" accept=".pdf,application/pdf" /></div>') +
      '<p class="dash-alert error" id="tn-error" hidden></p>' +
      '<div class="form-actions"><button type="button" class="role-btn secondary-btn" data-tn="later">Later</button>' +
      '<a class="role-btn secondary-btn" href="/dashboard/faculty/courses?offering=' + encodeURIComponent(s.course_offering_id || offeringSelect.value) + '">Open course materials</a>' +
      '<button type="button" class="role-btn" data-tn="save">Save</button></div></form>';
    document.body.appendChild(d);
    const close = function () { if (d.open) d.close(); d.remove(); };
    d.addEventListener("cancel", function (e) { e.preventDefault(); close(); });
    d.querySelector('[data-tn="later"]').addEventListener("click", close);
    d.querySelector('[data-tn="save"]').addEventListener("click", async function () {
      const btn = this, err = d.querySelector("#tn-error"), topic = d.querySelector("#tn-topic").value.trim(), file = d.querySelector("#tn-file");
      btn.disabled = true; err.hidden = true;
      if (topic && topic !== (s.title || "")) {
        const r = await VA.fetchJson("/api/v1/academics/class-sessions/" + s.id, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title: topic }) });
        if (!r.ok) { err.textContent = extractErrorMessage(r.body, "Could not save the topic."); err.hidden = false; btn.disabled = false; return; }
        s.title = topic;
      }
      if (file && file.files && file.files[0]) {
        const fd = new FormData();
        fd.append("file", file.files[0]);
        const r = await VA.fetchJson("/api/v1/academics/class-sessions/" + s.id + "/resources?resource_type=NOTES", { method: "POST", body: fd });
        if (!r.ok) { err.textContent = extractErrorMessage(r.body, "Could not upload the notes."); err.hidden = false; btn.disabled = false; return; }
        s.resources = (s.resources || []).concat([r.body]);
      }
      close();
      VA.toast(topic || (file && file.files && file.files[0]) ? "Saved to the course." : "Nothing to save.");
    });
    d.showModal();
    d.querySelector("#tn-topic").focus();
  }

  function clock_late_days() { return lateNow ? lateNow.days : ""; }

  // ---- My correction requests -----------------------------------------------
  const REQUEST_LABEL = { PENDING: "Waiting for the office", APPROVED: "Approved \u2014 attendance applied", REJECTED: "Not approved" };

  async function loadMyRequests() {
    const result = await VA.fetchJson("/api/v1/attendance/correction-requests");
    const list = document.getElementById("my-requests-list");
    const empty = document.getElementById("my-requests-empty");
    list.innerHTML = "";
    if (!result.ok) return;
    empty.hidden = result.body.length > 0;
    const pending = result.body.filter(function (r) { return r.status === "PENDING"; }).length;
    const countEl = document.getElementById("my-req-count");
    if (countEl) countEl.textContent = pending ? String(pending) : "";
    result.body.forEach(function (r) {
      const status = String(r.status || "").toLowerCase();
      const card = document.createElement("article");
      card.className = "complaint-card " + (status === "approved" ? "resolved" : status === "rejected" ? "dismissed" : "submitted");
      card.innerHTML =
        '<div class="cc-head"><div><strong>' + VA.escapeHtml(r.course_code) + " \u2014 " + VA.escapeHtml(r.course_title || "") + '</strong><span class="cc-role">' +
        VA.escapeHtml(VA.formatDateLong(r.session_date)) + "</span></div>" +
        '<div class="cc-badges"><span class="status-pill ' + status + '">' + VA.escapeHtml(REQUEST_LABEL[r.status] || r.status) + "</span></div></div>" +
        '<p class="cc-meta">' + VA.escapeHtml(r.present_count != null ? r.present_count + " students marked present" : "") + "</p>" +
        '<p class="cc-desc">' + VA.escapeHtml(r.reason) + "</p>" +
        (r.decision_note ? '<div class="cc-note"><strong>Note from the office</strong><span>' + VA.escapeHtml(r.decision_note) + "</span></div>" : "");
      list.appendChild(card);
    });
  }

  // Open one class's register: used by the Today strip and by the Home page's ?offering=...&session=... link.
  async function openSession(wantedOffering, wantedSession) {
    const hasOption = function (select, value) { return Array.prototype.some.call(select.options, function (o) { return o.value === value; }); };
    const waitFor = function (test) {
      return new Promise(function (resolve) {
        let tries = 0;
        (function poll() { if (test() || tries++ > 40) resolve(test()); else setTimeout(poll, 100); })();
      });
    };
    if (!(await waitFor(function () { return hasOption(offeringSelect, wantedOffering); }))) return;
    offeringSelect.value = wantedOffering;
    offeringSelect.dispatchEvent(new Event("change"));
    if (wantedSession && (await waitFor(function () { return hasOption(sessionSelect, wantedSession); }))) {
      sessionSelect.value = wantedSession;
      sessionSelect.dispatchEvent(new Event("change"));
    }
  }

  async function applyDeepLink() {
    const params = new URLSearchParams(window.location.search);
    if (params.get("offering")) await openSession(params.get("offering"), params.get("session"));
  }

  // ---- Today's classes ---------------------------------------------------------
  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function hm(d) { return pad(d.getHours()) + ":" + pad(d.getMinutes()); }

  async function loadToday() {
    const panel = document.getElementById("today-panel");
    const [clock, r] = await Promise.all([AU.loadClock(), VA.fetchJson("/api/v1/academics/offerings/me/schedule")]);
    if (!r.ok) return;
    const now = clock.now();
    const today = now.getFullYear() + "-" + pad(now.getMonth() + 1) + "-" + pad(now.getDate());
    const mine = r.body.filter(function (s) { return s.session_date === today; });
    panel.hidden = false;
    document.getElementById("today-date").textContent = VA.formatDateLong(today);
    const win = clock.config.marking_window_minutes;
    const box = document.getElementById("today-classes");
    if (!mine.length) { box.innerHTML = '<p class="empty-state">No classes today.</p>'; return; }
    box.innerHTML = mine.map(function (s) {
      const start = clock.start(s), until = clock.closes(s);
      let state, tone, btn;
      if (now < start) { state = "Starts at " + hm(start); tone = "later"; btn = "Open register"; }
      else if (now <= until) { state = "Open now \u2014 mark by " + hm(until); tone = "open"; btn = "Take attendance"; }
      else { state = "Window closed \u2014 send to the office"; tone = "closed"; btn = "Open register"; }
      return '<article class="att-today-card" data-tone="' + tone + '">' +
        '<div class="att-today-time">' + VA.escapeHtml(VA.formatTimeShort(s.start_time)) + "<small>" + VA.escapeHtml(VA.formatTimeShort(s.end_time)) + "</small></div>" +
        '<div class="att-today-main"><span class="crs-code">' + VA.escapeHtml(s.course_code) + "</span> <strong>" + VA.escapeHtml(s.course_title) + "</strong>" +
        '<span class="att-today-meta">Room ' + VA.escapeHtml(s.room || "\u2014") + " \u00b7 " + VA.escapeHtml(state) + "</span></div>" +
        '<button type="button" class="role-btn' + (tone === "open" ? "" : " secondary-btn") + '" data-today-offering="' + s.course_offering_id + '" data-today-session="' + s.id + '">' + btn + "</button></article>";
    }).join("");
  }

  document.getElementById("today-classes").addEventListener("click", async function (e) {
    const b = e.target.closest("[data-today-session]");
    if (!b) return;
    termSelect.value = "";
    renderOfferingOptions();
    await openSession(b.dataset.todayOffering, b.dataset.todaySession);
    document.getElementById("register-panel").scrollIntoView({ behavior: "smooth", block: "start" });
  });

  document.addEventListener("vistadmin:ready", function () {
    loadMyOfferings();
    loadMyRequests();
    applyDeepLink();
    loadToday();
  });
})();