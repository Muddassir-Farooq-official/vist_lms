(function () {
  "use strict";
  // Hostel / mess / transport challans. Student "My Fees": their own (print, consumer number). Monthly charges (accounts):
  // the month's challans and "Paid at the counter". API: /api/v1/charge-challans
  const VA = window.VistAdmin, esc = VA.escapeHtml;
  const $ = function (id) { return document.getElementById(id); };
  const API = "/api/v1/charge-challans";
  const money = function (n) { return "Rs. " + Number(n || 0).toLocaleString(undefined, { maximumFractionDigits: 2 }); };
  const day = function (iso) { return iso ? new Date(String(iso).slice(0, 10) + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "—"; };
  const STATUS = { PENDING: "Unpaid", PAID: "Paid", CLOSED: "Nothing left to pay" };

  function message(body, fallback) {
    const e = body && (body.error || body);
    return (e && (e.message || (typeof e.detail === "string" ? e.detail : ""))) || fallback;
  }
  function status(x) {
    const cls = x.status === "PENDING" ? (x.overdue ? "status-pill bad" : "status-pill pending") : "status-pill enrolled";
    return '<span class="' + cls + '">' + esc(x.overdue ? "Overdue" : (STATUS[x.status] || x.status)) + "</span>";
  }
  function printLink(x) { return '<a class="link-btn" href="' + API + "/" + esc(x.id) + '/pdf" target="_blank" rel="noopener">Print challan</a>'; }

  // ---------------------------------------------------------------- the student's own
  async function loadMine() {
    const box = $("charge-challans");
    if (!box) return;
    const r = await VA.fetchJson(API + "/me", { quiet: true });
    if (!r.ok || !r.body.length) { box.hidden = true; return; }
    box.hidden = false;
    $("cc-body").innerHTML = r.body.map(function (x) {
      return "<tr><td>" + esc(x.label) + '<div class="cc-meta">' + esc(x.charges.map(function (c) { return c.reason; }).join(" · ")) + "</div></td><td><b>" + esc(x.consumer_number) +
        '</b></td><td class="num">' + esc(money(x.due)) + "</td><td>" + esc(day(x.due_date)) + "</td><td>" + status(x) + "</td><td>" + printLink(x) + "</td></tr>";
    }).join("");
  }

  // ---------------------------------------------------------------- accounts
  async function loadAdmin() {
    const box = $("cc-admin");
    if (!box) return;
    const p = new URLSearchParams();
    if ($("cc-month").value) p.set("month", $("cc-month").value + "-01");
    if ($("cc-status").value) p.set("status", $("cc-status").value);
    const r = await VA.fetchJson(API + "?" + p.toString(), { quiet: true });
    if (!r.ok) { box.hidden = true; return; }                 // without the right to collect payments
    box.hidden = false;
    $("cc-admin-empty").hidden = r.body.length > 0;
    $("cc-admin-body").innerHTML = r.body.map(function (x) {
      return "<tr><td>" + esc(x.roll_number || "") + "</td><td><strong>" + esc(x.student_name) + '</strong><div class="cc-meta">' + esc(x.label) + "</div></td><td>" + esc(x.consumer_number) +
        '</td><td class="num">' + esc(money(x.due)) + "</td><td>" + esc(day(x.due_date)) + "</td><td>" + status(x) + "</td><td>" + printLink(x) +
        (x.status === "PENDING" && x.due > 0 ? ' <button type="button" class="role-btn small-btn" data-pay="' + esc(x.id) + '" data-amount="' + esc(String(x.due)) + '">Paid at the counter…</button>' : "") + "</td></tr>";
    }).join("");
  }

  if ($("cc-admin")) {
    const now = new Date();
    $("cc-month").value = now.getFullYear() + "-" + String(now.getMonth() + 1).padStart(2, "0");
    $("cc-month").addEventListener("change", loadAdmin);
    $("cc-status").addEventListener("change", loadAdmin);
    $("cc-admin-body").addEventListener("click", async function (e) {
      const b = e.target.closest("[data-pay]");
      if (!b) return;
      const method = await VA.ask({ title: "Challan paid: " + money(b.getAttribute("data-amount")), intro: "Every charge on it is marked paid, each with its own receipt.",
        label: "Paid by", input: "select", ok: "Next",
        options: [{ value: "CASH", label: "Cash at the counter" }, { value: "BANK_DEPOSIT", label: "Bank deposit slip" }, { value: "BANK_TRANSFER", label: "Bank transfer" }, { value: "CHEQUE", label: "Cheque" }] });
      if (!method) return;
      let ref = null;
      if (method !== "CASH") {
        ref = await VA.ask({ title: "Slip, transfer or cheque number", label: "Number", ok: "Record payment" });
        if (ref == null) return;
      }
      const r = await VA.fetchJson(API + "/" + b.getAttribute("data-pay") + "/pay", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ method: method, reference: ref }) });
      if (!r.ok) { VA.toast(message(r.body, "Could not record the payment."), "error"); return; }
      VA.toast("Paid. Receipts: " + r.body.receipts.join(", "));
      loadAdmin();
    });
  }
  document.addEventListener("vistadmin:ready", function () { loadMine(); loadAdmin(); });
})();
