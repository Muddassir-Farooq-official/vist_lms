(function () {
  "use strict";

  // Shared by the teacher and admin attendance pages.
  // Attendance has exactly two states: Present or Absent.
  function esc(v) {
    const d = document.createElement("div");
    d.textContent = v == null ? "" : String(v);
    return d.innerHTML;
  }

  // students: [{student_id, student_name, roll_number}], existing: {student_id: "PRESENT"|"ABSENT"}
  // A student with no record yet defaults to PRESENT (the common case: the
  // teacher only has to change the exceptions).
  function renderRoster(tbody, students, existing) {
    tbody.innerHTML = "";
    students.forEach(function (s) {
      const current = (existing && existing[s.student_id]) || "PRESENT";
      const name = "att-" + s.student_id;
      const tr = document.createElement("tr");
      if (s.student_status === "SUSPENDED") {
        // locked: not marked, and this class does not count for or against them
        tr.className = "att-locked";
        tr.innerHTML = '<td data-label="Student"><strong>' + esc(s.student_name) + '</strong><span class="roll-sub">' + esc(s.roll_number || "\u2014") +
          " \u00b7 suspended: not marked, not counted</span></td>" +
          '<td data-label="Attendance"><span class="badge badge-locked" title="Locked until the suspension is lifted">Suspended</span></td>';
        tbody.appendChild(tr);
        return;
      }
      tr.innerHTML =
        '<td data-label="Student"><strong>' + esc(s.student_name) + "</strong>" +
        '<span class="roll-sub">' + esc(s.roll_number || "\u2014") + (s.program ? " \u00b7 " + esc(s.program) + (s.section_label ? " (" + esc(s.section_label) + ")" : "") : "") + (current === "LEAVE" ? " \u00b7 on approved leave (stays so unless you mark Present)" : "") + "</span></td>" +
        '<td data-label="Attendance"><div class="seg" role="radiogroup" aria-label="Attendance for ' + esc(s.student_name) + '">' +
        '<label class="seg-opt seg-present"><input type="radio" class="att-radio" name="' + name + '" value="PRESENT" data-student-id="' + s.student_id + '"' +
        (current === "PRESENT" ? " checked" : "") + ' /><span>Present</span></label>' +
        '<label class="seg-opt seg-absent"><input type="radio" class="att-radio" name="' + name + '" value="ABSENT" data-student-id="' + s.student_id + '"' +
        (current === "ABSENT" ? " checked" : "") + ' /><span>Absent</span></label></div></td>';
      tbody.appendChild(tr);
    });
  }

  // Only the PRESENT ids are sent; everyone else enrolled is recorded as absent.
  function collect(tbody) {
    const out = { present_student_ids: [] };
    tbody.querySelectorAll('.att-radio[value="PRESENT"]:checked').forEach(function (r) {
      out.present_student_ids.push(r.getAttribute("data-student-id"));
    });
    return out;
  }

  function markAll(tbody, status) {
    tbody.querySelectorAll('.att-radio[value="' + status + '"]').forEach(function (r) { r.checked = true; });
  }

  // Server-authoritative clock. Class times are institute wall-clock values, so
  // compare them with the SERVER's institute time, not the browser's timezone.
  let clock = null;
  async function loadClock() {
    if (clock) return clock;
    const result = await window.VistAdmin.fetchJson("/api/v1/attendance/config");
    const cfg = result.ok
      ? result.body
      : { marking_window_minutes: 30, server_now: new Date().toISOString().slice(0, 19), eligibility_threshold: 75, fine_threshold: 65, drop_threshold: 40 };
    const base = new Date(cfg.server_now).getTime();
    const t0 = performance.now();
    clock = {
      config: cfg,
      now: function () { return new Date(base + (performance.now() - t0)); },
      start: function (session) { return new Date(session.session_date + "T" + session.start_time); },
      // the marking window closes some minutes after the class ENDS (Settings -> Attendance)
      closes: function (session) { return new Date(new Date(session.session_date + "T" + session.end_time).getTime() + (cfg.marking_window_minutes || 30) * 60000); },
    };
    return clock;
  }

  // The class dropdown: classes that have already happened but have no attendance yet are marked "Not marked"
  // (and coloured, where the browser allows), saved ones get a tick, and a line under the box counts the missing.
  function sessionLabel(s, missing) {
    const VA = window.VistAdmin;
    const text = VA.formatDateLong(s.session_date) + " \u00b7 " + VA.formatTimeShort(s.start_time) + (s.title ? " \u2014 " + s.title : "");
    if (missing) return "\u26a0 Not marked \u2014 " + text;
    return (s.attendance_marked ? "\u2713 " : "") + text;
  }
  async function fillSessionSelect(select, sessions, placeholder) {
    const c = await loadClock();
    const now = c.now();
    let missing = 0;
    select.innerHTML = "";
    const first = document.createElement("option");
    first.value = "";
    first.textContent = placeholder;
    select.appendChild(first);
    sessions.forEach(function (s) {
      const isMissing = !s.attendance_marked && c.start(s) <= now;
      if (isMissing) missing += 1;
      const opt = document.createElement("option");
      opt.value = s.id;
      opt.textContent = sessionLabel(s, isMissing);
      opt.className = isMissing ? "att-opt-missing" : (s.attendance_marked ? "att-opt-done" : "att-opt-upcoming");
      select.appendChild(opt);
    });
    let hint = document.getElementById(select.id + "-missing");
    if (!hint) {
      hint = document.createElement("p");
      hint.id = select.id + "-missing";
      hint.className = "att-missing-hint";
      (select.closest("label") || select).insertAdjacentElement("afterend", hint);
    }
    hint.textContent = missing ? "\u26a0 " + missing + (missing === 1 ? " class has" : " classes have") + " no attendance yet \u2014 shown as \u201cNot marked\u201d in the list." : "";
    hint.hidden = !missing;
  }
  // after a save: that class is no longer missing (the option is changed in place, so the selection stays)
  function markSessionSaved(select, sessions, id) {
    const s = sessions.find(function (x) { return x.id === id; });
    if (!s || s.attendance_marked) return;
    s.attendance_marked = true;
    const opt = Array.prototype.find.call(select.options, function (o) { return o.value === id; });
    if (opt) { opt.textContent = sessionLabel(s, false); opt.className = "att-opt-done"; }
    const hint = document.getElementById(select.id + "-missing");
    const left = Array.prototype.filter.call(select.options, function (o) { return o.className === "att-opt-missing"; }).length;
    if (hint) {
      hint.textContent = left ? "\u26a0 " + left + (left === 1 ? " class has" : " classes have") + " no attendance yet \u2014 shown as \u201cNot marked\u201d in the list." : "";
      hint.hidden = !left;
    }
  }

  window.AttendanceUI = { renderRoster: renderRoster, collect: collect, markAll: markAll, loadClock: loadClock, esc: esc,
    fillSessionSelect: fillSessionSelect, markSessionSaved: markSessionSaved };
})();