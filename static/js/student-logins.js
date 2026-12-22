// Students page -> More -> "Login details (PDF / SMS)": the usernames and one-time passwords of the students the
// filters pick, as cut-out slips or a class list (PDF), or sent to each student privately by SMS.
// Server: app/students/logins.py. A first password is handed over once; then only a reset gives a new one.
(function () {
  "use strict";
  const VA = window.VistAdmin;
  const $ = function (id) { return document.getElementById(id); };
  const modal = $("logins-modal");
  const openBtn = $("open-logins");
  if (!modal || !openBtn) return;
  let smsArmed = false;
  let lastCheck = null;

  function body() {
    const v = function (id) { const el = $(id); return el ? el.value.trim() : ""; };
    const out = {
      status: v("status-filter") || null,
      program_id: v("program-filter") || null,
      semester: v("semester-filter") ? Number(v("semester-filter")) : null,
      section: v("section-filter") || null,
      reset_others: $("logins-reset").checked,
      layout: (modal.querySelector("input[name=logins-layout]:checked") || {}).value || "slips",
    };
    return out;
  }

  function show(id, text) { const el = $(id); el.textContent = text || ""; el.hidden = !text; }

  function plural(n, one, many) { return n + " " + (n === 1 ? one : many); }

  async function check() {
    $("logins-summary").textContent = "Checking\u2026";
    const b = body(), q = new URLSearchParams();
    ["status", "program_id", "semester", "section"].forEach(function (k) { if (b[k] !== null && b[k] !== "") q.set(k, b[k]); });
    const r = await VA.fetchJson("/api/v1/students/logins/check?" + q.toString());
    if (!r.ok) {
      $("logins-summary").textContent = "";
      show("logins-error", (r.body && r.body.error && r.body.error.message) || "Could not check these students.");
      return;
    }
    lastCheck = r.body;
    const c = r.body;
    if (!c.students) { $("logins-summary").textContent = "No students match the filters above."; $("logins-reset-row").hidden = true; return; }
    const parts = [plural(c.students, "student", "students") + ": " + c.ready + " with a first password ready to hand out"];
    if (c.given_out) parts.push(c.given_out + " already received theirs or changed it (username only, unless you tick below)");
    if (c.no_account) parts.push(c.no_account + " without a login account");
    if (c.no_mobile) parts.push(c.no_mobile + " without a valid mobile number for SMS");
    $("logins-summary").textContent = parts.join("; ") + ".";
    $("logins-given-n").textContent = c.given_out;
    $("logins-reset-row").hidden = !c.given_out;
  }

  function layoutChanged() {
    $("logins-list-warning").hidden = body().layout !== "list";
  }

  async function downloadPdf() {
    show("logins-error", ""); show("logins-success", "");
    const btn = $("logins-pdf");
    btn.disabled = true;
    const b = body();
    const ok = await VA.downloadFile("/api/v1/students/logins/pdf", "student-logins.pdf", "login PDF",
      { method: "POST", body: JSON.stringify(b), headers: { "Content-Type": "application/json" } });
    btn.disabled = false;
    if (ok) {
      const any = b.reset_others ? lastCheck && lastCheck.students - lastCheck.no_account : lastCheck && lastCheck.ready;
      show("logins-success", any
        ? "Downloaded. The passwords in it are not kept anywhere now: keep this PDF until they are handed out."
        : "Downloaded, with usernames only: these students already received their passwords. Tick the box above to give them new ones.");
      $("logins-reset").checked = false;
      check();
    } else {
      show("logins-error", VA.downloadFile.lastError || "The PDF could not be made.");
    }
  }

  async function sendSms() {
    show("logins-error", ""); show("logins-success", "");
    const btn = $("logins-sms");
    if (!smsArmed) {
      smsArmed = true;
      btn.textContent = "Click again to send" + (lastCheck ? " to " + plural(lastCheck.students - lastCheck.no_mobile, "student", "students") : "");
      setTimeout(function () { smsArmed = false; btn.textContent = "Send each student by SMS"; }, 6000);
      return;
    }
    smsArmed = false;
    btn.disabled = true;
    const r = await VA.fetchJson("/api/v1/students/logins/sms", { method: "POST", body: JSON.stringify(body()), headers: { "Content-Type": "application/json" } });
    btn.disabled = false;
    btn.textContent = "Send each student by SMS";
    if (!r.ok) { show("logins-error", (r.body && r.body.error && r.body.error.message) || "Could not send."); return; }
    const x = r.body;
    let msg = plural(x.queued, "message", "messages") + " queued (SMS & WhatsApp sends them in a few minutes).";
    if (x.no_mobile) msg += " " + x.no_mobile + " without a valid mobile number: give them a slip (their first password is still kept for it).";
    if (x.no_password) msg += " " + x.no_password + " not sent: their first password was already given out (tick the box to give them a new one).";
    show("logins-success", msg);
    $("logins-reset").checked = false;                    // a second click must not give everyone yet another password
    check();
  }

  openBtn.addEventListener("click", function () {
    show("logins-error", ""); show("logins-success", "");
    $("logins-reset").checked = false;
    smsArmed = false;
    layoutChanged();
    if (!modal.open) modal.showModal();
    check();
  });
  $("close-logins-modal").addEventListener("click", function () { modal.close(); });
  modal.querySelectorAll("input[name=logins-layout]").forEach(function (el) { el.addEventListener("change", layoutChanged); });
  $("logins-pdf").addEventListener("click", downloadPdf);
  $("logins-sms").addEventListener("click", sendSms);
})();
