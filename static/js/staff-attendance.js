(function () {
  "use strict";

  // Staff attendance: /api/v1/staff-attendance/...  (guard: today's board; office: + month; administration: + corrections, timings, holidays, import)
  const VA = window.VistAdmin;
  const esc = VA.escapeHtml;
  const API = "/api/v1/staff-attendance";
  const $ = function (id) { return document.getElementById(id); };
  const msg = function (r, fallback) { return (r.body && r.body.error && r.body.error.message) || fallback; };
  const json = function (method, data) { return { method: method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) }; };
  const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const ymd = function (d) { return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); };
  const day = function (iso) { const d = new Date(String(iso).slice(0, 10) + "T00:00:00"); return isNaN(d) ? String(iso) : d.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" }); };
  const human = function (m) { const h = Math.floor(m / 60); return h ? h + " h " + (m % 60) + " min" : m + " min"; };
  let canManage = false, canMark = false, canView = false, today = null, timer = null, timingTarget = null, dayTarget = null, monthCache = null;

  // ------------------------------------------------------------------ daily board
  function stateCell(p) {
    const d = p.day;
    if (d && d.excused) return '<span class="status-pill enrolled">Excused</span><small>' + esc(d.excuse_reason || "") + "</small>";
    if (!p.working_today && !(d && d.check_in)) return '<span class="status-pill">Off day</span>';
    const parts = [];
    if (d && d.late_minutes > 0) parts.push('<span class="status-pill dropped">Late ' + human(d.late_minutes) + "</span>");
    if (d && d.early_minutes > 0) parts.push('<span class="status-pill dropped">Left early ' + human(d.early_minutes) + "</span>");
    if (!parts.length) parts.push(p.state === "NOT_IN" ? '<span class="status-pill pending">Not in yet</span>' : '<span class="status-pill active">On time</span>');
    return parts.join(" ");
  }

  async function loadBoard() {
    if (!$("sb-body")) return;
    const p = new URLSearchParams();
    if ($("sb-q").value.trim()) p.set("q", $("sb-q").value.trim());
    if ($("sb-state").value) p.set("state", $("sb-state").value);
    if ($("sb-day") && $("sb-day").value && canView) p.set("day", $("sb-day").value);
    const r = await VA.fetchJson(API + "/board?" + p.toString());
    if (!r.ok) return VA.toast(msg(r, "Could not load the list."), "error");
    today = r.body.today;
    const isToday = String(r.body.day) === String(r.body.today);
    const tb = $("sb-body");
    tb.innerHTML = "";
    r.body.people.forEach(function (x) {
      const d = x.day, t = x.timing;
      const tr = document.createElement("tr");
      tr.innerHTML = "<td><strong>" + esc(x.name) + "</strong><small>" + esc(x.employee_code + " · " + (x.job_title || "")) + "</small></td>" +
        "<td>" + esc(t.in_time + "–" + t.out_time) + "<small>" + esc(t.days_label + (t.grace_in_minutes || t.grace_out_minutes ? " · relax " + t.grace_in_minutes + "/" + t.grace_out_minutes + " min" : "")) + "</small></td>" +
        "<td><b>" + esc(d && d.check_in || "—") + "</b></td><td><b>" + esc(d && d.check_out || "—") + "</b></td><td>" + stateCell(x) + '</td><td class="row-actions"></td>';
      const cell = tr.querySelector(".row-actions");
      const add = function (label, cls, fn) { const b = document.createElement("button"); b.type = "button"; b.className = "role-btn small-btn " + (cls || ""); b.textContent = label; b.addEventListener("click", fn); cell.appendChild(b); };
      if (canMark && isToday && !(d && d.excused)) {
        if (!d || !d.check_in) add("In", "", function () { mark(x, "IN"); });
        else if (!d.check_out) add("Out", "", function () { mark(x, "OUT"); });
        if (d && d.check_in) add("Undo", "secondary-btn", function () { undo(x); });
      }
      if (canManage) add("Correct", "secondary-btn", function () { openDay(x.employee_id, x.name, r.body.day, d); });
      tb.appendChild(tr);
    });
    $("sb-empty").hidden = r.body.people.length > 0;
    const inCount = r.body.people.filter(function (x) { return x.state === "IN" || x.state === "OUT"; }).length;
    const late = r.body.people.filter(function (x) { return x.day && x.day.late_minutes > 0; }).length;
    $("sb-count").textContent = (isToday ? "Today, " + r.body.now + ": " : r.body.day + ": ") + inCount + " marked in, " + late + " late, " + r.body.people.length + " listed.";
    syncPrint();
  }
  async function mark(x, action) {
    const r = await VA.fetchJson(API + "/mark", json("POST", { employee_id: x.employee_id, action: action }));
    if (!r.ok) return VA.toast(msg(r, "Could not mark it."), "error");
    const d = r.body.day;
    VA.toast(x.name + (action === "IN" ? " in at " + d.check_in + (d.late_minutes ? " (late " + human(d.late_minutes) + ")" : "") : " out at " + d.check_out + (d.early_minutes ? " (left early " + human(d.early_minutes) + ")" : "")) + ".", d.late_minutes || d.early_minutes ? "error" : undefined);
    loadBoard();
  }
  async function undo(x) {
    if (!window.confirm("Take back the latest mark for " + x.name + "?")) return;
    const r = await VA.fetchJson(API + "/undo/" + x.employee_id, { method: "POST" });
    if (!r.ok) return VA.toast(msg(r, "Could not take it back."), "error");
    VA.toast("Taken back."); loadBoard();
  }
  function boardDay() { return ($("sb-day") && $("sb-day").value) || today || ymd(new Date()); }
  function syncPrint() { if ($("sb-print")) $("sb-print").setAttribute("href", API + "/print/day?day=" + boardDay()); }
  const SKIP = { recorded: "already marked or excused", off: "off that day", not_employed: "not on the staff that day", not_started: "their day has not started yet", future: "in the future" };
  function skippedText(sk) {
    return Object.keys(sk || {}).filter(function (k) { return sk[k]; }).map(function (k) { return sk[k] + " " + (SKIP[k] || k); }).join(", ");
  }
  async function markAll() {
    const day = boardDay();
    const pre = await VA.fetchJson(API + "/present/day", json("POST", { day: day, dry_run: true }));
    if (!pre.ok) return VA.toast(msg(pre, "Could not check the day."), "error");
    const b = pre.body, left = skippedText(b.skipped);
    if (!b.marked) return VA.toast("Nobody to mark on " + day + (left ? " (" + left + ")." : "."));
    const names = b.names.slice(0, 12).join(", ") + (b.names.length > 12 ? " and " + (b.names.length - 12) + " more" : "");
    const ok = await VA.confirm("Mark " + b.marked + " " + (b.marked === 1 ? "person" : "people") + " present on " + day + " at their own timing: " + names + "." +
      (left ? " Left as they are: " + left + "." : "") + " Late or absent marks already recorded are never changed. This is kept in the history.", "Mark them present");
    if (!ok) return;
    const r = await VA.fetchJson(API + "/present/day", json("POST", { day: day, dry_run: false }));
    if (!r.ok) return VA.toast(msg(r, "Could not mark them."), "error");
    VA.toast(r.body.marked + " marked present.");
    loadBoard();
  }
  if ($("sb-all")) $("sb-all").addEventListener("click", markAll);
  if ($("sb-q")) {
    $("sb-q").addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(loadBoard, 300); });
    $("sb-state").addEventListener("change", loadBoard);
    if ($("sb-day")) $("sb-day").addEventListener("change", loadBoard);
  }

  // ------------------------------------------------------------------ correcting a day
  function openDay(employeeId, name, day, d) {
    dayTarget = { employee_id: employeeId, day: day };
    $("dc-title").textContent = name; $("dc-sub").textContent = "Day: " + day + (d && d.expected_in ? " · expected " + d.expected_in + "–" + d.expected_out : "");
    $("dc-in").value = d && d.check_in || ""; $("dc-out").value = d && d.check_out || ""; $("dc-excused").checked = !!(d && d.excused);
    $("dc-reason").value = d && d.excuse_reason || ""; $("dc-reason-wrap").hidden = !(d && d.excused); $("dc-note").value = d && d.note || ""; $("dc-error").hidden = true;
    $("dc-modal").showModal();
  }
  async function saveDay(body) {
    const r = await VA.fetchJson(API + "/days/" + dayTarget.employee_id + "/" + dayTarget.day, json("PUT", body));
    if (!r.ok) { $("dc-error").textContent = msg(r, "Could not save it."); $("dc-error").hidden = false; return; }
    $("dc-modal").close(); VA.toast("Saved. It is in the history."); loadBoard();
    if ($("em-modal") && $("em-modal").open) openEmployeeMonth(monthCache);
  }
  if ($("dc-form")) {
    $("dc-excused").addEventListener("change", function () { $("dc-reason-wrap").hidden = !$("dc-excused").checked; });
    $("dc-form").addEventListener("submit", function (e) {
      e.preventDefault();
      saveDay({ check_in: $("dc-in").value || null, check_out: $("dc-out").value || null, excused: $("dc-excused").checked,
        excuse_reason: $("dc-excused").checked ? $("dc-reason").value.trim() : null, note: $("dc-note").value.trim() });
    });
    $("dc-clear").addEventListener("click", function () { if (window.confirm("Clear this day completely? (It will count as absent on a working day.)")) saveDay({ clear: true, note: $("dc-note").value.trim() }); });
    $("dc-close").addEventListener("click", function () { $("dc-modal").close(); });
  }

  // ------------------------------------------------------------------ month
  let payRows = {};
  const money = function (v) { return VA.formatMoney ? VA.formatMoney(v) : "Rs. " + Math.round(Number(v || 0)).toLocaleString(); };
  const kpi = function (label, value, cls, sub) {
    return '<div class="kpi ' + (cls || "") + '"><div class="kpi-label">' + esc(label) + '</div><div class="kpi-value">' + esc(String(value)) + "</div>" + (sub ? '<div class="kpi-sub">' + esc(sub) + "</div>" : "") + "</div>";
  };
  async function loadMonth() {
    if (!$("sm-body") || !$("sm-month").value) return;
    const m = $("sm-month").value + "-01";
    $("sm-print").setAttribute("href", API + "/print/month?month=" + m);
    const r = await VA.fetchJson(API + "/month-pay?month=" + m);
    if (!r.ok) return VA.toast(msg(r, "Could not load the month."), "error");
    const data = r.body, t = data.totals, pay = data.with_pay;
    payRows = {};
    document.querySelectorAll("[data-pay-col]").forEach(function (el) { el.hidden = !pay; });
    $("sm-kpis").innerHTML = kpi("Staff", data.rows.length) + kpi("Days present", t.present, "good") + kpi("Days absent", t.absent, t.absent ? "bad" : "") +
      kpi("Late arrivals", t.late, t.late ? "warn" : "") + (pay ? kpi("Actual salary", money(t.gross), "", t.paid_people + " paid staff") +
      kpi("After deductions", money(t.net), "good", money(t.attendance_deduction) + " cut for attendance") : kpi("Left early", t.early, t.early ? "warn" : ""));
    $("sm-pay-note").hidden = !pay;
    $("sm-pay-note").textContent = pay ? (data.pay_is_estimate ? "Pay is an estimate worked out now with the payroll rules, from attendance so far. The final amount is on the payslip." : "Pay is from this month's payroll.") : "";
    const tb = $("sm-body");
    tb.innerHTML = "";
    data.rows.forEach(function (x) {
      const p = x.pay;
      payRows[x.employee_id] = p;
      const tr = document.createElement("tr");
      if (x.absent) tr.className = "row-bad"; else if (x.late || x.early) tr.className = "row-warn";
      tr.innerHTML = "<td><strong>" + esc(x.name) + "</strong><small>" + esc(x.employee_code + " · " + x.job_title) + "</small></td>" +
        "<td>" + esc(x.timing.in_time + "–" + x.timing.out_time) + "<small>" + esc(x.timing.days_label) + "</small><small>Relaxation " + x.timing.grace_in_minutes + " min in / " + x.timing.grace_out_minutes + " min out</small></td>" +
        '<td class="num">' + x.scheduled + '</td><td class="num">' + x.present + (x.excused ? "<small>" + x.excused + " excused</small>" : "") + '</td><td class="num ' + (x.absent ? "bad" : "") + '">' + x.absent +
        '</td><td class="num ' + (x.late ? "warn" : "") + '">' + x.late + '</td><td class="num ' + (x.early ? "warn" : "") + '">' + x.early + '</td><td class="num">' + x.missing_out + "</td>" +
        (pay ? (p ? '<td class="num">' + money(p.gross) + (p.source === "ESTIMATE" ? "<small>estimate</small>" : p.attendance_changed ? '<small class="bad" title="' + esc(p.status_label) + '">out of date: ' + (p.status === "DRAFT" ? "recalculate payroll" : "rest next month") + "</small>" : "<small>" + esc(p.status_label) + "</small>") + '</td><td class="num ' + (p.attendance_deduction ? "bad" : "") + '">' +
          money(p.attendance_deduction) + '</td><td class="num"><b>' + money(p.net) + "</b>" + (p.held ? '<small class="bad">held</small>' : "") + "</td>"
          : '<td class="num" colspan="3"><small>' + esc(x.pay_note || "no salary on record") + "</small></td>") : "") + '<td class="row-actions"></td>';
      const b = document.createElement("button"); b.type = "button"; b.className = "role-btn small-btn secondary-btn"; b.textContent = "Days";
      b.addEventListener("click", function () { openEmployeeMonth({ id: x.employee_id, month: m }); });
      const pr = document.createElement("a"); pr.className = "role-btn small-btn secondary-btn"; pr.textContent = "Print"; pr.target = "_blank"; pr.rel = "noopener";
      pr.href = API + "/print/employee/" + x.employee_id + "?month=" + m;
      tr.querySelector(".row-actions").append(b, pr);
      tb.appendChild(tr);
    });
    $("sm-empty").hidden = data.rows.length > 0;
  }
  const ST = { PRESENT: ["On time", "active"], LATE: ["Late", "dropped"], EARLY: ["Left early", "dropped"], NO_OUT: ["No check-out", "pending"], EXCUSED: ["Excused", "enrolled"],
    ABSENT: ["Absent", "dropped"], OFF: ["Off day", ""], NOT_YET: ["Not marked yet", "pending"], UPCOMING: ["", ""], NOT_EMPLOYED: ["Not on staff", ""], NOT_RECORDED: ["Not recorded", ""] };
  async function openEmployeeMonth(target) {
    monthCache = target;
    const r = await VA.fetchJson(API + "/month/" + target.id + "?month=" + target.month);
    if (!r.ok) return VA.toast(msg(r, "Could not open it."), "error");
    const x = r.body, s = x.summary, p = payRows[x.employee_id];
    $("em-title").textContent = x.name + " (" + x.employee_code + ")";
    $("em-sub").textContent = "Timing " + s.timing.in_time + "–" + s.timing.out_time + ", " + s.timing.days_label + " · relaxation " + s.timing.grace_in_minutes + " / " + s.timing.grace_out_minutes + " min";
    $("em-kpis").innerHTML = kpi("Working days", s.scheduled) + kpi("Present", s.present, "good", s.excused ? s.excused + " excused" : "") + kpi("Absent", s.absent, s.absent ? "bad" : "") +
      kpi("Late", s.late, s.late ? "warn" : "") + kpi("Left early", s.early, s.early ? "warn" : "", s.missing_out ? s.missing_out + " without check-out" : "") +
      (p ? kpi("After deductions", money(p.net), "good", "of " + money(p.gross) + (p.source === "ESTIMATE" ? " (estimate)" : "")) : "");
    $("em-print").setAttribute("href", API + "/print/employee/" + x.employee_id + "?month=" + target.month);
    const first = String(target.month).slice(0, 10), lastDay = x.calendar.length ? String(x.calendar[x.calendar.length - 1].work_date) : first;
    $("em-from").value = first; $("em-to").value = lastDay < ymd(new Date()) ? lastDay : ymd(new Date());
    const tb = $("em-body");
    tb.innerHTML = "";
    x.calendar.forEach(function (d) {
      if (d.status === "UPCOMING") return;
      const tr = document.createElement("tr");
      tr.className = d.status === "ABSENT" ? "row-bad" : (d.status === "LATE" || d.status === "EARLY" || d.status === "NO_OUT") ? "row-warn" : (d.status === "OFF" || d.status === "NOT_EMPLOYED") ? "row-muted" : "";
      const st = ST[d.status] || [d.status, ""];
      const extra = [d.late_minutes && d.status !== "EXCUSED" ? "late " + human(d.late_minutes) : "", d.early_minutes && d.status !== "EXCUSED" ? "left early " + human(d.early_minutes) : "",
        d.excuse_reason || "", d.leave_note || ""].filter(Boolean).join(" · ");
      tr.innerHTML = "<td>" + esc(d.weekday + " " + String(d.work_date)) + "</td><td>" + esc(d.check_in || "—") + "</td><td>" + esc(d.check_out || "—") + "</td><td>" + esc(d.expected_in ? d.expected_in + "–" + d.expected_out : "") +
        '</td><td><span class="status-pill ' + st[1] + '">' + esc(st[0]) + "</span>" + (extra ? "<small>" + esc(extra) + "</small>" : "") +
        (d.source && d.source !== "MARKED" ? " <small>(" + esc(d.source.toLowerCase()) + ")</small>" : "") + '</td><td class="row-actions"></td>';
      if (canManage && d.status !== "NOT_EMPLOYED" && d.status !== "NOT_YET") {
        const b = document.createElement("button"); b.type = "button"; b.className = "role-btn small-btn secondary-btn"; b.textContent = "Correct";
        b.addEventListener("click", function () { openDay(x.employee_id, x.name, d.work_date, d.check_in || d.excused ? d : null); });
        tr.querySelector(".row-actions").appendChild(b);
      }
      tb.appendChild(tr);
    });
    $("em-modal").setAttribute("data-employee", x.employee_id);
    $("em-modal").setAttribute("data-name", x.name);
    if (!$("em-modal").open) $("em-modal").showModal();
  }
  async function fillRange() {
    const id = $("em-modal").getAttribute("data-employee"), name = $("em-modal").getAttribute("data-name");
    const body = { employee_id: id, first_day: $("em-from").value, last_day: $("em-to").value };
    if (!body.first_day || !body.last_day) return VA.toast("Choose the first and last day.", "error");
    const pre = await VA.fetchJson(API + "/present/range", json("POST", Object.assign({ dry_run: true }, body)));
    if (!pre.ok) return VA.toast(msg(pre, "Could not check those days."), "error");
    const left = skippedText(pre.body.skipped);
    if (!pre.body.marked) return VA.toast("No empty working days to mark" + (left ? " (" + left + ")." : "."));
    const ok = await VA.confirm("Mark " + name + " present on " + pre.body.marked + " working day" + (pre.body.marked === 1 ? "" : "s") + " between " + body.first_day + " and " + body.last_day +
      ", at their own timing." + (left ? " Left as they are: " + left + "." : "") + " Days already marked or excused are never changed. This is kept in the history.", "Mark them present");
    if (!ok) return;
    const r = await VA.fetchJson(API + "/present/range", json("POST", Object.assign({ dry_run: false }, body)));
    if (!r.ok) return VA.toast(msg(r, "Could not mark them."), "error");
    VA.toast(r.body.marked + " day" + (r.body.marked === 1 ? "" : "s") + " marked present.");
    await loadMonth();
    openEmployeeMonth(monthCache);
  }
  if ($("em-fill")) $("em-fill").addEventListener("click", fillRange);
  if ($("sm-load")) {
    $("sm-load").addEventListener("click", loadMonth);
    $("em-close").addEventListener("click", function () { $("em-modal").close(); loadMonth(); });
  }

  // ------------------------------------------------------------------ timings
  function timingText(t) { return t ? esc(t.in_time + "–" + t.out_time) : '<span class="cc-meta">default</span>'; }
  async function loadTimings() {
    if (!$("tm-roles")) return;
    const r = await VA.fetchJson(API + "/timings");
    if (!r.ok) return;
    const d = r.body.default;
    $("tm-default").innerHTML = "<p><b>" + esc(d.in_time + "–" + d.out_time) + "</b> · " + esc(d.days_label) + " · relaxation " + d.grace_in_minutes + " min on arrival, " + d.grace_out_minutes + " min on leaving</p>";
    if (canManage) {
      const b = document.createElement("button"); b.type = "button"; b.className = "role-btn small-btn"; b.textContent = "Change the default";
      b.addEventListener("click", function () { openTiming("default", "Default timing", d); }); $("tm-default").appendChild(b);
    }
    const roles = $("tm-roles"); roles.innerHTML = "";
    r.body.job_roles.forEach(function (j) {
      const t = j.timing;
      const tr = document.createElement("tr");
      tr.innerHTML = "<td><strong>" + esc(j.title) + "</strong>" + (j.is_teacher ? "<small>teacher</small>" : "") + "</td><td>" + timingText(t) + "</td><td>" + esc(t ? t.days_label : "") + "</td><td>" + (t ? t.grace_in_minutes + " / " + t.grace_out_minutes + " min" : "") + '</td><td class="row-actions"></td>';
      if (canManage) {
        const cell = tr.querySelector(".row-actions");
        const e = document.createElement("button"); e.type = "button"; e.className = "role-btn small-btn"; e.textContent = t ? "Change" : "Set timing";
        e.addEventListener("click", function () { openTiming("job-roles/" + j.job_role_id, j.title, t || d); }); cell.appendChild(e);
        if (t) { const c = document.createElement("button"); c.type = "button"; c.className = "role-btn small-btn secondary-btn"; c.textContent = "Use default";
          c.addEventListener("click", function () { clearTiming("job-roles/" + j.job_role_id); }); cell.appendChild(c); }
      }
      roles.appendChild(tr);
    });
    const emps = $("tm-emps"); emps.innerHTML = "";
    r.body.employees.forEach(function (x) {
      const t = x.timing;
      const tr = document.createElement("tr");
      tr.innerHTML = "<td><strong>" + esc(x.name) + "</strong><small>" + esc(x.employee_code) + "</small></td><td>" + timingText(t) + "</td><td>" + esc(t.days_label) + "</td><td>" + t.grace_in_minutes + " / " + t.grace_out_minutes + ' min</td><td class="row-actions"></td>';
      if (canManage) {
        const cell = tr.querySelector(".row-actions");
        const e = document.createElement("button"); e.type = "button"; e.className = "role-btn small-btn"; e.textContent = "Change";
        e.addEventListener("click", function () { openTiming("employees/" + x.employee_id, x.name, t); }); cell.appendChild(e);
        const c = document.createElement("button"); c.type = "button"; c.className = "role-btn small-btn secondary-btn"; c.textContent = "Remove";
        c.addEventListener("click", function () { clearTiming("employees/" + x.employee_id); }); cell.appendChild(c);
      }
      emps.appendChild(tr);
    });
    $("tm-emps-empty").hidden = r.body.employees.length > 0;
    loadPeriods(r.body);
  }

  // ------------------------------------------------------------------ date ranges (e.g. Ramadan)
  function loadPeriods(b) {
    const all = [], owners = [{ target: "default", name: "Default timing" }];
    (b.default.periods || []).forEach(function (p) { all.push([p, p.everyone ? "Everyone" : "Staff on the default timing"]); });
    b.job_roles.forEach(function (j) {
      if (!j.timing) return;
      owners.push({ target: "job-roles/" + j.job_role_id, name: "Job role: " + j.title });
      (j.timing.periods || []).forEach(function (p) { all.push([p, "Job role: " + j.title]); });
    });
    b.employees.forEach(function (x) {
      owners.push({ target: "employees/" + x.employee_id, name: x.name + " (" + x.employee_code + ")" });
      (x.timing.periods || []).forEach(function (p) { all.push([p, x.name]); });
    });
    all.sort(function (a, c) { return String(a[0].start_date).localeCompare(String(c[0].start_date)); });
    const body = $("tp-body"); body.innerHTML = "";
    all.forEach(function (row) {
      const p = row[0], tr = document.createElement("tr");
      const fri = p.day_times && p.day_times["4"] ? " · Fri " + p.day_times["4"][0] + "–" + p.day_times["4"][1] : "";
      tr.innerHTML = "<td><strong>" + esc(p.label) + "</strong></td><td>" + esc(day(p.start_date) + " – " + day(p.end_date)) + "</td><td>" + esc(p.in_time + "–" + p.out_time + fri) +
        "</td><td>" + esc(row[1]) + '</td><td class="row-actions"></td>';
      if (canManage) {
        const c = document.createElement("button"); c.type = "button"; c.className = "role-btn small-btn secondary-btn"; c.textContent = "Remove";
        c.addEventListener("click", async function () {
          if (!(await VA.confirm("Remove \u201c" + p.label + "\u201d? The usual times apply to marks made from now on.", "Remove"))) return;
          const r = await VA.fetchJson(API + "/timings/periods/" + p.id, { method: "DELETE" });
          if (r.ok) { VA.toast("Removed."); loadTimings(); }
        });
        tr.querySelector(".row-actions").appendChild(c);
      }
      body.appendChild(tr);
    });
    $("tp-empty").hidden = all.length > 0;
    $("tp-for").innerHTML = owners.map(function (o) { return '<option value="' + esc(o.target) + '">' + esc(o.name) + "</option>"; }).join("");
  }
  function periodFor() { $("tp-everyone-wrap").hidden = $("tp-for").value !== "default"; }
  function openTiming(target, title, t) {
    timingTarget = target;
    $("tm-title").textContent = "Timing: " + title;
    $("tm-in").value = t.in_time; $("tm-out").value = t.out_time; $("tm-gin").value = t.grace_in_minutes; $("tm-gout").value = t.grace_out_minutes;
    $("tm-days").innerHTML = DAYS.map(function (dname, i) { return '<label class="daybox"><input type="checkbox" value="' + i + '"' + (t.working_days.indexOf(i) !== -1 ? " checked" : "") + " /><span>" + dname + "</span></label>"; }).join("");
    const own = t.day_times || {};
    $("tm-daytimes").innerHTML = DAYS.map(function (dname, i) {
      const v = own[String(i)] || ["", ""];
      return '<tr data-day="' + i + '"><td>' + dname + '</td><td><input class="text-input" type="time" aria-label="' + dname + ' arrive by" value="' + esc(v[0]) +
        '" /></td><td><input class="text-input" type="time" aria-label="' + dname + ' leave at" value="' + esc(v[1]) + '" /></td></tr>';
    }).join("");
    $("tm-special").open = Object.keys(own).length > 0;
    $("tm-apply").checked = false;
    $("tm-error").hidden = true;
    $("tm-modal").showModal();
  }
  async function clearTiming(target) {
    const r = await VA.fetchJson(API + "/timings/" + target, { method: "DELETE" });
    if (!r.ok && r.status !== 204) return VA.toast(msg(r, "Could not remove it."), "error");
    VA.toast("Removed."); loadTimings();
  }
  if ($("tm-form")) {
    $("tp-add").addEventListener("click", function () {
      $("tp-form").reset(); $("tp-everyone").checked = true; $("tp-error").hidden = true; periodFor(); $("tp-modal").showModal();
    });
    $("tp-for").addEventListener("change", periodFor);
    $("tp-cancel").addEventListener("click", function () { $("tp-modal").close(); });
    $("tp-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      const fi = $("tp-fri-in").value, fo = $("tp-fri-out").value;
      if ((fi && !fo) || (!fi && fo)) { $("tp-error").textContent = "Friday: enter both times, or leave both blank."; $("tp-error").hidden = false; return; }
      const body = { label: $("tp-label").value.trim(), start_date: $("tp-from").value, end_date: $("tp-to").value, in_time: $("tp-in").value, out_time: $("tp-out").value,
        day_times: fi ? { "4": [fi, fo] } : null, everyone: $("tp-for").value === "default" && $("tp-everyone").checked };
      if (!body.label || !body.start_date || !body.end_date || !body.in_time || !body.out_time) { $("tp-error").textContent = "Fill in the name, both dates and both times."; $("tp-error").hidden = false; return; }
      const r = await VA.fetchJson(API + "/timings/" + $("tp-for").value + "/periods", json("POST", body));
      if (!r.ok) { $("tp-error").textContent = msg(r, "That did not work."); $("tp-error").hidden = false; return; }
      $("tp-modal").close(); VA.toast("Added. Marks from " + day(body.start_date) + " to " + day(body.end_date) + " use these times."); loadTimings();
    });
    $("tm-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      const days = Array.prototype.map.call($("tm-days").querySelectorAll("input:checked"), function (c) { return parseInt(c.value, 10); });
      const body = { in_time: $("tm-in").value, out_time: $("tm-out").value, grace_in_minutes: parseInt($("tm-gin").value || "0", 10), grace_out_minutes: parseInt($("tm-gout").value || "0", 10), working_days: days, day_times: {}, apply_to_marked: $("tm-apply").checked };
      let half = null;
      Array.prototype.forEach.call($("tm-daytimes").querySelectorAll("tr"), function (tr) {
        const inp = tr.querySelectorAll("input"), a = inp[0].value, b = inp[1].value;
        if (a && b) body.day_times[tr.getAttribute("data-day")] = [a, b];
        else if (a || b) half = DAYS[parseInt(tr.getAttribute("data-day"), 10)];
      });
      if (half) { $("tm-error").textContent = half + ": enter both the arrival and the leaving time, or leave both blank."; $("tm-error").hidden = false; return; }
      const r = await VA.fetchJson(API + "/timings/" + timingTarget, json("PUT", body));
      if (!r.ok && r.status !== 204) { $("tm-error").textContent = msg(r, "Could not save it."); $("tm-error").hidden = false; return; }
      $("tm-modal").close(); VA.toast(body.apply_to_marked ? "Saved. The new times and relaxation were applied to days already marked (not in approved or paid months)." : "Saved. New times apply from the next mark; a new relaxation also applies to days already marked (not in approved or paid months)."); loadTimings();
    });
    $("tm-close").addEventListener("click", function () { $("tm-modal").close(); });
    let empTimer = null;
    $("tm-emp-q").addEventListener("input", function () {
      clearTimeout(empTimer);
      empTimer = setTimeout(async function () {
        const list = $("tm-emp-list"); list.innerHTML = "";
        const q = $("tm-emp-q").value.trim();
        if (q.length < 2) return;
        const r = await VA.fetchJson(API + "/board?q=" + encodeURIComponent(q), { quiet: true });
        if (!r.ok) return;
        r.body.people.slice(0, 10).forEach(function (x) {
          const b = document.createElement("button"); b.type = "button"; b.className = "picker-item";
          b.innerHTML = "<strong>" + esc(x.name) + "</strong><small>" + esc(x.employee_code + " · " + (x.job_title || "") + " · now " + x.timing.in_time + "–" + x.timing.out_time) + "</small>";
          b.addEventListener("click", function () { list.innerHTML = ""; $("tm-emp-q").value = ""; openTiming("employees/" + x.employee_id, x.name, x.timing); });
          list.appendChild(b);
        });
      }, 300);
    });
  }

  // ------------------------------------------------------------------ holidays and import
  if ($("hd-save")) {
    $("hd-save").addEventListener("click", async function () {
      if (!$("hd-day").value || $("hd-reason").value.trim().length < 3) return VA.toast("Choose the day and give the reason.", "error");
      if (!window.confirm("Excuse " + $("hd-day").value + " for every member of staff?")) return;
      const r = await VA.fetchJson(API + "/holiday", json("POST", { day: $("hd-day").value, reason: $("hd-reason").value.trim() }));
      if (!r.ok) return VA.toast(msg(r, "Could not save it."), "error");
      VA.toast(r.body.employees + " staff excused for " + $("hd-day").value + "."); $("hd-reason").value = "";
    });
    const send = async function (dry) {
      const f = $("im-file").files[0];
      if (!f) return VA.toast("Choose the CSV file first.", "error");
      if (!dry && !window.confirm("Import these times? Existing times on the same days are replaced.")) return;
      const fd = new FormData(); fd.append("file", f);
      const r = await VA.fetchJson(API + "/import?dry_run=" + dry, { method: "POST", body: fd });
      const box = $("im-result");
      if (!r.ok) { box.textContent = msg(r, "Could not read the file."); box.hidden = false; return; }
      box.textContent = (dry ? r.body.rows_ok + " row(s) are fine." : r.body.rows_ok + " row(s) imported.") + (r.body.errors.length ? " Problems: " + r.body.errors.map(function (e) { return "row " + e.row + ": " + e.message; }).join(" | ") : "");
      box.hidden = false;
      if (!dry) loadBoard();
    };
    $("im-check").addEventListener("click", function () { send(true); });
    $("im-go").addEventListener("click", function () { send(false); });
  }

  document.addEventListener("vistadmin:ready", function (event) {
    const perms = (event.detail && event.detail.me && event.detail.me.permissions) || [];
    canManage = perms.indexOf("staff_attendance.manage") !== -1;
    canMark = perms.indexOf("staff_attendance.mark") !== -1;      // the principal can look but not mark (the API would refuse)
    canView = perms.indexOf("staff_attendance.view") !== -1;
    document.querySelectorAll("[data-manage-only]").forEach(function (el) { el.hidden = !canManage; });
    document.querySelectorAll("[data-view-only]").forEach(function (el) { el.hidden = !canView; });
    if ($("sb-day") && canView) { $("sb-day").hidden = false; }
    const d = new Date();
    if ($("sb-day")) $("sb-day").value = ymd(d);
    if ($("sm-month")) $("sm-month").value = d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0");
    if ($("hd-day")) $("hd-day").value = ymd(d);
    loadBoard();
    document.querySelectorAll(".portal-tab").forEach(function (t) {
      t.addEventListener("click", function () {
        const n = t.getAttribute("data-tab");
        if (n === "month") loadMonth();
        if (n === "timings") loadTimings();
      });
    });
  });
})();