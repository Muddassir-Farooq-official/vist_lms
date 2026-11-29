// Owner console pages. Every change is a fetch with the X-Console-Request header (the server refuses changes without it).
(function () {
  "use strict";
  const $ = function (s, r) { return (r || document).querySelector(s); };
  const $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  const esc = function (v) { return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); };
  const page = document.body.getAttribute("data-page");

  async function api(method, url, body) {
    const opt = { method: method, credentials: "same-origin", headers: { "X-Console-Request": "1" } };
    if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    const r = await fetch(url, opt);
    if (r.status === 401) { location.href = "/login"; throw new Error("signed out"); }
    let data = null; try { data = await r.json(); } catch (e) { /* empty */ }
    if (!r.ok) {
      let msg = data && data.detail;
      if (Array.isArray(msg)) msg = msg.map(function (d) { return (d.loc || []).slice(-1)[0] + ": " + d.msg; }).join("; ");
      throw new Error(msg || ("Error " + r.status));
    }
    return data;
  }
  function toast(msg) { const t = $("#toast"); t.textContent = msg; t.hidden = false; clearTimeout(toast.t); toast.t = setTimeout(function () { t.hidden = true; }, 4200); }
  function ago(iso) {
    if (!iso) return "never";
    const s = (Date.now() - new Date(iso).getTime()) / 1000;
    if (s < 90) return "just now"; if (s < 3600) return Math.round(s / 60) + " min ago";
    if (s < 86400 * 2) return Math.round(s / 3600) + " h ago"; return Math.round(s / 86400) + " days ago";
  }
  function day(iso) { if (!iso) return "—"; try { return new Date(iso.length === 10 ? iso + "T00:00:00" : iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }); } catch (e) { return iso; } }
  function bytes(n) { if (n == null) return "—"; const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0; while (n >= 1024 && i < 4) { n /= 1024; i++; } return n.toFixed(i ? 1 : 0) + " " + u[i]; }
  function formData(f) {
    const o = {};
    $$("input, select, textarea", f).forEach(function (el) {
      if (!el.name) return;
      if (el.type === "checkbox") { if (el.closest(".mods")) return; o[el.name] = el.checked; }
      else if (el.type === "number") o[el.name] = el.value === "" ? null : Number(el.value);
      else o[el.name] = el.value.trim() === "" ? null : el.value.trim();
    });
    return o;
  }
  function fill(f, obj) {
    $$("input, select, textarea", f).forEach(function (el) {
      if (!el.name || !(el.name in obj)) return;
      if (el.type === "checkbox") el.checked = !!obj[el.name]; else el.value = obj[el.name] == null ? "" : obj[el.name];
    });
  }
  function licPill(s, ro) {
    if (ro || s === "READ_ONLY") return '<span class="pill bad">Read-only</span>';
    if (s === "GRACE") return '<span class="pill bad">Grace period</span>';
    if (s === "EXPIRING") return '<span class="pill warn">Ending soon</span>';
    if (s === "ACTIVE") return '<span class="pill ok">Active</span>';
    return '<span class="pill none">—</span>';
  }
  function backupCell(iso, failed) {
    if (failed) return '<span class="pill bad">Failed</span><small>last good ' + esc(ago(iso)) + "</small>";
    if (!iso) return '<span class="pill bad">Never</span>';
    const h = (Date.now() - new Date(iso).getTime()) / 3600000;
    return '<span class="pill ' + (h > 36 ? "bad" : "ok") + '">' + esc(ago(iso)) + "</span>";
  }
  document.addEventListener("click", function (e) { const c = e.target.closest("[data-close]"); if (c) c.closest("dialog").close(); });

  // ================================================================ overview
  async function overview() {
    const d = await api("GET", "/api/overview");
    const t = d.totals;
    $("#ov-sub").textContent = "Checked every " + Math.round(d.poll_seconds / 60) + " minutes · last check " + ago(d.last_round);
    $("#ov-tiles").innerHTML =
      '<div class="tile"><b>' + t.institutes + "</b><span>institutes</span></div>" +
      '<div class="tile ' + (t.up === t.institutes ? "good" : "bad") + '"><b>' + t.up + " / " + t.institutes + "</b><span>answering</span></div>" +
      '<div class="tile"><b>' + t.students.toLocaleString() + "</b><span>active students</span></div>" +
      '<div class="tile"><b>' + t.staff.toLocaleString() + "</b><span>staff</span></div>" +
      '<div class="tile ' + (t.problems ? "bad" : "good") + '"><b>' + t.problems + "</b><span>need attention</span></div>";
    $("#ov-empty").hidden = !!d.institutes.length;
    $("#ov-body").innerHTML = d.institutes.map(function (i) {
      const c = i.counts || {};
      return '<tr class="link" data-href="/institutes/' + i.id + '"><td><b>' + esc(i.name) + "</b><small>" + esc(i.slug) + (i.public_url ? " · " + esc(i.public_url.replace(/^https?:\/\//, "")) : "") + "</small></td>" +
        "<td>" + (i.up ? '<span class="pill ok">Up</span><small>' + esc(i.latency_ms) + " ms</small>" : '<span class="pill bad">Down</span><small>' + esc(ago(i.checked_at)) + "</small>") + "</td>" +
        "<td>" + esc(i.version || "—") + "</td><td class=\"num\">" + esc(c.students == null ? "—" : c.students) + '</td><td class="num">' + esc(c.staff == null ? "—" : c.staff) + "</td>" +
        "<td>" + backupCell(i.last_backup, i.last_backup_failed) + "</td>" +
        "<td>" + (i.verify_ok === false ? '<span class="pill bad">Failed</span>' : i.last_verify ? '<span class="pill ok">' + esc(ago(i.last_verify)) + "</span>" : '<span class="pill warn">None yet</span>') + "</td>" +
        "<td>" + esc(i.plan) + "<small>" + i.modules_on + " of " + i.modules_total + " modules</small></td>" +
        "<td>" + licPill(i.licence_state, i.read_only) + "<small>" + (i.expires_on ? "ends " + esc(day(i.expires_on)) : "no end date") + (i.licence_synced === false ? " · not applied yet" : "") + "</small></td>" +
        "<td>" + (i.problems.length ? '<ul class="probs">' + i.problems.slice(0, 3).map(function (p) { return "<li>" + esc(p.message) + "</li>"; }).join("") + (i.problems.length > 3 ? "<li>… " + (i.problems.length - 3) + " more</li>" : "") + "</ul>" : '<span class="pill ok">All good</span>') + "</td></tr>";
    }).join("");
  }
  if (page === "overview") {
    overview();
    setInterval(overview, 60000);
    $("#ov-body").addEventListener("click", function (e) { const tr = e.target.closest("tr[data-href]"); if (tr) location.href = tr.getAttribute("data-href"); });
    $("#ov-round").addEventListener("click", async function (e) {
      e.target.disabled = true;
      try { const r = await api("POST", "/api/round"); toast("Checked. " + r.opened + " new, " + r.closed + " resolved, " + r.sent + " alerts sent."); await overview(); }
      catch (err) { toast(err.message); } e.target.disabled = false;
    });
    $("#ov-add").addEventListener("click", function () { $("#add-err").hidden = true; $("#add-form").reset(); $("#add-dlg").showModal(); });
    $("#add-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      const b = e.submitter; if (b) b.disabled = true;
      try { const r = await api("POST", "/api/institutes", formData(e.target)); location.href = "/institutes/" + r.id; }
      catch (err) { $("#add-err").textContent = err.message; $("#add-err").hidden = false; }
      if (b) b.disabled = false;
    });
  }

  // ================================================================ one institute
  const ACTIONS = { "licence.set": "Licence changed", "institute.added": "Added to the console", "institute.edited": "Details changed", "server.asked": "Asked the server" };
  const FIELDS = { plan_name: "plan", modules: "modules", expires_on: "ends", read_only: "read-only", read_only_reason: "reason", contact: "contact", warn_days: "warn days", grace_days: "grace days" };
  // "licence.set" keeps {field: [before, after]}; say it in words
  function plain(h) {
    if (h.action !== "licence.set" || h.detail.charAt(0) !== "{") return h.detail.slice(0, 220);
    try {
      const ch = JSON.parse(h.detail);
      return Object.keys(ch).filter(function (k) { return FIELDS[k]; }).map(function (k) {
        const v = function (x) { return x == null ? "—" : Array.isArray(x) ? x.length + " modules" : x === true ? "on" : x === false ? "off" : String(x); };
        return FIELDS[k] + ": " + v(ch[k][0]) + " → " + v(ch[k][1]);
      }).join("; ") || "no change";
    } catch (e) { return h.detail.slice(0, 220); }
  }
  let plans = [], catalog = [], inst = null;
  function drawMods() {
    const plan = plans.find(function (p) { return p.code === $("#lic-plan").value; });
    const fromPlan = plan ? plan.modules : catalog.map(function (m) { return m.key; });
    const extra = (inst && inst.extra_modules) || [];
    $("#lic-mods").innerHTML = catalog.map(function (m) {
      const byPlan = fromPlan.indexOf(m.key) !== -1;
      return '<label class="check' + (byPlan ? " from-plan" : "") + '"><input type="checkbox" data-mod="' + esc(m.key) + '"' + (byPlan || extra.indexOf(m.key) !== -1 ? " checked" : "") + (byPlan ? " disabled" : "") +
        " /><span>" + esc(m.label) + (byPlan ? " <small>in the plan</small>" : " <small>extra</small>") + "</span></label>";
    }).join("");
    countMods();
  }
  function countMods() { $("#lic-count").textContent = "(" + $$("#lic-mods input:checked").length + " of " + catalog.length + " on)"; }
  async function institute() {
    const id = document.body.getAttribute("data-id");
    const [d, p] = await Promise.all([api("GET", "/api/institutes/" + id), api("GET", "/api/plans")]);
    plans = p.plans; catalog = p.modules; inst = d.institute;
    const s = d.summary, st = d.status || {}, c = s.counts || {};
    document.title = inst.name + " · Owner console";
    $("#in-name").textContent = inst.name; $("#in-crumb").textContent = inst.name;
    $("#in-sub").textContent = inst.slug + " · " + inst.url + (st.version ? " · version " + st.version : "") + " · checked " + ago(s.checked_at);
    const open = $("#in-open"); if (s.public_url) { open.href = s.public_url; open.hidden = false; }
    $("#in-tiles").innerHTML =
      '<div class="tile ' + (s.up ? "good" : "bad") + '"><b>' + (s.up ? "Up" : "Down") + "</b><span>" + (s.up ? esc(s.latency_ms) + " ms" : esc(s.error || "")) + "</span></div>" +
      '<div class="tile"><b>' + esc(c.students == null ? "—" : c.students) + "</b><span>active students</span></div>" +
      '<div class="tile"><b>' + esc(c.staff == null ? "—" : c.staff) + "</b><span>staff</span></div>" +
      '<div class="tile"><b>' + esc(c.signed_in_last_7_days == null ? "—" : c.signed_in_last_7_days) + "</b><span>signed in this week</span></div>" +
      '<div class="tile"><b>' + licPill(s.licence_state, s.read_only) + "</b><span>" + (s.expires_on ? "ends " + esc(day(s.expires_on)) : "no end date") + "</span></div>";
    $("#in-problems").innerHTML = s.problems.length ? '<div class="alert bad"><b>Needs attention</b><ul class="probs">' + s.problems.map(function (x) { return "<li>" + esc(x.message) + "</li>"; }).join("") + "</ul></div>" : "";
    // licence form
    $("#lic-plan").innerHTML = '<option value="">No plan: every module</option>' + plans.map(function (x) { return '<option value="' + esc(x.code) + '">' + esc(x.name) + "</option>"; }).join("");
    fill($("#lic-form"), { plan_code: inst.plan_code || "", expires_on: inst.expires_on || "", warn_days: inst.warn_days, grace_days: inst.grace_days,
      licence_contact: inst.licence_contact, read_only: !!inst.read_only, read_only_reason: inst.read_only_reason });
    drawMods();
    const lic = st.licence || {};
    $("#lic-state").textContent = s.licence_synced === false ? "The institute does not have these settings yet: save to apply." : (lic.state ? "At the institute now: " + lic.state.replace("_", "-").toLowerCase() : "");
    // server
    const b = st.backups || {}, srv = ((st.server || {}).data || {}).server || {}, mine = ((((st.server || {}).data || {}).sites) || []).find(function (x) { return x.name === inst.slug; }) || {};
    const facts = [
      ["Last good backup", b.last_ok ? day(b.last_ok.finished_at) + " (" + ago(b.last_ok.finished_at) + ")" : "never"],
      ["Its size", b.last_ok ? bytes(b.last_ok.db_bytes) + " database, " + bytes(b.last_ok.files_bytes) + " files" : "—"],
      ["Restore test", b.verify ? (b.verify.ok ? "passed " : "FAILED ") + ago(b.verify.finished_at) : "none yet"],
      ["Failed backups, 30 days", b.failed_last_30_days == null ? "—" : b.failed_last_30_days],
      ["Server helper", st.helper_last_seen ? "checked in " + ago(st.helper_last_seen) : "never"],
      ["Disk", srv.disk_used_pct != null ? srv.disk_used_pct + "% used, " + bytes(srv.disk_free) + " free" : "—"],
      ["Memory", (srv.memory || {}).used_pct != null ? srv.memory.used_pct + "% used" : "—"],
      ["Uploaded files", bytes(mine.storage_bytes)],
      ["HTTPS certificate", mine.cert_expires ? "until " + day(mine.cert_expires) : "—"],
      ["Version", (st.version || "—") + (st.commit ? " (" + st.commit + ")" : "")]
    ];
    $("#in-server").innerHTML = facts.map(function (f) { return "<dt>" + esc(f[0]) + "</dt><dd>" + esc(f[1]) + "</dd>"; }).join("");
    $("#in-jobs").innerHTML = (st.jobs || []).map(function (j) {
      return "<li>" + esc(j.kind === "VERIFY" ? "Restore test" : "Backup") + ' <span class="pill ' + (j.status === "DONE" ? "ok" : j.status === "FAILED" ? "bad" : "warn") + '">' + esc(j.status) + "</span><small>" + esc(ago(j.created_at)) + (j.detail ? " · " + esc(j.detail) : "") + "</small></li>";
    }).join("") || '<li class="muted">None yet.</li>';
    fill($("#cust-form"), inst);
    $("#cust-form").token.value = "";
    $("#in-history").innerHTML = d.history.map(function (h) { return "<li>" + esc(ACTIONS[h.action] || h.action) + "<small>" + esc(day(h.at)) + " · " + esc(ago(h.at)) + (h.detail ? " · " + esc(plain(h)) : "") + "</small></li>"; }).join("") || '<li class="muted">Nothing yet.</li>';
  }
  if (page === "institute") {
    const id = document.body.getAttribute("data-id");
    institute();
    $("#lic-plan").addEventListener("change", function () { if (inst) inst.extra_modules = $$("#lic-mods input:checked:not(:disabled)").map(function (x) { return x.getAttribute("data-mod"); }); drawMods(); });
    $("#lic-mods").addEventListener("change", countMods);
    $("#lic-form").addEventListener("submit", async function (e) {
      e.preventDefault(); $("#lic-err").hidden = true;
      const body = formData(e.target);
      body.extra_modules = $$("#lic-mods input:checked:not(:disabled)").map(function (x) { return x.getAttribute("data-mod"); });
      body.read_only = e.target.read_only.checked;
      if (body.warn_days == null) body.warn_days = 15; if (body.grace_days == null) body.grace_days = 14;
      const b = e.submitter; if (b) b.disabled = true;
      try { await api("PUT", "/api/institutes/" + id + "/licence", body); toast("Saved and applied at the institute."); await institute(); }
      catch (err) { $("#lic-err").textContent = err.message; $("#lic-err").hidden = false; }
      if (b) b.disabled = false;
    });
    $$("[data-job]").forEach(function (b) {
      b.addEventListener("click", async function () {
        b.disabled = true;
        try { const r = await api("POST", "/api/institutes/" + id + "/jobs", { kind: b.getAttribute("data-job") }); toast(r.already ? "Already waiting for the server." : "Asked. The server starts within a minute."); await institute(); }
        catch (err) { toast(err.message); }
        b.disabled = false;
      });
    });
    $("#in-refresh").addEventListener("click", async function (e) { e.target.disabled = true; try { await api("POST", "/api/institutes/" + id + "/refresh"); await institute(); } catch (err) { toast(err.message); } e.target.disabled = false; });
    $("#cust-form").addEventListener("submit", async function (e) {
      e.preventDefault(); $("#cust-err").hidden = true;
      try { await api("PUT", "/api/institutes/" + id, formData(e.target)); toast("Saved."); await institute(); }
      catch (err) { $("#cust-err").textContent = err.message; $("#cust-err").hidden = false; }
    });
    $("#cust-remove").addEventListener("click", async function () {
      const typed = window.prompt("This removes " + inst.name + " from the console only; the institute keeps working with its current licence. Type " + inst.slug + " to remove it.");
      if (!typed) return;
      try { await api("POST", "/api/institutes/" + id + "/remove", { confirm: typed.trim() }); location.href = "/"; } catch (err) { toast(err.message); }
    });
  }

  // ================================================================ billing (one institute, and Who owes me)
  const STATE = { ISSUED: ["warn", "Unpaid"], PART_PAID: ["warn", "Part paid"], OVERDUE: ["bad", "Overdue"], PAID: ["ok", "Paid"], CANCELLED: ["none", "Cancelled"] };
  let cur = "Rs";
  function amt(v) { return cur + " " + Number(v || 0).toLocaleString(undefined, { maximumFractionDigits: 2 }); }
  function stPill(s) { const x = STATE[s] || ["none", s]; return '<span class="pill ' + x[0] + '">' + esc(x[1]) + "</span>"; }
  function today() { const d = new Date(); return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); }
  let bill = null, payInv = null;
  async function drawBilling(id) {
    bill = await api("GET", "/api/institutes/" + id + "/billing");
    cur = bill.company.currency || "Rs";
    const p = bill.profile;
    $("#bi-cycle").innerHTML = bill.cycles.map(function (c) { return '<option value="' + c.months + '">' + esc(c.label) + "</option>"; }).join("");
    $("#pay-method").innerHTML = bill.methods.map(function (m) { return '<option value="' + esc(m.key) + '">' + esc(m.label) + "</option>"; }).join("");
    fill($("#bi-form"), p);
    const open = bill.invoices.filter(function (i) { return i.status === "ISSUED" || i.status === "PART_PAID"; });
    const left = open.reduce(function (s, i) { return s + Number(i.left); }, 0);
    $("#bi-sum").textContent = (p.set ? amt(p.amount) + " " + p.cycle_text.toLowerCase() + (p.auto_invoice && p.next_period_start ? " · next invoice for the period from " + day(p.next_period_start) : " · invoices by hand") : "Not set up yet: enter what they pay.") +
      (open.length ? " · " + amt(left) + " still to pay" : "");
    $("#bi-invoices").innerHTML = bill.invoices.map(function (i) {
      const canPay = i.status === "ISSUED" || i.status === "PART_PAID";
      return "<tr><td><b>" + esc(i.number) + "</b><small>" + esc(day(i.issued_on)) + " · due " + esc(day(i.due_on)) + "</small></td>" +
        "<td>" + (i.period_start ? esc(day(i.period_start)) + " – " + esc(day(i.period_end)) : '<span class="muted">—</span>') + "</td>" +
        '<td class="num">' + esc(amt(i.total)) + (Number(i.paid) > 0 && i.status !== "PAID" ? "<small>" + esc(amt(i.left)) + " left</small>" : "") + "</td>" +
        "<td>" + stPill(i.state) + (i.cancelled_reason ? "<small>" + esc(i.cancelled_reason) + "</small>" : "") +
        i.payments.map(function (x) { return "<small>" + esc(day(x.received_on)) + " · " + esc(amt(x.amount)) + " · " + esc(x.method_text) + ' <a href="#" data-undo="' + x.id + '">undo</a></small>'; }).join("") + "</td>" +
        '<td><div class="row-btns"><a class="ghost btn small" href="/invoices/' + i.id + '" target="_blank" rel="noopener">View</a>' +
        (canPay ? '<button type="button" class="primary small" data-pay="' + i.id + '">Paid…</button>' : "") +
        (canPay && Number(i.paid) === 0 ? '<button type="button" class="ghost danger small" data-cancel="' + i.id + '">Cancel</button>' : "") + "</div></td></tr>";
    }).join("") || '<tr><td colspan="5" class="muted">No invoices yet.</td></tr>';
  }
  function lineRow(d) {
    return '<div class="inv-line"><label>Description<input data-l="description" maxlength="200" value="' + esc(d.description || "") + '" /></label>' +
      '<label>Amount<input data-l="amount" inputmode="decimal" value="' + esc(d.amount || "") + '" /></label><button type="button" class="ghost" data-rm-line>✕</button></div>';
  }
  if (page === "institute") {
    const id = document.body.getAttribute("data-id");
    drawBilling(id);
    $("#bi-form").addEventListener("submit", async function (e) {
      e.preventDefault(); $("#bi-err").hidden = true;
      const body = formData(e.target);
      if (body.invoice_days_before == null) body.invoice_days_before = 15;
      body.cycle_months = Number(body.cycle_months || 1); body.amount = body.amount || "0";
      try { const r = await api("PUT", "/api/institutes/" + id + "/billing", body); toast("Saved." + (r.round && r.round.invoices_made ? " " + r.round.invoices_made + " invoice made and sent." : "")); await drawBilling(id); }
      catch (err) { $("#bi-err").textContent = err.message; $("#bi-err").hidden = false; }
    });
    $("#bi-new").addEventListener("click", function () {
      const p = bill ? bill.profile : {};
      $("#inv-form").reset(); $("#inv-err").hidden = true;
      $("#inv-lines").innerHTML = lineRow({ description: p.description || "", amount: Number(p.amount) > 0 ? p.amount : "" });
      $("#inv-form").issued_on.value = today();
      $("#inv-dlg").showModal();
    });
    $("#inv-add-line").addEventListener("click", function () { $("#inv-lines").insertAdjacentHTML("beforeend", lineRow({})); });
    $("#inv-lines").addEventListener("click", function (e) { if (e.target.matches("[data-rm-line]") && $$(".inv-line").length > 1) e.target.closest(".inv-line").remove(); });
    $("#inv-form").addEventListener("submit", async function (e) {
      e.preventDefault(); $("#inv-err").hidden = true;
      const f = e.target, body = formData(f);
      body.lines = $$(".inv-line").map(function (r) { return { description: $('[data-l="description"]', r).value.trim(), amount: $('[data-l="amount"]', r).value.trim() || "0" }; });
      try { const r = await api("POST", "/api/institutes/" + id + "/invoices", body); $("#inv-dlg").close(); toast(r.number + " made and sent."); await drawBilling(id); }
      catch (err) { $("#inv-err").textContent = err.message; $("#inv-err").hidden = false; }
    });
    $("#bi-invoices").addEventListener("click", async function (e) {
      const pay = e.target.closest("[data-pay]"), cancel = e.target.closest("[data-cancel]"), undo = e.target.closest("[data-undo]");
      if (pay) {
        payInv = bill.invoices.find(function (i) { return String(i.id) === pay.getAttribute("data-pay"); });
        $("#pay-form").reset(); $("#pay-err").hidden = true;
        $("#pay-for").textContent = payInv.number;
        $("#pay-form").amount.value = payInv.left; $("#pay-form").received_on.value = today();
        $("#pay-hint").textContent = payInv.period_end ? "Paid in full, the licence moves to end on " + day(payInv.period_end) + " (if that is later than now) and is applied at the institute." : "This invoice has no period: the licence does not move.";
        $("#pay-dlg").showModal();
      }
      if (cancel) {
        const why = window.prompt("Why is it cancelled? (kept in the history; the institute sees it as cancelled)");
        if (!why) return;
        try { await api("POST", "/api/invoices/" + cancel.getAttribute("data-cancel") + "/cancel", { reason: why }); toast("Cancelled."); await drawBilling(id); } catch (err) { toast(err.message); }
      }
      if (undo) {
        e.preventDefault();
        if (!window.confirm("Remove this payment? The licence end date is not moved back.")) return;
        try { await api("POST", "/api/payments/" + undo.getAttribute("data-undo") + "/undo"); toast("Payment removed."); await drawBilling(id); } catch (err) { toast(err.message); }
      }
    });
    $("#pay-form").addEventListener("submit", async function (e) {
      e.preventDefault(); $("#pay-err").hidden = true;
      try {
        const r = await api("POST", "/api/invoices/" + payInv.id + "/payments", formData(e.target));
        $("#pay-dlg").close();
        const L = r.licence;
        toast("Recorded." + (L && L.moved ? (L.sent ? " Licence now ends " + day(L.expires_on) + ", applied at the institute." : " Licence now ends " + day(L.expires_on) + ". " + (L.error || "")) : ""));
        await drawBilling(id); await institute();
      } catch (err) { $("#pay-err").textContent = err.message; $("#pay-err").hidden = false; }
    });
  }

  async function drawOwes() {
    const d = await api("GET", "/api/billing");
    cur = d.currency || "Rs";
    const t = d.totals;
    $("#bl-tiles").innerHTML =
      '<div class="tile ' + (Number(t.overdue) > 0 ? "bad" : "") + '"><b>' + esc(amt(t.overdue)) + "</b><span>overdue</span></div>" +
      '<div class="tile"><b>' + esc(amt(t.left)) + "</b><span>still to be paid (" + t.owing + " institute" + (t.owing === 1 ? "" : "s") + ")</span></div>" +
      '<div class="tile good"><b>' + esc(amt(t.received_this_month)) + "</b><span>received this month</span></div>";
    $("#bl-empty").hidden = !!d.institutes.length;
    $("#bl-body").innerHTML = d.institutes.map(function (r) {
      return '<tr class="link" data-href="/institutes/' + r.id + '#billing"><td><b>' + esc(r.name) + "</b><small>" + esc(r.slug) + "</small></td>" +
        "<td>" + (r.cycle ? esc(amt(r.amount)) + "<small>" + esc(r.cycle) + (r.next_period_start ? " · next from " + esc(day(r.next_period_start)) : "") + "</small>" : '<span class="pill none">Not set</span>') + "</td>" +
        "<td>" + (r.invoices.map(function (i) { return esc(i.number) + " " + stPill(i.state); }).join("<br>") || '<span class="muted">—</span>') + "</td>" +
        '<td class="num"><b>' + esc(amt(r.left)) + "</b></td>" +
        "<td>" + (r.overdue ? '<span class="pill bad">' + esc(amt(r.overdue_left)) + "</span><small>" + r.days_overdue + " days</small>" : '<span class="pill ok">None</span>') + "</td>" +
        "<td>" + (r.expires_on ? esc(day(r.expires_on)) : '<span class="muted">no end date</span>') + "</td></tr>";
    }).join("");
    $("#bl-pays").innerHTML = d.recent_payments.map(function (p) {
      return "<li><b>" + esc(amt(p.amount)) + "</b> " + esc(p.institute) + " · " + esc(p.number) + "<small>" + esc(day(p.received_on)) + " · " + esc(p.method) + (p.reference ? " · " + esc(p.reference) : "") + "</small></li>";
    }).join("") || '<li class="muted">Nothing recorded yet.</li>';
    fill($("#co-form"), d.company);
  }
  if (page === "billing") {
    drawOwes();
    $("#bl-body").addEventListener("click", function (e) { const tr = e.target.closest("tr[data-href]"); if (tr) location.href = tr.getAttribute("data-href"); });
    $("#co-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      const body = formData(e.target); Object.keys(body).forEach(function (k) { if (body[k] == null) body[k] = ""; });
      try { await api("PUT", "/api/billing/company", body); toast("Saved. New and open invoices show it."); await drawOwes(); } catch (err) { toast(err.message); }
    });
  }

  // ================================================================ updates
  const UST = { UPDATED: ["ok", "Updated"], UPDATING: ["warn", "Updating"], ROLLED_BACK: ["warn", "Put back"], FAILED: ["bad", "Failed"] };
  function uPill(s) { const x = UST[s] || ["none", s || "—"]; return '<span class="pill ' + x[0] + '">' + esc(x[1]) + "</span>"; }
  let upd = null;
  async function drawUpdates() {
    upd = await api("GET", "/api/updates");
    $("#up-notready").hidden = upd.ready;
    if (!upd.ready) { $("#up-notready").textContent = "Safe updates are not set up on this server yet. On the server run: sudo bash /opt/vist-lms/scripts/server/sites.sh console-restart"; return; }
    const p = upd.pending;
    $("#up-pending").hidden = !p;
    if (p) {
      $("#up-title").textContent = "Version " + (p.version || p.IMAGE) + " · " + p.stage_text;
      $("#up-sub").textContent = (p.IMAGE || "") + (p.COMMIT ? " · commit " + p.COMMIT : "") + " · " + day(p.AT) + " (" + ago(p.AT) + ")" + (p.DETAIL ? " · " + p.DETAIL : "");
      $("#up-approve").hidden = p.STAGE !== "WAITING";
      $("#up-notes").innerHTML = upd.notes.length ? "<h3>What changes" + (upd.notes_from ? " since " + esc(upd.notes_from) : "") + "</h3>" + upd.notes.map(function (n) {
        return '<div class="note-ver"><b>' + esc(n.version) + " · " + esc(n.title || "") + '</b><p class="muted small">' + esc(n.summary || "") + '</p><ul class="notes">' +
          (n.changes || []).map(function (c) { return "<li>" + esc(c.for ? c.for + ": " : "") + esc(c.text) + "</li>"; }).join("") + "</ul></div>";
      }).join("") : '<p class="muted small">Everyone already runs this version.</p>';
    }
    $("#up-body").innerHTML = upd.institutes.map(function (r) {
      const acts = [];
      if (r.prev_image) acts.push('<button type="button" class="ghost danger small" data-u="rollback" data-n="' + esc(r.name) + '">Back to ' + esc(r.prev_version || r.prev_image) + "</button>");
      if (r.hold) acts.push('<button type="button" class="ghost small" data-u="release" data-n="' + esc(r.name) + '">Release</button>');
      else acts.push('<button type="button" class="ghost small" data-u="hold" data-n="' + esc(r.name) + '">Hold</button>');
      if (p && p.IMAGE && !r.on_pending && !r.hold && p.STAGE !== "ROLLING") acts.push('<button type="button" class="primary small" data-u="update" data-n="' + esc(r.name) + '">Update to ' + esc(p.version || "new") + "</button>");
      return "<tr><td><b>" + (r.institute_id ? '<a href="/institutes/' + r.institute_id + '">' + esc(r.title) + "</a>" : esc(r.title)) + "</b><small>" + esc(r.name) + "</small></td>" +
        "<td>" + esc(r.version || "—") + (r.on_pending ? ' <span class="pill ok">newest</span>' : "") + "<small>" + esc(r.image || "") + "</small></td>" +
        "<td>" + uPill(r.status) + "<small>" + (r.at ? esc(ago(r.at)) : "") + (r.detail && r.status !== "UPDATED" ? " · " + esc(r.detail) : "") + "</small></td>" +
        "<td>" + (r.hold ? '<span class="pill warn">On hold</span><small>' + esc(r.hold.reason || "") + "</small>" : '<span class="muted">—</span>') + "</td>" +
        '<td><div class="row-btns">' + acts.join("") + "</div></td></tr>";
    }).join("") || '<tr><td colspan="5" class="muted">Nothing deployed with safe updates yet: the next deploy fills this in.</td></tr>';
    $("#up-reqs").innerHTML = upd.requests.map(function (q) {
      const tone = q.result === "OK" ? "ok" : q.result === "FAILED" || q.result === "REFUSED" ? "bad" : "warn";
      return "<li>" + esc(q.action) + (q.name ? " " + esc(q.name) : "") + ' <span class="pill ' + tone + '">' + esc(q.result) + "</span><small>" + (q.at ? esc(ago(q.at)) + " · " : "") + esc(q.detail || "") + "</small></li>";
    }).join("") || '<li class="muted">None yet.</li>';
    $("#up-log").innerHTML = upd.log.map(function (l) {
      return "<li>" + esc(l.name === "-" ? "Update" : l.name) + " " + uPill(l.status) + (l.version ? " " + esc(l.version) : "") + "<small>" + esc(ago(l.at)) + (l.detail ? " · " + esc(l.detail) : "") + "</small></li>";
    }).join("") || '<li class="muted">Nothing yet.</li>';
  }
  if (page === "updates") {
    drawUpdates();
    setInterval(drawUpdates, 20000);
    $("#up-reload").addEventListener("click", drawUpdates);
    $("#up-approve").addEventListener("click", async function (e) {
      const p = upd.pending;
      if (!window.confirm("Roll version " + (p.version || p.IMAGE) + " out to every institute (except those on hold)? Each is backed up first and put back by itself if it fails its checks.")) return;
      e.target.disabled = true;
      try { const r = await api("POST", "/api/updates/approve", { image: p.IMAGE }); toast(r.note); await drawUpdates(); } catch (err) { toast(err.message); }
      e.target.disabled = false;
    });
    $("#up-body").addEventListener("click", async function (e) {
      const b = e.target.closest("[data-u]"); if (!b) return;
      const act = b.getAttribute("data-u"), n = b.getAttribute("data-n"), body = {};
      if (act === "rollback") { const t = window.prompt("Put " + n + " back on its previous version? The database is kept. Type " + n + " to confirm."); if (!t) return; body.confirm = t.trim(); }
      if (act === "hold") { const t = window.prompt("Keep " + n + " on its current version until you release it. Why? (e.g. exams until 15 December)"); if (!t) return; body.reason = t.trim(); }
      if (act === "update") { if (!window.confirm("Update " + n + " to version " + (upd.pending.version || upd.pending.IMAGE) + " now?")) return; body.image = upd.pending.IMAGE; }
      b.disabled = true;
      try { const r = await api("POST", "/api/updates/" + encodeURIComponent(n) + "/" + act, body); toast(r.note); await drawUpdates(); } catch (err) { toast(err.message); }
      b.disabled = false;
    });
  }

  // ================================================================ plans
  async function drawPlans() {
    const d = await api("GET", "/api/plans");
    catalog = d.modules;
    $("#pl-list").innerHTML = d.plans.map(function (p) { return planCard(p); }).join("");
  }
  function planCard(p) {
    return '<section class="card" data-plan="' + esc(p.code) + '"><form class="stack">' +
      '<div class="cols"><label>Name<input name="name" value="' + esc(p.name) + '" required maxlength="60" /></label>' +
      '<label>Code<input name="code" value="' + esc(p.code) + '"' + (p.institutes != null ? " readonly" : "") + ' required pattern="[a-z][a-z0-9_-]{1,29}" /></label></div>' +
      '<label>Price note<input name="price_note" value="' + esc(p.price_note || "") + '" maxlength="200" /></label>' +
      '<fieldset><legend>Modules</legend><div class="mods">' + catalog.map(function (m) {
        return '<label class="check"><input type="checkbox" data-mod="' + esc(m.key) + '"' + ((p.modules || []).indexOf(m.key) !== -1 ? " checked" : "") + " /><span>" + esc(m.label) + "<small>" + esc(m.about) + "</small></span></label>";
      }).join("") + "</div></fieldset>" +
      '<div class="row-end"><span class="muted small">' + (p.institutes ? p.institutes + " institute" + (p.institutes === 1 ? "" : "s") + " on this plan" : "No institute on it") + "</span>" +
      (p.institutes ? "" : '<button type="button" class="ghost danger" data-del>Delete</button>') + '<button type="submit" class="primary">Save</button></div></form></section>';
  }
  if (page === "plans") {
    drawPlans();
    $("#pl-new").addEventListener("click", function () { $("#pl-list").insertAdjacentHTML("afterbegin", planCard({ code: "", name: "", modules: [], price_note: "", institutes: null })); });
    $("#pl-list").addEventListener("submit", async function (e) {
      e.preventDefault();
      const f = e.target, code = f.code.value.trim();
      const body = { code: code, name: f.name.value.trim(), price_note: f.price_note.value.trim() || null, modules: $$("input[data-mod]:checked", f).map(function (x) { return x.getAttribute("data-mod"); }) };
      try { const r = await api("PUT", "/api/plans/" + encodeURIComponent(code), body); toast("Saved" + (r.institutes_updated ? " and applied to " + r.institutes_updated + " institute(s)" : "") + "." + (r.failed.length ? " Not reached: " + r.failed.join("; ") : "")); await drawPlans(); }
      catch (err) { toast(err.message); }
    });
    $("#pl-list").addEventListener("click", async function (e) {
      if (!e.target.matches("[data-del]")) return;
      const code = e.target.closest("[data-plan]").getAttribute("data-plan");
      if (!window.confirm("Delete the plan " + code + "?")) return;
      try { await api("DELETE", "/api/plans/" + encodeURIComponent(code)); await drawPlans(); } catch (err) { toast(err.message); }
    });
  }

  // ================================================================ alerts
  async function drawAlerts() {
    const d = await api("GET", "/api/alerts");
    fill($("#al-email"), d.settings.email);
    fill($("#al-wa"), d.settings.whatsapp);
    if (d.settings.email.password_set) $("#al-email").password.placeholder = "saved; leave empty to keep";
    if (d.settings.whatsapp.meta_token_set) $("#al-wa").meta_token.placeholder = "saved; leave empty to keep";
    waMode();
    $("#al-issues").innerHTML = d.issues.map(function (i) {
      return "<tr><td>" + esc(i.institute || "—") + "</td><td>" + esc(i.message) + "</td><td>" + esc(ago(i.first_seen)) + "</td><td>" + (i.notified_at ? esc(ago(i.notified_at)) : "—") + "</td><td>" + (i.resolved_at ? '<span class="pill ok">' + esc(ago(i.resolved_at)) + "</span>" : '<span class="pill bad">Open</span>') + "</td></tr>";
    }).join("") || '<tr><td colspan="5" class="muted">No problems recorded.</td></tr>';
    $("#al-sent").innerHTML = d.sent.map(function (s) { return "<li>" + esc(s.detail) + "<small>" + esc(ago(s.at)) + "</small></li>"; }).join("") || '<li class="muted">Nothing sent yet.</li>';
    $("#al-logins").innerHTML = d.logins.map(function (s) { return "<li>" + (s.action === "login" ? "Signed in" : '<span class="pill bad">Failed</span>') + "<small>" + esc(ago(s.at)) + " · " + esc(s.detail) + "</small></li>"; }).join("");
  }
  function waMode() { const m = $("#al-wa").mode.value; $$("[data-wa]").forEach(function (x) { x.hidden = x.getAttribute("data-wa") !== m; }); }
  if (page === "alerts") {
    drawAlerts();
    $("#al-wa").mode.addEventListener("change", waMode);
    [["#al-email", "email"], ["#al-wa", "whatsapp"]].forEach(function (pair) {
      $(pair[0]).addEventListener("submit", async function (e) {
        e.preventDefault();
        const body = {}; body[pair[1]] = formData(e.target);
        try { await api("PUT", "/api/alerts", body); toast("Saved."); await drawAlerts(); } catch (err) { toast(err.message); }
      });
    });
    $("#al-test").addEventListener("click", async function () { try { const r = await api("POST", "/api/alerts/test"); toast(r.result.join(" · ")); await drawAlerts(); } catch (err) { toast(err.message); } });
  }
})();
