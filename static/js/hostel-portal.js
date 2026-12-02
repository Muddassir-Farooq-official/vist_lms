/* The hostel room and the monthly hostel / mess / transport charges with receipts, on the student's and the parent's
   fee pages: HostelPortal.load(url) fills templates/shared/hostel_portal.html (hidden when there is nothing). */
(function () {
  "use strict";
  const VA = window.VistAdmin;
  const esc = VA.escapeHtml;
  const $ = function (id) { return document.getElementById(id); };
  const money = function (v) { return VA.formatMoney(v); };
  const day = function (iso) { return iso ? new Date(String(iso).slice(0, 10) + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : ""; };
  const STATUS = { PENDING: ["Unpaid", "dropped"], PAID: ["Paid", "active"], WAIVED: ["Cancelled", ""] };
  const METHOD = { CASH: "cash", BANK_TRANSFER: "bank transfer", CHEQUE: "cheque", ONLINE: "online", CARD: "card" };
  const kpi = function (label, value, cls, sub) {
    return '<div class="kpi ' + (cls || "") + '"><div class="kpi-label">' + esc(label) + '</div><div class="kpi-value">' + esc(String(value)) + "</div>" + (sub ? '<div class="kpi-sub">' + esc(sub) + "</div>" : "") + "</div>";
  };

  async function load(url) {
    const box = $("hp");
    if (!box) return;
    const r = await VA.fetchJson(url, { quiet: true });
    if (!r.ok || !r.body || !r.body.has_anything) { box.hidden = true; return; }
    const d = r.body, c = d.current;
    box.hidden = false;
    $("hp-room").hidden = !c;
    if (c) {
      $("hp-room").innerHTML = "<strong>Room " + esc(c.room) + "</strong>" + (c.block ? " · " + esc(c.block) : "") + (c.floor ? " · floor " + esc(c.floor) : "") +
        (c.bed_no ? " · bed " + esc(c.bed_no) : "") + " · since " + esc(day(c.since));
    }
    $("hp-kpis").innerHTML = (c ? kpi("Rent a month", money(c.monthly_fee)) + kpi("Mess a month", c.mess_fee > 0 ? money(c.mess_fee) : "Not in the mess") : "") +
      kpi("Unpaid", money(d.unpaid), d.unpaid > 0 ? "bad" : "good", d.unpaid_count ? d.unpaid_count + " charge" + (d.unpaid_count === 1 ? "" : "s") : "nothing to pay") +
      kpi("Paid so far", money(d.paid), "", "");
    const tb = $("hp-body");
    tb.innerHTML = d.charges.map(function (x) {
      const st = STATUS[x.status] || [x.status, ""];
      const when = x.status === "PAID" ? "Paid " + day(x.paid_on) + (x.method ? " by " + (METHOD[x.method] || x.method.toLowerCase()) : "") : "Added " + day(x.issued_on);
      const rec = x.receipt_url ? '<a class="role-btn small-btn secondary-btn" href="' + esc(x.receipt_url) + '" target="_blank" rel="noopener" data-download="receipt-' + esc(x.receipt_number) + '.pdf">' + esc(x.receipt_number) + "</a>" : "";
      return '<tr class="' + (x.status === "PENDING" ? "row-bad" : "") + '"><td><strong>' + esc(x.label) + "</strong><small>" + esc(when) + (x.note ? " · " + esc(x.note) : "") + "</small></td><td>" + esc(x.kind_text) +
        '</td><td class="num"><b>' + money(x.amount) + '</b></td><td><span class="status-pill ' + st[1] + '">' + st[0] + "</span></td><td>" + rec + "</td></tr>";
    }).join("");
    $("hp-empty").hidden = d.charges.length > 0;
    $("hp-hist-wrap").hidden = !d.history.length;
    $("hp-hist").innerHTML = d.history.map(function (h) {
      return "<li>Room " + esc(h.room) + (h.block ? " (" + esc(h.block) + ")" : "") + ": " + esc(day(h.from)) + " – " + esc(day(h.to)) + (h.reason ? " · " + esc(h.reason) : "") + "</li>";
    }).join("");
  }
  window.HostelPortal = { load: load };
  // The student's own page says where to load from (data-url); the parent page calls load() for the child chosen.
  document.addEventListener("vistadmin:ready", function () { const b = $("hp"); if (b && b.getAttribute("data-url")) load(b.getAttribute("data-url")); });
})();
