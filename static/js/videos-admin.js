// Admin > Training videos: watch each one and choose which roles see it (/api/v1/videos/manage, /{id}/audience).
(function () {
  "use strict";
  const VA = window.VistAdmin;     // was missing: the whole page stopped with "VA is not defined"
  const $ = function (s) { return document.querySelector(s); };
  const esc = function (v) { return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); };
  const json = function (method, body) { return { method: method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }; };
  async function load() {
    const r = await VA.fetchJson("/api/v1/videos/manage");
    if (!r.ok) return;
    const d = r.body;
    $("#tv-empty").hidden = d.items.length > 0;
    $("#tv-list").innerHTML = d.items.map(function (v) {
      return '<div class="tv-item" data-id="' + v.id + '"><div class="tv-frame"><iframe src="https://www.youtube-nocookie.com/embed/' + esc(v.youtube_id) + '?rel=0" title="' + esc(v.title) +
        '" loading="lazy" allow="encrypted-media; picture-in-picture; fullscreen" allowfullscreen></iframe></div><div><h3>' + esc(v.title) + "</h3>" +
        (v.description ? '<p class="tv-desc">' + esc(v.description) + "</p>" : "") + '<p class="panel-hint">Who sees it (administrators always do):</p><div class="tv-roles">' +
        d.roles.map(function (ro) { return '<label class="check-row"><input type="checkbox" value="' + esc(ro.code) + '"' + (v.roles.indexOf(ro.code) >= 0 ? " checked" : "") + " /> " + esc(ro.name) + "</label>"; }).join("") +
        '</div><button type="button" class="role-btn" data-save>Save</button> <span class="panel-hint" data-msg></span></div></div>';
    }).join("");
  }
  document.addEventListener("vistadmin:ready", function () {
    load();
    $("#tv-list").addEventListener("click", async function (e) {
      if (!e.target.matches("[data-save]")) return;
      const box = e.target.closest("[data-id]"), roles = Array.prototype.map.call(box.querySelectorAll("input:checked"), function (i) { return i.value; });
      const r = await VA.fetchJson("/api/v1/videos/" + box.getAttribute("data-id") + "/audience", json("PUT", { roles: roles, notify: true }));
      box.querySelector("[data-msg]").textContent = r.ok ? "Saved." + (r.body.told ? " " + r.body.told + " people notified." : "") : "Could not save.";
    });
  });
})();
