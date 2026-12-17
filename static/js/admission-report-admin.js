(function () {
  "use strict";

  // Admin → Admission bot → Report: where people stop in the chat, for the chats started between two dates.
  // API: /api/v1/admission-bot/admin/report?from=&to= and /report/export.xlsx
  const VA = window.VistAdmin, esc = VA.escapeHtml;
  const $ = function (id) { return document.getElementById(id); };
  const API = "/api/v1/admission-bot/admin/report";
  if (!$("rp-steps")) return;

  function iso(d) { return d.toISOString().slice(0, 10); }
  const today = new Date();
  $("rp-to").value = iso(today);
  $("rp-from").value = iso(new Date(today.getTime() - 29 * 86400000));
  function query() { return "?from=" + encodeURIComponent($("rp-from").value) + "&to=" + encodeURIComponent($("rp-to").value); }

  async function load() {
    $("rp-xlsx").href = API + "/export.xlsx" + query();
    const r = await VA.fetchJson(API + query());
    if (!r.ok) { VA.toast((r.body && r.body.error && r.body.error.message) || "Could not load the report.", "error"); return; }
    const d = r.body;
    const none = !d.steps.length || !d.steps[0].count;
    $("rp-empty").hidden = !none;
    $("rp-steps").innerHTML = none ? "" : d.steps.map(function (s, i) {
      const worst = i === d.biggest;
      return '<li class="rp-step' + (worst ? " is-worst" : "") + '">' +
        '<div class="rp-label"><b>' + esc(s.label) + "</b><span>" + s.count + " (" + s.of_start + "%)</span></div>" +
        '<div class="rp-bar" aria-hidden="true"><i style="width:' + Math.max(0, Math.min(100, s.of_start)) + '%"></i></div>' +
        (i && s.lost ? '<p class="rp-lost">' + (worst ? "Biggest drop: " : "") + s.lost + " stopped here (" + s.lost_pct + "% of the step before)</p>" : "") +
        "</li>";
    }).join("");
    $("rp-stopped-wrap").hidden = !d.stopped_at.length;
    $("rp-stopped").innerHTML = d.stopped_at.map(function (x) { return "<tr><td>" + esc(x.label) + "</td><td>" + x.count + "</td></tr>"; }).join("");
  }
  $("rp-show").addEventListener("click", load);
  ["rp-from", "rp-to"].forEach(function (id) { $(id).addEventListener("change", function () { $("rp-xlsx").href = API + "/export.xlsx" + query(); }); });
  let loaded = false;
  const tab = document.querySelector('.portal-tab[data-tab="report"]');
  if (tab) tab.addEventListener("click", function () { if (!loaded) { loaded = true; load(); } });
})();
