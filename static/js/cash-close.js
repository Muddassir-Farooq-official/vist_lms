(function () {
  "use strict";
  // Cashier day-close (Finance page). API: /api/v1/cash-closings
  const VA = window.VistAdmin, esc = VA.escapeHtml;
  const $ = function (id) { return document.getElementById(id); };
  const API = "/api/v1/cash-closings";
  const money = function (v) { return VA.formatMoney(v); };
  const day = function (iso) { return iso ? new Date(String(iso).slice(0, 10) + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "—"; };
  const has = function (me, p) { return !!(me && Array.isArray(me.permissions) && me.permissions.indexOf(p) !== -1); };
  const today = function () { const d = new Date(); return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); };
  let expected = 0, canSign = false;

  function message(body, fallback) { const e = body && (body.error || body); return (e && (e.message || (typeof e.detail === "string" ? e.detail : ""))) || fallback; }
  function diffText(d) { return Math.abs(d) < 0.005 ? "Matches" : d < 0 ? "Short " + money(-d) : "Over " + money(d); }

  async function loadMine() {
    const r = await VA.fetchJson(API + "/mine?day=" + ($("cc-day").value || today()), { quiet: true });
    if (!r.ok) { $("cash-close").hidden = true; return; }
    $("cash-close").hidden = false;
    expected = r.body.expected;
    $("cc-expected").textContent = money(r.body.expected) + "  (in " + money(r.body.cash_in) + ", out " + money(r.body.cash_out) + ", " + r.body.entries + " entries)";
    const c = r.body.closing;
    $("cc-close-form").hidden = !!c;
    $("cc-done").hidden = !c;
    if (c) $("cc-done").textContent = "Closed: counted " + money(c.counted) + " — " + diffText(c.difference) + (c.status === "ACCEPTED" ? ". Signed off by " + (c.decided_by || "an administrator") + "." : ". Waiting for an administrator to sign it off.");
    showDiff();
  }
  function showDiff() {
    const v = $("cc-counted").value;
    $("cc-diff").textContent = v === "" ? "" : diffText(Number(v) - expected);
  }
  async function loadList() {
    const r = await VA.fetchJson(API + "?only_mine=" + (canSign ? "false" : "true"), { quiet: true });
    if (!r.ok) { $("cash-closes").hidden = true; return; }
    $("cash-closes").hidden = false;
    $("cc-empty").hidden = r.body.length > 0;
    $("cc-rows").innerHTML = r.body.map(function (c) {
      const tone = Math.abs(c.difference) < 0.005 ? "" : c.difference < 0 ? ' class="bad"' : "";
      return "<tr><td>" + esc(day(c.day)) + "</td><td>" + esc(c.cashier) + '</td><td class="num">' + esc(money(c.expected)) +
        (c.changed_since ? '<div class="cc-meta">now ' + esc(money(c.expected_now)) + " (entries changed after closing)</div>" : "") +
        '</td><td class="num">' + esc(money(c.counted)) + '</td><td class="num"' + tone + ">" + esc(diffText(c.difference)) + "</td><td>" + esc(c.note || "") +
        (c.decision_note ? '<div class="cc-meta">' + esc(c.decision_note) + "</div>" : "") + "</td><td>" +
        (c.status === "ACCEPTED" ? '<span class="status-pill enrolled">Signed off</span>' : '<span class="status-pill pending">Waiting</span>') + "</td><td>" +
        (c.status === "SUBMITTED" && canSign ? '<button type="button" class="role-btn small-btn" data-accept="' + esc(c.id) + '" data-diff="' + esc(String(c.difference)) + '">Sign off…</button>' : "") + "</td></tr>";
    }).join("");
  }

  $("cc-day").addEventListener("change", loadMine);
  $("cc-counted").addEventListener("input", showDiff);
  $("cc-close-form").addEventListener("submit", async function (e) {
    e.preventDefault();
    $("cc-error").hidden = true;
    const v = $("cc-counted").value;
    if (v === "") { $("cc-error").textContent = "Enter the cash you counted."; $("cc-error").hidden = false; return; }
    if (!(await VA.confirm("Close " + day($("cc-day").value || today()) + " with " + money(Number(v)) + " counted (" + diffText(Number(v) - expected) + ")? It cannot be changed afterwards.", "Close the day"))) return;
    $("cc-submit").disabled = true;
    const r = await VA.fetchJson(API, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ day: $("cc-day").value || null, counted: Number(v), note: $("cc-note").value.trim() || null }) });
    $("cc-submit").disabled = false;
    if (!r.ok) { $("cc-error").textContent = message(r.body, "Could not close the day."); $("cc-error").hidden = false; return; }
    VA.toast("Day closed.");
    loadMine(); loadList();
  });
  $("cc-rows").addEventListener("click", async function (e) {
    const b = e.target.closest("[data-accept]");
    if (!b) return;
    const d = Number(b.getAttribute("data-diff"));
    const note = await VA.ask({ title: "Sign off this day-close", intro: diffText(d) + ".", label: Math.abs(d) < 0.005 ? "Note (optional)" : "How is it settled? (deposited, recovered, written off…)",
      input: "textarea", min: Math.abs(d) < 0.005 ? 0 : 5, ok: "Sign off" });
    if (note == null) return;
    const r = await VA.fetchJson(API + "/" + b.getAttribute("data-accept") + "/accept", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ note: note || null }) });
    if (!r.ok) { VA.toast(message(r.body, "Could not sign it off."), "error"); return; }
    VA.toast("Signed off.");
    loadList();
  });
  document.addEventListener("vistadmin:ready", function (ev) {
    const me = (ev && ev.detail && ev.detail.me) || null;
    canSign = has(me, "account.approve");
    $("cc-day").value = today();
    if (!has(me, "payment.record")) $("cash-close").hidden = true; else loadMine();
    loadList();
  });
})();
