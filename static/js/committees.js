(function () {
  "use strict";
  // Committees (API /api/v1/committees): coming meetings with "I will come", committees with members / meetings /
  // regular schedule, a meeting's agenda, minutes, photos and actions, and the actions given to me.
  const VA = window.VistAdmin;
  const API = "/api/v1/committees";
  const $ = function (id) { return document.getElementById(id); };
  const esc = function (v) { return VA.escapeHtml(v == null ? "" : String(v)); };
  const err = function (r, fb) { return (r.body && r.body.error && r.body.error.message) || fb; };
  const send = function (url, method, body) { return VA.fetchJson(url, { method: method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined }); };
  const day = function (v, opt) { return v ? new Date(String(v).slice(0, 10) + "T00:00:00").toLocaleDateString(undefined, opt || { weekday: "short", day: "numeric", month: "short", year: "numeric" }) : "—"; };
  const t12 = function (hm) {
    if (!hm || /M$/.test(hm)) return hm || "";
    const p = hm.split(":"), h = Number(p[0]);
    return ((h % 12) || 12) + ":" + p[1] + (h < 12 ? " AM" : " PM");
  };
  const STATUS = { SCHEDULED: "Scheduled", FINAL: "Minutes final", CANCELLED: "Cancelled", OPEN: "Open", DONE: "Done", DROPPED: "Dropped" };
  const ROLE = { CHAIR: "Chair", SECRETARY: "Secretary", MEMBER: "Member" };
  const admin = !!$("cm-new");
  let list = [], committee = null, meeting = null, editing = null, chosen = [];

  // ------------------------------------------------------------------ small helpers
  function seg(barId, root) {
    const bar = $(barId);
    bar.addEventListener("click", function (e) {
      const b = e.target.closest("[data-seg]");
      if (!b) return;
      showSeg(bar, root, b.getAttribute("data-seg"));
    });
  }
  function showSeg(bar, root, name) {
    bar.querySelectorAll("[data-seg]").forEach(function (x) { x.classList.toggle("active", x.getAttribute("data-seg") === name); });
    root.querySelectorAll("[data-seg-panel]").forEach(function (p) { p.hidden = p.getAttribute("data-seg-panel") !== name; });
  }
  function closeOn(dlg) { dlg.querySelectorAll("[data-close]").forEach(function (b) { b.addEventListener("click", function () { dlg.close(); }); }); }
  function empty(text) { return '<p class="sd-dim cm-empty">' + esc(text) + "</p>"; }

  // a "type a name or employee code" box; onPick(person)
  function finder(input, box, onPick) {
    let timer = null;
    input.addEventListener("input", function () {
      clearTimeout(timer);
      const q = input.value.trim();
      if (q.length < 2) { box.hidden = true; return; }
      timer = setTimeout(async function () {
        const r = await VA.fetchJson(API + "/people?q=" + encodeURIComponent(q), { quiet: true });
        const rows = r.ok ? r.body : [];
        box.innerHTML = rows.map(function (p, i) {
          return '<button type="button" data-i="' + i + '"><b>' + esc(p.name) + "</b> <small>" + esc(p.employee_code || "") + "</small></button>";
        }).join("") || '<p class="sd-dim">Nobody found. Try part of the name or the employee code.</p>';
        box.hidden = false;
        box.onclick = function (e) {
          const b = e.target.closest("[data-i]");
          if (!b) return;
          onPick(rows[Number(b.getAttribute("data-i"))]);
          box.hidden = true;
        };
      }, 220);
    });
    document.addEventListener("click", function (e) { if (!box.contains(e.target) && e.target !== input) box.hidden = true; });
  }

  // ------------------------------------------------------------------ coming meetings
  async function upcoming() {
    const r = await VA.fetchJson(API + "/meetings/upcoming");
    const rows = r.ok ? r.body : [];
    const waiting = rows.filter(function (m) { return m.can_confirm && !m.i_am_coming; }).length;
    $("cm-up-count").textContent = waiting; $("cm-up-count").hidden = !waiting;
    let month = "";
    $("cm-upcoming").innerHTML = rows.map(function (m) {
      const mo = day(m.held_on, { month: "long", year: "numeric" });
      const head = mo !== month ? '<h3 class="cm-month">' + esc(mo) + "</h3>" : "";
      month = mo;
      return head + '<article class="cm-up" data-mid="' + esc(m.id) + '"><div class="cm-up-date"><b>' + esc(day(m.held_on, { day: "numeric" })) + "</b><span>" +
        esc(day(m.held_on, { weekday: "short" })) + '</span></div><div class="cm-up-body"><strong>' + esc(m.committee) + "</strong><span>" +
        esc([m.start_time, m.place].filter(Boolean).join(" · ")) + (m.regular ? ' <em class="cm-tag">regular</em>' : "") + "</span></div>" +
        '<div class="cm-up-act">' + (m.can_confirm ? '<label class="cm-mini"><input type="checkbox" data-confirm' + (m.i_am_coming ? " checked" : "") + "> I will come</label>" : "") +
        '<button type="button" class="role-btn secondary-btn small-btn" data-open>Open</button></div></article>';
    }).join("") || empty("No meetings in the next three months.");
  }
  $("cm-upcoming").addEventListener("click", function (e) {
    const card = e.target.closest("[data-mid]");
    if (card && e.target.closest("[data-open]")) openMeeting(card.getAttribute("data-mid"));
  });
  $("cm-upcoming").addEventListener("change", async function (e) {
    const box = e.target.closest("[data-confirm]");
    if (!box) return;
    const r = await send(API + "/meetings/" + box.closest("[data-mid]").getAttribute("data-mid") + "/confirm", "POST", { coming: box.checked });
    if (!r.ok) { box.checked = !box.checked; return VA.toast(err(r, "Not saved."), "error"); }
    VA.toast(box.checked ? "Thank you — you will get one reminder on the day." : "Noted. Reminders will continue.");
    upcoming();
  });

  // ------------------------------------------------------------------ committees
  async function load() {
    const r = await VA.fetchJson(API);
    list = r.ok ? r.body : [];
    $("cm-list").innerHTML = list.map(function (c) {
      const chair = c.members.find(function (m) { return m.role === "CHAIR"; });
      return '<article class="cm-card' + (c.is_active ? "" : " cm-closed-card") + '" data-id="' + esc(c.id) + '"><h3>' + esc(c.name) + (c.is_active ? "" : " <small>(closed)</small>") + "</h3>" +
        (c.purpose ? '<p class="cm-purpose">' + esc(c.purpose) + "</p>" : "") +
        '<p class="cm-meta">' + c.members.length + " member" + (c.members.length === 1 ? "" : "s") + (chair ? " · Chair: " + esc(chair.name) : "") +
        (c.my_role ? " · You: " + esc(ROLE[c.my_role]) : "") + "</p>" +
        '<p class="cm-meta">' + (c.schedule_text ? "Regular: " + esc(c.schedule_text) : "No regular meetings") + (c.next_meeting ? " · Next: " + esc(day(c.next_meeting)) : "") + "</p>" +
        '<div class="decision-bar"><button type="button" class="role-btn small-btn" data-open>Open</button>' +
        (admin ? ' <button type="button" class="role-btn secondary-btn small-btn" data-edit>Change</button>' : "") + "</div></article>";
    }).join("") || empty(admin ? "No committees yet. Press New committee." : "You are not on any committee.");
    if (committee) { const again = list.find(function (c) { return c.id === committee.id; }); if (again) { committee = again; drawCommittee(); } }
  }
  $("cm-list").addEventListener("click", function (e) {
    const card = e.target.closest("[data-id]");
    if (!card) return;
    const c = list.find(function (x) { return x.id === card.getAttribute("data-id"); });
    if (e.target.closest("[data-open]")) openCommittee(c);
    if (e.target.closest("[data-edit]")) openEditor(c);
  });
  $("cm-back").addEventListener("click", function () { committee = null; $("cm-one").hidden = true; $("cm-list-view").hidden = false; });

  function openCommittee(c) {
    committee = c;
    $("cm-list-view").hidden = true; $("cm-one").hidden = false;
    showSeg($("cm-one-tabs"), $("cm-one"), "meetings");
    drawCommittee();
    meetings();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
  function drawCommittee() {
    const c = committee;
    $("cm-one-title").textContent = c.name + (c.is_active ? "" : " (closed)");
    $("cm-one-purpose").textContent = c.purpose || "";
    $("cm-mt-new").hidden = !c.can_run || !c.is_active;
    $("cm-members-view").innerHTML = '<ul class="cm-people">' + c.members.map(function (m) {
      return "<li><span class=\"cm-avatar\">" + esc((m.name || "?").slice(0, 1)) + "</span><span><b>" + esc(m.name) + "</b><small>" + esc(ROLE[m.role]) +
        (m.employee_code ? " · " + esc(m.employee_code) : "") + (m.away ? " · away" : "") + "</small></span></li>";
    }).join("") + "</ul>" + (admin ? '<p><button type="button" class="role-btn secondary-btn small-btn" id="cm-mem-edit">Change members</button></p>' : "");
    const me = $("cm-mem-edit");
    if (me) me.addEventListener("click", function () { openEditor(c); });
    // regular schedule
    const s = c.schedule;
    $("cm-sch-now").innerHTML = s ? "<b>Now:</b> " + esc(c.schedule_text) + (s.agenda ? "<br><small>Standing agenda: " + esc(s.agenda) + "</small>" : "") : "No regular meetings yet.";
    $("cm-sch-form").hidden = !c.can_run || !c.is_active;
    $("cm-sch-stop").hidden = !s;
    document.querySelectorAll(".cm-weeks input").forEach(function (b) { b.checked = !!(s && s.weeks.indexOf(Number(b.value)) !== -1); });
    $("cm-sch-day").value = (s && s.weekday) || "MONDAY";
    $("cm-sch-time").value = (s && s.time) || "11:00";
    $("cm-sch-place").value = (s && s.place) || "";
    $("cm-sch-agenda").value = (s && s.agenda) || "";
  }
  async function meetings() {
    const r = await VA.fetchJson(API + "/" + committee.id + "/meetings");
    const rows = r.ok ? r.body : [];
    const today = new Date().toISOString().slice(0, 10);
    const coming = rows.filter(function (m) { return m.held_on >= today && m.status === "SCHEDULED"; }).reverse();
    const past = rows.filter(function (m) { return !(m.held_on >= today && m.status === "SCHEDULED"); });
    const row = function (m) {
      return '<article class="cm-mt" data-mid="' + esc(m.id) + '"><div><b>' + esc(day(m.held_on)) + "</b>" + (m.start_time ? " · " + esc(t12(m.start_time)) : "") +
        (m.place ? " · " + esc(m.place) : "") + '<br><small>' + esc(STATUS[m.status]) + (m.regular ? " · regular" : "") +
        (m.status === "SCHEDULED" ? " · " + m.coming + " confirmed" : "") + (m.open_actions ? " · " + m.open_actions + " open action(s)" : "") +
        '</small></div><button type="button" class="role-btn secondary-btn small-btn" data-open>Open</button></article>';
    };
    $("cm-meetings").innerHTML = (coming.length ? '<h4 class="cm-sub">Coming</h4>' + coming.map(row).join("") : "") +
      (past.length ? '<h4 class="cm-sub">Earlier</h4>' + past.map(row).join("") : "") || empty("No meetings yet.");
  }
  $("cm-meetings").addEventListener("click", function (e) { const a = e.target.closest("[data-mid]"); if (a && e.target.closest("[data-open]")) openMeeting(a.getAttribute("data-mid")); });
  $("cm-mt-new").addEventListener("click", function () { $("cm-mt-form").hidden = false; $("cm-mt-date").focus(); });
  $("cm-mt-cancel").addEventListener("click", function () { $("cm-mt-form").hidden = true; });
  $("cm-mt-form").addEventListener("submit", async function (e) {
    e.preventDefault();
    const r = await send(API + "/" + committee.id + "/meetings", "POST", { held_on: $("cm-mt-date").value, start_time: $("cm-mt-time").value || null, place: $("cm-mt-place").value || null, agenda: $("cm-mt-agenda").value });
    if (!r.ok) return VA.toast(err(r, "Not added."), "error");
    VA.toast("Meeting added. Members are told."); $("cm-mt-form").reset(); $("cm-mt-form").hidden = true; meetings(); load(); upcoming();
  });
  seg("cm-one-tabs", $("cm-one"));

  // regular schedule
  $("cm-sch-form").addEventListener("submit", async function (e) {
    e.preventDefault();
    const weeks = Array.prototype.map.call(document.querySelectorAll(".cm-weeks input:checked"), function (b) { return Number(b.value); });
    if (!weeks.length) return VA.toast("Tick at least one week of the month.", "error");
    const r = await send(API + "/" + committee.id + "/schedule", "PUT", { weeks: weeks, weekday: $("cm-sch-day").value, time: $("cm-sch-time").value,
      place: $("cm-sch-place").value || null, agenda: $("cm-sch-agenda").value || null });
    if (!r.ok) return VA.toast(err(r, "Not saved."), "error");
    VA.toast("Saved: " + r.body.schedule_text + ". " + r.body.meetings.length + " meetings planned; members are told.");
    await load(); meetings(); upcoming();
  });
  $("cm-sch-stop").addEventListener("click", async function () {
    if (!(await VA.confirm("Stop the regular meetings? Coming regular meetings that nobody has started on (no minutes, photos, actions or confirmations) are taken off.", "Stop"))) return;
    const r = await send(API + "/" + committee.id + "/schedule", "DELETE");
    if (!r.ok) return VA.toast(err(r, "Not done."), "error");
    await load(); meetings(); upcoming();
  });

  // ------------------------------------------------------------------ make / change a committee (administration)
  function drawChosen() {
    $("cm-chosen").innerHTML = chosen.map(function (p, i) {
      return '<li data-i="' + i + '"><span><b>' + esc(p.name) + "</b> <small>" + esc(p.employee_code || "") + '</small></span><select class="select-input small-input" data-role aria-label="Role">' +
        ["CHAIR", "SECRETARY", "MEMBER"].map(function (r) { return '<option value="' + r + '"' + (p.role === r ? " selected" : "") + ">" + ROLE[r] + "</option>"; }).join("") +
        '</select><button type="button" class="link-btn" data-remove aria-label="Remove">Remove</button></li>';
    }).join("") || '<li class="sd-dim">No members yet.</li>';
  }
  function openEditor(c) {
    editing = c ? c.id : null;
    $("cm-edit-title").textContent = c ? "Change " + c.name : "New committee";
    $("cm-name").value = c ? c.name : ""; $("cm-purpose").value = c ? (c.purpose || "") : "";
    chosen = c ? c.members.map(function (m) { return { user_id: m.user_id, name: m.name, employee_code: m.employee_code, role: m.role }; }) : [];
    document.querySelector(".cm-closed").hidden = !c; $("cm-active").checked = c ? c.is_active : true;
    $("cm-edit-err").hidden = true; $("cm-find").value = "";
    drawChosen();
    $("cm-edit-dlg").showModal();
  }
  if (admin) {
    $("cm-new").addEventListener("click", function () { openEditor(null); });
    finder($("cm-find"), $("cm-find-results"), function (p) {
      if (chosen.some(function (x) { return x.user_id === p.user_id; })) return VA.toast(p.name + " is already a member.");
      chosen.push({ user_id: p.user_id, name: p.name, employee_code: p.employee_code, role: chosen.length ? "MEMBER" : "CHAIR" });
      $("cm-find").value = ""; drawChosen(); $("cm-find").focus();
    });
    $("cm-chosen").addEventListener("change", function (e) { const s = e.target.closest("[data-role]"); if (s) chosen[Number(s.closest("li").getAttribute("data-i"))].role = s.value; });
    $("cm-chosen").addEventListener("click", function (e) { if (e.target.closest("[data-remove]")) { chosen.splice(Number(e.target.closest("li").getAttribute("data-i")), 1); drawChosen(); } });
    $("cm-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      const r = await send(API + (editing ? "/" + editing : ""), editing ? "PUT" : "POST", { name: $("cm-name").value, purpose: $("cm-purpose").value || null,
        is_active: editing ? $("cm-active").checked : null,
        members: chosen.map(function (p) { return { user_id: p.user_id, role: p.role }; }) });
      if (!r.ok) { $("cm-edit-err").textContent = err(r, "Not saved."); $("cm-edit-err").hidden = false; return; }
      $("cm-edit-dlg").close(); VA.toast("Saved."); load();
    });
    closeOn($("cm-edit-dlg"));
  }

  // ------------------------------------------------------------------ one meeting
  async function openMeeting(id) {
    const r = await VA.fetchJson(API + "/meetings/" + id);
    if (!r.ok) return VA.toast(err(r, "Could not open."), "error");
    meeting = r.body;
    const m = meeting;
    const runs = m.can_edit;
    $("cm-m-title").textContent = m.committee;
    $("cm-m-sub").textContent = day(m.held_on) + (m.start_time ? " · " + t12(m.start_time) : "") + (m.place ? " · " + m.place : "") + " · " + STATUS[m.status] +
      (m.moved_from ? " (moved from " + day(m.moved_from) + ", a holiday)" : "");
    // agenda and who is coming
    $("cm-coming-box").hidden = !m.can_confirm; $("cm-coming").checked = !!m.i_am_coming;
    $("cm-m-agenda").textContent = m.agenda || "";
    $("cm-n-coming").textContent = "(" + m.coming.length + " of " + m.members_total + ")";
    $("cm-m-coming").innerHTML = m.coming.map(function (n) { return "<li>" + esc(n) + "</li>"; }).join("") || '<li class="sd-dim">Nobody yet</li>';
    $("cm-m-notyet").innerHTML = m.not_confirmed.map(function (n) { return "<li>" + esc(n) + "</li>"; }).join("") || '<li class="sd-dim">Everyone confirmed</li>';
    // minutes
    const f = $("cm-min-form");
    ["agenda", "attended", "minutes", "decisions"].forEach(function (k) { f.elements[k].value = m[k] || ""; f.elements[k].readOnly = !runs; });
    $("cm-min-bar").hidden = !runs; $("cm-final").hidden = !m.can_finalise;
    $("cm-pdf").href = API + "/meetings/" + m.id + "/pdf";
    // photos
    $("cm-ph-count").textContent = m.photos.length ? "(" + m.photos.length + ")" : "";
    $("cm-ph-add").hidden = !runs;
    $("cm-photos").innerHTML = m.photos.map(function (p) {
      return '<figure data-pid="' + esc(p.id) + '"><a href="' + esc(p.url) + '" target="_blank" rel="noopener"><img src="' + esc(p.url) + '" alt="' + esc(p.caption || "Meeting photo") + '" loading="lazy"></a>' +
        "<figcaption>" + esc(p.caption || "") + (runs ? ' <button type="button" class="link-btn" data-del>Remove</button>' : "") + "</figcaption></figure>";
    }).join("") || empty(runs ? "No photos yet. Take one with the camera, or choose from the phone." : "No photos.");
    // actions
    $("cm-act-form").hidden = !runs && !(committee && committee.can_run) || m.status === "CANCELLED";
    $("cm-actions").innerHTML = m.actions.map(function (a) {
      const btns = a.status === "OPEN" && runs ? '<button type="button" class="role-btn secondary-btn small-btn" data-adone>Done</button> <button type="button" class="link-btn" data-adrop>Drop</button>' : "";
      return '<article class="cm-mt" data-aid="' + esc(a.id) + '"><div><b>' + esc(a.title) + "</b><br><small>" + esc(a.owner) + " · due " + esc(day(a.due_on)) +
        (a.overdue ? " · <b>overdue</b>" : "") + " · " + esc(STATUS[a.status]) + (a.done_note ? " · " + esc(a.done_note) : "") + "</small></div><div>" + btns + "</div></article>";
    }).join("") || empty("No actions.");
    showSeg($("cm-m-tabs"), $("cm-mt-dlg"), "agenda");
    if (!$("cm-mt-dlg").open) $("cm-mt-dlg").showModal();
  }
  seg("cm-m-tabs", $("cm-mt-dlg"));
  closeOn($("cm-mt-dlg"));
  $("cm-coming").addEventListener("change", async function () {
    const r = await send(API + "/meetings/" + meeting.id + "/confirm", "POST", { coming: this.checked });
    if (!r.ok) { this.checked = !this.checked; return VA.toast(err(r, "Not saved."), "error"); }
    openMeeting(meeting.id); upcoming();
  });
  $("cm-min-form").addEventListener("submit", async function (e) {
    e.preventDefault();
    const f = e.target, body = {};
    ["agenda", "attended", "minutes", "decisions"].forEach(function (k) { body[k] = f.elements[k].value; });
    const r = await send(API + "/meetings/" + meeting.id, "PUT", body);
    if (!r.ok) return VA.toast(err(r, "Not saved."), "error");
    VA.toast("Minutes saved.");
  });
  $("cm-final").addEventListener("click", async function () {
    if (!(await VA.confirm("Make these minutes final? They, and the photos, can no longer be changed. Save any edits first."))) return;
    const r = await send(API + "/meetings/" + meeting.id + "/final", "POST");
    if (!r.ok) return VA.toast(err(r, "Not done."), "error");
    openMeeting(meeting.id); if (committee) meetings();
  });
  $("cm-cancel-mt").addEventListener("click", async function () {
    if (!(await VA.confirm("Cancel this meeting? Members see it as cancelled."))) return;
    const r = await send(API + "/meetings/" + meeting.id + "/cancel", "POST");
    if (!r.ok) return VA.toast(err(r, "Not done."), "error");
    openMeeting(meeting.id); if (committee) meetings(); upcoming();
  });
  async function upload(files) {
    for (const file of files) {
      const fd = new FormData();
      fd.append("file", file);
      if ($("cm-ph-caption").value.trim()) fd.append("caption", $("cm-ph-caption").value.trim());
      const r = await VA.fetchJson(API + "/meetings/" + meeting.id + "/photos", { method: "POST", body: fd });
      if (!r.ok) { VA.toast(err(r, "Photo not kept."), "error"); break; }
    }
    $("cm-ph-caption").value = ""; $("cm-ph-cam").value = ""; $("cm-ph-file").value = "";
    openMeeting(meeting.id).then(function () { showSeg($("cm-m-tabs"), $("cm-mt-dlg"), "photos"); });
  }
  $("cm-ph-cam").addEventListener("change", function () { if (this.files.length) upload(this.files); });
  $("cm-ph-file").addEventListener("change", function () { if (this.files.length) upload(this.files); });
  $("cm-photos").addEventListener("click", async function (e) {
    const b = e.target.closest("[data-del]");
    if (!b || !(await VA.confirm("Remove this photo?"))) return;
    const r = await send(API + "/photos/" + b.closest("[data-pid]").getAttribute("data-pid"), "DELETE");
    if (!r.ok) return VA.toast(err(r, "Not removed."), "error");
    openMeeting(meeting.id).then(function () { showSeg($("cm-m-tabs"), $("cm-mt-dlg"), "photos"); });
  });
  // actions
  let owner = null;
  finder($("cm-act-owner"), $("cm-act-results"), function (p) { owner = p; $("cm-act-owner").value = p.name + (p.employee_code ? " (" + p.employee_code + ")" : ""); });
  $("cm-act-owner").addEventListener("input", function () { owner = null; });
  $("cm-act-form").addEventListener("submit", async function (e) {
    e.preventDefault();
    if (!owner) return VA.toast("Choose who does it from the list (type a name or employee code).", "error");
    const r = await send(API + "/meetings/" + meeting.id + "/actions", "POST", { title: $("cm-act-title").value, owner_id: owner.user_id, due_on: $("cm-act-due").value });
    if (!r.ok) return VA.toast(err(r, "Not saved."), "error");
    VA.toast("Action given. They are told."); $("cm-act-form").reset(); owner = null;
    openMeeting(meeting.id).then(function () { showSeg($("cm-m-tabs"), $("cm-mt-dlg"), "mactions"); }); mine(); openAll();
  });
  $("cm-actions").addEventListener("click", function (e) {
    const a = e.target.closest("[data-aid]");
    if (!a) return;
    if (e.target.closest("[data-adone]")) actionTo(a.getAttribute("data-aid"), "DONE");
    if (e.target.closest("[data-adrop]")) actionTo(a.getAttribute("data-aid"), "DROPPED");
  });
  async function actionTo(id, status, note) {
    const r = await send(API + "/actions/" + id, "POST", { status: status, note: note || null });
    if (!r.ok) return VA.toast(err(r, "Not saved."), "error");
    mine(); openAll();
    if (meeting && $("cm-mt-dlg").open) openMeeting(meeting.id).then(function () { showSeg($("cm-m-tabs"), $("cm-mt-dlg"), "mactions"); });
  }

  // ------------------------------------------------------------------ my actions / all open actions
  async function mine() {
    const r = await VA.fetchJson(API + "/actions/mine");
    const rows = r.ok ? r.body : [];
    const open = rows.filter(function (a) { return a.status === "OPEN"; }).length;
    $("cm-act-count").textContent = open; $("cm-act-count").hidden = !open;
    $("cm-mine").innerHTML = rows.map(function (a) {
      return '<article class="cm-mt" data-aid="' + esc(a.id) + '"><div><b>' + esc(a.title) + "</b><br><small>" + esc(a.committee) + " · due " + esc(day(a.due_on)) +
        (a.overdue ? " · <b>overdue</b>" : "") + " · " + esc(STATUS[a.status]) + (a.done_note ? " · " + esc(a.done_note) : "") + "</small></div>" +
        (a.status === "OPEN" ? '<button type="button" class="role-btn small-btn" data-mdone>Done…</button>' : "") + "</article>";
    }).join("") || empty("No actions given to you.");
  }
  $("cm-mine").addEventListener("click", async function (e) {
    if (!e.target.closest("[data-mdone]")) return;
    const note = await VA.ask({ title: "Action done", label: "What was done (optional)", min: 0 });
    if (note === null) return;
    actionTo(e.target.closest("[data-aid]").getAttribute("data-aid"), "DONE", note);
  });
  async function openAll() {
    if (!$("cm-open")) return;
    const r = await VA.fetchJson(API + "/actions/open");
    $("cm-open").innerHTML = (r.ok ? r.body : []).map(function (a) {
      return '<article class="cm-mt"><div><b>' + esc(a.title) + "</b><br><small>" + esc(a.committee) + " · " + esc(a.owner) + " · due " + esc(day(a.due_on)) +
        (a.overdue ? " · <b>overdue</b>" : "") + "</small></div></article>";
    }).join("") || empty("No open actions.");
  }

  upcoming(); load(); mine(); openAll();
})();
