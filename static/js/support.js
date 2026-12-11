// Admin > Support: report a problem to the portal provider (app/support), with an optional pasted screenshot.
(function () {
  "use strict";
  const VA = window.VistAdmin;     // was missing: the whole page stopped with "VA is not defined"
  const $ = function (s) { return document.querySelector(s); };
  const esc = function (v) { return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); };
  const STATUS = { OPEN: "Waiting for the provider", ANSWERED: "Answered", CLOSED: "Solved" };
  let shot = null, current = null;
  const json = function (method, body) { return { method: method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }; };
  const msg = function (r, fallback) { return (r && r.body && r.body.error && r.body.error.message) || fallback; };
  const when = function (iso) { try { return new Date(iso).toLocaleString(); } catch (e) { return iso; } };

  async function load() {
    const res = await VA.fetchJson("/api/v1/support/tickets");
    if (!res.ok) return;
    const r = res.body;
    $("#sp-empty").hidden = r.items.length > 0;
    $("#sp-list").innerHTML = r.items.map(function (t) {
      const last = t.messages[t.messages.length - 1] || {};
      return '<div class="sp-item" data-id="' + esc(t.id) + '"><b>#' + t.number + " " + esc(t.subject) + '</b><span class="sp-pill ' + esc(t.status) + '">' + esc(STATUS[t.status] || t.status) + "</span>" +
        "<small>" + esc(when(t.updated_at)) + " · " + esc((last.from === "provider" ? "Provider: " : "") + (last.text || "").slice(0, 120)) + "</small></div>";
    }).join("");
  }
  function setShot(data) {
    shot = data; $("#sp-shot").hidden = !data; if (data) $("#sp-shot").src = data;
  }
  function readFile(f) {
    if (!f || !/^image\/(png|jpeg|webp)$/.test(f.type)) return;
    if (f.size > 1500000) { $("#sp-err").textContent = "The picture is too big (1.5 MB at most)."; $("#sp-err").hidden = false; return; }
    const rd = new FileReader(); rd.onload = function () { setShot(rd.result); }; rd.readAsDataURL(f);
  }
  document.addEventListener("vistadmin:ready", function () {
    load();
    const params = new URLSearchParams(location.search);
    $("#sp-new").addEventListener("click", function () { $("#sp-form").reset(); setShot(null); $("#sp-err").hidden = true; $("#sp-page").value = params.get("from") || ""; $("#sp-modal").showModal(); });
    if (params.get("new")) $("#sp-new").click();
    $("#sp-cancel").addEventListener("click", function () { $("#sp-modal").close(); });
    $("#sp-file").addEventListener("change", function (e) { readFile(e.target.files[0]); });
    $("#sp-paste").addEventListener("paste", function (e) {
      const it = Array.prototype.find.call((e.clipboardData || {}).items || [], function (x) { return x.type.indexOf("image/") === 0; });
      if (it) { e.preventDefault(); readFile(it.getAsFile()); }
    });
    $("#sp-form").addEventListener("submit", async function (e) {
      e.preventDefault(); $("#sp-err").hidden = true;
      const r = await VA.fetchJson("/api/v1/support/tickets", json("POST", { subject: $("#sp-subject").value, message: $("#sp-message").value,
        page: $("#sp-page").value || null, browser: navigator.userAgent.slice(0, 300), screenshot: shot }));
      if (!r.ok) { $("#sp-err").textContent = msg(r, "Could not send. Check the subject and the message, then try again."); $("#sp-err").hidden = false; return; }
      $("#sp-modal").close(); load();
    });
    $("#sp-list").addEventListener("click", async function (e) {
      const it = e.target.closest("[data-id]"); if (!it) return;
      const g = await VA.fetchJson("/api/v1/support/tickets/" + it.getAttribute("data-id")); if (!g.ok) return;
      current = g.body;
      $("#sv-title").textContent = "#" + current.number + " " + current.subject;
      $("#sv-body").innerHTML = '<p class="panel-hint">' + esc(STATUS[current.status] || current.status) + (current.page ? " · page: " + esc(current.page) : "") + "</p>" +
        current.messages.map(function (m) { return '<div class="sv-msg ' + esc(m.from) + '"><b>' + esc(m.from === "provider" ? "Portal provider" : m.by) + "</b> <small>" + esc(when(m.at)) + "</small><br>" + esc(m.text) + "</div>"; }).join("") +
        (current.screenshot ? '<img class="sv-shot" alt="Screenshot" src="' + esc(current.screenshot) + '">' : "");
      $("#sv-text").value = ""; $("#sv-err").hidden = true; $("#sv-solved").hidden = current.status === "CLOSED";
      $("#sp-view").showModal();
    });
    $("#sv-close").addEventListener("click", function () { $("#sp-view").close(); });
    $("#sv-solved").addEventListener("click", async function () { await VA.fetchJson("/api/v1/support/tickets/" + current.id + "/close", json("POST", {})); $("#sp-view").close(); load(); });
    $("#sv-form").addEventListener("submit", async function (e) {
      e.preventDefault(); if (!$("#sv-text").value.trim()) return;
      const r = await VA.fetchJson("/api/v1/support/tickets/" + current.id + "/reply", json("POST", { text: $("#sv-text").value }));
      if (!r.ok) { $("#sv-err").textContent = msg(r, "Could not send."); $("#sv-err").hidden = false; return; }
      $("#sp-view").close(); load();
    });
  });
})();
