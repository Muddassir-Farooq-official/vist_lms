(function () {
  "use strict";

  // Admin → Admission bot → the admission portal: its setup, an application's documents and payments, campus visits,
  // live chat and campaigns. API: /api/v1/admission-bot/admin (portal, applications/{id}/detail, documents, payments,
  // visits, live, campaigns). The rest of the page: admission-bot-admin.js.
  const VA = window.VistAdmin, esc = VA.escapeHtml;
  const $ = function (id) { return document.getElementById(id); };
  const API = "/api/v1/admission-bot/admin";
  const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const VISIT = { BOOKED: "Booked", VISITED: "Visited", NO_SHOW: "Didn't come", CANCELLED: "Cancelled" };
  const METHOD = { JAZZCASH: "JazzCash", EASYPAISA: "Easypaisa", BANK: "Bank transfer" };
  let data = null;

  function msg(r, fallback) { return (r.body && r.body.error && r.body.error.message) || fallback; }
  function json(method, body) { return { method: method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }; }
  function when(iso) { return iso ? new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : ""; }
  function rs(n) { return "Rs " + Number(n || 0).toLocaleString("en-PK"); }
  function num(id) { const v = $(id).value.trim(); return v === "" ? 0 : Number(v); }
  function count(id, n) { const b = $(id); if (!b) return; b.textContent = n; b.hidden = !n; }
  function slugify(t) { return t.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 38) || "campaign"; }

  // ------------------------------------------------------------------ setup
  function days(box, chosen) {
    $(box).innerHTML = DAYS.map(function (d, i) {
      return '<label class="ab-day"><input type="checkbox" value="' + i + '"' + (chosen.indexOf(i) >= 0 ? " checked" : "") + "> " + d + "</label>";
    }).join("");
  }
  function daysOf(box) { return Array.prototype.map.call($(box).querySelectorAll("input:checked"), function (i) { return +i.value; }); }
  function drawDocs(list) {
    $("pt-docs").innerHTML = list.map(function (d, i) {
      return '<li class="ab-doc" data-i="' + i + '"><input class="text-input" data-k="label" maxlength="80" value="' + esc(d.label) + '" aria-label="Document name">' +
        '<label class="check-row"><input type="checkbox" data-k="required"' + (d.required ? " checked" : "") + "> Required</label>" +
        '<input type="hidden" data-k="key" value="' + esc(d.key) + '">' +
        '<button type="button" class="link-btn danger" data-remove="' + i + '">Remove</button></li>';
    }).join("");
  }
  function readDocs() {
    return Array.prototype.map.call($("pt-docs").querySelectorAll(".ab-doc"), function (li) {
      const label = li.querySelector('[data-k="label"]').value.trim();
      let key = li.querySelector('[data-k="key"]').value || label.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 29);
      if (!/^[a-z]/.test(key)) key = "doc_" + key;
      return { key: key, label: label, required: li.querySelector('[data-k="required"]').checked };
    }).filter(function (d) { return d.label.length >= 2; });
  }
  function ruleRow(p, r) {
    const on = !!r;
    r = r || { min_matric: 0, min_inter: 0, w_matric: 10, w_inter: 90, w_test: 0, subjects: "", fee: null, seats: 0, quotas: [] };
    const quotas = (r.quotas || []).map(function (q) { return q.name + ":" + q.seats; }).join(", ");
    const n = function (k, max) { return '<input class="text-input small-num" type="number" min="0" max="' + (max || 100) + '" step="any" data-k="' + k + '" value="' + esc(String(r[k] == null ? "" : r[k])) + '" aria-label="' + k + '">'; };
    return '<tr data-p="' + esc(p.id) + '"><td><label class="check-row"><input type="checkbox" data-k="on"' + (on ? " checked" : "") + "> " + esc(p.label) + "</label></td>" +
      "<td>" + n("min_matric") + "</td><td>" + n("min_inter") + "</td><td>" + n("w_matric") + "</td><td>" + n("w_inter") + "</td><td>" + n("w_test") + "</td>" +
      '<td><input class="text-input" data-k="subjects" maxlength="120" placeholder="e.g. Pre-Medical" value="' + esc(r.subjects || "") + '"></td>' +
      '<td><input class="text-input small-num" type="number" min="0" step="1" data-k="fee" placeholder="default" value="' + esc(r.fee == null ? "" : String(r.fee)) + '"></td>' +
      '<td><input class="text-input small-num" type="number" min="0" step="1" data-k="seats" value="' + esc(String(r.seats || 0)) + '" aria-label="Seats"></td>' +
      '<td><input class="text-input" data-k="quotas" maxlength="200" placeholder="Sports:4, Disabled:3" value="' + esc(quotas) + '" aria-label="Quota seats"></td></tr>';
  }
  function readRules() {
    const out = {};
    $("pt-rules").querySelectorAll("tr[data-p]").forEach(function (tr) {
      if (!tr.querySelector('[data-k="on"]').checked) return;
      const v = function (k) { const x = tr.querySelector('[data-k="' + k + '"]').value.trim(); return x === "" ? 0 : Number(x); };
      const fee = tr.querySelector('[data-k="fee"]').value.trim();
      const quotas = tr.querySelector('[data-k="quotas"]').value.split(/[,;\n]+/).map(function (x) { return x.trim(); }).filter(Boolean).map(function (x) {
        const m = x.match(/^(.{2,40}?)\s*[:=]\s*(\d+)$/);
        if (!m) throw new Error("Write quota seats like Sports:4, Disabled:3.");
        return { key: m[1].toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").replace(/^(\d)/, "q$1").slice(0, 30) || "quota", name: m[1].trim(), seats: +m[2] };
      });
      out[tr.getAttribute("data-p")] = { min_matric: v("min_matric"), min_inter: v("min_inter"), w_matric: v("w_matric"), w_inter: v("w_inter"),
        w_test: v("w_test"), subjects: tr.querySelector('[data-k="subjects"]').value.trim(), fee: fee === "" ? null : Number(fee), seats: v("seats"), quotas: quotas };
    });
    return out;
  }
  function parseTiers(t) {
    return t.split(/[,;\n]+/).map(function (x) { return x.trim(); }).filter(Boolean).map(function (x) {
      const m = x.match(/^(\d+(?:\.\d+)?)\s*[:=→>-]+\s*(\d+(?:\.\d+)?)%?$/);
      return m ? [Number(m[1]), Number(m[2])] : null;
    });
  }

  function slotRow(x) {
    const progs = (data && data.programs) || [];
    return '<tr data-slot="' + esc(x.id) + '"><td><select class="select-input small-select" data-k="kind"><option value="test"' + (x.kind === "test" ? " selected" : "") +
      '>Entry test</option><option value="interview"' + (x.kind === "interview" ? " selected" : "") + ">Interview</option></select></td>" +
      '<td><input class="text-input" type="date" data-k="day" value="' + esc(x.day || "") + '"></td>' +
      '<td><input class="text-input" type="time" data-k="time" value="' + esc(x.time || "10:00") + '"></td>' +
      '<td><input class="text-input" data-k="venue" maxlength="120" placeholder="Main hall" value="' + esc(x.venue || "") + '"></td>' +
      '<td><input class="text-input small-num" type="number" min="1" data-k="capacity" value="' + esc(String(x.capacity || 50)) + '"></td>' +
      '<td><select class="select-input small-select" data-k="program"><option value="">All programs</option>' + progs.map(function (p) {
        return '<option value="' + esc(p.id) + '"' + ((x.programs || [])[0] === p.id ? " selected" : "") + ">" + esc(p.label) + "</option>"; }).join("") + "</select></td>" +
      '<td><button type="button" class="link-btn danger" data-slot-remove>Remove</button></td></tr>';
  }
  function readSlots() {
    return Array.prototype.map.call($("pt-slots").querySelectorAll("tr[data-slot]"), function (tr) {
      const g = function (k) { return tr.querySelector('[data-k="' + k + '"]').value.trim(); };
      if (!g("day")) throw new Error("Each test or interview time needs a date.");
      return { id: tr.getAttribute("data-slot"), kind: g("kind"), day: g("day"), time: g("time") || "10:00", venue: g("venue"), capacity: +g("capacity") || 1,
        programs: g("program") ? [g("program")] : [] };
    });
  }
  $("pt-slot-add").addEventListener("click", function () {
    const id = "s" + Date.now().toString(36).slice(-6) + Math.floor(Math.random() * 90 + 10);
    $("pt-slots").insertAdjacentHTML("beforeend", slotRow({ id: id, kind: "test", day: "", time: "10:00", venue: "", capacity: 50, programs: [] }));
  });
  $("pt-slots").addEventListener("click", function (e) { const b = e.target.closest("[data-slot-remove]"); if (b) b.closest("tr").remove(); });

  async function loadPortal() {
    const r = await VA.fetchJson(API + "/portal");
    if (!r.ok) return;
    data = r.body;
    const p = data.portal, a = p.accounts, s = p.scholarships;
    $("pt-email").hidden = data.email_ready;
    $("pt-on").checked = !!p.on;
    $("pt-deadline").value = p.deadline || "";
    $("pt-fee").value = p.fee || 0;
    $("pt-jc-n").value = a.jazzcash.number || ""; $("pt-jc-t").value = a.jazzcash.title || "";
    $("pt-ep-n").value = a.easypaisa.number || ""; $("pt-ep-t").value = a.easypaisa.title || "";
    $("pt-bk-b").value = a.bank.bank || ""; $("pt-bk-t").value = a.bank.title || ""; $("pt-bk-a").value = a.bank.account || ""; $("pt-bk-i").value = a.bank.iban || "";
    $("pt-rules").innerHTML = data.programs.length ? data.programs.map(function (pr) { return ruleRow(pr, p.programs[pr.id]); }).join("")
      : '<tr><td colspan="8" class="cc-meta">No active programs yet (Academics → Programs).</td></tr>';
    $("pt-sch-merit").value = (s.merit || []).map(function (t) { return t[0] + ":" + t[1]; }).join(", ");
    $("pt-sch-hafiz").value = s.hafiz || 0; $("pt-sch-sib").value = s.sibling || 0; $("pt-sch-emp").value = s.employee || 0;
    $("pt-sch-on").value = s.applies_to || "tuition"; $("pt-sch-how").value = s.combine || "largest"; $("pt-sch-need").value = s.need_note || "";
    drawDocs(p.documents || []);
    $("pt-live-on").checked = !!p.live.on; days("pt-live-days", p.live.days || []); $("pt-live-from").value = p.live.from; $("pt-live-to").value = p.live.to;
    $("pt-vis-on").checked = !!p.visits.on; days("pt-vis-days", p.visits.days || []); $("pt-vis-times").value = (p.visits.times || []).join(", ");
    $("pt-vis-per").value = p.visits.per_slot; $("pt-vis-ahead").value = p.visits.ahead;
    $("cp-embed").value = data.embed;
    $("pt-tests-on").checked = !!(p.tests && p.tests.on); $("pt-roll").value = (p.tests && p.tests.roll_prefix) || ""; $("pt-offer-days").value = p.offer_days || 3; $("pt-ch-days").value = p.challan_days || 7;
    $("pt-slots").innerHTML = ((p.tests && p.tests.slots) || []).map(slotRow).join("");
    drawCampaignStats();
  }
  $("pt-docs").addEventListener("click", function (e) {
    const b = e.target.closest("[data-remove]"); if (!b) return;
    const list = readDocs(); list.splice(+b.getAttribute("data-remove"), 1); drawDocs(list);
  });
  $("pt-doc-add").addEventListener("click", function () {
    const list = readDocs(); list.push({ key: "", label: "", required: false }); drawDocs(list);
    const last = $("pt-docs").querySelector(".ab-doc:last-child input"); if (last) last.focus();
  });

  function portalBody(extra) {
    const tiers = parseTiers($("pt-sch-merit").value);
    if (tiers.some(function (t) { return t === null; })) throw new Error("Write merit scholarships like 80:25, 90:50.");
    const times = $("pt-vis-times").value.split(/[,\s]+/).map(function (t) { return t.trim(); }).filter(Boolean)
      .map(function (t) { return /^\d:\d\d$/.test(t) ? "0" + t : t; });
    return Object.assign({
      on: $("pt-on").checked, deadline: $("pt-deadline").value || "", fee: num("pt-fee"),
      accounts: { jazzcash: { number: $("pt-jc-n").value.trim(), title: $("pt-jc-t").value.trim() }, easypaisa: { number: $("pt-ep-n").value.trim(), title: $("pt-ep-t").value.trim() },
        bank: { bank: $("pt-bk-b").value.trim(), title: $("pt-bk-t").value.trim(), account: $("pt-bk-a").value.trim(), iban: $("pt-bk-i").value.trim().toUpperCase() } },
      programs: readRules(),
      scholarships: { merit: tiers, hafiz: num("pt-sch-hafiz"), sibling: num("pt-sch-sib"), employee: num("pt-sch-emp"), need_note: $("pt-sch-need").value.trim(),
        applies_to: $("pt-sch-on").value, combine: $("pt-sch-how").value },
      documents: readDocs(),
      live: { on: $("pt-live-on").checked, days: daysOf("pt-live-days"), from: $("pt-live-from").value || "09:00", to: $("pt-live-to").value || "16:00" },
      visits: { on: $("pt-vis-on").checked, days: daysOf("pt-vis-days"), times: times, per_slot: num("pt-vis-per") || 1, ahead: num("pt-vis-ahead") || 14 },
      campaigns: (data && data.portal.campaigns) || [],
      tests: { on: $("pt-tests-on").checked, roll_prefix: $("pt-roll").value.trim(), slots: readSlots() }, offer_days: num("pt-offer-days") || 3, challan_days: num("pt-ch-days") || 7
    }, extra || {});
  }
  async function savePortal(extra, okText) {
    $("pt-error").hidden = true;
    let body;
    try { body = portalBody(extra); } catch (err) { $("pt-error").textContent = err.message; $("pt-error").hidden = false; return false; }
    const r = await VA.fetchJson(API + "/portal", json("PUT", body));
    if (!r.ok) { $("pt-error").textContent = msg(r, "Could not save."); $("pt-error").hidden = false; return false; }
    VA.toast(okText || "Saved. The bot uses it from the next message.");
    await loadPortal();
    document.dispatchEvent(new CustomEvent("ab:menu-changed"));
    return true;
  }
  $("pt-save").addEventListener("click", function () { savePortal(); });

  // ------------------------------------------------------------------ one application: documents, payments, receipt
  function pill(text, kind) { return '<span class="ab-pill ' + kind + '">' + esc(text) + "</span>"; }
  async function drawApp(id) {
    const box = $("ab-app-portal");
    const r = await VA.fetchJson(API + "/applications/" + id + "/detail");
    if (!r.ok) return;
    const a = r.body;
    const facts = [];
    if (a.email && a.email_verified) facts.push("<dt>Email</dt><dd>" + pill("confirmed with a code", "ok") + "</dd>");
    if (a.merit && a.merit.aggregate != null) facts.push("<dt>Merit (from the chat)</dt><dd>" + esc(String(a.merit.aggregate)) + "% for " + esc(a.merit.program || "") +
      (a.merit.test == null ? " (no entry test yet)" : "") + "</dd>");
    if (a.source) facts.push("<dt>Campaign</dt><dd>" + esc(a.source) + "</dd>");
    if (a.roll_no) facts.push("<dt>Roll number</dt><dd><b>" + esc(a.roll_no) + '</b> · <a target="_blank" rel="noopener" href="' + esc(a.slip) + '">slip</a></dd>');
    if (a.test.slot) facts.push("<dt>Entry test</dt><dd>" + (a.test.absent ? "Absent" : a.test.score != null ? esc(String(a.test.score)) + "%" : "Booked, no result yet") + "</dd>");
    if (a.interview.slot) facts.push("<dt>Interview</dt><dd>" + esc({ PASS: "Passed", FAIL: "Not passed", ABSENT: "Absent" }[a.interview.result] || "Booked, no result yet") + "</dd>");
    if (a.offer) facts.push("<dt>Merit list</dt><dd>List " + a.offer.list + ", position " + a.offer.position + (a.offer.quota ? " (" + esc(a.offer.quota) + " quota)" : " (open merit)") +
      " · " + esc({ OFFERED: "seat offered until " + a.offer.accept_by, ACCEPTED: "seat accepted", DECLINED: "declined", EXPIRED: "offer ended" }[a.offer.status] || a.offer.status) + "</dd>");
    let html = facts.length ? '<dl class="ab-answers">' + facts.join("") + "</dl>" : "";
    html += '<p><a class="role-btn secondary small-btn" target="_blank" rel="noopener" href="' + esc(a.receipt) + '">Open the receipt (PDF)</a></p>';
    html += '<div class="form-grid three-col ab-facts"><div class="form-field"><label for="af-matric">Matric %</label><input id="af-matric" class="text-input" type="number" step="any" min="0" max="100" value="' +
      esc(a.matric_pct == null ? "" : String(a.matric_pct)) + '"></div><div class="form-field"><label for="af-inter">Inter %</label><input id="af-inter" class="text-input" type="number" step="any" min="0" max="100" value="' +
      esc(a.inter_pct == null ? "" : String(a.inter_pct)) + '"></div><div class="form-field"><label for="af-quota">Seat</label><input id="af-quota" class="text-input" maxlength="30" placeholder="open merit" value="' +
      esc(a.quota || "") + '"></div></div><p><button type="button" class="role-btn secondary small-btn" id="af-save" data-id="' + esc(a.id) + '">Save marks and seat</button> ' +
      '<small class="cc-meta">Correct these from the result cards; merit lists use them. Seat: the quota name (e.g. sports), empty for open merit.</small></p>';
    if (a.documents.length) {
      html += '<h3 class="ab-h3">Documents</h3><ul class="ab-list">' + a.documents.map(function (d) {
        const st = d.status === "ACCEPTED" ? pill("Accepted", "ok") : d.status === "REJECTED" ? pill("Not accepted", "bad") : pill("To check", "info");
        return '<li class="ab-docrow"><span><b>' + esc(d.label) + "</b> " + st + '<br><small class="cc-meta">' + esc(d.filename) + " · " + Math.max(1, Math.round(d.size / 1024)) + " KB · " +
          esc(when(d.created_at)) + (d.note ? " · " + esc(d.note) : "") + "</small></span>" +
          '<span class="ab-row-actions"><a class="link-btn" target="_blank" rel="noopener" href="' + esc(d.url) + '">View</a>' +
          (d.status !== "ACCEPTED" ? '<button type="button" class="link-btn" data-doc="' + esc(d.id) + '" data-to="ACCEPTED">Accept</button>' : "") +
          (d.status !== "REJECTED" ? '<button type="button" class="link-btn danger" data-doc="' + esc(d.id) + '" data-to="REJECTED">Not accepted…</button>' : "") +
          "</span></li>";
      }).join("") + "</ul>";
    }
    if (a.fee_due) {
      html += '<h3 class="ab-h3">Processing fee: ' + esc(rs(a.fee_due)) + "</h3>";
      if (!a.payments.length) html += '<p class="cc-meta">Not paid yet.</p>';
      html += '<ul class="ab-list">' + a.payments.map(function (p) {
        const st = p.status === "CONFIRMED" ? pill("Paid", "ok") : p.status === "REJECTED" ? pill("Not confirmed", "bad") : pill("To confirm", "info");
        return '<li class="ab-docrow"><span><b>' + esc(rs(p.amount)) + "</b> · " + esc(METHOD[p.method] || p.method) + " · TID <b>" + esc(p.txn_id) + "</b> " + st +
          '<br><small class="cc-meta">Sent ' + esc(when(p.created_at)) + (p.note ? " · " + esc(p.note) : "") + "</small></span>" +
          '<span class="ab-row-actions">' + (p.screenshot ? '<a class="link-btn" target="_blank" rel="noopener" href="' + esc(p.screenshot) + '">Screenshot</a>' : "") +
          (p.status !== "CONFIRMED" ? '<button type="button" class="link-btn" data-pay="' + esc(p.id) + '" data-to="CONFIRMED">Paid ✓</button>' : "") +
          (p.status !== "REJECTED" ? '<button type="button" class="link-btn danger" data-pay="' + esc(p.id) + '" data-to="REJECTED">Not paid…</button>' : "") +
          "</span></li>";
      }).join("") + "</ul>";
    }
    box.innerHTML = html;
    box.setAttribute("data-app", id);
  }
  document.addEventListener("ab:app-open", function (e) { drawApp(e.detail.id); });
  $("ab-app-portal").addEventListener("click", async function (e) {
    const f = e.target.closest("#af-save");
    if (f) {
      const n = function (id) { const v = $(id).value.trim(); return v === "" ? null : +v; };
      const r = await VA.fetchJson(API + "/applications/" + f.getAttribute("data-id") + "/facts", json("PATCH",
        { matric_pct: n("af-matric"), inter_pct: n("af-inter"), quota: $("af-quota").value.trim().toLowerCase().replace(/[^a-z0-9]+/g, "_") }));
      return VA.toast(r.ok ? "Saved." : msg(r, "Could not save."), r.ok ? undefined : "error");
    }
    const b = e.target.closest("[data-doc],[data-pay]"); if (!b) return;
    const isDoc = b.hasAttribute("data-doc"), to = b.getAttribute("data-to");
    let note = "";
    if (to === "REJECTED") {
      note = await VA.ask({ title: isDoc ? "Document not accepted" : "Payment not confirmed", label: "Why? (the applicant is emailed this)",
        intro: isDoc ? "e.g. The photo is blurred, please send a clear one." : "e.g. No payment with this transaction ID reached us.", ok: "Send", danger: true, required: true });
      if (note === null) return;
    }
    const url = isDoc ? API + "/documents/" + b.getAttribute("data-doc") : API + "/payments/" + b.getAttribute("data-pay");
    const r = await VA.fetchJson(url, json("PATCH", { status: to, note: note || "" }));
    if (!r.ok) return VA.toast(msg(r, "Could not save."), "error");
    VA.toast(to === "REJECTED" ? "Saved. The applicant has been emailed." : isDoc ? "Accepted." : "Marked as paid. The applicant has been emailed.");
    drawApp($("ab-app-portal").getAttribute("data-app"));
    document.dispatchEvent(new CustomEvent("ab:apps-changed"));
  });

  // ------------------------------------------------------------------ visits
  async function loadVisits() {
    const r = await VA.fetchJson(API + "/visits?when=" + $("vs-when").value);
    if (!r.ok) return;
    const rows = r.body.visits;
    if ($("vs-when").value === "upcoming") count("ab-n-visits", r.body.today);
    $("vs-empty").hidden = rows.length > 0;
    $("vs-rows").innerHTML = rows.map(function (v) {
      return "<tr><td>" + esc(v.label) + "</td><td>" + esc(v.name) + '</td><td><a href="tel:' + esc(v.phone.replace(/[^0-9+]/g, "")) + '">' + esc(v.phone) + "</a></td><td>" +
        esc(v.email) + '</td><td><select class="select-input small-select" data-visit="' + esc(v.id) + '" aria-label="Status">' + Object.keys(VISIT).map(function (k) {
          return '<option value="' + k + '"' + (k === v.status ? " selected" : "") + ">" + VISIT[k] + "</option>"; }).join("") + "</select></td>" +
        '<td><input class="text-input" data-visit-notes="' + esc(v.id) + '" maxlength="2000" value="' + esc(v.notes) + '" placeholder="Notes" aria-label="Notes"></td></tr>';
    }).join("");
  }
  $("vs-when").addEventListener("change", loadVisits);
  $("vs-rows").addEventListener("change", async function (e) {
    const s = e.target.closest("[data-visit]"), n = e.target.closest("[data-visit-notes]");
    const id = s ? s.getAttribute("data-visit") : n ? n.getAttribute("data-visit-notes") : null; if (!id) return;
    const r = await VA.fetchJson(API + "/visits/" + id, json("PATCH", s ? { status: s.value } : { notes: n.value }));
    VA.toast(r.ok ? "Saved." : msg(r, "Could not save."), r.ok ? undefined : "error");
  });

  // ------------------------------------------------------------------ live chat
  let liveOpen = null, liveLast = 0, liveTimer = null;
  async function loadLive() {
    const r = await VA.fetchJson(API + "/live");
    if (!r.ok) return;
    count("ab-n-live", r.body.waiting);
    const chats = r.body.chats;
    $("lv-empty").hidden = chats.length > 0;
    $("lv-list").innerHTML = chats.map(function (c) {
      return '<li><button type="button" class="ab-chat-item' + (c.id === liveOpen ? " active" : "") + '" data-live="' + esc(c.id) + '"><b>' + esc(c.who) + "</b> " +
        (c.waiting ? pill("Waiting", "warn") : c.live === "ACTIVE" ? pill("Talking", "ok") : pill("Ended", "none")) +
        '<br><small class="cc-meta">' + esc(c.since) + " · " + esc(c.last) + "</small></button></li>";
    }).join("");
  }
  function liveLine(m) {
    const p = document.createElement("p");
    p.className = "ab-bubble " + (m.from === "visitor" ? "me" : m.from === "staff" ? "staff" : "bot");
    p.textContent = m.text;
    $("lv-log").appendChild(p);
  }
  async function pollChat() {
    if (!liveOpen) return;
    const r = await VA.fetchJson(API + "/live/" + liveOpen + "?after=" + liveLast);
    if (!r.ok) return;
    r.body.messages.forEach(function (m) { liveLine(m); liveLast = Math.max(liveLast, m.id); });
    if (r.body.messages.length) $("lv-log").scrollTop = $("lv-log").scrollHeight;
    $("lv-form").hidden = !(r.body.live === "WAITING" || r.body.live === "ACTIVE");
    $("lv-end").hidden = $("lv-form").hidden;
  }
  $("lv-list").addEventListener("click", function (e) {
    const b = e.target.closest("[data-live]"); if (!b) return;
    liveOpen = b.getAttribute("data-live"); liveLast = 0;
    $("lv-log").innerHTML = ""; $("lv-chat").hidden = false;
    $("lv-who").textContent = b.querySelector("b").textContent;
    pollChat().then(function () { $("lv-text").focus(); });
    loadLive();
  });
  $("lv-form").addEventListener("submit", async function (e) {
    e.preventDefault();
    const t = $("lv-text").value.trim(); if (!t || !liveOpen) return;
    $("lv-text").value = "";
    const r = await VA.fetchJson(API + "/live/" + liveOpen, json("POST", { text: t }));
    if (!r.ok) return VA.toast(msg(r, "Could not send."), "error");
    pollChat(); loadLive();
  });
  $("lv-end").addEventListener("click", async function () {
    if (!liveOpen) return;
    await VA.fetchJson(API + "/live/" + liveOpen + "/end", json("POST", {}));
    pollChat(); loadLive();
  });
  function liveTick() {
    clearTimeout(liveTimer);
    if (document.visibilityState === "visible") { loadLive(); pollChat(); }
    liveTimer = setTimeout(liveTick, 5000);
  }

  // ------------------------------------------------------------------ campaigns and the website code
  async function drawCampaignStats() {
    const r = await VA.fetchJson(API + "/campaigns");
    if (!r.ok) return;
    $("cp-rows").innerHTML = r.body.campaigns.map(function (c) {
      const tools = c.link ? '<button type="button" class="link-btn" data-copy="' + esc(c.link) + '">Copy link</button>' +
        (c.qr ? ' <a class="link-btn" href="' + esc(c.qr) + '" download>QR code</a> <button type="button" class="link-btn danger" data-cp-remove="' + esc(c.slug) + '">Remove</button>' : "") : "";
      return "<tr><td><b>" + esc(c.name) + "</b>" + (c.slug && c.slug !== "website" ? '<br><small class="cc-meta">?src=' + esc(c.slug) + "</small>" : "") + "</td><td>" + c.chats +
        "</td><td>" + c.applications + "</td><td>" + c.admitted + "</td><td>" + c.visits + "</td><td>" + tools + "</td></tr>";
    }).join("");
  }
  $("cp-rows").addEventListener("click", async function (e) {
    const c = e.target.closest("[data-copy]"), rm = e.target.closest("[data-cp-remove]");
    if (c) {
      try { await navigator.clipboard.writeText(c.getAttribute("data-copy")); VA.toast("Link copied."); } catch (err) { VA.toast(c.getAttribute("data-copy")); }
    }
    if (rm) {
      const list = data.portal.campaigns.filter(function (x) { return x.slug !== rm.getAttribute("data-cp-remove"); });
      await savePortal({ campaigns: list }, "Campaign removed. Its numbers stay in the totals.");
    }
  });
  $("cp-form").addEventListener("submit", async function (e) {
    e.preventDefault();
    const name = $("cp-name").value.trim(); if (name.length < 2) return;
    let slug = slugify(name);
    const list = (data.portal.campaigns || []).slice();
    while (list.some(function (x) { return x.slug === slug; }) || slug === "website") slug = slug.slice(0, 34) + "-" + Math.floor(Math.random() * 90 + 10);
    list.push({ slug: slug, name: name });
    if (await savePortal({ campaigns: list }, "Campaign added. Copy its link or download its QR code.")) $("cp-name").value = "";
  });
  $("cp-embed-copy").addEventListener("click", async function () {
    try { await navigator.clipboard.writeText($("cp-embed").value); VA.toast("Code copied. Paste it on your website."); }
    catch (err) { $("cp-embed").select(); VA.toast("Press Ctrl+C to copy."); }
  });

  loadPortal(); loadVisits(); liveTick();
})();
