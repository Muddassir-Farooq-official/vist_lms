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
    hint.textContent = missing ? "\u26a0 " + missing + (missing === 1 ? " class has" : " classes have") + " no attendance yet \u2014 shown in red on the calendar." : "";
    hint.hidden = !missing;
    buildCalendar(select, sessions, c);
  }

  // The class picker as a calendar (design 1B): a month at a glance, red days still need attendance, green days are done;
  // pick a day, then its class. The <select> stays (hidden) as the source of truth: picking a class sets it and fires
  // "change", so the pages' own code is unchanged.
  const WD = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  function state(s, c) { return s.attendance_marked ? "done" : (c.start(s) <= c.now() ? "missing" : "soon"); }
  function buildCalendar(select, sessions, c) {
    const label = select.closest("label") || select;
    label.classList.add("att-cal-native");
    let box = document.getElementById(select.id + "-cal");
    if (!box) {
      box = document.createElement("div");
      box.id = select.id + "-cal";
      box.className = "att-cal";
      (document.getElementById(select.id + "-missing") || label).insertAdjacentElement("afterend", box);   // under the "N classes" line
    }
    const byDay = {};
    sessions.forEach(function (s) { (byDay[s.session_date] = byDay[s.session_date] || []).push(s); });
    const days = Object.keys(byDay).sort();
    if (!days.length) { box.innerHTML = '<p class="panel-hint">No classes in this course yet.</p>'; return; }
    const months = days.map(function (d) { return d.slice(0, 7); }).filter(function (m, i, a) { return a.indexOf(m) === i; });
    const chosen = sessions.find(function (s) { return s.id === select.value; });
    const firstMissing = sessions.filter(function (s) { return state(s, c) === "missing"; }).map(function (s) { return s.session_date; }).sort()[0];
    const today = c.now().toISOString().slice(0, 10);
    const st = { month: null, day: null };
    st.day = chosen ? chosen.session_date : (firstMissing || days.filter(function (d) { return d <= today; }).pop() || days[0]);
    st.month = st.day.slice(0, 7);

    function dayState(d) {
      const k = (byDay[d] || []).map(function (s) { return state(s, c); });
      return k.indexOf("missing") !== -1 ? "missing" : (k.indexOf("done") !== -1 ? "done" : (k.length ? "soon" : ""));
    }
    const WORD = { missing: "not marked", done: "marked", soon: "upcoming" };
    function render() {
      const y = +st.month.slice(0, 4), m = +st.month.slice(5, 7);
      const first = new Date(Date.UTC(y, m - 1, 1)), count = new Date(Date.UTC(y, m, 0)).getUTCDate();
      const offset = (first.getUTCDay() + 6) % 7;
      const mi = months.indexOf(st.month);
      let cells = "";
      for (let i = 0; i < offset; i++) cells += '<span class="att-cal-pad" aria-hidden="true"></span>';
      for (let d = 1; d <= count; d++) {
        const iso = st.month + "-" + String(d).padStart(2, "0");
        const k = dayState(iso), n = (byDay[iso] || []).length;
        const name = WD[(offset + d - 1) % 7] + " " + d + " " + MONTHS[m - 1];
        cells += n
          ? '<button type="button" class="att-cal-day ' + k + (iso === st.day ? " on" : "") + '" data-day="' + iso + '" aria-pressed="' + (iso === st.day) + '" aria-label="' +
            esc(name + ": " + n + " class" + (n === 1 ? "" : "es") + ", " + WORD[k]) + '">' + d + '<span class="att-cal-dot" aria-hidden="true"></span></button>'
          : '<span class="att-cal-day empty' + (iso === today ? " today" : "") + '">' + d + "</span>";
      }
      const list = (byDay[st.day] || []).slice().sort(function (a, b) { return a.start_time < b.start_time ? -1 : 1; }).map(function (s) {
        const k = state(s, c);
        return '<button type="button" class="att-cal-class ' + k + (s.id === select.value ? " on" : "") + '" data-id="' + esc(s.id) + '" aria-pressed="' + (s.id === select.value) + '">' +
          '<span class="att-cal-class-body"><b>' + esc(s.title || "Class") + "</b><small>" + esc(window.VistAdmin.formatTimeShort(s.start_time)) + " \u00b7 " +
          (k === "missing" ? "No attendance yet" : k === "done" ? "Attendance saved" : "Not started yet") + '</small></span><span class="att-cal-go">' +
          (s.id === select.value ? "Selected" : k === "missing" ? "Mark attendance" : k === "done" ? "View / correct" : "Open") + "</span></button>";
      }).join("");
      const dd = new Date(st.day + "T00:00:00");
      box.innerHTML = '<div class="att-cal-head"><button type="button" class="att-cal-nav" data-go="-1" aria-label="Previous month"' + (mi <= 0 ? " disabled" : "") + '>\u2039</button>' +
        '<b class="att-cal-month" aria-live="polite">' + MONTHS[m - 1] + " " + y + '</b><button type="button" class="att-cal-nav" data-go="1" aria-label="Next month"' +
        (mi >= months.length - 1 ? " disabled" : "") + ">\u203a</button></div>" +
        '<div class="att-cal-grid">' + WD.map(function (w) { return '<span class="att-cal-wd">' + w + "</span>"; }).join("") + cells + "</div>" +
        '<div class="att-cal-legend"><span class="missing">Not marked</span><span class="done">Marked</span><span class="soon">Upcoming</span></div>' +
        '<div class="att-cal-list"><b class="att-cal-daytitle">' + esc(WD[(dd.getDay() + 6) % 7] + ", " + dd.getDate() + " " + MONTHS[dd.getMonth()]) + "</b>" +
        (list || '<p class="panel-hint">No class this day.</p>') + "</div>";
    }
    function pick(id) {
      if (select.value === id) return;
      select.value = id;
      select.dispatchEvent(new Event("change", { bubbles: true }));
      render();
    }
    box.onclick = function (e) {
      const go = e.target.closest("[data-go]"), day = e.target.closest("[data-day]"), cls = e.target.closest("[data-id]");
      if (go) {
        const i = months.indexOf(st.month) + Number(go.getAttribute("data-go"));
        if (i < 0 || i >= months.length) return;
        st.month = months[i];
        st.day = days.filter(function (d) { return d.slice(0, 7) === st.month; })[0];
        render();
      } else if (day) {
        st.day = day.getAttribute("data-day");
        render();
        const on = byDay[st.day] || [];
        if (on.length === 1) pick(on[0].id);       // one class that day: that's the one
      } else if (cls) {
        pick(cls.getAttribute("data-id"));
      }
    };
    box._render = render;
    // a class chosen by the page itself ("Mark Now", a link from a notification): the calendar follows it
    box._sync = function () {
      const s = sessions.find(function (x) { return x.id === select.value; });
      if (s) { st.day = s.session_date; st.month = st.day.slice(0, 7); }
      render();
    };
    if (!select._calWatch) { select._calWatch = true; select.addEventListener("change", function () { const b = document.getElementById(select.id + "-cal"); if (b && b._sync) b._sync(); }); }
    render();
  }
  // after a save: that class is no longer missing (the option is changed in place, so the selection stays)
  function markSessionSaved(select, sessions, id) {
    const s = sessions.find(function (x) { return x.id === id; });
    if (!s || s.attendance_marked) return;
    s.attendance_marked = true;
    const opt = Array.prototype.find.call(select.options, function (o) { return o.value === id; });
    if (opt) { opt.textContent = sessionLabel(s, false); opt.className = "att-opt-done"; }
    const cal = document.getElementById(select.id + "-cal");
    if (cal && cal._render) cal._render();
    const hint = document.getElementById(select.id + "-missing");
    const left = Array.prototype.filter.call(select.options, function (o) { return o.className === "att-opt-missing"; }).length;
    if (hint) {
      hint.textContent = left ? "\u26a0 " + left + (left === 1 ? " class has" : " classes have") + " no attendance yet \u2014 shown in red on the calendar." : "";
      hint.hidden = !left;
    }
  }

  window.AttendanceUI = { renderRoster: renderRoster, collect: collect, markAll: markAll, loadClock: loadClock, esc: esc,
    fillSessionSelect: fillSessionSelect, markSessionSaved: markSessionSaved };
})();