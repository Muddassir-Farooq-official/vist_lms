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
      const ed = i.edition === "school" ? ' <span class="pill info">School &amp; College</span>' : i.edition === "university" ? ' <span class="pill none">University</span>' : "";
      return '<tr class="link" data-href="/institutes/' + i.id + '"><td><b>' + esc(i.name) + "</b>" + ed + "<small>" + esc(i.slug) + (i.public_url ? " · " + esc(i.public_url.replace(/^https?:\/\//, "")) : "") + "</small></td>" +
        "<td>" + (i.up ? '<span class="pill ok">Up</span><small>' + esc(i.latency_ms) + " ms</small>" : '<span class="pill bad">Down</span><small>' + esc(ago(i.checked_at)) + "</small>") + "</td>" +
        "<td>" + esc(i.version || "—") + "</td><td class=\"num\">" + esc(c.students == null ? "—" : c.students) + '</td><td class="num">' + esc(c.staff == null ? "—" : c.staff) + "</td>" +
        "<td>" + backupCell(i.last_backup, i.last_backup_failed) + "</td>" +
        "<td>" + (i.verify_ok === false ? '<span class="pill bad">Failed</span>' : i.last_verify ? '<span class="pill ok">' + esc(ago(i.last_verify)) + "</span>" : '<span class="pill warn">None yet</span>') + "</td>" +
        "<td>" + setupCell(i.setup) + "</td>" +
        "<td>" + esc(i.plan) + "<small>" + i.modules_on + " of " + i.modules_total + " modules</small></td>" +
        "<td>" + licPill(i.licence_state, i.read_only) + "<small>" + (i.expires_on ? "ends " + esc(day(i.expires_on)) : "no end date") + (i.licence_synced === false ? " · not applied yet" : "") + "</small></td>" +
        "<td>" + (i.problems.length ? '<ul class="probs">' + i.problems.slice(0, 3).map(function (p) { return "<li>" + esc(p.message) + "</li>"; }).join("") + (i.problems.length > 3 ? "<li>… " + (i.problems.length - 3) + " more</li>" : "") + "</ul>" : '<span class="pill ok">All good</span>') + "</td></tr>";
    }).join("");
  }
  function setupCell(su) {
    if (!su || !su.total) return '<span class="muted">—</span>';
    const pct = Math.round(su.done / su.total * 100);
    return '<span class="pill ' + (pct === 100 ? "ok" : pct >= 50 ? "warn" : "bad") + '">' + pct + "%</span><small>" + su.done + " of " + su.total + " steps</small>";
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
    let srvT = null;
    async function drawSrv() {
      try {
        const r = await api("GET", "/api/server-portals");
        $("#srv-body").innerHTML = r.portals.map(function (p) {
          const btn = p.linked ? '<a class="ghost btn small" href="/institutes/' + p.institute_id + '">Linked ✓</a>'
            : p.linking ? '<span class="pill warn">Linking… (within a minute)</span>'
            : '<button type="button" class="primary small" data-link="' + esc(p.name) + '">Link</button>';
          return "<tr><td><b>" + esc(p.title) + "</b><small>" + esc(p.name) + (p.demo ? " · demo" : "") + (p.enabled ? "" : " · switched off") + "</small></td>" +
            "<td>" + esc(p.domain || "—") + "</td><td>" + btn + "</td></tr>";
        }).join("") || '<tr><td colspan="3" class="muted">' + (r.ready ? "No portals listed yet: the server lists them every minute." : "The server's list is not here yet (it appears within a minute after the next deploy).") + "</td></tr>";
        if (r.added && r.added.length) { toast("Added: " + r.added.join(", ")); overview(); }
        clearTimeout(srvT);
        if ($("#srv-dlg").open && r.portals.some(function (p) { return p.linking; })) srvT = setTimeout(drawSrv, 10000);
      } catch (err) { $("#srv-err").textContent = err.message; $("#srv-err").hidden = false; }
    }
    $("#ov-srv").addEventListener("click", function () { $("#srv-err").hidden = true; $("#srv-dlg").showModal(); drawSrv(); });
    $("#srv-body").addEventListener("click", async function (e) {
      const b = e.target.closest("[data-link]"); if (!b) return;
      b.disabled = true;
      try { await api("POST", "/api/server-portals/" + encodeURIComponent(b.getAttribute("data-link")) + "/link"); await drawSrv(); }
      catch (err) { $("#srv-err").textContent = err.message; $("#srv-err").hidden = false; b.disabled = false; }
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
    if ($("#sa-vertex")) {                       // the server's own institute: the hard switch-off is refused; Close the portal works
      const vertex = inst.slug === "vertex";
      $("#sa-vertex").hidden = !vertex; $("#sa-off").hidden = vertex; $("#sa-on").hidden = vertex;
    }
    const s = d.summary, st = d.status || {}, c = s.counts || {};
    document.title = inst.name + " · Owner console";
    const su = s.setup;
    if ($("#in-setup")) $("#in-setup").innerHTML = !su ? '<p class="muted small">Not reported yet (the institute reports it with its next check).</p>' :
      '<p class="muted small">' + su.done + " of " + su.total + " steps done (" + Math.round(su.done / su.total * 100) + "%). Their administrators see the same list on their dashboard, with a link to each step.</p>" +
      '<ul class="list">' + su.steps.map(function (x) { return "<li>" + (x.done ? '<span class="pill ok">Done</span> ' : '<span class="pill warn">To do</span> ') + "<b>" + esc(x.title) + "</b>" + (x.done ? "" : "<small>" + esc(x.text) + "</small>") + "</li>"; }).join("") + "</ul>";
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
        // the portal was closed (perhaps for this very invoice): offer to reopen it now, so it isn't forgotten
        if (r.portal_closed === true && window.confirm("Payment recorded. This institute's portal is closed" +
            (r.still_overdue ? " and " + r.still_overdue + " invoice" + (r.still_overdue === 1 ? " is" : "s are") + " still overdue" : "") + ". Reopen the portal now?")) {
          const nm = ($("#in-name") || {}).textContent || "The institute";
          if (await reopenPortal(id, nm)) await drawClosure(id);
        }
      } catch (err) { $("#pay-err").textContent = err.message; $("#pay-err").hidden = false; }
    });
  }

  // Portal open / closed, from each institute's latest status (every 5 minutes, and at once after a change here)
  let owesRows = [];
  function portalCell(r) {
    if (r.portal_closed === true) return '<span class="pill bad">Closed</span> <button type="button" class="ghost small" data-reopen="' + r.id + '">Reopen</button>';
    if (r.portal_closed === false) return '<span class="pill ok">Open</span>' + (r.overdue ? ' <button type="button" class="ghost danger small" data-np="' + r.id + '">Close for non-payment</button>' : "");
    return '<span class="pill none" title="Not known yet: the institute has not reported it (it may need the latest update)">—</span>';
  }
  async function reopenPortal(instId, name) {
    try { await api("PUT", "/api/institutes/" + instId + "/closure", { closed: false }); toast(name + " is open again. Everyone can use it within a few seconds."); return true; }
    catch (err) { toast(err.message); return false; }
  }
  let npRow = null;
  function openNonPayment(r) {
    npRow = r;
    const f = $("#np-form");
    const overdue = r.invoices.filter(function (i) { return i.state === "OVERDUE"; });
    const nums = overdue.map(function (i) { return i.number; }).join(", ");
    $("#np-for").textContent = r.name + " · " + amt(r.overdue_left) + " overdue (" + nums + "), " + r.days_overdue + " days.";
    f.elements.title.value = "Portal paused";
    f.elements.message.value = "Services are paused because " + (overdue.length === 1 ? "invoice " : "invoices ") + nums + " (" + amt(r.overdue_left) + ") " +
      (overdue.length === 1 ? "is" : "are") + " overdue. Please contact the administration to restore access. Nothing has been lost.";
    f.elements.admins_may_enter.checked = true;
    $("#np-err").hidden = true;
    $("#np-dlg").showModal();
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
        "<td>" + (r.expires_on ? esc(day(r.expires_on)) : '<span class="muted">no end date</span>') + "</td>" +
        "<td>" + portalCell(r) + "</td></tr>";
    }).join("");
    owesRows = d.institutes;
    $("#bl-pays").innerHTML = d.recent_payments.map(function (p) {
      return "<li><b>" + esc(amt(p.amount)) + "</b> " + esc(p.institute) + " · " + esc(p.number) + "<small>" + esc(day(p.received_on)) + " · " + esc(p.method) + (p.reference ? " · " + esc(p.reference) : "") + "</small></li>";
    }).join("") || '<li class="muted">Nothing recorded yet.</li>';
    fill($("#co-form"), d.company);
    $("#co-logo").hidden = !d.logo; if (d.logo) $("#co-logo").src = d.logo;
    $("#co-logo-rm").hidden = !d.logo;
  }
  if (page === "billing") {
    drawOwes();
    $("#co-logo-file").addEventListener("change", function (e) {
      const f = e.target.files[0]; if (!f) return;
      if (f.size > 300000) { toast("Use a picture under 300 KB."); e.target.value = ""; return; }
      const rd = new FileReader();
      rd.onload = async function () {
        try { await api("PUT", "/api/billing/logo", { data_url: rd.result }); toast("Logo saved."); await drawOwes(); } catch (err) { toast(err.message); }
        e.target.value = "";
      };
      rd.readAsDataURL(f);
    });
    $("#co-logo-rm").addEventListener("click", async function () {
      if (!window.confirm("Remove the logo?")) return;
      try { await api("PUT", "/api/billing/logo", { data_url: null }); toast("Logo removed."); await drawOwes(); } catch (err) { toast(err.message); }
    });
    $("#bl-body").addEventListener("click", async function (e) {
      const np = e.target.closest("[data-np]"), ro = e.target.closest("[data-reopen]");
      const row = function (b, a) { return owesRows.find(function (r) { return String(r.id) === b.getAttribute(a); }); };
      if (np) { e.stopPropagation(); openNonPayment(row(np, "data-np")); return; }
      if (ro) {
        e.stopPropagation();
        const r = row(ro, "data-reopen");
        if (!window.confirm("Reopen " + r.name + "'s portal now?")) return;
        if (await reopenPortal(r.id, r.name)) await drawOwes();
        return;
      }
      const tr = e.target.closest("tr[data-href]"); if (tr) location.href = tr.getAttribute("data-href");
    });
    $("#np-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      const f = e.target;
      $("#np-err").hidden = true; $("#np-go").disabled = true;
      try {
        await api("PUT", "/api/institutes/" + npRow.id + "/closure", { closed: true, title: f.elements.title.value.trim(), message: f.elements.message.value.trim(),
          admins_may_enter: f.elements.admins_may_enter.checked });
        $("#np-dlg").close();
        toast(npRow.name + " is closed. It reopens when you choose: here, or after you record the payment.");
        await drawOwes();
      } catch (err) { $("#np-err").textContent = err.message; $("#np-err").hidden = false; }
      $("#np-go").disabled = false;
    });
    $("#co-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      const body = formData(e.target); Object.keys(body).forEach(function (k) { if (body[k] == null) body[k] = ""; });
      try { await api("PUT", "/api/billing/company", body); toast("Saved. New and open invoices show it."); await drawOwes(); } catch (err) { toast(err.message); }
    });
  }

  // ================================================================ control (one institute)
  async function drawControl(id) {
    try {
      const a = await api("GET", "/api/institutes/" + id + "/admins");
      $("#pw-user").innerHTML = a.admins.map(function (u) {
        return '<option value="' + esc(u.username) + '">' + esc(u.username) + (u.active ? "" : " (switched off)") + (u.two_step ? " · code app on" : "") +
          (u.last_login_at ? " · last in " + esc(ago(u.last_login_at)) : " · never signed in") + "</option>";
      }).join("");
    } catch (e) { $("#pw-user").innerHTML = '<option value="">' + esc(e.message) + "</option>"; }
    if ($("#tf-user")) $("#tf-user").innerHTML = $("#pw-user").innerHTML;
    drawMessages(id); drawPackage(id); drawDesigns(id); drawBot(id); drawClosure(id); drawEdition(id);
  }
  async function drawEdition(id) {
    const box = $("#ed-box"); if (!box) return;
    try {
      const r = await api("GET", "/api/institutes/" + id + "/edition");
      const names = (await api("GET", "/api/products")).names;
      box.classList.remove("muted");
      const now = r.kind ? (r.kind === "school" ? "School & College" : "University") + (r.product ? " (" + r.product + ")" : "") : "Not chosen yet";
      box.innerHTML = "<p>Runs: <b>" + esc(now) + "</b></p>" +
        '<label class="cols"><span>Product</span><select id="ed-kind"><option value="university"' + (r.kind === "university" ? " selected" : "") + ">University" +
        (names.university ? " (" + esc(names.university) + ")" : "") + '</option><option value="school"' + (r.kind === "school" ? " selected" : "") + ">School &amp; College" +
        (names.school ? " (" + esc(names.school) + ")" : "") + "</option></select></label>" +
        '<div class="row-end"><button type="button" class="ghost" id="ed-save">Save</button></div>';
      $("#ed-save").addEventListener("click", async function () {
        const kind = $("#ed-kind").value;
        if (kind === r.kind) return toast("No change.");
        const what = kind === "school" ? "the School & College edition: classes and sections, school words in the menus, roll call and report cards"
          : "the University edition: programs, semesters, courses and GPA results";
        if (!window.confirm("Switch this institute to " + what + "?" + (r.kind ? " Its records stay, but its menus and pages change at once." : ""))) return;
        try { await api("PUT", "/api/institutes/" + id + "/edition", { kind: kind }); toast("Saved. The institute's portal uses it within a minute."); drawEdition(id); }
        catch (err) { toast(err.message); }
      });
    } catch (e) { box.textContent = e.message; }
  }
  async function drawClosure(id) {
    const st = $("#cl-state"), f = $("#cl-form"), open = $("#cl-open");
    try {
      const r = await api("GET", "/api/institutes/" + id + "/closure");
      st.classList.remove("muted");
      if (r.closed) {
        st.innerHTML = '<p class="alert bad"><b>Closed' + (r.since ? " since " + esc(ago(r.since)) : "") + ".</b> " + esc(r.title || "This portal is closed for now") +
          (r.message ? " — " + esc(r.message) : "") + (r.admins_may_enter ? " (administrators can still sign in)" : "") + "</p>";
      } else st.innerHTML = '<p class="muted">Open: everyone can use it.</p>';
      f.hidden = r.closed; open.hidden = !r.closed;
      if (!r.closed && r.title) { f.elements.title.value = r.title; f.elements.message.value = r.message; }
    } catch (e) { st.textContent = e.message; }
  }
  async function drawBot(id) {
    const box = $("#bot-box"); if (!box) return;
    try {
      const r = await api("GET", "/api/institutes/" + id + "/admission-bot");
      box.classList.remove("muted");
      const state = r.enabled ? (r.live ? "On and working." : "Allowed, but the institute has switched it off.") : "Off for this institute.";
      box.innerHTML = '<label class="cols"><span>Allow the admission bot</span><select id="bot-on">' +
        '<option value="0"' + (r.enabled ? "" : " selected") + ">Off</option>" +
        '<option value="1"' + (r.enabled ? " selected" : "") + ">On</option></select></label>" +
        '<p class="muted small">' + esc(state) + " Applications so far: " + esc(String(r.applications)) + ", call-backs: " + esc(String(r.callbacks)) + ".</p>";
    } catch (e) { box.textContent = e.message; }
  }
  async function drawDesigns(id) {
    const box = $("#ds-box"); if (!box) return;
    try {
      const r = await api("GET", "/api/institutes/" + id + "/designs");
      box.classList.remove("muted");
      box.innerHTML = r.designs.map(function (d) {
        return '<label class="cols"><span>' + esc(d.label) + '</span><select data-design="' + esc(d.key) + '">' +
          '<option value="classic"' + (d.value === "classic" ? " selected" : "") + ">Classic</option>" +
          '<option value="new"' + (d.value === "new" ? " selected" : "") + ">New</option></select></label>";
      }).join("");
    } catch (e) { box.textContent = e.message; }
  }
  async function drawMessages(id) {
    try {
      const m = await api("GET", "/api/institutes/" + id + "/messages");
      $("#msg-list").innerHTML = m.messages.map(function (x) {
        return "<li>" + (x.showing ? '<span class="pill ok">Showing</span> ' : '<span class="pill none">Ended</span> ') + esc(x.message) +
          "<small>" + (x.audience === "EVERYONE" ? "everyone" : "administrators") + " · until " + esc(day(x.ends_at)) +
          (x.showing ? ' · <a href="#" data-unmsg="' + esc(x.id) + '">take it down</a>' : "") + "</small></li>";
      }).join("") || '<li class="muted">No messages sent yet.</li>';
    } catch (e) { $("#msg-list").innerHTML = '<li class="muted">' + esc(e.message) + "</li>"; }
  }
  let pkPoll = null;
  async function drawPackage(id) {
    const r = await api("GET", "/api/institutes/" + id + "/package");
    const p = r.package, st = $("#pk-state");
    $("#pk-get").hidden = $("#pk-code").hidden = !(p && p.ready);
    if (!p) { st.textContent = "No package prepared yet."; return; }
    if (p.ready) st.innerHTML = '<span class="pill ok">Ready</span> ' + esc(p.file_name) + " · " + esc(bytes(p.file_bytes)) + " · until " + esc(new Date(p.expires_at).toLocaleTimeString()) + (p.downloaded_at ? " · downloaded" : "");
    else if (p.status === "PENDING" || p.status === "RUNNING") st.innerHTML = '<span class="pill warn">' + (p.status === "PENDING" ? "Waiting for the server" : "Being made") + "</span> asked " + esc(ago(p.created_at));
    else if (p.status === "FAILED") st.innerHTML = '<span class="pill bad">Failed</span> ' + esc(p.detail || "");
    else st.innerHTML = '<span class="pill none">Expired</span> prepare a new one';
    clearTimeout(pkPoll);
    if (p.status === "PENDING" || p.status === "RUNNING") pkPoll = setTimeout(function () { drawPackage(id); }, 15000);
  }
  function drawActivity(a) {
    const c = a.counts;
    $("#ac-box").innerHTML =
      '<p><b>' + c.signed_in_24h + "</b> signed in today · <b>" + c.signed_in_7d + "</b> this week · " + c.active_users + " active accounts · " +
      '<b class="' + (c.failed_24h > 20 ? "bad-t" : "") + '">' + c.failed_24h + "</b> failed sign-ins today (" + c.failed_7d + " this week)</p>" +
      (a.failed_by_username_24h.length ? "<p>Most failed today: " + a.failed_by_username_24h.map(function (f) { return esc(f.username) + " (" + f.count + ")"; }).join(", ") + "</p>" : "") +
      '<details open><summary>Latest sign-ins</summary><table class="grid mini-table"><tbody>' + a.sign_ins.slice(0, 20).map(function (x) {
        return "<tr><td>" + esc(ago(x.at)) + "</td><td>" + esc(x.username) + "</td><td>" + (x.ok ? '<span class="pill ok">OK</span>' : '<span class="pill bad">Wrong</span>') + "</td><td>" + esc(x.ip || "") + "</td></tr>";
      }).join("") + "</tbody></table></details>" +
      '<details><summary>Latest activity</summary><table class="grid mini-table"><tbody>' + a.activity.map(function (x) {
        return "<tr><td>" + esc(ago(x.at)) + "</td><td>" + esc(x.who) + "</td><td>" + esc(x.action) + "</td></tr>";
      }).join("") + "</tbody></table></details>";
  }
  if (page === "institute") {
    const id = document.body.getAttribute("data-id");
    drawControl(id);
    $("#pw-form").addEventListener("submit", async function (e) {
      e.preventDefault(); $("#pw-err").hidden = true;
      const b = formData(e.target);
      try { const r = await api("PUT", "/api/institutes/" + id + "/admin-password", b); e.target.reset(); toast("New password set for " + r.username + "."); drawControl(id); }
      catch (err) { $("#pw-err").textContent = err.message; $("#pw-err").hidden = false; }
    });
    $("#tf-form").addEventListener("submit", async function (e) {
      e.preventDefault(); $("#tf-err").hidden = true;
      const b = formData(e.target);
      if (!confirm("Switch off the sign-in code app for " + b.username + "? They will scan a new QR code at their next sign-in.")) return;
      try {
        const r = await api("POST", "/api/institutes/" + id + "/admin-two-step-reset", b); e.target.reset();
        toast("Done. " + r.username + " sets up the code app again at their next sign-in" + (r.was_on ? "." : " (it was not on)."));
        drawControl(id);
      } catch (err) { $("#tf-err").textContent = err.message; $("#tf-err").hidden = false; }
    });
    $("#msg-form").addEventListener("submit", async function (e) {
      e.preventDefault(); $("#msg-err").hidden = true;
      const b = formData(e.target); b.days = Number(b.days);
      try { const r = await api("POST", "/api/institutes/" + id + "/messages", b); e.target.reset(); toast("Sent." + (r.told ? " " + r.told + " administrator(s) notified." : "")); drawMessages(id); }
      catch (err) { $("#msg-err").textContent = err.message; $("#msg-err").hidden = false; }
    });
    $("#msg-list").addEventListener("click", async function (e) {
      const a = e.target.closest("[data-unmsg]"); if (!a) return; e.preventDefault();
      try { await api("DELETE", "/api/institutes/" + id + "/messages/" + a.getAttribute("data-unmsg")); toast("Taken down."); drawMessages(id); } catch (err) { toast(err.message); }
    });
    $("#cl-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      const f = e.target, slug = inst ? inst.slug : "";
      $("#cl-err").hidden = true;
      if (!f.elements.message.value.trim()) { $("#cl-err").textContent = "Write the message people will see."; $("#cl-err").hidden = false; return; }
      const t = window.prompt("Close " + slug + "? Everyone sees your message instead of the portal until you reopen it. Type " + slug + " to confirm.");
      if (!t || t.trim() !== slug) return;
      try {
        await api("PUT", "/api/institutes/" + id + "/closure", { closed: true, title: f.elements.title.value.trim(), message: f.elements.message.value.trim(),
          admins_may_enter: f.elements.admins_may_enter.checked });
        toast("Closed. People see your message within a few seconds.");
      } catch (err) { $("#cl-err").textContent = err.message; $("#cl-err").hidden = false; }
      drawClosure(id);
    });
    $("#cl-open").addEventListener("click", async function (e) {
      e.target.disabled = true;
      try { await api("PUT", "/api/institutes/" + id + "/closure", { closed: false }); toast("Open again. Everyone can use it within a few seconds."); }
      catch (err) { $("#cl-err").textContent = err.message; $("#cl-err").hidden = false; }
      e.target.disabled = false; drawClosure(id);
    });
    $("#bot-box").addEventListener("change", async function (e) {
      if (!e.target || e.target.id !== "bot-on") return;
      e.target.disabled = true;
      try { await api("PUT", "/api/institutes/" + id + "/admission-bot", { enabled: e.target.value === "1" }); toast("Saved."); }
      catch (err) { toast(err.message); }
      drawBot(id);
    });
    $("#ds-box").addEventListener("change", async function (e) {
      const sel = e.target.closest("[data-design]"); if (!sel) return;
      sel.disabled = true;
      try { await api("PUT", "/api/institutes/" + id + "/designs", { key: sel.getAttribute("data-design"), value: sel.value }); toast("Saved. People see it within a minute."); }
      catch (err) { toast(err.message); }
      drawDesigns(id);
    });
    $("#ac-load").addEventListener("click", async function () {
      $("#ac-box").textContent = "Loading…";
      try { drawActivity(await api("GET", "/api/institutes/" + id + "/activity")); } catch (err) { $("#ac-box").textContent = err.message; }
    });
    $("#pk-ask").addEventListener("click", async function () {
      $("#pk-err").hidden = true;
      try { const r = await api("POST", "/api/institutes/" + id + "/package"); toast(r.already ? "Already being prepared." : "Asked. The server starts within a minute."); drawPackage(id); }
      catch (err) { $("#pk-err").textContent = err.message; $("#pk-err").hidden = false; }
    });
    $("#pk-get").addEventListener("click", async function () {
      $("#pk-err").hidden = true;
      try { const r = await api("POST", "/api/institutes/" + id + "/package/unlock", { code: $("#pk-code").value }); $("#pk-code").value = ""; location.href = r.url; setTimeout(function () { drawPackage(id); }, 4000); }
      catch (err) { $("#pk-err").textContent = err.message; $("#pk-err").hidden = false; }
    });
    $$("[data-sa]").forEach(function (b) {
      b.addEventListener("click", async function () {
        const act = b.getAttribute("data-sa"), slug = inst ? inst.slug : "";
        const body = { action: act };
        if (act === "off" || act === "restart") {
          const t = window.prompt((act === "off" ? "Switch " + slug + " OFF? Nobody can use it until you switch it on (data kept)." : "Restart " + slug + "? It is unavailable for a few seconds.") + " Type " + slug + " to confirm.");
          if (!t) return; body.confirm = t.trim();
        }
        try { const r = await api("POST", "/api/institutes/" + id + "/server-action", body); toast(r.note); if (act === "logs") setTimeout(loadLogs, 65000); } catch (err) { toast(err.message); }
      });
    });
    async function loadLogs() {
      const l = await api("GET", "/api/institutes/" + id + "/logs");
      $("#lg-meta").textContent = l.taken ? "(" + l.lines + " line(s), taken " + ago(new Date(l.at * 1000).toISOString()) + ")" : "(none taken yet: press Get recent errors)";
      $("#lg-text").textContent = l.text || "Nothing yet.";
    }
    loadLogs();
  }

  // ================================================================ the server
  if (page === "server") {
    const pct = function (v) { return v == null ? "—" : Math.round(v) + "%"; };
    async function drawServer() {
      const d = await api("GET", "/api/server");
      $("#sv-none").hidden = d.ready;
      if (!d.ready) return;
      const sv = d.server || {}, m = sv.memory || {};
      const memPct = m.total ? (m.total - (m.available || 0)) / m.total * 100 : null;
      $("#sv-sub").textContent = "As reported " + ago(d.taken_at) + " (through " + d.from + ").";
      $("#sv-tiles").innerHTML =
        '<div class="tile ' + ((sv.disk_used_pct || 0) > 85 ? "bad" : "") + '"><b>' + pct(sv.disk_used_pct) + "</b><span>disk used · " + esc(bytes(sv.disk_free)) + " free</span></div>" +
        '<div class="tile ' + ((memPct || 0) > 90 ? "bad" : "") + '"><b>' + pct(memPct) + "</b><span>memory used · " + esc(bytes(m.available)) + " free</span></div>" +
        '<div class="tile"><b>' + esc((sv.load || []).join(" / ") || "—") + "</b><span>load (1 / 5 / 15 min) · " + esc(sv.cpus || "?") + " CPU</span></div>" +
        '<div class="tile"><b>' + esc(sv.uptime_s ? Math.floor(sv.uptime_s / 86400) + " d" : "—") + "</b><span>running since the last restart</span></div>";
      $("#sv-problems").innerHTML = (d.problems || []).length ? '<p class="alert bad">' + d.problems.map(function (x) { return esc(x.message || x); }).join("<br>") + "</p>" : "";
      $("#sv-sites").innerHTML = (d.sites || []).map(function (x) {
        return "<tr><td><b>" + esc(x.name) + "</b><small>" + esc(x.domain || "") + "</small></td>" +
          "<td>" + (x.enabled === false ? '<span class="pill none">Switched off</span>' : x.up ? '<span class="pill ok">Up</span>' : '<span class="pill bad">Down</span>') + "</td>" +
          "<td>" + esc(x.version || "—") + "</td><td>" + (x.response_ms != null ? esc(x.response_ms) + " ms" : "—") + "</td>" +
          "<td>" + esc(bytes(x.storage_bytes)) + "</td><td>" + esc(day(x.cert_expires)) + "</td><td>" + (x.backup_ok_at ? esc(ago(x.backup_ok_at)) : "—") + "</td></tr>";
      }).join("") || '<tr><td colspan="7" class="muted">No portals reported.</td></tr>';
    }
    drawServer();
    $("#sv-reload").addEventListener("click", drawServer);
    setInterval(drawServer, 60000);
  }

  // ================================================================ documents
  if (page === "documents") {
    const DST = { UNPAID: ["warn", "Unpaid"], PART_PAID: ["warn", "Part paid"], PAID: ["ok", "Paid"], OVERDUE: ["bad", "Overdue"], CANCELLED: ["none", "Cancelled"],
      OPEN: ["warn", "Open"], EXPIRED: ["none", "Expired"], ACCEPTED: ["ok", "Accepted"], RECEIVED: ["ok", "Received"] };
    let kindF = "", list = null, editing = null, editKind = "INVOICE", custs = [], payDoc = null;
    const num = function (v) { const n = parseFloat(String(v).replace(/,/g, "")); return isFinite(n) ? n : 0; };
    const m2 = function (v) { return cur + " " + Number(v || 0).toLocaleString(undefined, { maximumFractionDigits: 2 }); };
    async function drawDocs() {
      list = await api("GET", "/api/documents?kind=" + encodeURIComponent(kindF) + "&q=" + encodeURIComponent($("#dc-q").value || ""));
      cur = list.currency || "Rs";
      $("#dc-nologo").hidden = list.has_logo;
      $("#ed-method").innerHTML = $("#dp-method").innerHTML = list.methods.map(function (m) { return '<option value="' + esc(m.key) + '">' + esc(m.label) + "</option>"; }).join("");
      $("#dc-body").innerHTML = list.items.map(function (d) {
        const x = DST[d.state] || ["none", d.state], acts = ['<a class="ghost btn small" href="/documents/' + d.id + '/print" target="_blank" rel="noopener">Open</a>'];
        const live = d.status !== "CANCELLED" && d.status !== "ACCEPTED";
        if (live) acts.push('<button type="button" class="ghost small" data-a="edit" data-id="' + d.id + '">Edit</button>');
        if (d.kind === "INVOICE" && live && num(d.totals.due) > 0) acts.push('<button type="button" class="primary small" data-a="pay" data-id="' + d.id + '">Paid…</button>');
        if (d.kind === "QUOTATION" && live) acts.push('<button type="button" class="primary small" data-a="invoice" data-id="' + d.id + '">Make invoice</button>');
        acts.push('<button type="button" class="ghost small" data-a="copy" data-id="' + d.id + '">Copy</button>');
        if (live) acts.push('<button type="button" class="ghost danger small" data-a="cancel" data-id="' + d.id + '">Cancel</button>');
        return "<tr><td><b>" + esc(d.number) + "</b><small>" + esc(d.kind_text) + "</small></td><td>" + esc(d.customer.name) + "<small>" + esc(d.customer.phone || d.customer.email || "") + "</small></td>" +
          "<td>" + esc(day(d.issued_on)) + (d.until_on ? "<small>" + (d.kind === "QUOTATION" ? "valid until " : "due ") + esc(day(d.until_on)) + "</small>" : "") + "</td>" +
          '<td class="num">' + esc(m2(d.totals.total)) + (d.kind === "INVOICE" && num(d.totals.paid) > 0 && num(d.totals.due) > 0 ? "<small>" + esc(m2(d.totals.due)) + " due</small>" : "") + "</td>" +
          '<td><span class="pill ' + x[0] + '">' + esc(x[1]) + "</span></td>" + '<td><div class="row-btns">' + acts.join("") + "</div></td></tr>";
      }).join("") || '<tr><td colspan="6" class="muted">Nothing yet: make your first one with the buttons above.</td></tr>';
    }
    function lineRow(l) {
      return '<tr><td><input data-l="description" maxlength="300" value="' + esc(l.description || "") + '" /></td>' +
        '<td class="num"><input data-l="qty" inputmode="decimal" value="' + esc(l.qty == null ? "1" : l.qty) + '" class="short" /></td>' +
        '<td class="num"><input data-l="unit_price" inputmode="decimal" value="' + esc(l.unit_price || "") + '" /></td><td class="num" data-amt></td>' +
        '<td><button type="button" class="ghost small" data-rm>✕</button></td></tr>';
    }
    function calc() {
      const f = $("#ed-form");
      let sub = 0;
      $$("#ed-lines tr").forEach(function (tr) {
        const a = num($('[data-l="qty"]', tr).value) * num($('[data-l="unit_price"]', tr).value);
        sub += a; $("[data-amt]", tr).textContent = a ? m2(a) : "";
      });
      const dt = f.discount_type.value, dv = num(f.discount_value.value);
      let disc = dt === "PERCENT" ? sub * dv / 100 : dt === "AMOUNT" ? dv : 0; disc = Math.min(Math.max(disc, 0), sub);
      const tax = (sub - disc) * num(f.tax_percent.value) / 100, total = sub - disc + tax, paid = editKind === "INVOICE" ? num(f.paid.value) : total;
      let h = "<dt>Subtotal</dt><dd>" + m2(sub) + "</dd>";
      if (disc) h += "<dt>Discount</dt><dd>- " + m2(disc) + "</dd>";
      if (tax) h += "<dt>" + esc(f.tax_label.value || "Tax") + " (" + num(f.tax_percent.value) + "%)</dt><dd>" + m2(tax) + "</dd>";
      h += '<dt class="big">' + (editKind === "RECEIPT" ? "Amount received" : "Total") + '</dt><dd class="big">' + m2(total) + "</dd>";
      if (editKind === "INVOICE" && paid) h += "<dt>Balance due</dt><dd>" + m2(Math.max(total - paid, 0)) + "</dd>";
      $("#ed-totals").innerHTML = h;
    }
    function iso(d) { return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); }
    async function openEditor(kind, d) {
      editing = d || null; editKind = kind;
      const f = $("#ed-form"); f.reset(); $("#ed-err").hidden = true;
      $("#ed-title").textContent = (d ? "Edit " + d.number : "New " + kind.toLowerCase());
      $("#ed-until-l").hidden = kind === "RECEIPT"; $("#ed-until-t").textContent = kind === "QUOTATION" ? "Valid until" : "Due on";
      $("#ed-method-l").hidden = kind !== "RECEIPT"; $("#ed-paid-l").hidden = kind !== "INVOICE";
      try { custs = (await api("GET", "/api/customers")).items; } catch (e) { custs = []; }
      $("#ed-customers").innerHTML = custs.map(function (c) { return '<option value="' + esc(c.name) + '">' + esc(c.phone || c.email || "") + "</option>"; }).join("");
      const today = new Date(), later = new Date(Date.now() + 15 * 864e5);
      f.issued_on.value = d ? d.issued_on : iso(today);
      f.until_on.value = d ? (d.until_on || "") : (kind === "RECEIPT" ? "" : iso(later));
      if (d) {
        ["name", "contact_person", "phone", "email", "address"].forEach(function (k) { f["c_" + k].value = d.customer[k] || ""; });
        f.discount_type.value = d.discount_type; f.discount_value.value = d.discount_value; f.tax_label.value = d.tax_label || ""; f.tax_percent.value = d.tax_percent;
        f.paid.value = d.paid; f.notes.value = d.notes || ""; f.reference.value = d.reference || ""; if (d.method) f.method.value = d.method;
      }
      $("#ed-lines").innerHTML = (d ? d.lines : [{}]).map(lineRow).join("");
      calc(); $("#ed-dlg").showModal();
    }
    $("#ed-form").addEventListener("input", function (e) {
      if (e.target.name === "c_name") {
        const c = custs.find(function (x) { return x.name === e.target.value; });
        if (c) { const f = $("#ed-form"); ["contact_person", "phone", "email", "address"].forEach(function (k) { if (!f["c_" + k].value) f["c_" + k].value = c[k] || ""; }); f.dataset.cid = c.id; }
        else delete $("#ed-form").dataset.cid;
      }
      calc();
    });
    $("#ed-form").addEventListener("change", calc);
    $("#ed-add").addEventListener("click", function () { $("#ed-lines").insertAdjacentHTML("beforeend", lineRow({})); });
    $("#ed-lines").addEventListener("click", function (e) { if (e.target.matches("[data-rm]") && $$("#ed-lines tr").length > 1) { e.target.closest("tr").remove(); calc(); } });
    $("#ed-form").addEventListener("submit", async function (e) {
      e.preventDefault(); $("#ed-err").hidden = true;
      const f = e.target, body = {
        kind: editKind, save_customer: f.save_customer.checked, customer_id: f.dataset.cid ? Number(f.dataset.cid) : null,
        customer: { name: f.c_name.value, contact_person: f.c_contact_person.value || null, phone: f.c_phone.value || null, email: f.c_email.value || null, address: f.c_address.value || null },
        issued_on: f.issued_on.value, until_on: editKind === "RECEIPT" ? null : (f.until_on.value || null),
        lines: $$("#ed-lines tr").map(function (tr) { return { description: $('[data-l="description"]', tr).value.trim(), qty: $('[data-l="qty"]', tr).value.trim() || "1", unit_price: $('[data-l="unit_price"]', tr).value.trim() || "0" }; }),
        discount_type: f.discount_type.value, discount_value: f.discount_value.value || "0", tax_label: f.tax_label.value || null, tax_percent: f.tax_percent.value || "0",
        paid: editKind === "INVOICE" ? (f.paid.value || "0") : "0", method: editKind === "RECEIPT" ? f.method.value : null, reference: f.reference.value || null, notes: f.notes.value || null };
      try {
        const d = editing ? await api("PUT", "/api/documents/" + editing.id, body) : await api("POST", "/api/documents", body);
        $("#ed-dlg").close(); toast(d.number + " saved."); window.open("/documents/" + d.id + "/print", "_blank", "noopener"); drawDocs();
      } catch (err) { $("#ed-err").textContent = err.message; $("#ed-err").hidden = false; }
    });
    $$("[data-new]").forEach(function (b) { b.addEventListener("click", function () { openEditor(b.getAttribute("data-new")); }); });
    $("#dc-tabs").addEventListener("click", function (e) {
      const b = e.target.closest("[data-k]"); if (!b) return;
      $$("#dc-tabs button").forEach(function (x) { x.classList.toggle("on", x === b); }); kindF = b.getAttribute("data-k"); drawDocs();
    });
    let qT = null; $("#dc-q").addEventListener("input", function () { clearTimeout(qT); qT = setTimeout(drawDocs, 300); });
    $("#dc-body").addEventListener("click", async function (e) {
      const b = e.target.closest("[data-a]"); if (!b) return;
      const id = b.getAttribute("data-id"), a = b.getAttribute("data-a"), d = list.items.find(function (x) { return String(x.id) === id; });
      try {
        if (a === "edit") return openEditor(d.kind, d);
        if (a === "pay") {
          payDoc = d; const f = $("#dp-form"); f.reset(); $("#dp-err").hidden = true; $("#dp-for").textContent = d.number;
          f.amount.value = d.totals.due; f.received_on.value = iso(new Date()); $("#dp-dlg").showModal(); return;
        }
        if (a === "invoice") { const inv = await api("POST", "/api/documents/" + id + "/invoice"); toast(inv.number + " made from " + d.number + "."); window.open("/documents/" + inv.id + "/print", "_blank", "noopener"); }
        if (a === "copy") { const c = await api("POST", "/api/documents/" + id + "/duplicate"); toast("Copied as " + c.number + "."); openEditor(c.kind, c); }
        if (a === "cancel") { const why = window.prompt("Why is " + d.number + " cancelled? (it stays in the list, marked Cancelled)"); if (!why) return; await api("POST", "/api/documents/" + id + "/cancel", { reason: why }); toast("Cancelled."); }
        drawDocs();
      } catch (err) { toast(err.message); }
    });
    $("#dp-form").addEventListener("submit", async function (e) {
      e.preventDefault(); $("#dp-err").hidden = true;
      try {
        const r = await api("POST", "/api/documents/" + payDoc.id + "/payment", formData(e.target));
        $("#dp-dlg").close(); toast("Recorded." + (r.receipt ? " Receipt " + r.receipt.number + " made." : ""));
        if (r.receipt) window.open("/documents/" + r.receipt.id + "/print", "_blank", "noopener");
        drawDocs();
      } catch (err) { $("#dp-err").textContent = err.message; $("#dp-err").hidden = false; }
    });
    drawDocs();
  }

  // ================================================================ videos
  if (page === "videos") {
    let editing = null, items = [];
    async function drawVideos() {
      items = (await api("GET", "/api/videos")).items;
      $("#vd-list").innerHTML = items.map(function (v, i) {
        return '<li><b>' + esc(v.title) + '</b> <a href="https://youtu.be/' + esc(v.youtube_id) + '" target="_blank" rel="noopener">watch</a><small>' + esc((v.description || "").slice(0, 120)) + "</small>" +
          '<div class="row-btns">' + (i ? '<button type="button" class="ghost small" data-v="up" data-id="' + v.id + '">↑</button>' : "") +
          (i < items.length - 1 ? '<button type="button" class="ghost small" data-v="down" data-id="' + v.id + '">↓</button>' : "") +
          '<button type="button" class="ghost small" data-v="edit" data-id="' + v.id + '">Edit</button><button type="button" class="ghost danger small" data-v="del" data-id="' + v.id + '">Delete</button></div></li>';
      }).join("") || '<li class="muted">No videos yet.</li>';
    }
    function reset() { editing = null; $("#vd-form").reset(); $("#vd-h").textContent = "Add a video"; $("#vd-cancel").hidden = true; $("#vd-err").hidden = true; }
    $("#vd-cancel").addEventListener("click", reset);
    $("#vd-form").addEventListener("submit", async function (e) {
      e.preventDefault(); $("#vd-err").hidden = true;
      try { const r = await api(editing ? "PUT" : "POST", "/api/videos" + (editing ? "/" + editing : ""), formData(e.target)); toast("Saved. Sent to " + r.sent_to + " institute(s)."); reset(); drawVideos(); }
      catch (err) { $("#vd-err").textContent = err.message; $("#vd-err").hidden = false; }
    });
    $("#vd-list").addEventListener("click", async function (e) {
      const b = e.target.closest("[data-v]"); if (!b) return;
      const id = b.getAttribute("data-id"), a = b.getAttribute("data-v"), v = items.find(function (x) { return String(x.id) === id; });
      try {
        if (a === "edit") { editing = id; const f = $("#vd-form"); f.title.value = v.title; f.url.value = "https://youtu.be/" + v.youtube_id; f.description.value = v.description || ""; $("#vd-h").textContent = "Edit video"; $("#vd-cancel").hidden = false; return; }
        if (a === "del") { if (!window.confirm("Delete \"" + v.title + "\" from every institute?")) return; await api("DELETE", "/api/videos/" + id); }
        if (a === "up" || a === "down") await api("POST", "/api/videos/" + id + "/move?step=" + (a === "up" ? -1 : 1));
        drawVideos();
      } catch (err) { toast(err.message); }
    });
    drawVideos();
  }

  // ================================================================ support
  if (page === "support") {
    const TST = { OPEN: ["bad", "Waiting for you"], ANSWERED: ["warn", "Answered"], CLOSED: ["ok", "Solved"] };
    let sel = null;
    async function drawTickets(refresh) {
      const r = await api("GET", "/api/support?refresh=" + (refresh ? "1" : "") + "&open_only=" + ($("#sp-open").checked ? "1" : ""));
      $("#sp-sub").textContent = r.waiting + " waiting for your answer.";
      $("#sp-list").innerHTML = r.items.map(function (t) {
        const x = TST[t.status] || ["none", t.status], last = t.messages[t.messages.length - 1] || {};
        return '<li class="link" data-t="' + t.id + '"><b>#' + t.number + " " + esc(t.subject) + '</b> <span class="pill ' + x[0] + '">' + x[1] + "</span>" +
          "<small>" + esc(t.institute) + " · " + esc(ago(t.remote_updated_at)) + " · " + esc((last.text || "").slice(0, 90)) + "</small></li>";
      }).join("") || '<li class="muted">No tickets.</li>';
    }
    async function drawOne(id) {
      const t = await api("GET", "/api/support/" + id); sel = t;
      $("#sp-one").innerHTML = "<h2>#" + t.number + " " + esc(t.subject) + "</h2><p class=\"muted small\">" + esc(t.institute) + (t.page ? " · page: " + esc(t.page) : "") + (t.browser ? " · " + esc(t.browser.slice(0, 80)) : "") + "</p>" +
        t.messages.map(function (m) { return '<div class="tk-msg ' + esc(m.from) + '"><b>' + esc(m.from === "provider" ? "You" : m.by) + "</b> <small>" + esc(ago(m.at)) + "</small><br>" + esc(m.text) + "</div>"; }).join("") +
        (t.screenshot && /^data:image\/(png|jpeg|webp);base64,/.test(t.screenshot) ? '<img class="tk-shot" alt="Screenshot" src="' + esc(t.screenshot) + '">' : "") +
        '<form id="tk-form" class="stack"><label>Your answer<textarea name="text" rows="4" maxlength="4000" required></textarea></label>' +
        '<label class="check"><input type="checkbox" name="close" /> Mark it solved</label><p class="alert bad" id="tk-err" hidden></p>' +
        '<div class="row-end"><button type="submit" class="primary">Send to the institute</button></div></form>';
      $("#tk-form").addEventListener("submit", async function (e) {
        e.preventDefault();
        try { await api("POST", "/api/support/" + sel.id + "/reply", formData(e.target)); toast("Sent. Their administrators are notified."); await drawOne(sel.id); drawTickets(false); }
        catch (err) { $("#tk-err").textContent = err.message; $("#tk-err").hidden = false; }
      });
    }
    $("#sp-list").addEventListener("click", function (e) { const li = e.target.closest("[data-t]"); if (li) drawOne(li.getAttribute("data-t")); });
    $("#sp-open").addEventListener("change", function () { drawTickets(false); });
    $("#sp-reload").addEventListener("click", function () { drawTickets(true); });
    drawTickets(true);
    setInterval(function () { drawTickets(true); }, 60000);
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
    (async function () {
      const f = $("#pr-form"); if (!f) return;
      try { const r = await api("GET", "/api/products"); f.elements.university.value = r.names.university; f.elements.school.value = r.names.school; } catch (e) { /* shown empty */ }
      f.addEventListener("submit", async function (e) {
        e.preventDefault();
        try {
          const r = await api("PUT", "/api/products", { university: f.elements.university.value, school: f.elements.school.value });
          toast("Saved." + (r.sent ? " " + r.sent + " institute" + (r.sent === 1 ? "" : "s") + " updated." : "") + (r.failed.length ? " Couldn't reach: " + r.failed.join(", ") + "." : ""));
        } catch (err) { toast(err.message); }
      });
    })();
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

  // ================================================================ small charts (SVG, no library)
  function svgBars(el, labels, series, o) {
    // series: [{values: [...], cls: "bar1"}] stacked; o: {height, fmt, max, cls: function(i) -> class override}
    o = o || {};
    const W = Math.max(280, Math.round(el.clientWidth || 720)), H = o.height || 200, L = 4, B = 22, T = 18, n = labels.length || 1;
    const sums = labels.map(function (_, i) { return series.reduce(function (a, s) { return a + (Number(s.values[i]) || 0); }, 0); });
    const max = o.max || Math.max.apply(null, sums.concat([1]));
    const bw = (W - L * 2) / n, h = H - B - T;
    let out = '<svg viewBox="0 0 ' + W + " " + H + '" width="' + W + '" height="' + H + '" xmlns="http://www.w3.org/2000/svg">';
    out += '<line class="grid-l" x1="' + L + '" x2="' + (W - L) + '" y1="' + (T + h) + '" y2="' + (T + h) + '"/>';
    if (o.line != null) { const y = T + h - o.line / max * h; out += '<line class="warn-l" x1="' + L + '" x2="' + (W - L) + '" y1="' + y + '" y2="' + y + '"/>'; }
    labels.forEach(function (lab, i) {
      let y = T + h; const x = L + i * bw + bw * 0.15, w = bw * 0.7;
      series.forEach(function (s) {
        const v = Number(s.values[i]) || 0, bh = v / max * h;
        if (bh > 0) { y -= bh; out += '<rect class="' + esc((o.cls && o.cls(i, v)) || s.cls) + '" x="' + x.toFixed(1) + '" y="' + y.toFixed(1) + '" width="' + w.toFixed(1) + '" height="' + bh.toFixed(1) + '" rx="2"><title>' + esc(lab + ": " + (o.fmt ? o.fmt(v) : v)) + "</title></rect>"; }
      });
      if (o.showVal !== false && sums[i] > 0 && bw >= 30) out += '<text class="val" text-anchor="middle" x="' + (L + i * bw + bw / 2).toFixed(1) + '" y="' + (y - 4).toFixed(1) + '">' + esc(o.short ? o.short(sums[i]) : sums[i]) + "</text>";
      if (n <= Math.floor(W / 44) || i % Math.ceil(n / Math.floor(W / 44)) === 0) out += '<text text-anchor="middle" x="' + (L + i * bw + bw / 2).toFixed(1) + '" y="' + (H - 6) + '">' + esc(o.label ? o.label(lab) : lab) + "</text>";
    });
    el.innerHTML = out + "</svg>";
  }
  function shortNum(v) { v = Number(v) || 0; return v >= 1e6 ? (v / 1e6).toFixed(1) + "M" : v >= 1e4 ? Math.round(v / 1e3) + "k" : Math.round(v).toLocaleString(); }

  // ================================================================ business
  if (page === "business") {
    async function drawBiz() {
      const d = await api("GET", "/api/business");
      cur = d.currency || "Rs";
      const k = d.kpis;
      $("#bz-tiles").innerHTML =
        '<div class="tile good"><b>' + esc(amt(k.mrr)) + "</b><span>recurring per month · " + esc(amt(k.arr)) + " a year</span></div>" +
        '<div class="tile"><b>' + esc(amt(k.in_this_month)) + "</b><span>in this month · " + esc(amt(k.in_last_month)) + " last month</span></div>" +
        '<div class="tile"><b>' + esc(amt(k.in_last_12)) + "</b><span>in over the last 12 months</span></div>" +
        '<div class="tile ' + (Number(k.overdue) > 0 ? "bad" : "") + '"><b>' + esc(amt(k.to_collect)) + "</b><span>still to collect · " + esc(amt(k.overdue)) + " overdue</span></div>" +
        '<div class="tile"><b>' + k.renew_30 + "</b><span>renewal" + (k.renew_30 === 1 ? "" : "s") + " in 30 days</span></div>" +
        '<div class="tile ' + (k.at_risk ? "bad" : "") + '"><b>' + k.at_risk + "</b><span>institute" + (k.at_risk === 1 ? "" : "s") + " at risk</span></div>" +
        '<div class="tile"><b>' + k.institutes + " · " + Number(k.students).toLocaleString() + "</b><span>institutes · active students</span></div>";
      svgBars($("#bz-money"), d.money_in.map(function (m) { return m.month; }),
        [{ values: d.money_in.map(function (m) { return m.subscriptions; }), cls: "bar1" }, { values: d.money_in.map(function (m) { return m.other; }), cls: "bar2" }],
        { fmt: amt, short: shortNum, label: function (l) { return l.slice(0, 3); } });
      const link = function (r) { return '<a href="/institutes/' + r.id + '">' + esc(r.name) + "</a>"; };
      $("#bz-renew").innerHTML = d.renewals.map(function (r) {
        return "<tr><td>" + link(r) + "</td><td>" + esc(day(r.expires_on)) + "<small>" + (r.days_left < 0 ? "ended " + (-r.days_left) + " days ago" : "in " + r.days_left + " days") + "</small></td>" +
          '<td class="num">' + esc(amt(r.mrr)) + '</td><td class="num">' + (Number(r.left) > 0 ? esc(amt(r.left)) : "—") + "</td></tr>";
      }).join("") || '<tr><td colspan="4" class="muted">No licence ends in the next 90 days.</td></tr>';
      $("#bz-risk").innerHTML = d.at_risk.map(function (r) {
        return "<tr><td>" + link(r) + '</td><td><ul class="risks">' + r.risk.map(function (x) { return "<li>" + esc(x) + "</li>"; }).join("") + '</ul></td><td class="num">' + esc(amt(r.mrr)) + "</td></tr>";
      }).join("") || '<tr><td colspan="3" class="muted">Nobody at risk.</td></tr>';
      const g = d.growth.filter(function (m) { return m.students != null; });
      if (g.length) {
        svgBars($("#bz-growth"), g.map(function (m) { return m.month; }), [{ values: g.map(function (m) { return m.students; }), cls: "bar1" }],
          { height: 180, short: shortNum, label: function (l) { return l.slice(0, 3); } });
        $("#bz-growth-note").textContent = "Active students at the end of each month, across every institute." + (g.length < 3 ? " The history starts from when this page was added, so it fills in month by month." : "");
      } else {
        $("#bz-growth").innerHTML = "";
        $("#bz-growth-note").textContent = "The history starts now: the figures are kept every day from the 5-minute checks, so the graph fills in month by month.";
      }
      $("#bz-plans").innerHTML = d.by_plan.map(function (p) {
        return "<tr><td>" + esc(p.plan) + '</td><td class="num">' + p.institutes + '</td><td class="num">' + Number(p.students).toLocaleString() + '</td><td class="num">' + esc(amt(p.mrr)) + "</td></tr>";
      }).join("") || '<tr><td colspan="4" class="muted">No institutes yet.</td></tr>';
      $("#bz-all").innerHTML = d.institutes.map(function (r) {
        return "<tr><td>" + link(r) + "</td><td>" + esc(r.plan) + '</td><td class="num">' + esc(amt(r.mrr)) + '</td><td class="num">' + Number(r.students).toLocaleString() +
          '</td><td class="num">' + (r.per_student ? esc(amt(r.per_student)) : "—") + '</td><td class="num">' + esc(amt(r.paid_this_year)) +
          '</td><td class="num">' + (Number(r.left) > 0 ? esc(amt(r.left)) : "—") + '</td><td class="num">' + (r.signed_in_7d == null ? "—" : r.signed_in_7d) + "</td></tr>";
      }).join("") || '<tr><td colspan="8" class="muted">No institutes yet.</td></tr>';
    }
    drawBiz();
    $("#bz-reload").addEventListener("click", drawBiz);
  }

  // ================================================================ institute: uptime & trends
  if (page === "institute") {
    (async function drawUptime() {
      const id = document.body.getAttribute("data-id");
      let d;
      try { d = await api("GET", "/api/institutes/" + id + "/trends"); } catch (e) { return; }
      const pc = function (u) { return u.pct == null ? "—" : u.pct.toFixed(u.pct === 100 ? 0 : 2) + "%"; };
      const mins = function (m) { return m < 60 ? m + " min" : m < 1440 ? (m / 60).toFixed(1) + " h" : (m / 1440).toFixed(1) + " days"; };
      const lat = d.days.filter(function (x) { return x.latency_ms != null; });
      $("#up-tiles").innerHTML =
        '<div class="tile ' + (d.this_month.pct != null && d.this_month.pct < 99 ? "bad" : "good") + '"><b>' + pc(d.this_month) + "</b><span>uptime this month" + (d.this_month.checks ? " · down about " + mins(d.this_month.down_minutes) : "") + "</span></div>" +
        '<div class="tile"><b>' + pc(d.last_month) + "</b><span>" + esc(d.last_month.month) + "</span></div>" +
        '<div class="tile"><b>' + (lat.length ? Math.round(lat.reduce(function (a, x) { return a + x.latency_ms; }, 0) / lat.length) + " ms" : "—") + "</b><span>answers in, on average (30 days)</span></div>";
      if (d.days.length) {
        svgBars($("#up-days"), d.days.map(function (x) { return x.day; }), [{ values: d.days.map(function (x) { return x.uptime == null ? 0 : x.uptime; }), cls: "bar1" }],
          { height: 150, max: 100, line: 99, showVal: false, fmt: function (v) { return v + "%"; }, cls: function (i, v) { return v < 99 ? "barbad" : null; },
            label: function (l) { return l.slice(8) + "/" + l.slice(5, 7); } });
      } else { $("#up-days").innerHTML = '<p class="muted small">No checks counted yet: they start with the next 5-minute round.</p>'; }
      $("#up-months").innerHTML = d.months.map(function (m) {
        return "<tr><td>" + esc(m.month) + '</td><td class="num">' + pc(m) + '</td><td class="num">' + (m.down_minutes ? mins(m.down_minutes) : "—") + "</td></tr>";
      }).join("") || '<tr><td colspan="3" class="muted">Nothing yet.</td></tr>';
    })();
  }

  // ================================================================ server: disk trend
  if (page === "server") {
    (async function drawDisk() {
      let d;
      try { d = (await api("GET", "/api/server")).disk_trend; } catch (e) { return; }
      if (!d || !d.series.length) { $("#sv-disk-note").textContent = "The history starts now: one point a day from the 5-minute checks."; return; }
      svgBars($("#sv-disk"), d.series.map(function (x) { return x.day; }), [{ values: d.series.map(function (x) { return x.pct; }), cls: "bar1" }],
        { height: 150, max: 100, line: 85, showVal: false, fmt: function (v) { return v + "%"; }, cls: function (i, v) { return v > 85 ? "barbad" : null; },
          label: function (l) { return l.slice(8) + "/" + l.slice(5, 7); } });
      $("#sv-disk-note").textContent = d.growth_per_month_pct == null ? "A forecast appears after a week of figures." :
        "Growing about " + d.growth_per_month_pct + "% of the disk a month" + (d.full_in_days != null ? "; at this pace it would be full in about " + d.full_in_days + " days." : "; not filling up.");
    })();
  }

  // ================================================================ payment notices
  if (page === "institute") {
    const a = $("#in-notice"); if (a) a.href = "/notices?institute=" + encodeURIComponent(document.body.getAttribute("data-id"));
  }
  if (page === "notices") {
    let M = null;
    const want = new URLSearchParams(location.search).get("institute");
    const ST = { SHOWING: ["bad", "Showing"], WAITING: ["warn", "Starts " ], ENDED: ["none", "Ended"], REMOVED: ["none", "Taken down"] };
    const chosen = function () { return $$("#nt-insts input:checked").map(function (x) { return Number(x.value); }); };
    function drawInvoices() {
      const ids = chosen();
      const one = ids.length === 1 ? M.institutes.find(function (i) { return i.id === ids[0]; }) : null;
      $("#nt-inv").innerHTML = one && one.open_invoice ? '<option value="' + one.open_invoice.id + '">' + esc(one.open_invoice.number) + " · " + esc(amt(one.open_invoice.left)) + " · due " + esc(day(one.open_invoice.due_on)) + "</option><option value=\"\">No invoice</option>"
        : '<option value="">' + (ids.length > 1 ? "Each institute's oldest unpaid invoice" : "No unpaid invoice") + "</option>";
    }
    function useTemplate(key) {
      const t = M.templates.find(function (x) { return x.key === key; }); if (!t) return;
      Object.keys(M.groups).forEach(function (g) { $("#nt-m-" + g).value = t.messages[g] || ""; });
      $("#nt-form").tone.value = t.tone;
    }
    function body() {
      const f = $("#nt-form"), b = { institute_ids: chosen(), messages: {}, tone: f.tone.value, popup: f.popup.checked, invoice_button: f.invoice_button.checked,
        remove_when_paid: f.remove_when_paid.checked, notify: f.notify.checked, starts_on: f.starts_on.value || null, ends_on: f.ends_on.value || null,
        stop_on: f.stop_on.value || null, invoice_id: f.invoice_id.value ? Number(f.invoice_id.value) : null };
      Object.keys(M.groups).forEach(function (g) { b.messages[g] = $("#nt-m-" + g).value; });
      return b;
    }
    async function draw() {
      M = await api("GET", "/api/notices");
      cur = M.currency || "Rs";
      if (!$("#nt-insts").children.length) {
        $("#nt-insts").innerHTML = M.institutes.map(function (i) {
          return '<label class="check"><input type="checkbox" value="' + i.id + '"' + (String(i.id) === want || (!want && M.institutes.length === 1) ? " checked" : "") + "> <span>" + esc(i.name) +
            "<small>" + (i.open_invoice ? esc(i.open_invoice.number) + " · " + esc(amt(i.open_invoice.left)) + (i.open_invoice.state === "OVERDUE" ? " · overdue" : " · due " + esc(day(i.open_invoice.due_on))) : "No unpaid invoice") + "</small></span></label>";
        }).join("") || '<p class="muted">No institutes yet.</p>';
        $("#nt-tpl").innerHTML = '<option value="">Choose…</option>' + M.templates.map(function (t) { return '<option value="' + esc(t.key) + '">' + esc(t.name) + "</option>"; }).join("");
        $("#nt-msgs").innerHTML = Object.keys(M.groups).map(function (g) {
          return '<label>' + esc(M.groups[g]) + '<textarea id="nt-m-' + g + '" rows="6" maxlength="400" placeholder="Empty: they see nothing"></textarea></label>';
        }).join("");
        drawInvoices();
      }
      $("#nt-body").innerHTML = M.notices.map(function (n) {
        const st = ST[n.status] || ["none", n.status];
        return "<tr><td><b>" + esc(n.institute) + "</b></td><td>" + Object.keys(n.messages).map(function (g) { return '<span class="pill none" title="' + esc(n.messages[g]) + '">' + esc(M.groups[g].split(" (")[0]) + "</span>"; }).join(" ") +
          (n.popup ? '<small>bar + box at sign-in</small>' : "<small>bar only</small>") + "</td>" +
          '<td><span class="pill ' + st[0] + '">' + esc(st[1]) + (n.status === "WAITING" ? esc(day(n.starts_on)) : "") + "</span>" + (n.ends_on && n.status === "SHOWING" ? "<small>until " + esc(day(n.ends_on)) + "</small>" : "") +
          (n.removed_why ? "<small>" + esc(n.removed_why) + "</small>" : "") + (n.remove_error && !n.removed_at ? '<small class="bad-text">' + esc(n.remove_error) + "</small>" : "") + "</td>" +
          "<td>" + (n.invoice_number ? esc(n.invoice_number) + "<small>" + (n.remove_when_paid ? "down by itself when paid" : "") + "</small>" : "—") + "</td>" +
          "<td>" + esc(day(n.created_at)) + "</td><td>" + (n.status !== "REMOVED" ? '<button type="button" class="ghost danger" data-down="' + n.id + '">Take down</button>' : "") + "</td></tr>";
      }).join("") || '<tr><td colspan="6" class="muted">No notices yet.</td></tr>';
    }
    draw();
    $("#nt-insts").addEventListener("change", drawInvoices);
    $("#nt-tpl").addEventListener("change", function (e) { useTemplate(e.target.value); });
    $("#nt-prev").addEventListener("click", async function () {
      $("#nt-err").hidden = true;
      try {
        const r = await api("POST", "/api/notices/preview", body());
        $("#nt-preview").innerHTML = r.previews.map(function (p) {
          return '<div class="card notice-prev"><h3>' + esc(p.name) + (p.invoice ? ' <span class="muted small">' + esc(p.invoice.number) + "</span>" : "") + "</h3>" +
            (p.problem ? '<p class="alert bad">' + esc(p.problem) + "</p>" : "") +
            Object.keys(p.messages).map(function (g) { return '<p class="small"><b>' + esc(M.groups[g].split(" (")[0]) + ":</b> " + esc(p.messages[g]) + ' <span class="muted">(' + p.messages[g].length + ")</span></p>"; }).join("") + "</div>";
        }).join("");
      } catch (err) { $("#nt-err").textContent = err.message; $("#nt-err").hidden = false; }
    });
    $("#nt-form").addEventListener("submit", async function (e) {
      e.preventDefault(); $("#nt-err").hidden = true;
      const b = e.submitter; if (b) b.disabled = true;
      try {
        const r = await api("POST", "/api/notices", body());
        toast("Placed on " + r.placed.length + " institute" + (r.placed.length === 1 ? "" : "s") + "." + (r.failed.length ? " Not placed: " + r.failed.map(function (f) { return f.name + " (" + f.error + ")"; }).join("; ") : ""));
        $("#nt-preview").innerHTML = "";
        await draw();
      } catch (err) { $("#nt-err").textContent = err.message; $("#nt-err").hidden = false; }
      if (b) b.disabled = false;
    });
    $("#nt-body").addEventListener("click", async function (e) {
      const x = e.target.closest("[data-down]"); if (!x) return;
      x.disabled = true;
      try { await api("POST", "/api/notices/" + x.getAttribute("data-down") + "/remove"); toast("Taken down."); await draw(); }
      catch (err) { toast(err.message); x.disabled = false; }
    });
  }

  // ================================================================ usage
  if (page === "usage") {
    const LV = { high: ["ok", "Busy"], some: ["ok", "Used"], little: ["warn", "A little"], none: ["none", "Not used"] };
    const HK = { UNUSED: "warn", UPSELL: "ok", QUIET: "bad", GOOD: "none" };
    const ROLE = { ADMIN: "Admins", PRINCIPAL: "Principal", HOD: "HODs", TEACHER: "Teachers", STUDENT: "Students", PARENT: "Parents",
      ACCOUNTS_OFFICER: "Accounts", EXAM_CONTROLLER: "Exams", LIBRARIAN: "Library", STAFF: "Staff" };
    function card(r) {
      // rows with something in them; modules on the plan that nobody used are named in the "Not used" hint instead
      const mods = r.modules.filter(function (m) { return m.reads || m.writes || m.blocked || m.reads_before || m.writes_before; });
      const sig = r.signins || [];
      return '<section class="card" data-inst="' + r.id + '"><div class="head"><div><h2><a href="/institutes/' + r.id + '">' + esc(r.name) + "</a></h2>" +
        '<p class="muted small">' + (r.fetched_at ? "Read " + esc(ago(r.fetched_at)) : "Not read yet") + (r.error ? ' · <span class="bad-text">' + esc(r.error) + "</span>" : "") +
        (r.admin_last_sign_in ? " · an administrator last signed in " + esc(ago(r.admin_last_sign_in)) : "") + "</p></div>" +
        '<div class="actions"><button type="button" class="ghost" data-refresh="' + r.id + '">Read now</button></div></div>' +
        (r.hints.length ? '<ul class="hints">' + r.hints.map(function (h) { return '<li><span class="pill ' + (HK[h.kind] || "none") + '">' + esc({ UNUSED: "Not used", UPSELL: "Upsell", QUIET: "Going quiet", GOOD: "Doing well" }[h.kind] || h.kind) + "</span> " + esc(h.text) + "</li>"; }).join("") + "</ul>" : "") +
        (mods.length ? '<div class="table-wrap"><table class="grid"><thead><tr><th>Module</th><th>30 days</th><th class="num">Changes</th><th class="num">Pages and look-ups</th><th class="num">The 30 days before</th><th>Last used</th></tr></thead><tbody>' +
          mods.map(function (m) {
            const lv = LV[m.level];
            return "<tr><td>" + esc(m.label) + (m.on ? "" : ' <span class="pill none">not in plan</span>') + "</td><td>" +
              (m.on ? '<span class="pill ' + lv[0] + '">' + lv[1] + "</span>" : '<span class="pill ok">Tried ' + m.blocked + " times</span>") + "</td>" +
              '<td class="num">' + Number(m.writes).toLocaleString() + '</td><td class="num">' + Number(m.reads).toLocaleString() + '</td><td class="num">' +
              Number(m.writes_before).toLocaleString() + " / " + Number(m.reads_before).toLocaleString() + "</td><td>" + esc(m.last_used ? day(m.last_used) : "—") + "</td></tr>";
          }).join("") + "</tbody></table></div>" : "") +
        (sig.length ? '<h3>Sign-ins a day, last ' + sig.length + ' days</h3><div class="chart" data-sig="' + r.id + '"></div>' : "") +
        (Object.keys(r.active_by_role || {}).length ? '<p class="muted small">Signed in during the last 30 days: ' + Object.keys(r.active_by_role).sort(function (a, b) { return r.active_by_role[b] - r.active_by_role[a]; }).map(function (k) { return esc(ROLE[k] || k) + " " + r.active_by_role[k]; }).join(" · ") + "</p>" : "") +
        "</section>";
    }
    async function drawUsage() {
      const d = await api("GET", "/api/usage");
      const t = d.totals;
      $("#us-tiles").innerHTML =
        '<div class="tile ' + (t.quiet ? "bad" : "") + '"><b>' + t.quiet + "</b><span>going quiet</span></div>" +
        '<div class="tile good"><b>' + t.upsell + "</b><span>upsell chances (locked modules tried)</span></div>" +
        '<div class="tile"><b>' + t.unused + "</b><span>paying for modules they don't use</span></div>";
      $("#us-list").innerHTML = d.institutes.map(card).join("") || '<p class="muted">No institutes yet.</p>';
      d.institutes.forEach(function (r) {
        const el = $('[data-sig="' + r.id + '"]'); if (!el) return;
        svgBars(el, r.signins.map(function (x) { return x.day; }), [{ values: r.signins.map(function (x) { return x.n; }), cls: "bar1" }],
          { height: 120, showVal: false, label: function (l) { return l.slice(8) + "/" + l.slice(5, 7); } });
      });
    }
    drawUsage();
    $("#us-list").addEventListener("click", async function (e) {
      const b = e.target.closest("[data-refresh]"); if (!b) return;
      b.disabled = true;
      try { await api("POST", "/api/institutes/" + b.getAttribute("data-refresh") + "/usage/refresh"); await drawUsage(); toast("Read just now."); }
      catch (err) { toast(err.message); b.disabled = false; }
    });
  }

  // ================================================================ one message to many institutes (Notices page)
  if (page === "notices") {
    let B = null;
    function bcCount() {
      const f = $("#bc-form"), who = f.who.value;
      $("#bc-plans").hidden = who !== "PLANS"; $("#bc-insts").hidden = who !== "CHOSEN";
      let n = B.institutes.length;
      if (who === "PLANS") { const ps = $$("#bc-plans input:checked").map(function (x) { return x.value; }); n = B.institutes.filter(function (i) { return ps.indexOf(i.plan_code || "") >= 0; }).length; }
      if (who === "CHOSEN") n = $$("#bc-insts input:checked").length;
      $("#bc-count").textContent = n + " institute" + (n === 1 ? "" : "s");
    }
    async function bcDraw() {
      B = await api("GET", "/api/broadcasts");
      if (!$("#bc-plans").children.length) {
        $("#bc-plans").innerHTML = B.plans.map(function (p) { return '<label class="check"><input type="checkbox" value="' + esc(p.code) + '"> <span>' + esc(p.name) + "<small>" + p.institutes + " institute" + (p.institutes === 1 ? "" : "s") + "</small></span></label>"; }).join("") || '<p class="muted">No plans yet.</p>';
        $("#bc-insts").innerHTML = B.institutes.map(function (i) { return '<label class="check"><input type="checkbox" value="' + i.id + '"> <span>' + esc(i.name) + "</span></label>"; }).join("");
      }
      bcCount();
      $("#bc-body").innerHTML = B.broadcasts.map(function (b) {
        const ok = b.results.filter(function (r) { return r.ok; }), bad = b.results.filter(function (r) { return !r.ok; });
        const live = ok.some(function (r) { return !r.removed; });
        return "<tr><td>" + esc(b.message) + "<small>" + (b.audience === "EVERYONE" ? "Everyone" : "Administrators") + " · " + b.days + " day" + (b.days === 1 ? "" : "s") + "</small></td><td>" +
          ok.length + " of " + b.results.length + (bad.length ? '<small class="bad-text">Not reached: ' + esc(bad.map(function (r) { return r.name; }).join(", ")) + "</small>" : "") +
          (b.removed_at ? "<small>Taken down " + esc(day(b.removed_at)) + "</small>" : "") + "</td><td>" + esc(day(b.created_at)) + "</td><td>" +
          (live && !b.removed_at ? '<button type="button" class="ghost danger" data-bc-down="' + b.id + '">Take down everywhere</button>' : "") + "</td></tr>";
      }).join("") || '<tr><td colspan="4" class="muted">Nothing sent yet.</td></tr>';
    }
    bcDraw();
    $("#bc-form").addEventListener("change", bcCount);
    $("#bc-form").addEventListener("submit", async function (e) {
      e.preventDefault(); $("#bc-err").hidden = true;
      const f = e.target, btn = e.submitter; if (btn) btn.disabled = true;
      const body = { who: f.who.value, audience: f.audience.value, days: Number(f.days.value), tone: f.tone.value, message: f.message.value, notify_admins: f.notify_admins.checked,
        plans: $$("#bc-plans input:checked").map(function (x) { return x.value; }), institute_ids: $$("#bc-insts input:checked").map(function (x) { return Number(x.value); }) };
      try {
        const r = await api("POST", "/api/broadcasts", body);
        const ok = r.results.filter(function (x) { return x.ok; }).length;
        toast("Sent to " + ok + " of " + r.results.length + " institutes.");
        f.message.value = ""; await bcDraw();
      } catch (err) { $("#bc-err").textContent = err.message; $("#bc-err").hidden = false; }
      if (btn) btn.disabled = false;
    });
    $("#bc-body").addEventListener("click", async function (e) {
      const x = e.target.closest("[data-bc-down]"); if (!x) return;
      x.disabled = true;
      try { const r = await api("POST", "/api/broadcasts/" + x.getAttribute("data-bc-down") + "/remove"); toast(r.removed_at ? "Taken down everywhere." : "Some institutes did not answer; try again later."); await bcDraw(); }
      catch (err) { toast(err.message); x.disabled = false; }
    });
  }
})();
