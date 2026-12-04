(function () {
  "use strict";

  const VA = window.VistAdmin;
  const esc = VA.escapeHtml;
  const API = "/api/v1/payroll";
  const $ = function (id) { return document.getElementById(id); };
  const money = function (v) { return VA.formatMoney(v); };
  const day = function (iso) { return iso ? new Date(String(iso).slice(0, 10) + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "\u2014"; };
  const METHOD = { CASH: "cash", BANK_TRANSFER: "bank transfer", CHEQUE: "cheque", ONLINE: "online" };
  const rows = function (list, sign) { return list.length ? list.map(function (l) { return '<div class="auth-row"><span class="grow">' + esc(l.label) + '</span><span class="sched"><b>' + sign + money(l.amount) + "</b></span></div>"; }).join("") : '<p class="cc-meta">None</p>'; };

  async function open(id) {
    const r = await VA.fetchJson(API + "/payslips/" + id);
    if (!r.ok) return VA.toast("Could not open that payslip.", "error");
    const p = r.body;
    $("pv-title").textContent = "Salary slip: " + p.month_label;
    $("pv-meta").textContent = p.employee_name + " \u00b7 " + p.employee_code + (p.job_title ? " \u00b7 " + p.job_title : "") + (p.paid_date ? " \u00b7 paid " + day(p.paid_date) + (p.payment_method ? " by " + (METHOD[p.payment_method] || "") : "") : "") + (p.days_payable < p.days_in_month ? " \u00b7 " + p.days_payable + " of " + p.days_in_month + " days" : "");
    $("pv-earn").innerHTML = rows(p.earnings, "");
    $("pv-ded").innerHTML = rows(p.deduction_lines, "\u2212");
    $("pv-net").innerHTML = "<span>Net pay</span><strong>" + money(p.net) + "</strong>";
    $("pv-pdf").setAttribute("href", API + "/payslips/" + id + "/pdf"); $("pv-pdf").setAttribute("data-download", "payslip-" + p.employee_code + "-" + String(p.month).slice(0, 7) + ".pdf");
    $("pv-modal").showModal();
  }
  $("pv-close").addEventListener("click", function () { $("pv-modal").close(); });

  // ---- my month: attendance with highlights, and pay (an estimate until payroll is prepared) -- /api/v1/staff-attendance/me/pay
  const ST = { PRESENT: ["On time", ""], LATE: ["Late", "row-warn"], EARLY: ["Left early", "row-warn"], NO_OUT: ["No leaving mark", "row-warn"], EXCUSED: ["Excused", ""],
    ABSENT: ["Absent", "row-bad"], OFF: ["Off day", "row-muted"], NOT_YET: ["Not marked yet", ""], NOT_EMPLOYED: ["Not on staff yet", "row-muted"], NOT_RECORDED: ["Not recorded", "row-muted"] };
  const kpi = function (label, value, cls, sub) {
    return '<div class="kpi ' + (cls || "") + '"><div class="kpi-label">' + esc(label) + '</div><div class="kpi-value">' + esc(String(value)) + "</div>" + (sub ? '<div class="kpi-sub">' + esc(sub) + "</div>" : "") + "</div>";
  };
  async function loadAttendance() {
    const m = $("ma-month").value;
    const r = await VA.fetchJson("/api/v1/staff-attendance/me/pay" + (m ? "?month=" + m + "-01" : ""));
    const tb = $("ma-table").tBodies[0];
    if (!r.ok) {
      if (r.status === 422) { $("my-att").hidden = true; $("my-month").hidden = true; return; }      // not a staff record (e.g. an admin-only sign-in)
      tb.innerHTML = '<tr><td colspan="7">Could not load your attendance. <button type="button" class="link-btn" id="ma-retry">Try again</button></td></tr>';
      $("ma-retry").addEventListener("click", loadAttendance);
      return;
    }
    const x = r.body, s = x.summary || {}, p = x.pay, t = x.timing || {};
    $("mm-print").setAttribute("href", "/api/v1/staff-attendance/me/print" + (m ? "?month=" + m + "-01" : ""));
    $("mm-hint").textContent = x.month_label + " · your timing " + t.in_time + "–" + t.out_time + ", " + t.days_label + " (relaxation " + t.grace_in_minutes + " min)." +
      " Every " + x.late_marks_per_day + " late arrivals or early leavings cost one day's pay.";
    $("mm-kpis").innerHTML = kpi("Working days", s.scheduled) + kpi("Present", s.present, "good", s.excused ? s.excused + " excused" : "") +
      kpi("Absent", s.absent, s.absent ? "bad" : "", (s.absent_dates || []).map(function (d) { return day(d).replace(/,? \d{4}$/, ""); }).join(", ")) +
      kpi("Late", s.late, s.late ? "warn" : "", x.late_minutes_total ? x.late_minutes_total + " min in all" : "") +
      kpi("Left early", s.early, s.early ? "warn" : "", s.missing_out ? s.missing_out + " without leaving mark" : "") +
      (p ? kpi("Actual salary", money(p.gross), "", "basic " + money(p.base_salary)) : "");
    $("mm-pay").hidden = !p;
    const note = $("mm-note");
    note.hidden = true; note.className = "dash-alert";
    if (p) {
      $("mm-earn").innerHTML = rows(p.earnings, "");
      $("mm-ded").innerHTML = p.deduction_lines.length ? p.deduction_lines.map(function (l) {
        const att = ["ABSENT", "LATE", "LATE_ABSENT", "UNPAID", "UNPAID_LEAVE"].indexOf(l.source) !== -1;
        return '<div class="auth-row"><span class="grow">' + esc(l.label) + '</span><span class="sched"><b' + (att ? ' class="bad"' : "") + ">\u2212" + money(l.amount) + "</b></span></div>";
      }).join("") : '<p class="cc-meta">None</p>';
      $("mm-net").textContent = money(p.net);
      $("mm-net-label").textContent = p.source === "ESTIMATE" ? "Expected after deductions (so far)" : (p.status === "PAID" && !p.held ? "Paid after deductions" : "After deductions");
      note.hidden = false;
      if (p.held) { note.className = "dash-alert error"; note.textContent = "Held \u2013 not paid yet: " + String(p.held_reason || "ask the accounts office").replace(/[.\s]+$/, "") + ". It is paid once the accounts office releases it."; }
      else if (p.source === "ESTIMATE") note.textContent = "This is an estimate from your attendance so far, worked out with the payroll rules. It changes as the month goes on; the final amount is on your payslip.";
      else note.textContent = p.status_label + ". " + (p.status === "PAID" ? "Your payslip is below." : "It may still change until it is approved.");
    } else {
      note.hidden = false; note.textContent = "No salary is on record for you yet, so only your attendance is shown.";
    }
    const days = (x.calendar || []).filter(function (d) { return d.status !== "UPCOMING"; });
    $("ma-empty").hidden = days.length > 0;
    tb.innerHTML = days.map(function (d) {
      const st = ST[d.status] || [d.status, ""];
      const label = d.status === "EXCUSED" ? "Excused" + (d.excuse_reason ? ": " + d.excuse_reason : "") : st[0];
      return '<tr class="' + st[1] + '"><td>' + esc(d.weekday + " " + day(d.work_date)) + "</td><td>" + esc(d.expected_in ? d.expected_in + "–" + d.expected_out : "") + "</td><td>" + esc(d.check_in || "\u2014") +
        "</td><td>" + esc(d.check_out || "\u2014") + '</td><td class="num">' + (d.status !== "EXCUSED" && d.late_minutes ? d.late_minutes : "") + '</td><td class="num">' +
        (d.status !== "EXCUSED" && d.early_minutes ? d.early_minutes : "") + "</td><td><b>" + esc(label) + "</b>" + (d.leave_note ? "<small>" + esc(d.leave_note) + "</small>" : "") + (d.note && d.status !== "EXCUSED" ? "<small>" + esc(d.note) + "</small>" : "") + "</td></tr>";
    }).join("");
  }
  (function () {
    const now = new Date();
    $("ma-month").value = now.getFullYear() + "-" + String(now.getMonth() + 1).padStart(2, "0");
    $("ma-month").addEventListener("change", loadAttendance);
  })();
  document.addEventListener("vistadmin:ready", loadAttendance);

  // My security deposit: held now, the target (one basic salary), each month's cut, and any pay-back when leaving.
  document.addEventListener("vistadmin:ready", async function () {
    const r = await VA.fetchJson(API + "/me/security", { quiet: true });
    if (!r.ok) return;
    const s = r.body;
    if (!s.held && !s.percent && !s.released) return;          // no security for this person
    $("my-security").hidden = false;
    const pct = s.target ? Math.min(100, Math.round(100 * (s.held + s.released) / s.target)) : 0;
    $("sec-ring").style.setProperty("--p", s.released ? 100 : pct);
    $("sec-ring-val").textContent = s.released ? "Paid" : pct + "%";
    $("sec-hint").textContent = s.released
      ? "Your security deposit of " + money(s.released) + " was paid back to you" + (s.released_on ? " on " + day(s.released_on) : "") + "."
      : (s.percent ? s.percent + "% of your basic salary is kept each month until it reaches one month's basic salary. It is paid back when you leave, after clearance." :
        "Nothing is being kept from your salary at the moment.");
    const k = [["Held now", money(s.held)], ["Target", money(s.target)], ["Still to collect", money(s.remaining)], ["Kept each month", s.percent ? s.percent + "% of basic" : "None"]];
    if (s.opening) k[3] = ["Paid before this system", money(s.opening)];
    $("sec-kpis").innerHTML = k.map(function (x) { return '<div class="kpi"><span class="kpi-label">' + esc(x[0]) + '</span><strong class="kpi-value">' + esc(x[1]) + "</strong></div>"; }).join("");
    $("sec-months-wrap").hidden = !s.months.length;
    $("sec-months").innerHTML = s.months.map(function (m) { return "<li><span>" + esc(m.month_label) + "</span><b>" + money(m.amount) + "</b></li>"; }).join("");
  });

  document.addEventListener("vistadmin:ready", async function () {
    const r = await VA.fetchJson(API + "/me");
    if (!r.ok) return;
    const box = $("ps-list"); box.innerHTML = "";
    r.body.forEach(function (s) {
      const row = document.createElement("div"); row.className = "auth-row";
      row.innerHTML = '<span class="grow"><strong>' + esc(s.month_label) + "</strong><small>Paid " + esc(day(s.paid_date)) + " \u00b7 earned " + money(s.gross) + " \u00b7 deductions " + money(s.deductions) + '</small></span><span class="sched"><b>' + money(s.net) + "</b></span>";
      const b = document.createElement("button"); b.type = "button"; b.className = "role-btn small-btn"; b.textContent = "View"; b.addEventListener("click", function () { open(s.id); });
      row.appendChild(b); box.appendChild(row);
    });
    $("ps-empty").hidden = r.body.length > 0;
  });

  // visiting faculty: this month's lectures and what they pay
  (function () {
    const box = document.getElementById("my-lectures");
    if (!box) return;
    const m = document.getElementById("lec-month");
    const now = new Date();
    m.value = now.getFullYear() + "-" + String(now.getMonth() + 1).padStart(2, "0");
    async function lectures() {
      const r = await VA.fetchJson("/api/v1/payroll/me/lectures?month=" + m.value + "-01", { quiet: true });
      if (!r.ok || !r.body.rate) { box.hidden = true; return; }
      const c = r.body.count, rs = function (v) { return "Rs. " + Number(v).toLocaleString(undefined, { maximumFractionDigits: 0 }); };
      box.hidden = false;
      document.getElementById("lec-pdf").href = "/api/v1/payroll/me/lectures.pdf?month=" + m.value + "-01";
      document.getElementById("lec-kpis").innerHTML = [["Taken", c.TAKEN + " of " + r.body.held, rs(r.body.earned)],
        ["Not taken", String(c.NOT_TAKEN), c.NOT_TAKEN ? rs(c.NOT_TAKEN * r.body.rate) + " not paid" : "none"],
        ["Covered by others", String(c.COVERED), c.COVERED ? rs(c.COVERED * r.body.rate) + " not paid" : "none"],
        ["Later this month", String(c.UPCOMING), rs(r.body.rate) + " a lecture"]].map(function (k) {
          return '<div class="kpi"><span class="kpi-label">' + VA.escapeHtml(k[0]) + '</span><strong class="kpi-value">' + VA.escapeHtml(k[1]) +
            '</strong><small class="kpi-sub">' + VA.escapeHtml(k[2]) + "</small></div>";
        }).join("");
    }
    m.addEventListener("change", lectures);
    lectures();
  })();
})();
