(function () {
  "use strict";
  // Finance -> Categories -> Budgets for the year. API: /api/v1/accounts/budgets
  const VA = window.VistAdmin, esc = VA.escapeHtml;
  const $ = function (id) { return document.getElementById(id); };
  const money = function (v) { return VA.formatMoney(v); };
  let canEdit = false, rows = [];

  function years() {
    const now = new Date(), start = now.getMonth() >= 6 ? now.getFullYear() : now.getFullYear() - 1;
    $("bg-year").innerHTML = [start + 1, start, start - 1, start - 2].map(function (y) {
      return '<option value="' + y + '"' + (y === start ? " selected" : "") + ">Jul " + y + " – Jun " + (y + 1) + "</option>";
    }).join("");
  }
  async function load() {
    const r = await VA.fetchJson("/api/v1/accounts/budgets?fy=" + $("bg-year").value, { quiet: true });
    if (!r.ok) { $("bg-panel").hidden = true; return; }
    rows = r.body.rows;
    $("bg-rows").innerHTML = rows.map(function (x) {
      const used = x.used_percent == null ? (x.spent ? "no budget" : "") : x.used_percent + "%";
      const tone = x.over ? ' class="bad"' : "";
      return "<tr><td>" + esc(x.category) + (x.is_system ? ' <small class="cc-meta">(system)</small>' : "") + '</td><td class="num">' +
        (canEdit ? '<input class="text-input" type="number" min="0" step="1" data-cat="' + esc(x.category_id) + '" value="' + (x.budget == null ? "" : x.budget) + '" aria-label="Budget for ' + esc(x.category) + '" />'
                 : esc(x.budget == null ? "—" : money(x.budget))) +
        '</td><td class="num">' + esc(money(x.spent)) + '</td><td class="num"' + tone + ">" + esc(x.remaining == null ? "—" : money(x.remaining)) + "</td><td" + tone + ">" + esc(used) +
        (x.ahead_of_plan && !x.over ? ' <small class="cc-meta">ahead of plan</small>' : "") + "</td></tr>";
    }).join("");
    $("bg-actions").hidden = !canEdit;
  }
  $("bg-year").addEventListener("change", load);
  $("bg-save").addEventListener("click", async function () {
    const fy = Number($("bg-year").value);
    const changed = Array.from(document.querySelectorAll("#bg-rows input")).filter(function (i) {
      const was = rows.find(function (x) { return x.category_id === i.getAttribute("data-cat"); });
      return String(was && was.budget != null ? was.budget : "") !== String(i.value === "" ? "" : Number(i.value));
    });
    if (!changed.length) { VA.toast("Nothing changed."); return; }
    $("bg-save").disabled = true;
    for (const i of changed) {
      const r = await VA.fetchJson("/api/v1/accounts/budgets", { method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ fy: fy, category_id: i.getAttribute("data-cat"), amount: i.value === "" ? null : Number(i.value) }) });
      if (!r.ok) { $("bg-save").disabled = false; VA.toast((r.body && r.body.error && r.body.error.message) || "Could not save.", "error"); return; }
    }
    $("bg-save").disabled = false;
    VA.toast("Saved " + changed.length + " budget(s).");
    load();
  });
  document.addEventListener("vistadmin:ready", function (ev) {
    const me = ev && ev.detail && ev.detail.me;
    canEdit = !!(me && me.permissions && me.permissions.indexOf("account.approve") !== -1);
    years();
    load();
  });
})();
