(function () {
  "use strict";

  // Admin → Admission bot. API: /api/v1/admission-bot/admin
  const VA = window.VistAdmin, esc = VA.escapeHtml;
  const $ = function (id) { return document.getElementById(id); };
  const API = "/api/v1/admission-bot/admin";
  const KIND = { text: "Written answer", programs: "Programs", fees: "Fee structure", apply: "Apply for admission", ai: "Any other question (AI)",
    callback: "Ask the office to call me", link: "Link", merit: "Eligibility and merit", calculator: "Fee calculator", status: "Check my application",
    visit: "Book a campus visit", human: "Talk to an admission officer" };
  const TYPE = { text: "Text", phone: "Phone", cnic: "CNIC / B-form", email: "Email", marks: "Marks", number: "Number", program: "Program", choice: "One of a list" };
  const RULE = { required: "Required", optional: "Optional", off: "Off" };
  const APP_STATUS = { NEW: "New", CALLED: "Called", DOCUMENTS: "Documents needed", INTERVIEW: "Interview / test", ADMITTED: "Admitted", NOT_ADMITTED: "Not admitted", WITHDRAWN: "Withdrawn" };
  const CB_STATUS = { NEW: "New", CONTACTED: "Contacted", ADMITTED: "Admitted", NOT_INTERESTED: "Not interested" };
  const THEMES = [["classic", "Classic", "Your colour, light and clear"], ["whatsapp", "WhatsApp style", "Green chat, feels familiar"],
    ["minimal", "Minimal", "Plain white, no frills"], ["dark", "Dark", "Easy on the eyes at night"]];
  let settings = null, items = [], fields = [], apps = [], editingItem = null, editingField = null, openApp = null;

  function msg(r, fallback) { return (r.body && r.body.error && r.body.error.message) || fallback; }
  function json(method, body) { return { method: method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }; }
  function when(iso) { return iso ? new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : ""; }
  function count(id, n) { const b = $(id); b.textContent = n; b.hidden = !n; }
  function modal(id, on) { const d = $(id); if (on) d.showModal(); else d.close(); }
  document.querySelectorAll("dialog [data-close]").forEach(function (b) { b.addEventListener("click", function () { b.closest("dialog").close(); }); });

  // ------------------------------------------------------------------ set-up and look
  async function loadSettings() {
    const r = await VA.fetchJson(API + "/settings");
    if (!r.ok) return VA.toast(msg(r, "Could not load the bot's settings."), "error");
    settings = r.body;
    const owner = $("ab-owner");
    owner.hidden = settings.owner_enabled;
    owner.className = "dash-alert";
    owner.textContent = "Your portal provider hasn't switched the admission bot on for this institute yet. You can set everything up now and test it in the “Try it” chat; people will see it once it is switched on.";
    $("ab-enabled").checked = settings.enabled; $("ab-signin").checked = settings.show_on_signin; $("ab-link").checked = settings.public_link;
    $("ab-name").value = settings.bot_name; $("ab-phone").value = settings.office_phone; $("ab-view").value = settings.view || "whatsapp"; $("ab-wa").value = settings.whatsapp || ""; $("ab-greeting").value = settings.greeting;
    $("ab-greeting").placeholder = settings.default_greeting; $("ab-after").value = settings.after_submit;
    $("ab-accent").value = settings.accent; $("ab-launcher").value = settings.launcher_text;
    drawThemes(settings.theme);
    drawWhere();
    radio("ab-pmode", settings.programs_mode); radio("ab-fmode", settings.fees_mode);
    $("ab-programs").innerHTML = settings.programs.length ? settings.programs.map(function (p) {
      const on = settings.programs_mode === "all" || p.public;
      return '<label class="check-row"><input type="checkbox" value="' + esc(p.id) + '"' + (on ? " checked" : "") + " /> " + esc(p.name) +
        (p.years ? ' <small class="cc-meta">' + p.years + " year" + (p.years === 1 ? "" : "s") + "</small>" : "") + "</label>";
    }).join("") : '<p class="empty-state">No programs yet.</p>';
    $("ab-fees").innerHTML = settings.fee_structures.length ? settings.fee_structures.map(function (f) {
      const on = settings.fees_mode === "chosen" ? f.public : f.shown;
      return '<label class="check-row"><input type="checkbox" value="' + esc(f.id) + '"' + (on ? " checked" : "") + " /> " + esc(f.name) +
        ' <small class="cc-meta">' + esc(f.term) + " · Rs " + Math.round(f.amount).toLocaleString() + (f.instalments > 1 ? " in " + f.instalments : "") + "</small></label>";
    }).join("") : '<p class="empty-state">No fee structures yet.</p>';
  }
  // Where people can see the bot right now, and why not when they can't (saved settings, not unsaved ticks)
  function drawWhere() {
    const why = !settings.owner_enabled ? "waiting for your portal provider to switch the bot on" : !settings.enabled ? "the bot is off (tick “Bot is on”)" : "";
    const line = function (id, on, yes, tick) {
      const el = $(id);
      const shown = !why && on;
      el.className = "ab-where-line " + (shown ? "is-on" : "is-off");
      el.textContent = (shown ? "✓ " : "✕ ") + yes + (shown ? ": visible now." : ": not visible, " + (why || tick) + ".");
    };
    line("ab-where-signin", settings.show_on_signin, "Sign-in page chat button", "“On the sign-in page” is not ticked");
    line("ab-where-link", settings.public_link, "Public link", "“Public link” is not ticked");
    $("ab-link-url").value = window.location.origin + "/admissions-chat";
    const bl = $("ab-where-blanks");
    bl.hidden = !settings.blanks.length;
    bl.textContent = settings.blanks.length ? "Fill in the blanks in Menu & answers: " + settings.blanks.map(function (b) {
      return b.title + " (" + b.blanks.join(", ") + ")";
    }).join("; ") + ". Until then, visitors don't see the lines with blanks." : "";
  }
  $("ab-link-copy").addEventListener("click", async function () {
    const v = $("ab-link-url").value;
    try { await navigator.clipboard.writeText(v); VA.toast("Link copied."); }
    catch (e) { $("ab-link-url").select(); VA.toast("Press Ctrl+C to copy the link."); }
  });

  function radio(name, value) {
    document.querySelectorAll('input[name="' + name + '"]').forEach(function (r) { r.checked = r.value === value; });
    ticksFollow();
  }
  // The ticks only matter for "Only the ones I tick"; otherwise they show what the bot uses and can't be changed.
  function ticksFollow() {
    const pm = (document.querySelector('input[name="ab-pmode"]:checked') || {}).value, fm = (document.querySelector('input[name="ab-fmode"]:checked') || {}).value;
    $("ab-programs").querySelectorAll("input").forEach(function (i) { i.disabled = pm !== "chosen"; });
    $("ab-fees").querySelectorAll("input").forEach(function (i) { i.disabled = fm !== "chosen"; });
    $("ab-fees").hidden = fm === "none";
  }
  document.addEventListener("change", function (e) { if (e.target && (e.target.name === "ab-pmode" || e.target.name === "ab-fmode")) ticksFollow(); });
  function drawThemes(current) {
    $("ab-themes").innerHTML = THEMES.map(function (t) {
      const on = t[0] === current;
      return '<button type="button" role="radio" aria-checked="' + on + '" class="ab-theme t-' + t[0] + (on ? " on" : "") + '" data-theme="' + t[0] + '">' +
        '<span class="ab-theme-pic" aria-hidden="true"><i></i><i></i><i></i></span><b>' + esc(t[1]) + "</b><small>" + esc(t[2]) + "</small></button>";
    }).join("");
  }
  $("ab-themes").addEventListener("click", function (e) {
    const b = e.target.closest("[data-theme]"); if (!b) return;
    drawThemes(b.getAttribute("data-theme"));
  });
  async function saveSettings(body, btn, done) {
    btn.disabled = true;
    const r = await VA.fetchJson(API + "/settings", json("PUT", body));
    btn.disabled = false;
    if (!r.ok) return VA.toast(msg(r, "Could not save."), "error");
    VA.toast(done || "Saved.");
    await loadSettings();
    tryStart();
  }
  $("ab-save").addEventListener("click", function () {
    const on = document.querySelector("#ab-themes [aria-checked=true]");
    saveSettings({ enabled: $("ab-enabled").checked, show_on_signin: $("ab-signin").checked, public_link: $("ab-link").checked,
      bot_name: $("ab-name").value.trim() || "Admissions assistant", office_phone: $("ab-phone").value.trim(), greeting: $("ab-greeting").value,
      after_submit: $("ab-after").value, theme: on ? on.getAttribute("data-theme") : "classic", accent: $("ab-accent").value,
      launcher_text: $("ab-launcher").value.trim() || "Questions about admission?", view: $("ab-view").value, whatsapp: $("ab-wa").value.trim() }, $("ab-save"));
  });
  $("ab-save-public").addEventListener("click", function () {
    const ids = function (box) { return Array.prototype.map.call($(box).querySelectorAll("input:checked"), function (i) { return i.value; }); };
    const pm = document.querySelector('input[name="ab-pmode"]:checked'), fm = document.querySelector('input[name="ab-fmode"]:checked');
    saveSettings({ programs_mode: pm ? pm.value : "all", fees_mode: fm ? fm.value : "latest",
      public_program_ids: ids("ab-programs"), public_fee_structure_ids: ids("ab-fees") }, $("ab-save-public"), "Saved. Try it to see what the bot says now.");
  });

  // ------------------------------------------------------------------ menu
  async function loadMenu() {
    const r = await VA.fetchJson(API + "/menu");
    if (!r.ok) return VA.toast(msg(r, "Could not load the menu."), "error");
    items = r.body.items;
    let n = 0;
    $("ab-items").innerHTML = items.map(function (it, i) {
      const shown = it.is_active && it.kind !== "ai";
      if (shown) n += 1;
      const preview = it.kind === "text" ? it.answer : it.kind === "link" ? it.url : "";
      return '<li class="ab-row' + (shown ? "" : " off") + '"><span class="ab-num">' + (shown ? n : "–") + '</span><div class="ab-row-text"><b>' + esc(it.title) +
        '</b><small class="cc-meta">' + esc(KIND[it.kind] || it.kind) + (it.is_active ? "" : " · hidden") + (it.kind === "ai" ? " · comes with AI answers" : "") + "</small>" +
        (preview ? '<span class="ab-preview">' + esc(preview.slice(0, 160)) + (preview.length > 160 ? "…" : "") + "</span>" : "") + "</div>" +
        '<span class="ab-row-btns"><button type="button" class="icon-btn" data-up="' + i + '" aria-label="Move up"' + (i === 0 ? " disabled" : "") + ">↑</button>" +
        '<button type="button" class="icon-btn" data-down="' + i + '" aria-label="Move down"' + (i === items.length - 1 ? " disabled" : "") + ">↓</button>" +
        '<button type="button" class="role-btn small-btn secondary-btn" data-edit="' + esc(it.id) + '">Edit</button>' +
        '<button type="button" class="role-btn small-btn secondary-btn danger-btn" data-del="' + esc(it.id) + '">Delete</button></span></li>';
    }).join("");
  }
  async function reorder(url, list, from, to, reload) {
    if (to < 0 || to >= list.length) return;
    const ids = list.map(function (x) { return x.id; });
    const t = ids[from]; ids[from] = ids[to]; ids[to] = t;
    const r = await VA.fetchJson(API + url, json("PUT", { ids: ids }));
    if (!r.ok) return VA.toast(msg(r, "Could not move it."), "error");
    await reload(); tryStart();
  }
  function openItem(it) {
    editingItem = it || null;
    $("ab-item-title").textContent = it ? "Edit menu question" : "New menu question";
    $("ab-item-text").value = it ? it.title : ""; $("ab-item-kind").value = it ? it.kind : "text";
    $("ab-item-answer").value = it ? it.answer : ""; $("ab-item-url").value = it ? it.url : ""; $("ab-item-active").checked = it ? it.is_active : true;
    $("ab-item-error").hidden = true; itemKind(); modal("ab-item-modal", true); $("ab-item-text").focus();
  }
  function itemKind() {
    const k = $("ab-item-kind").value;
    $("ab-item-answer-wrap").hidden = !(k === "text" || k === "link");
    $("ab-item-url-wrap").hidden = k !== "link";
    $("ab-item-answer").previousElementSibling.textContent = k === "link" ? "A line before the link (optional)" : "Answer";
  }
  $("ab-item-kind").addEventListener("change", itemKind);
  $("ab-add-item").addEventListener("click", function () { openItem(null); });
  $("ab-items").addEventListener("click", async function (e) {
    const up = e.target.closest("[data-up]"), down = e.target.closest("[data-down]"), ed = e.target.closest("[data-edit]"), del = e.target.closest("[data-del]");
    if (up) return reorder("/menu/order", items, +up.getAttribute("data-up"), +up.getAttribute("data-up") - 1, loadMenu);
    if (down) return reorder("/menu/order", items, +down.getAttribute("data-down"), +down.getAttribute("data-down") + 1, loadMenu);
    if (ed) return openItem(items.find(function (x) { return x.id === ed.getAttribute("data-edit"); }));
    if (del) {
      const it = items.find(function (x) { return x.id === del.getAttribute("data-del"); });
      if (!await VA.ask({ title: "Delete “" + it.title + "”?", intro: "It is taken out of the menu. To keep it for later, edit it and untick “Shown in the menu”.", danger: true, ok: "Delete", input: "none" })) return;
      const r = await VA.fetchJson(API + "/menu/" + it.id, { method: "DELETE" });
      if (!r.ok) return VA.toast(msg(r, "Could not delete it."), "error");
      await loadMenu(); tryStart();
    }
  });
  $("ab-item-form").addEventListener("submit", async function (e) {
    e.preventDefault();
    const body = { title: $("ab-item-text").value.trim(), kind: $("ab-item-kind").value, answer: $("ab-item-answer").value, url: $("ab-item-url").value.trim(),
      is_active: $("ab-item-active").checked };
    const r = await VA.fetchJson(API + "/menu" + (editingItem ? "/" + editingItem.id : ""), json(editingItem ? "PUT" : "POST", body));
    if (!r.ok) { $("ab-item-error").textContent = msg(r, "Could not save. Give the question at least two letters."); $("ab-item-error").hidden = false; return; }
    modal("ab-item-modal", false); VA.toast("Saved."); await loadMenu(); tryStart();
  });

  // ------------------------------------------------------------------ application form
  async function loadForm() {
    const r = await VA.fetchJson(API + "/form");
    if (!r.ok) return VA.toast(msg(r, "Could not load the form."), "error");
    fields = r.body.fields;
    let n = 0;
    $("ab-fields").innerHTML = fields.map(function (f, i) {
      const on = f.rule !== "off";
      if (on) n += 1;
      return '<li class="ab-row' + (on ? "" : " off") + '"><span class="ab-num">' + (on ? n : "–") + '</span><div class="ab-row-text"><b>' + esc(f.label) + "</b>" +
        '<span class="ab-preview">' + esc(f.prompt) + '</span><small class="cc-meta">' + esc(TYPE[f.type] || f.type) + " · " + esc(RULE[f.rule]) +
        (f.locked ? " · always asked" : "") + (f.choices.length ? " · " + esc(f.choices.join(", ")) : "") + "</small></div>" +
        '<span class="ab-row-btns"><button type="button" class="icon-btn" data-up="' + i + '" aria-label="Move up"' + (i === 0 ? " disabled" : "") + ">↑</button>" +
        '<button type="button" class="icon-btn" data-down="' + i + '" aria-label="Move down"' + (i === fields.length - 1 ? " disabled" : "") + ">↓</button>" +
        '<button type="button" class="role-btn small-btn secondary-btn" data-edit="' + esc(f.id) + '">Edit</button>' +
        (f.custom ? '<button type="button" class="role-btn small-btn secondary-btn danger-btn" data-del="' + esc(f.id) + '">Delete</button>' : "") + "</span></li>";
    }).join("");
  }
  function fieldType() { $("ab-field-choices-wrap").hidden = $("ab-field-type").value !== "choice"; }
  $("ab-field-type").addEventListener("change", fieldType);
  function openField(f) {
    editingField = f || null;
    $("ab-field-title").textContent = f ? "Edit question" : "New question";
    $("ab-field-label").value = f ? f.label : ""; $("ab-field-prompt").value = f ? f.prompt : "";
    $("ab-field-type").value = f ? f.type : "text"; $("ab-field-rule").value = f ? f.rule : "required";
    $("ab-field-choices").value = f ? f.choices.join("\n") : "";
    $("ab-field-type").disabled = !!(f && f.locked); $("ab-field-rule").disabled = !!(f && f.locked);
    $("ab-field-error").hidden = true; fieldType(); modal("ab-field-modal", true); $("ab-field-label").focus();
  }
  $("ab-add-field").addEventListener("click", function () { openField(null); });
  $("ab-fields").addEventListener("click", async function (e) {
    const up = e.target.closest("[data-up]"), down = e.target.closest("[data-down]"), ed = e.target.closest("[data-edit]"), del = e.target.closest("[data-del]");
    if (up) return reorder("/form/order", fields, +up.getAttribute("data-up"), +up.getAttribute("data-up") - 1, loadForm);
    if (down) return reorder("/form/order", fields, +down.getAttribute("data-down"), +down.getAttribute("data-down") + 1, loadForm);
    if (ed) return openField(fields.find(function (x) { return x.id === ed.getAttribute("data-edit"); }));
    if (del) {
      const f = fields.find(function (x) { return x.id === del.getAttribute("data-del"); });
      if (!await VA.ask({ title: "Delete “" + f.label + "”?", intro: "Applications already received keep their answer to it.", danger: true, ok: "Delete", input: "none" })) return;
      const r = await VA.fetchJson(API + "/form/" + f.id, { method: "DELETE" });
      if (!r.ok) return VA.toast(msg(r, "Could not delete it."), "error");
      await loadForm(); tryStart();
    }
  });
  $("ab-field-form").addEventListener("submit", async function (e) {
    e.preventDefault();
    const body = { label: $("ab-field-label").value.trim(), prompt: $("ab-field-prompt").value.trim(), type: $("ab-field-type").value, rule: $("ab-field-rule").value,
      choices: $("ab-field-choices").value.split("\n").map(function (x) { return x.trim(); }).filter(Boolean) };
    const r = await VA.fetchJson(API + "/form" + (editingField ? "/" + editingField.id : ""), json(editingField ? "PUT" : "POST", body));
    if (!r.ok) { $("ab-field-error").textContent = msg(r, "Could not save. Fill in the name and what the bot asks."); $("ab-field-error").hidden = false; return; }
    modal("ab-field-modal", false); VA.toast("Saved."); await loadForm(); tryStart();
  });

  // ------------------------------------------------------------------ applications, call-backs, unanswered, chats
  function statusSelect(map, value, attr) {
    return '<select class="select-input small-select" ' + attr + ' aria-label="Status">' + Object.keys(map).map(function (k) {
      return '<option value="' + k + '"' + (k === value ? " selected" : "") + ">" + esc(map[k]) + "</option>";
    }).join("") + "</select>";
  }
  let appTimer = null;
  async function loadApps() {
    const q = new URLSearchParams();
    if ($("ab-app-status").value) q.set("status", $("ab-app-status").value);
    if ($("ab-app-q").value.trim()) q.set("q", $("ab-app-q").value.trim());
    if ($("ab-app-pay").value) q.set("pay", $("ab-app-pay").value);
    const r = await VA.fetchJson(API + "/applications" + (q.toString() ? "?" + q : ""));
    if (!r.ok) return VA.toast(msg(r, "Could not load the applications."), "error");
    apps = r.body.applications;
    count("ab-n-apps", r.body.counts.NEW || 0);
    $("ab-apps-empty").hidden = apps.length > 0;
    $("ab-apps").innerHTML = apps.map(function (a) {
      return '<tr><td><button type="button" class="link-btn" data-open="' + esc(a.id) + '">' + esc(a.ref) + "</button></td><td>" + esc(a.name) + "</td><td>" + esc(a.program) +
        "</td><td>" + esc(a.phone) + "</td><td>" + esc(when(a.created_at)) + "</td><td>" + statusSelect(APP_STATUS, a.status, 'data-app="' + esc(a.id) + '"') +
        "</td><td>" + payPill(a) +
        '</td><td><button type="button" class="link-btn ab-note" data-open="' + esc(a.id) + '">' + (a.notes ? esc(short(a.notes)) : "Add a note") + "</button></td></tr>";
    }).join("");
    $("ab-app-xlsx").href = API + "/applications/export.xlsx" + ($("ab-app-status").value ? "?status=" + encodeURIComponent($("ab-app-status").value) : "");
  }
  const PAY = { DUE: ["Not paid", "warn"], SUBMITTED: ["To confirm", "info"], PAID: ["Paid", "ok"], REJECTED: ["Not confirmed", "bad"] };
  function payPill(a) { const p = PAY[a.payment_status]; return p ? '<span class="ab-pill ' + p[1] + '">' + esc(p[0]) + "</span>" : '<span class="cc-meta">—</span>'; }
  function short(t) { t = String(t).replace(/\s+/g, " "); return t.length > 40 ? t.slice(0, 39) + "…" : t; }
  $("ab-app-status").innerHTML = '<option value="">All</option>' + Object.keys(APP_STATUS).map(function (k) { return '<option value="' + k + '">' + esc(APP_STATUS[k]) + "</option>"; }).join("");
  $("ab-app-status").addEventListener("change", loadApps);
  $("ab-app-pay").addEventListener("change", loadApps);
  document.addEventListener("ab:apps-changed", function () { loadApps(); });
  $("ab-app-q").addEventListener("input", function () { clearTimeout(appTimer); appTimer = setTimeout(loadApps, 300); });
  async function setAppStatus(id, status, notes) {
    const body = { status: status };
    if (notes !== undefined) body.notes = notes;
    const r = await VA.fetchJson(API + "/applications/" + id, json("PATCH", body));
    if (!r.ok) { VA.toast(msg(r, "Could not save."), "error"); return false; }
    VA.toast("Saved."); loadApps(); return true;
  }
  $("ab-apps").addEventListener("change", function (e) { const s = e.target.closest("[data-app]"); if (s) setAppStatus(s.getAttribute("data-app"), s.value); });
  $("ab-apps").addEventListener("click", function (e) {
    const b = e.target.closest("[data-open]"); if (!b) return;
    openApp = apps.find(function (x) { return x.id === b.getAttribute("data-open"); });
    $("ab-app-title").textContent = openApp.ref + " · " + openApp.name;
    $("ab-app-meta").textContent = "Received " + when(openApp.created_at) + " from the " + (openApp.channel === "whatsapp" ? "WhatsApp" : openApp.channel === "link" ? "public link" : "sign-in page") + " chat.";
    $("ab-app-answers").innerHTML = openApp.answers.map(function (x) { return "<dt>" + esc(x.label) + "</dt><dd>" + esc(x.value) + "</dd>"; }).join("");
    $("ab-app-set").innerHTML = Object.keys(APP_STATUS).map(function (k) { return '<option value="' + k + '"' + (k === openApp.status ? " selected" : "") + ">" + esc(APP_STATUS[k]) + "</option>"; }).join("");
    $("ab-app-notes").value = openApp.notes || "";
    $("ab-app-portal").innerHTML = "";
    modal("ab-app-modal", true);
    document.dispatchEvent(new CustomEvent("ab:app-open", { detail: { id: openApp.id } }));
  });
  $("ab-app-save").addEventListener("click", async function () {
    if (await setAppStatus(openApp.id, $("ab-app-set").value, $("ab-app-notes").value)) modal("ab-app-modal", false);
  });

  let calls = [], openCall = null;
  async function loadCalls() {
    const st = $("ab-cb-status").value;
    const r = await VA.fetchJson(API + "/callbacks" + (st ? "?status=" + encodeURIComponent(st) : ""));
    if (!r.ok) return;
    calls = r.body.callbacks;
    if (!st) count("ab-n-calls", calls.filter(function (c) { return c.status === "NEW"; }).length);
    $("ab-calls-empty").hidden = calls.length > 0;
    $("ab-calls").innerHTML = calls.map(function (c) {
      return "<tr><td>" + esc(c.name) + '</td><td><a href="tel:' + esc(c.phone.replace(/[^0-9+]/g, "")) + '">' + esc(c.phone) + "</a></td><td>" + esc(c.program || "—") +
        "</td><td>" + esc(when(c.created_at)) + "</td><td>" + statusSelect(CB_STATUS, c.status, 'data-cb="' + esc(c.id) + '"') +
        '</td><td><button type="button" class="link-btn ab-note" data-cb-open="' + esc(c.id) + '">' + (c.notes ? esc(short(c.notes)) : "Add a note") + "</button></td></tr>";
    }).join("");
    $("ab-cb-xlsx").href = API + "/callbacks/export.xlsx" + (st ? "?status=" + encodeURIComponent(st) : "");
  }
  $("ab-cb-status").innerHTML = '<option value="">All</option>' + Object.keys(CB_STATUS).map(function (k) { return '<option value="' + k + '">' + esc(CB_STATUS[k]) + "</option>"; }).join("");
  $("ab-cb-status").addEventListener("change", loadCalls);
  async function saveCall(id, body) {
    const r = await VA.fetchJson(API + "/callbacks/" + id, json("PATCH", body));
    if (!r.ok) { VA.toast(msg(r, "Could not save."), "error"); return false; }
    VA.toast("Saved."); loadCalls(); return true;
  }
  $("ab-calls").addEventListener("change", function (e) {
    const s = e.target.closest("[data-cb]"); if (s) saveCall(s.getAttribute("data-cb"), { status: s.value });
  });
  $("ab-calls").addEventListener("click", function (e) {
    const b = e.target.closest("[data-cb-open]"); if (!b) return;
    openCall = calls.find(function (x) { return x.id === b.getAttribute("data-cb-open"); });
    $("ab-cb-title").textContent = openCall.name + " · " + openCall.phone;
    $("ab-cb-meta").textContent = "Asked " + when(openCall.created_at) + (openCall.program ? " about " + openCall.program : "") + ".";
    $("ab-cb-set").innerHTML = Object.keys(CB_STATUS).map(function (k) { return '<option value="' + k + '"' + (k === openCall.status ? " selected" : "") + ">" + esc(CB_STATUS[k]) + "</option>"; }).join("");
    $("ab-cb-notes").value = openCall.notes || "";
    modal("ab-cb-modal", true);
  });
  $("ab-cb-save").addEventListener("click", async function () {
    if (await saveCall(openCall.id, { status: $("ab-cb-set").value, notes: $("ab-cb-notes").value })) modal("ab-cb-modal", false);
  });

  async function loadUnanswered() {
    const r = await VA.fetchJson(API + "/unanswered");
    if (!r.ok) return;
    const rows = r.body.questions;
    count("ab-n-un", rows.length);
    $("ab-un-empty").hidden = rows.length > 0;
    $("ab-un").innerHTML = rows.map(function (u) {
      return '<li class="ab-row"><div class="ab-row-text"><b>“' + esc(u.question) + '”</b><small class="cc-meta">asked ' + u.times + " time" + (u.times === 1 ? "" : "s") +
        " · last " + esc(when(u.last_at)) + '</small></div><span class="ab-row-btns"><button type="button" class="role-btn small-btn" data-add="' + esc(u.id) + '">Add to menu</button>' +
        '<button type="button" class="role-btn small-btn secondary-btn" data-done="' + esc(u.id) + '">Done</button></span></li>';
    }).join("");
    $("ab-un").dataset.rows = JSON.stringify(rows);
  }
  $("ab-un").addEventListener("click", async function (e) {
    const add = e.target.closest("[data-add]"), done = e.target.closest("[data-done]");
    const id = (add || done) && (add || done).getAttribute(add ? "data-add" : "data-done");
    if (!id) return;
    const u = JSON.parse($("ab-un").dataset.rows || "[]").find(function (x) { return x.id === id; });
    await VA.fetchJson(API + "/unanswered/" + id, { method: "DELETE" });
    loadUnanswered();
    if (add) {
      document.querySelector('[data-tab="menu"]').click();
      openItem(null);
      $("ab-item-text").value = u ? u.question.slice(0, 120) : "";
      $("ab-item-answer").focus();
    }
  });

  async function loadChats() {
    const r = await VA.fetchJson(API + "/chats");
    if (!r.ok) return;
    const rows = r.body.chats;
    $("ab-chats-hint").textContent = "Chats are kept for " + r.body.kept_days + " days. Click one to read it.";
    $("ab-chats-empty").hidden = rows.length > 0;
    $("ab-chats").innerHTML = rows.map(function (c) {
      return '<li><button type="button" class="ab-chat-row" data-chat="' + esc(c.id) + '"><b>' + esc(c.name || "Visitor") + '</b><small class="cc-meta">' +
        esc(c.channel === "whatsapp" ? "WhatsApp" : c.channel === "link" ? "Public link" : "Sign-in page") + " · " + c.messages + " messages · " + esc(when(c.last_at)) + "</small></button></li>";
    }).join("");
  }
  $("ab-chats").addEventListener("click", async function (e) {
    const b = e.target.closest("[data-chat]"); if (!b) return;
    const r = await VA.fetchJson(API + "/chats/" + b.getAttribute("data-chat"));
    if (!r.ok) return;
    const t = $("ab-transcript");
    t.hidden = false;
    t.innerHTML = r.body.messages.map(function (m) { return '<p class="ab-bubble ' + (m.from_bot ? "bot" : "me") + '">' + esc(m.text) + "</p>"; }).join("");
  });

  // ------------------------------------------------------------------ try it (nothing saved)
  let tryState = null;
  function bubble(text, me, options) {
    const log = $("ab-try-log");
    const p = document.createElement("div");
    p.className = "ab-bubble " + (me ? "me" : "bot");
    p.textContent = text;
    if (options && options.length) {
      const box = document.createElement("div");
      box.className = "ab-options";
      options.forEach(function (label, i) {
        const b = document.createElement("button");
        b.type = "button"; b.textContent = label; b.setAttribute("data-choice", String(i + 1));
        box.appendChild(b);
      });
      p.appendChild(box);
    }
    log.appendChild(p);
    log.scrollTop = log.scrollHeight;
  }
  async function trySend(body, shown) {
    if (shown) bubble(shown, true);
    $("ab-try-log").querySelectorAll(".ab-options button").forEach(function (b) { b.disabled = true; });
    const r = await VA.fetchJson(API + "/try", json("POST", Object.assign({ state: tryState }, body)));
    if (!r.ok) return bubble(msg(r, "The bot could not answer."), false);
    tryState = r.body.state;
    r.body.messages.forEach(function (m) { bubble(m.text + (m.upload ? "\n\n📎 (Here the visitor uploads: " + m.upload.label + ". Try it can't take files: tap an option below to carry on.)" : ""), false, m.options); });
    r.body.notes.forEach(function (n) { const p = document.createElement("p"); p.className = "ab-note"; p.textContent = n; $("ab-try-log").appendChild(p); });
  }
  function tryStart() { $("ab-try-log").innerHTML = ""; tryState = null; trySend({}); }
  $("ab-try-restart").addEventListener("click", tryStart);
  $("ab-try-log").addEventListener("click", function (e) {
    const b = e.target.closest("[data-choice]"); if (!b || b.disabled) return;
    trySend({ choice: +b.getAttribute("data-choice") }, b.textContent);
  });
  $("ab-try-form").addEventListener("submit", function (e) {
    e.preventDefault();
    const t = $("ab-try-text").value.trim(); if (!t) return;
    $("ab-try-text").value = "";
    trySend({ text: t }, t);
  });

  document.addEventListener("ab:menu-changed", function () { loadMenu(); loadForm(); tryStart(); });
  loadSettings().then(function () { loadMenu(); loadForm(); tryStart(); });
  loadApps(); loadCalls(); loadUnanswered(); loadChats();
})();
