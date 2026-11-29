// Payroll -> Pay clearance: for a month, who is clear to be paid, who is not (and why), and who was excused.
// Only an administrator can excuse someone (with a reason) or withdraw an excuse. API: /api/v1/payroll/clearance
(function () {
  "use strict";
  const VA = window.VistAdmin;
  const $ = function (id) { return document.getElementById(id); };
  if (!$("pc-body")) return;
  const esc = function (v) { return VA.escapeHtml(v == null ? "" : String(v)); };
  const API = "/api/v1/payroll/clearance";
  const LABEL = { NOT_CLEAR: "Not clear", EXCUSED: "Excused", NOT_PAID: "Not paid", CLEAR: "Clear" };
  const now = new Date();
  // default: last month until the 10th (when its payroll is usually made), then this month
  const d = now.getDate() <= 10 ? new Date(now.getFullYear(), now.getMonth() - 1, 1) : now;
  $("pc-month").value = d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0");
  const month = function () { return $("pc-month").value + "-01"; };
  let data = null;
  let loaded = false;

  function err(r, fallback) { return (r.body && r.body.error && r.body.error.message) || fallback; }

  function draw() {
    if (!data) return;
    const f = $("pc-filter").value;
    const rows = data.people.filter(function (p) { return !f || p.status === f; });
    $("pc-off").hidden = data.on;
    $("pc-counts").textContent = data.counts.NOT_CLEAR + " not clear · " + data.counts.EXCUSED + " excused · " +
      (data.counts.NOT_PAID ? data.counts.NOT_PAID + " not paid · " : "") + data.counts.CLEAR + " clear";
    $("pc-empty").hidden = !!rows.length;
    $("pc-body").innerHTML = rows.map(function (p) {
      const day = function (d) { return new Date(d + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short" }); };
      const items = p.not_paid ? '<span class="cc-meta">Left without ' + esc(p.not_paid.notice_days) + " days' notice (" +
        (p.not_paid.notice_given_on ? "notice given " + esc(day(p.not_paid.notice_given_on)) : "no notice given") + ", " + esc(p.not_paid.short) +
        " days short): this month's worked days are not paid, so nothing is held.</span>" : p.items.length ? '<ul class="pc-items">' + p.items.map(function (i) {
        return "<li><strong>" + esc(i.label) + "</strong>" + ((i.list || []).length ? "<br><small>" + i.list.slice(0, 3).map(esc).join("; ") +
          (i.list.length > 3 ? " …" : "") + "</small>" : "") + "</li>";
      }).join("") + "</ul>" : '<span class="cc-meta">Nothing</span>';
      let act = "";
      if (data.can_excuse && p.status === "NOT_CLEAR") act = '<button type="button" class="role-btn small-btn secondary-btn pc-excuse" data-id="' + esc(p.employee_id) + '" data-name="' + esc(p.name) + '">Excuse…</button>';
      if (p.status === "EXCUSED") act = '<small class="list-sub">' + esc(p.excused.reason) + "</small>";
      return "<tr><td><strong>" + esc(p.name) + '</strong><small class="list-sub">' + esc(p.employee_code) + " · " + esc(p.job_title || "") + (p.teacher ? " · teacher" : "") +
        '</small></td><td><span class="pc-chip ' + p.status + '">' + LABEL[p.status] + "</span>" +
        (p.left_on ? '<small class="list-sub">Left on ' + esc(day(p.left_on)) + (p.not_paid ? "" : ": counted up to that day") + "</small>" : "") + "</td><td>" + items + "</td><td>" + act + "</td></tr>";
    }).join("");
    $("pc-ex-body").innerHTML = (data.excuses || []).map(function (x) {
      const live = !x.withdrawn_at;
      return "<tr><td>" + esc(x.employee) + '<small class="list-sub">' + esc(x.employee_code) + "</small></td><td>" + esc(x.reason) + "</td><td>" + esc(x.by || "") +
        "<small class=\"list-sub\">" + esc(new Date(x.at).toLocaleDateString()) + "</small></td><td>" +
        (live ? (data.can_excuse ? '<button type="button" class="role-btn small-btn secondary-btn pc-withdraw" data-id="' + esc(x.id) + '">Withdraw</button>' : "In force")
              : '<span class="cc-meta">Withdrawn</span>') + "</td></tr>";
    }).join("") || '<tr><td colspan="4" class="cc-meta">Nobody was excused for this month.</td></tr>';
  }

  async function load() {
    loaded = true;
    $("pc-error").hidden = true;
    const r = await VA.fetchJson(API + "?month=" + month());
    if (!r.ok) { $("pc-error").textContent = err(r, "Could not load."); $("pc-error").hidden = false; return; }
    data = r.body;
    draw();
  }

  $("pc-month").addEventListener("change", load);
  $("pc-filter").addEventListener("change", draw);
  $("pc-body").addEventListener("click", async function (e) {
    const b = e.target.closest(".pc-excuse");
    if (!b) return;
    const reason = await VA.ask({ title: "Excuse " + b.dataset.name + " for " + (data && data.month_label),
      intro: "Their salary for this month will not be held, whatever is still open. The reason is kept in the history and shown to the accounts office.",
      label: "Reason", ok: "Excuse", required: true });
    if (!reason) return;
    const r = await VA.fetchJson(API + "/excuses", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ employee_id: b.dataset.id, month: month(), reason: reason }) });
    if (!r.ok) { $("pc-error").textContent = err(r, "Could not excuse."); $("pc-error").hidden = false; return; }
    load();
  });
  $("pc-ex-body").addEventListener("click", async function (e) {
    const b = e.target.closest(".pc-withdraw");
    if (!b) return;
    const ok = await VA.ask({ title: "Withdraw this excuse?", intro: "If they are still not clear, their salary for this month is held again (in a draft payroll at once).",
      ok: "Withdraw", input: "none", danger: true });
    if (!ok) return;
    const r = await VA.fetchJson(API + "/excuses/" + b.dataset.id + "/withdraw", { method: "POST" });
    if (!r.ok) { $("pc-error").textContent = err(r, "Could not withdraw."); $("pc-error").hidden = false; return; }
    load();
  });
  // load when the tab is first opened (or straight away if the page opens on it)
  document.addEventListener("click", function (e) {
    const t = e.target.closest('.portal-tab[data-tab="clearance"]');
    if (t && !loaded) load();
  });
  if (location.hash === "#clearance") load();
})();
