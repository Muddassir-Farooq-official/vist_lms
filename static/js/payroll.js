(function () {
  "use strict";

  const VA = window.VistAdmin;
  const esc = VA.escapeHtml;
  const API = "/api/v1/payroll";
  const $ = function (id) { return document.getElementById(id); };
  const msg = function (body, fallback) { return body && body.error && body.error.message ? body.error.message : fallback; };
  const json = function (method, data) { return { method: method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) }; };
  const money = function (v) { return VA.formatMoney(v); };
  const day = function (iso) { return iso ? new Date(String(iso).slice(0, 10) + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "\u2014"; };
  const tile = function (a, b, c, tone) { return '<div class="kpi ' + (tone || "") + '"><span class="kpi-label">' + a + '</span><strong class="kpi-value">' + b + '</strong><span class="kpi-sub">' + (c || "") + "</span></div>"; };
  const STATUS = { DRAFT: ["Draft", "pending"], SUBMITTED: ["Waiting for approval", "pending"], APPROVED: ["Approved: ready to pay", "enrolled"], PAID: ["Paid", "active"], CANCELLED: ["Cancelled", ""] };
  const ADV = { REQUESTED: ["Waiting for approval", "pending"], APPROVED: ["Approved: to be paid", "enrolled"], REJECTED: ["Rejected", "dropped"], CANCELLED: ["Cancelled", ""], ACTIVE: ["Being recovered", "pending"], CLEARED: ["Cleared", "active"] };
  const pill = function (s) { const x = STATUS[s] || [s, ""]; return '<span class="status-pill ' + x[1] + '">' + esc(x[0]) + "</span>"; };
  const fail = function (id, t) { $(id).textContent = t; $(id).hidden = false; };
  let isApprover = false, run = null, slipEdit = null, itemEmployee = null, advEmployee = null, today = new Date().toISOString().slice(0, 10);

  // ------------------------------------------------------------------ an employee picker

  // Attendance changed after this payroll was worked out, and people with no attendance marks at all this month.
  function attendanceNotes(d) {
    let html = "";
    const ch = d.attendance_changed || [];
    if (ch.length) {
      const who = ch.map(function (c) {
        const parts = [];
        if (c.absent_was !== c.absent_now) parts.push("absent " + c.absent_was + " \u2192 " + c.absent_now);
        if (c.late_was !== c.late_now) parts.push("late / early marks " + c.late_was + " \u2192 " + c.late_now);
        return esc(c.employee_name) + " (" + parts.join(", ") + ")";
      }).join("; ");
      html += '<div class="cc-note warn"><strong>Staff attendance changed after this payroll was worked out</strong><span>' + who + ". " +
        (d.status === "DRAFT" ? "Press <strong>Recalculate</strong> to include it." : "It is taken in next month's payroll.") + "</span></div>";
    }
    if ((d.double_tax || []).length && d.status !== "PAID" && d.status !== "CANCELLED") {
      html += '<div class="cc-note warn"><strong>Income tax may be taken twice</strong><span>' + d.double_tax.map(esc).join(", ") +
        " also have a tax deduction added by hand (Allowances &amp; deductions). Switch that item off, or set them to a fixed amount in Income tax.</span></div>";
    }
    const nm = d.no_marks || [];
    if (nm.length && d.status !== "PAID" && d.status !== "CANCELLED") {
      html += '<div class="cc-note warn"><strong>No attendance marks this month: every working day counted absent</strong><span>' + nm.map(esc).join(", ") +
        ". If someone does not mark attendance, open their payslip and set the absent days to 0.</span></div>";
    }
    return html;
  }
  function picker(input, list, onPick) {
    let timer = null;
    const state = { employee: null };
    input.addEventListener("input", function () {
      state.employee = null; onPick(null); clearTimeout(timer);
      timer = setTimeout(async function () {
        list.innerHTML = "";
        const q = input.value.trim();
        if (q.length < 2) return;
        const r = await VA.fetchJson(API + "/employees?q=" + encodeURIComponent(q), { quiet: true });
        if (!r.ok) return;
        r.body.forEach(function (e) {
          const b = document.createElement("button"); b.type = "button"; b.className = "picker-item";
          b.innerHTML = "<strong>" + esc(e.name) + "</strong><small>" + esc(e.employee_code) + " \u00b7 " + esc(e.job_title || "") + " \u00b7 " + money(e.base_salary) + "</small>";
          b.addEventListener("click", function () { state.employee = e; input.value = e.name + " (" + e.employee_code + ")"; list.innerHTML = ""; onPick(e); });
          list.appendChild(b);
        });
        if (!r.body.length) list.innerHTML = '<p class="cc-meta">Nobody matches.</p>';
      }, 300);
    });
    return state;
  }

  // ------------------------------------------------------------------ the runs
  async function loadRuns() {
    const r = await VA.fetchJson(API + "/runs");
    if (!r.ok) return;
    const body = $("rn-body"); body.innerHTML = "";
    r.body.forEach(function (x) {
      const tr = document.createElement("tr"); tr.className = "clickrow";
      tr.innerHTML = "<td><strong>" + esc(x.month_label) + "</strong><small>" + esc(x.reference) + "</small></td><td>" + pill(x.status) + '</td><td class="num">' + x.employees_count + '</td><td class="num">' + money(x.total_gross) + '</td><td class="num">' + money(x.total_deductions) + '</td><td class="num"><b>' + money(x.total_net) + "</b></td>";
      tr.addEventListener("click", function () { openRun(x.id); });
      body.appendChild(tr);
    });
    $("rn-empty").hidden = r.body.length > 0;
  }
  $("pr-prepare").addEventListener("click", async function () {
    $("pr-prep-error").hidden = true;
    if (!$("pr-month").value) return fail("pr-prep-error", "Choose the month to pay for.");
    const wd = parseInt($("pr-wd").value || "0", 10);
    const r = await VA.fetchJson(API + "/runs", json("POST", { month: $("pr-month").value + "-01", working_days: wd > 0 ? wd : null }));
    if (!r.ok) return fail("pr-prep-error", msg(r.body, "Could not prepare it."));
    VA.toast("Prepared payroll for " + r.body.month_label + ": " + r.body.employees_count + " employees." + (r.body.skipped.length ? " Left out: " + r.body.skipped.join("; ") + "." : ""), r.body.skipped.length ? "error" : undefined);
    loadRuns(); openRun(r.body.id);
  });

  async function openRun(id) {
    const r = await VA.fetchJson(API + "/runs/" + id);
    if (!r.ok) return VA.toast(msg(r.body, "Could not open it."), "error");
    const d = r.body; run = d;
    $("rd-badges").innerHTML = '<span class="pill">' + esc(d.reference) + "</span>" + pill(d.status);
    $("rd-title").textContent = "Payroll for " + d.month_label;
    $("rd-meta").textContent = [d.created_by_name ? "Prepared by " + d.created_by_name : "", d.submitted_by_name && d.status !== "DRAFT" ? "sent for approval by " + d.submitted_by_name : "", d.approved_by_name ? "approved by " + d.approved_by_name : "", d.status === "PAID" ? "paid " + day(d.paid_date) + (d.payment_reference ? " (" + d.payment_reference + ")" : "") + " \u00b7 booked as " + (d.expense_reference || "") : ""].filter(Boolean).join(" \u00b7 ");
    $("rd-tiles").innerHTML = '<div class="kpi-grid kpi-grid-6">' + tile("Employees", d.employees_count, d.held_count ? d.held_count + " held back" : "") + tile("Gross pay", money(d.total_gross), "") + tile("Deductions", money(d.total_deductions), "tax, advances, unpaid days...") + tile("Net pay", money(d.total_net), "to be paid out", "good") + "</div>";
    $("rd-problems").innerHTML = d.problems.length ? '<p class="dash-alert error">' + d.problems.map(esc).join("<br>") + "</p>" : (d.status === "CANCELLED" ? '<div class="cc-note rejected"><strong>Cancelled</strong><span>' + esc(d.cancel_reason || "") + "</span></div>"
      : (d.status === "DRAFT" && d.returned_reason ? '<div class="cc-note rejected"><strong>Sent back by the administration</strong><span>' + esc(d.returned_reason) + "</span></div>" : ""))
      + attendanceNotes(d);
    const body = $("rd-body"); body.innerHTML = "";
    d.payslips.forEach(function (s) {
      const tr = document.createElement("tr");
      if (s.held) tr.className = "replaced";
      const notes = [s.attendance_note || "", s.days_payable < s.days_in_month ? "joined: " + s.days_payable + "/" + s.days_in_month + " days" : "", s.unpaid_days ? s.unpaid_days + " unpaid day" + (s.unpaid_days !== 1 ? "s" : "") : "", s.adjustment ? (s.adjustment > 0 ? "+" : "\u2212") + money(Math.abs(s.adjustment)) + (s.adjustment_note ? " " + s.adjustment_note : "") : "", s.held ? "HELD: " + (s.held_reason || "") : ""].filter(Boolean);
      tr.innerHTML = "<td><strong>" + esc(s.employee_name) + "</strong><small>" + esc(s.employee_code) + " \u00b7 " + esc(s.job_title || "") + '</small></td><td class="num">' + money(s.base_salary) + '</td><td class="num">\u00f7 ' + s.working_days + "<small>" + money(s.day_rate) + " a day</small>" + '</td><td class="num">' + s.absent_days +
        (s.casual_leaves ? "<small>" + s.casual_leaves + " forgiven (casual leave)</small><small>" + Math.max(0, s.absent_days - s.casual_leaves) + " charged</small>" : "") +
        '</td><td class="num">' + s.late_marks + (s.late_days ? "<small>= " + s.late_days + " day" + (s.late_days > 1 ? "s" : "") + "</small>" : "") + (s.attendance_override ? "<small>set by hand</small>" : "") + '</td><td class="num">' + money(s.gross) + '</td><td class="num">' + money(s.deductions) + '</td><td class="num ' + (s.net < 0 ? "bad" : "") + '"><b>' + money(s.net) + "</b></td><td><small>" + esc(notes.join(" \u00b7 ")) + "</small></td><td></td>";
      const cell = tr.lastElementChild;
      const pdf = document.createElement("a"); pdf.className = "role-btn small-btn secondary-btn"; pdf.href = API + "/payslips/" + s.id + "/pdf"; pdf.setAttribute("data-download", "payslip-" + s.employee_code + ".pdf"); pdf.setAttribute("data-label", "file"); pdf.textContent = "PDF"; cell.appendChild(pdf);
      if (d.status === "DRAFT") { const b = document.createElement("button"); b.type = "button"; b.className = "role-btn small-btn"; b.textContent = "Adjust"; b.addEventListener("click", function () { openSlip(s); }); cell.appendChild(b); }
      if (s.held && isApprover && (d.status === "APPROVED" || d.status === "PAID")) {
        const b = document.createElement("button"); b.type = "button"; b.className = "role-btn small-btn"; b.textContent = d.status === "PAID" ? "Pay now\u2026" : "Release";
        b.addEventListener("click", function () {
          if (d.status === "PAID") return openPay(s);
          VA.fetchJson(API + "/runs/" + run.id + "/payslips/" + s.id + "/release", json("POST", { payment_method: "CASH", paid_date: today, reference_no: null }))
            .then(function (r) { if (!r.ok) return fail("rd-error", msg(r.body, "Could not release it.")); VA.toast("Released: it will be paid with the rest of the month."); openRun(run.id); loadRuns(); });
        });
        cell.appendChild(b);
      }
      if (s.released_on) { const sm = document.createElement("small"); sm.textContent = "Paid separately " + day(s.released_on); cell.appendChild(sm); }
      body.appendChild(tr);
    });
    const bar = $("rd-actions"); bar.innerHTML = ""; $("rd-error").hidden = true;
    Array.prototype.forEach.call(document.querySelectorAll(".rd-bank-note"), function (n) { n.remove(); });
    const add = function (label, cls, fn) { const b = document.createElement("button"); b.type = "button"; b.className = "role-btn small-btn " + cls; b.textContent = label; b.addEventListener("click", fn); bar.appendChild(b); };
    if (d.status === "DRAFT") { add("Recalculate", "secondary-btn", function () { call("recalculate", null, "Worked out again."); }); add("Send for approval", "", function () { call("submit", null, "Sent to the administration for approval."); }); }
    if (d.status === "SUBMITTED" && isApprover) {
      add("Approve", "", function () { call("approve", null, "Approved. The accounts office can pay it now."); });
      add("Send back\u2026", "secondary-btn", function () { ask("Send back to the accounts office", "Say what needs correcting. They can adjust the draft and send it again.", "Send back").then(function (t) { if (t) call("send-back", { reason: t }, "Sent back."); }); });
    }
    if (d.status === "APPROVED") add("Pay the salaries\u2026", "", openPay);
    if (d.status === "APPROVED" || d.status === "PAID") {
      const a = document.createElement("a"); a.className = "role-btn small-btn secondary-btn"; a.textContent = "Bank salary file (CSV)";
      a.href = "/api/v1/finance-reports/salary-bank-sheet/" + d.id + ".csv"; a.setAttribute("data-download", "salary-bank-file-" + String(d.month).slice(0, 7) + ".csv"); a.setAttribute("data-label", "CSV");
      bar.appendChild(a);
      VA.fetchJson("/api/v1/finance-reports/salary-bank-sheet/" + d.id, { quiet: true }).then(function (r) {
        if (!r.ok) return;
        const b = r.body, parts = [b.to_bank + " in the bank file, " + money(b.bank_total) + "."];
        if (b.without_account.length) parts.push("No bank account on record (pay by cash or cheque): " + b.without_account.join(", ") + ".");
        if ((b.bad_account || []).length) parts.push("Left out, the account on record is not valid (fix it on their record first): " + b.bad_account.map(function (x) { return x.name + " (" + x.problem.replace(/[.\s]+$/, "") + ")"; }).join("; ") + ".");
        const note = document.createElement("p"); note.className = "cc-meta rd-bank-note"; note.textContent = parts.join(" ");
        bar.parentNode.insertBefore(note, bar.nextSibling);
      });
    }
    if (d.status === "DRAFT" || d.status === "SUBMITTED" || d.status === "APPROVED") add("Cancel\u2026", "danger-btn", function () { ask("Cancel this payroll run", "Nothing has been paid. You can prepare the month again.", "Cancel it").then(function (t) { if (t) call("cancel", { reason: t }, "Cancelled."); }); });
    if (d.status === "PAID" && isApprover) add("Reverse the payment\u2026", "danger-btn", function () { ask("Reverse this payment", "The salary expense is voided, advances recovered are restored, and the run goes back to Approved.", "Reverse it").then(function (t) { if (t) call("reverse-payment", { reason: t }, "Payment reversed."); }); });
    if (!$("rd-modal").open) $("rd-modal").showModal();
  }
  async function call(what, body, done) {
    const r = await VA.fetchJson(API + "/runs/" + run.id + "/" + what, body ? json("POST", body) : { method: "POST" });
    if (!r.ok) return fail("rd-error", msg(r.body, "That did not work."));
    VA.toast(done); await openRun(run.id); loadRuns(); loadAdvances();
  }
  $("rd-close").addEventListener("click", function () { $("rd-modal").close(); });

  // ------------------------------------------------------------------ adjusting a payslip
  async function openSlip(s) {
    slipEdit = s;
    $("sl-title").textContent = s.employee_name; $("sl-sub").textContent = s.employee_code + " \u00b7 basic " + money(s.base_salary) + " \u00b7 " + s.days_in_month + " days in the month";
    $("sl-wd").value = s.working_days; $("sl-absent").value = s.absent_days; $("sl-late").value = s.late_marks; $("sl-reset").checked = false;
    $("sl-att").textContent = (s.attendance_note || "") + " Day's pay: " + money(s.day_rate) + ". Casual leave forgiven: " + s.casual_leaves + ". Every " + s.late_marks_per_day + " late / early marks = 1 day." + (s.attendance_override ? " (Figures set by hand.)" : "");
    $("sl-unpaid").value = s.unpaid_days || 0; $("sl-adj").value = s.adjustment || ""; $("sl-note").value = s.adjustment_note || ""; $("sl-hold").checked = s.held; $("sl-hold-reason").value = s.held_reason || ""; $("sl-hold-wrap").hidden = !s.held; $("sl-error").hidden = true;
    const d = await VA.fetchJson(API + "/payslips/" + s.id, { quiet: true });
    $("sl-lines").innerHTML = d.ok ? "<b>Now:</b> " + d.body.earnings.concat(d.body.deduction_lines.map(function (x) { return { label: x.label, amount: -x.amount }; })).map(function (x) { return esc(x.label) + " " + (x.amount < 0 ? "\u2212" : "") + money(Math.abs(x.amount)); }).join(" \u00b7 ") : "";
    $("sl-modal").showModal();
  }
  $("sl-hold").addEventListener("change", function () { $("sl-hold-wrap").hidden = !$("sl-hold").checked; });
  $("sl-close").addEventListener("click", function () { $("sl-modal").close(); });
  $("sl-save").addEventListener("click", async function () {
    const body = { working_days: parseInt($("sl-wd").value || "0", 10) || null, unpaid_days: parseFloat($("sl-unpaid").value || "0"), adjustment: parseFloat($("sl-adj").value || "0"), adjustment_note: $("sl-note").value.trim(), held: $("sl-hold").checked, held_reason: $("sl-hold").checked ? $("sl-hold-reason").value.trim() : null };
    if ($("sl-reset").checked) body.reset_attendance = true;
    else {
      if (parseFloat($("sl-absent").value) !== slipEdit.absent_days) body.absent_days = parseFloat($("sl-absent").value || "0");
      if (parseInt($("sl-late").value, 10) !== slipEdit.late_marks) body.late_marks = parseInt($("sl-late").value || "0", 10);
    }
    const r = await VA.fetchJson(API + "/runs/" + run.id + "/payslips/" + slipEdit.id, json("PATCH", body));
    if (!r.ok) return fail("sl-error", msg(r.body, "Could not save it."));
    $("sl-modal").close(); VA.toast("Saved. The payslip has been worked out again."); await openRun(run.id); loadRuns();
  });

  // ------------------------------------------------------------------ paying
  let paySlip = null;   // a held payslip paid on its own, or null for the whole month
  let paySecurity = null;   // a security deposit being paid back
  function openPaySecurity(p) {
    paySlip = null; paySecurity = p; payAdvance = null;
    $("pp-title").textContent = "Pay back a security deposit";
    $("pp-for").textContent = "Security deposit of " + p.name + ": " + money(p.held) + " to pay back";
    $("pp-ref").value = ""; $("pp-date").value = today; $("pp-error").hidden = true; $("pp-modal").showModal();
  }
  function openPay(slip) {
    paySecurity = null; payAdvance = null;
    paySlip = slip && slip.id ? slip : null;
    $("pp-title").textContent = paySlip ? "Pay a held payslip" : "Pay the salaries";
    $("pp-for").textContent = paySlip ? paySlip.employee_name + " \u00b7 held payslip for " + run.month_label + " \u00b7 " + money(paySlip.net)
      : run.month_label + " \u00b7 " + run.employees_count + " employees \u00b7 " + money(run.total_net); $("pp-ref").value = ""; $("pp-date").value = today; $("pp-error").hidden = true; $("pp-modal").showModal(); }
  $("pp-cancel").addEventListener("click", function () { $("pp-modal").close(); });
  $("pp-ok").addEventListener("click", async function () {
    const body = { payment_method: $("pp-method").value, paid_date: $("pp-date").value, reference_no: $("pp-ref").value.trim() || null };
    if (payAdvance) {
      const a = await VA.fetchJson(API + "/advances/" + payAdvance.id + "/pay", json("POST", { payment_method: body.payment_method, reference_no: body.reference_no, paid_on: body.paid_date }));
      if (!a.ok) return fail("pp-error", msg(a.body, "Could not record the payment."));
      $("pp-modal").close(); VA.toast("Advance paid. It will be taken back from the next payslips."); payAdvance = null; loadAdvances(); return;
    }
    if (paySecurity) {
      const s = await VA.fetchJson(API + "/security/" + paySecurity.employee_id + "/release", json("POST", body));
      if (!s.ok) return fail("pp-error", msg(s.body, "Could not record the payment."));
      $("pp-modal").close(); VA.toast("Paid back " + money(s.body.paid_back) + ". Booked as " + s.body.expense_reference + "."); paySecurity = null; loadSecurity(); return;
    }
    const path = paySlip ? "/payslips/" + paySlip.id + "/release" : "/pay";
    const r = await VA.fetchJson(API + "/runs/" + run.id + path, json("POST", body));
    if (!r.ok) return fail("pp-error", msg(r.body, "Could not record the payment."));
    $("pp-modal").close();
    VA.toast(paySlip ? "Paid " + paySlip.employee_name + "'s held salary. It is booked as its own expense." : "Paid. Everyone has been sent their payslip. Booked as " + r.body.expense_reference + ".");
    paySlip = null; await openRun(run.id); loadRuns();
  });

  let asking = null;
  function ask(title, intro, ok) {
    return new Promise(function (resolve) { $("pa-ask-title").textContent = title; $("pa-ask-intro").textContent = intro; $("pa-ask-text").value = ""; $("pa-ask-error").hidden = true; $("pa-ask-ok").textContent = ok; asking = resolve; $("pa-ask").showModal(); });
  }
  $("pa-ask-ok").addEventListener("click", function () { const t = $("pa-ask-text").value.trim(); if (t.length < 3) return fail("pa-ask-error", "Give a short reason."); const r = asking; asking = null; $("pa-ask").close(); r(t); });
  $("pa-ask-cancel").addEventListener("click", function () { $("pa-ask").close(); });
  $("pa-ask").addEventListener("close", function () { if (asking) { const r = asking; asking = null; r(null); } });

  // ------------------------------------------------------------------ allowances and deductions
  async function loadItems() {
    if (!itemEmployee) return;
    const r = await VA.fetchJson(API + "/items?employee_id=" + itemEmployee.id);
    if (!r.ok) return;
    $("it-body").innerHTML = r.body.map(function (i) {
      return "<tr><td><strong>" + esc(i.name) + "</strong></td><td>" + (i.kind === "ALLOWANCE" ? "Allowance" : "Deduction") + "</td><td>" + (i.calc === "PERCENT_OF_BASE" ? i.value + "% of basic" : "Fixed") + (i.tax_free ? " \u00b7 not taxed" : "") + '</td><td class="num"><b>' + (i.calc === "PERCENT_OF_BASE" ? money(itemEmployee.base_salary * i.value / 100) : money(i.value)) + '</b></td><td><label class="check-row"><input type="checkbox" data-item="' + i.id + '"' + (i.is_active ? " checked" : "") + " /> <span>" + (i.is_active ? "On" : "Off") + "</span></label></td></tr>";
    }).join("") || '<tr><td colspan="5" class="cc-meta">No allowances or deductions yet.</td></tr>';
    $("it-body").querySelectorAll("input[data-item]").forEach(function (c) {
      c.addEventListener("change", async function () { const x = await VA.fetchJson(API + "/items/" + c.getAttribute("data-item"), json("PATCH", { is_active: c.checked })); if (x.ok) loadItems(); else VA.toast(msg(x.body, "Could not change it."), "error"); });
    });
  }
  const itPick = picker($("it-emp"), $("it-emp-list"), function (e) { itemEmployee = e; $("it-panel").hidden = !e; if (e) { $("it-title").textContent = e.name + " \u00b7 basic salary " + money(e.base_salary); loadItems(); } });
  $("it-add").addEventListener("click", async function () {
    $("it-error").hidden = true;
    if (!itemEmployee) return fail("it-error", "Choose the employee first.");
    if ($("it-name").value.trim().length < 2) return fail("it-error", "Give it a name.");
    if (!($("it-value").value > 0)) return fail("it-error", "Enter the amount or percentage.");
    const r = await VA.fetchJson(API + "/items", json("POST", { employee_id: itemEmployee.id, kind: $("it-kind").value, name: $("it-name").value.trim(), calc: $("it-calc").value, value: $("it-value").value, tax_free: $("it-kind").value === "ALLOWANCE" && $("it-taxfree").checked }));
    if (!r.ok) return fail("it-error", msg(r.body, "Could not add it."));
    $("it-name").value = ""; $("it-value").value = ""; $("it-taxfree").checked = false; VA.toast("Added."); loadItems();
  });

  // ------------------------------------------------------------------ advances
  let payAdvance = null;   // an approved advance being handed over
  async function loadAdvances() {
    const r = await VA.fetchJson(API + "/advances");
    if (!r.ok) return;
    const tb = $("ad-body"); tb.innerHTML = "";
    r.body.forEach(function (a) {
      const st = ADV[a.status] || [a.status, ""];
      const tr = document.createElement("tr");
      const who = [a.requested_by_name ? "asked by " + a.requested_by_name : "", a.decided_by_name ? (a.status === "REJECTED" ? "rejected by " : "approved by ") + a.decided_by_name : "", a.paid_by_name ? "paid by " + a.paid_by_name : ""].filter(Boolean).join(" \u00b7 ");
      tr.innerHTML = "<td><strong>" + esc(a.employee_name) + "</strong><small>" + esc(a.employee_code) + " \u00b7 " + esc(a.reason || "") + "</small></td><td>" + esc(day(a.granted_on)) + '</td><td class="num">' + money(a.amount) + '</td><td class="num">' + money(a.monthly_recovery) +
        '</td><td class="num"><b>' + (a.status === "ACTIVE" || a.status === "CLEARED" ? money(a.balance) : "\u2014") + '</b></td><td><span class="status-pill ' + st[1] + '">' + esc(st[0]) + "</span><small>" + esc(who) + (a.decision_note ? " \u00b7 " + esc(a.decision_note) : "") + "</small></td><td></td>";
      const cell = tr.lastElementChild;
      const btn = function (label, cls, fn) { const b = document.createElement("button"); b.type = "button"; b.className = "role-btn small-btn " + cls; b.textContent = label; b.addEventListener("click", fn); cell.appendChild(b); };
      if (a.status === "REQUESTED" && isApprover) {
        btn("Approve", "", function () { decide(a, true, null); });
        btn("Reject\u2026", "danger-btn", function () { ask("Reject this advance", a.employee_name + ": " + money(a.amount), "Reject").then(function (t) { if (t) decide(a, false, t); }); });
      }
      if (a.status === "APPROVED") btn("Pay it\u2026", "", function () { openPayAdvance(a); });
      if (a.status === "REQUESTED" || a.status === "APPROVED") btn("Cancel\u2026", "secondary-btn", function () {
        ask("Cancel this advance", "Nothing has been paid yet.", "Cancel it").then(async function (t) {
          if (!t) return; const x = await VA.fetchJson(API + "/advances/" + a.id + "/cancel", json("POST", { reason: t }));
          if (!x.ok) return VA.toast(msg(x.body, "Could not cancel it."), "error"); VA.toast("Cancelled."); loadAdvances(); });
      });
      tb.appendChild(tr);
    });
    $("ad-empty").hidden = r.body.length > 0;
  }
  async function decide(a, approve, note) {
    const x = await VA.fetchJson(API + "/advances/" + a.id + "/decision", json("POST", { approve: approve, note: note }));
    if (!x.ok) return VA.toast(msg(x.body, "That did not work."), "error");
    VA.toast(approve ? "Approved. The accounts office can pay it now." : "Rejected."); loadAdvances();
  }
  function openPayAdvance(a) {
    paySlip = null; paySecurity = null; payAdvance = a;
    $("pp-title").textContent = "Hand over a salary advance";
    $("pp-for").textContent = "Salary advance to " + a.employee_name + ": " + money(a.amount) + " (taken back " + money(a.monthly_recovery) + " a month)";
    $("pp-ref").value = ""; $("pp-date").value = today; $("pp-error").hidden = true; $("pp-modal").showModal();
  }
  const adPick = picker($("ad-emp"), $("ad-emp-list"), function (e) { advEmployee = e; });
  $("ad-save").addEventListener("click", async function () {
    $("ad-error").hidden = true;
    if (!advEmployee) return fail("ad-error", "Choose the employee from the list.");
    if (!($("ad-amount").value > 0) || !($("ad-rec").value > 0)) return fail("ad-error", "Enter the advance and how much is taken back each month.");
    if ($("ad-reason").value.trim().length < 3) return fail("ad-error", "Enter the reason.");
    const r = await VA.fetchJson(API + "/advances", json("POST", { employee_id: advEmployee.id, amount: $("ad-amount").value, monthly_recovery: $("ad-rec").value, reason: $("ad-reason").value.trim(), payment_method: $("ad-method").value }));
    if (!r.ok) return fail("ad-error", msg(r.body, "Could not send it."));
    VA.toast("Sent to the administration for approval."); ["ad-emp", "ad-amount", "ad-rec", "ad-reason"].forEach(function (id) { $(id).value = ""; }); advEmployee = null; loadAdvances();
  });

  // ------------------------------------------------------------------ security deposits
  async function loadWithholdings() {
    const y = $("wh-year");
    if (!y.value) y.value = new Date().getFullYear();
    const r = await VA.fetchJson(API + "/withholdings?year=" + encodeURIComponent(y.value));
    const tb = $("wh-table").tBodies[0];
    if (!r.ok) { tb.innerHTML = '<tr><td colspan="3">' + esc(msg(r.body, "Could not load this.")) + "</td></tr>"; return; }
    tb.innerHTML = r.body.months.length ? r.body.months.map(function (m) {
      const parts = Object.keys(m.by_head).map(function (k) { return esc(k) + " " + money(m.by_head[k]); }).join(" \u00b7 ");
      return "<tr><td>" + esc(new Date(String(m.month).slice(0, 10) + "T00:00:00").toLocaleDateString("en-GB", { month: "long", year: "numeric" })) + "</td><td>" + parts + '</td><td class="num"><b>' + money(m.total) + "</b></td></tr>";
    }).join("") : '<tr><td colspan="3">Nothing held from paid payrolls in ' + esc(String(r.body.year)) + ".</td></tr>";
    $("wh-total").textContent = "Year total: " + money(r.body.total) + (r.body.heads.length ? " (" + r.body.heads.map(function (h) { return h.name + " " + money(h.total); }).join(", ") + ")" : "") +
      ". Security deposits held right now: " + money(r.body.security_held_now) + ".";
  }
  $("wh-year").addEventListener("change", loadWithholdings);

  async function loadSecurity() {
    loadWithholdings();
    const r = await VA.fetchJson(API + "/security");
    if (!r.ok) return;
    $("sc-intro").textContent = "Each month " + (r.body.institute_percent ? r.body.institute_percent + "% of basic salary is held" : "nothing is held (the institute percentage in Settings \u2192 Payroll is 0)") +
      " until the total held equals one basic salary. A different percentage (0 = none) can be set for one person. Total held now: " + money(r.body.total_held) + ".";
    const tb = $("sc-body"); tb.innerHTML = "";
    r.body.people.forEach(function (p) {
      const tr = document.createElement("tr");
      tr.innerHTML = "<td><strong>" + esc(p.name) + "</strong>" + (p.left ? ' <span class="status-pill dropped">left</span>' : "") + "<small>" + esc(p.employee_code + " \u00b7 " + (p.job_title || "")) + (p.released ? " \u00b7 " + money(p.released) + " paid back" : "") + '</small></td><td class="num">' + money(p.base_salary) + '</td><td class="num"><b>' + money(p.held) + "</b>" +
        (p.opening ? "<small>" + money(p.opening) + " before</small>" : "") + '</td><td class="num">' + money(p.remaining) + "</td><td>" + (p.own_percent == null ? '<span class="cc-meta">institute</span>' : p.own_percent + "%") + (p.note ? "<small>" + esc(p.note) + "</small>" : "") + "</td><td></td>";
      if (isApprover) {
        const b = document.createElement("button"); b.type = "button"; b.className = "role-btn small-btn secondary-btn"; b.textContent = "Change";
        b.addEventListener("click", async function () {
          const pct = (await window.VistAdmin.promptText("Security % of basic for " + p.name + " (empty = the institute's %, 0 = none):", p.own_percent == null ? "" : String(p.own_percent)));
          if (pct === null) return;
          const opening = (await window.VistAdmin.promptText("Deposit already held before this system (Rs.):", String(p.opening || 0)));
          if (opening === null) return;
          const x = await VA.fetchJson(API + "/settings/" + p.employee_id, json("PUT", { security_percent: pct.trim() === "" ? null : Number(pct), security_opening: Number(opening || 0), note: p.note }));
          if (!x.ok) return VA.toast(msg(x.body, "Could not save it."), "error");
          VA.toast("Saved. It applies when a draft payroll is recalculated."); loadSecurity();
        });
        tr.lastElementChild.appendChild(b);
      }
      if (p.held > 0) {
        const pb = document.createElement("button"); pb.type = "button"; pb.className = "role-btn small-btn" + (p.left ? "" : " secondary-btn"); pb.textContent = "Pay back\u2026";
        pb.addEventListener("click", function () { openPaySecurity(p); });
        tr.lastElementChild.appendChild(pb);
      }
      tb.appendChild(tr);
    });
  }
  document.querySelectorAll('.portal-tab[data-tab="security"]').forEach(function (t) { t.addEventListener("click", loadSecurity); });

  // ------------------------------------------------------------------ income tax
  async function loadTax() {
    const r = await VA.fetchJson(API + "/tax");
    if (!r.ok) return;
    const t = r.body;
    $("tx-status").innerHTML = t.enabled ? "<b>On.</b> Income tax is deducted on payslips by the slabs below. Turn it off in Settings &rarr; Payroll &rarr; Income tax."
      : "<b>Off.</b> Nothing is deducted. Turn it on in Settings &rarr; Payroll &rarr; Income tax, after removing any income tax added by hand as a deduction.";
    slabRows(t.slabs);
    const tb = $("tx-people"); tb.innerHTML = "";
    t.people.forEach(function (p) {
      const tr = document.createElement("tr");
      tr.innerHTML = "<td><strong>" + esc(p.name) + "</strong><small>" + esc(p.employee_code) + "</small></td><td>" + (p.mode === "EXEMPT" ? "Not taxed" : "Fixed " + money(p.fixed) + " a month") + '</td><td class="row-actions"></td>';
      if (isApprover) {
        const b = document.createElement("button"); b.type = "button"; b.className = "role-btn small-btn secondary-btn"; b.textContent = "Use the slabs";
        b.addEventListener("click", function () { setTax(p.employee_id, "AUTO", null); });
        tr.lastElementChild.appendChild(b);
      }
      tb.appendChild(tr);
    });
    if (!t.people.length) tb.innerHTML = '<tr><td colspan="3" class="cc-meta">Everyone is taxed by the slabs.</td></tr>';
    const y = new Date(t.tax_year.end).getFullYear();
    $("tc-year").innerHTML = [y, y - 1, y - 2].map(function (v) { return '<option value="' + v + '">Tax year ' + v + " (Jul " + (v - 1) + " \u2013 Jun " + v + ")</option>"; }).join("");
    document.querySelectorAll("[data-approve-only]").forEach(function (x) { x.hidden = !isApprover; });
  }
  function slabRows(slabs) {
    $("tx-slabs").innerHTML = slabs.map(function (s) {
      const ro = isApprover ? "" : " readonly";
      return '<tr><td class="num"><input class="text-input" type="number" min="0" step="1" value="' + s.from_amount + '"' + ro + ' /></td><td class="num"><input class="text-input" type="number" min="0" step="1" value="' + s.fixed_tax +
        '"' + ro + ' /></td><td class="num"><input class="text-input" type="number" min="0" max="100" step="0.01" value="' + s.rate + '"' + ro + " /></td><td>" + (isApprover ? '<button type="button" class="role-btn small-btn secondary-btn" data-del>Remove</button>' : "") + "</td></tr>";
    }).join("");
    $("tx-slabs").querySelectorAll("[data-del]").forEach(function (b) { b.addEventListener("click", function () { b.closest("tr").remove(); }); });
  }
  async function setTax(id, mode, fixed) {
    const r = await VA.fetchJson(API + "/tax/employees/" + id, json("PUT", { mode: mode, fixed: fixed }));
    if (!r.ok) return VA.toast(msg(r.body, "Could not save it."), "error");
    VA.toast("Saved. It applies when a draft payroll is recalculated."); loadTax();
  }
  $("tx-row").addEventListener("click", function () {
    const cur = Array.prototype.map.call($("tx-slabs").querySelectorAll("tr"), function (tr) { const i = tr.querySelectorAll("input"); return { from_amount: i[0].value, fixed_tax: i[1].value, rate: i[2].value }; });
    cur.push({ from_amount: "", fixed_tax: "", rate: "" }); slabRows(cur);
  });
  $("tx-save").addEventListener("click", async function () {
    $("tx-error").hidden = true;
    const slabs = Array.prototype.map.call($("tx-slabs").querySelectorAll("tr"), function (tr) { const i = tr.querySelectorAll("input"); return { from_amount: Number(i[0].value || 0), fixed_tax: Number(i[1].value || 0), rate: Number(i[2].value || 0) }; });
    const r = await VA.fetchJson(API + "/tax/slabs", json("PUT", { slabs: slabs }));
    if (!r.ok) return fail("tx-error", msg(r.body, "Could not save the slabs."));
    VA.toast("Slabs saved. They apply when a draft payroll is recalculated."); loadTax();
  });
  let taxEmployee = null;
  picker($("tx-emp"), $("tx-emp-list"), function (e) {
    taxEmployee = e; $("tx-set").hidden = !e;
    if (e) { $("tx-who").textContent = e.name; $("tx-mode").value = "EXEMPT"; $("tx-fixed").value = ""; $("tx-fixed").disabled = true; }
  });
  $("tx-mode").addEventListener("change", function () { $("tx-fixed").disabled = $("tx-mode").value !== "FIXED"; });
  $("tx-set-save").addEventListener("click", function () {
    if (!taxEmployee) return;
    const fixed = $("tx-mode").value === "FIXED" ? Number($("tx-fixed").value) : null;
    if ($("tx-mode").value === "FIXED" && !(fixed > 0)) return VA.toast("Enter the fixed monthly tax.", "error");
    setTax(taxEmployee.id, $("tx-mode").value, fixed);
    taxEmployee = null; $("tx-set").hidden = true; $("tx-emp").value = "";
  });
  let certEmployee = null;
  function certLink() {
    $("tc-pdf").hidden = !certEmployee;
    if (certEmployee) { $("tc-pdf").href = API + "/tax/certificate/" + certEmployee.id + ".pdf?year=" + $("tc-year").value; $("tc-pdf").setAttribute("data-download", "tax-certificate-" + certEmployee.employee_code + "-" + $("tc-year").value + ".pdf"); }
  }
  picker($("tc-emp"), $("tc-emp-list"), function (e) { certEmployee = e; certLink(); });
  $("tc-year").addEventListener("change", certLink);
  document.querySelectorAll('.portal-tab[data-tab="tax"]').forEach(function (t) { t.addEventListener("click", loadTax); });

  document.addEventListener("vistadmin:ready", async function () {
    const me = await VA.fetchJson("/api/v1/auth/me", { quiet: true });
    isApprover = !!(me.ok && (me.body.permissions || []).indexOf("payroll.approve") !== -1);
    const d = new Date(); $("pr-month").value = d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0"); 
    loadRuns(); loadAdvances();
    const open = new URLSearchParams(window.location.search).get("open");
    if (open === "advances") VA.showTab("advances");
  });
})();