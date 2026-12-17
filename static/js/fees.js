(function () {
  "use strict";

  const VA = window.VistAdmin;
  let activeAssignmentId = null;
  let programsCache = [];

  // =========================================================================
  // Tabs — same pattern as static/js/courses.js
  // =========================================================================
  const tabButtons = document.querySelectorAll(".portal-tab");
  const tabPanels = document.querySelectorAll(".portal-tab-panel");

  function activateTab(tabName) {
    tabButtons.forEach(function (btn) {
      btn.classList.toggle("active", btn.dataset.tab === tabName);
    });
    tabPanels.forEach(function (panel) {
      panel.hidden = panel.dataset.tabPanel !== tabName;
    });
  }

  tabButtons.forEach(function (btn) {
    btn.addEventListener("click", function () {
      activateTab(btn.dataset.tab);
    });
  });
  // A link with #accounts (e.g. "Open the fee account" from the student lookup) opens that tab.
  (function () {
    const want = (location.hash || "").replace("#", "");
    if (want && Array.prototype.some.call(tabButtons, function (b) { return b.dataset.tab === want; })) activateTab(want);
  })();

  const feeTypesSection = document.getElementById("fee-types-section");
  const structuresSection = document.getElementById("fee-structures-section");

  const feeTypesTbody = document.getElementById("fee-types-tbody");
  const feeTypesEmpty = document.getElementById("fee-types-empty");
  const createFeeTypeForm = document.getElementById("create-fee-type-form");
  const createFeeTypeSubmit = document.getElementById("create-fee-type-submit");
  const feeTypeError = document.getElementById("fee-type-error");
  const fsTypeSelect = document.getElementById("fs-type");

  const fsProgramsList = document.getElementById("fs-programs-list");
  const fsSemestersList = document.getElementById("fs-semesters-list");
  const createStructureForm = document.getElementById("create-structure-form");
  const createStructureSubmit = document.getElementById("create-structure-submit");
  const structureError = document.getElementById("structure-error");
  const structureSuccess = document.getElementById("structure-success");
  const structuresTbody = document.getElementById("structures-tbody");
  const structuresEmpty = document.getElementById("structures-empty");

  const assignmentsTbody = document.getElementById("assignments-tbody");
  const assignmentsEmpty = document.getElementById("assignments-empty");

  const assignmentModal = document.getElementById("assignment-modal");
  const assignmentModalTitle = document.getElementById("assignment-modal-title");
  const assignmentDetailList = document.getElementById("assignment-detail-list");
  const paymentAmount = document.getElementById("payment-amount");
  const paymentDescription = document.getElementById("payment-description");
  const paymentMethod = document.getElementById("payment-method");
  const paymentReference = document.getElementById("payment-reference");
  const paymentPaidOn = document.getElementById("payment-paid-on");
  const recordPaymentBtn = document.getElementById("record-payment-btn");
  const assignmentStatusSelect = document.getElementById("assignment-status-select");
  const saveAssignmentStatusBtn = document.getElementById("save-assignment-status-btn");
  const assignmentModalError = document.getElementById("assignment-modal-error");
  const assignmentModalSuccess = document.getElementById("assignment-modal-success");
  const ledgerTbody = document.getElementById("ledger-tbody");
  const closeAssignmentModalBtn = document.getElementById("close-assignment-modal");

  function extractErrorMessage(body, fallback) {
    if (body && body.error && body.error.message) return body.error.message;
    if (body && Array.isArray(body.detail)) {
      return body.detail.map((e) => e.loc[e.loc.length - 1] + ": " + e.msg).join("; ");
    }
    return fallback;
  }

  function standingPillHtml(isGood) {
    return isGood
      ? '<span class="status-pill active">Good Standing</span>'
      : '<span class="status-pill dropped">Dues Pending</span>';
  }

  // A small dialog: (instalment), new due date (today or later) and the reason. Resolves {installment, date, reason} or null.
  function dueDateDialog(o) {
    return new Promise(function (resolve) {
      const d = document.createElement("dialog");
      d.className = "modal";
      const t = new Date();
      const today = t.getFullYear() + "-" + String(t.getMonth() + 1).padStart(2, "0") + "-" + String(t.getDate()).padStart(2, "0");
      let opts = "";
      for (let i = 1; i <= (o.installments || 0); i++) opts += '<option value="' + i + '">Instalment ' + i + "</option>";
      d.innerHTML = '<div class="modal-body"><h2>' + VA.escapeHtml(o.title) + '</h2><p class="cc-meta">' + VA.escapeHtml(o.intro || "") + "</p>" +
        (o.installments ? '<div class="form-field"><label for="dd-inst">Instalment</label><select id="dd-inst" class="select-input">' + opts + "</select></div>" : "") +
        (o.narrow ? '<fieldset class="dd-only"><legend>Only these students (leave blank for everyone on the fee)</legend>' +
          '<div class="form-field"><label for="dd-prog">Program</label><select id="dd-prog" class="select-input"><option value="">All programs</option>' +
          (programsCache || []).map(function (p) { return '<option value="' + VA.escapeHtml(p.id) + '">' + VA.escapeHtml(p.code + " \u2014 " + p.name) + "</option>"; }).join("") +
          '</select></div><div class="dd-row"><div class="form-field"><label for="dd-sem">Semester</label><select id="dd-sem" class="select-input"><option value="">All</option>' +
          [1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map(function (n) { return '<option value="' + n + '">' + n + "</option>"; }).join("") +
          '</select></div><div class="form-field"><label for="dd-sec">Section</label><input type="text" id="dd-sec" class="text-input" maxlength="10" placeholder="All"></div></div>' +
          '<p class="cc-meta" id="dd-preview" aria-live="polite"></p></fieldset>' : "") +
        '<div class="form-field"><label for="dd-date">New due date</label><input type="date" id="dd-date" class="text-input" min="' + today + '"></div>' +
        '<div class="form-field"><label for="dd-reason">Reason (kept on record)</label><input type="text" id="dd-reason" class="text-input" maxlength="300" placeholder="e.g. Extension approved by the principal"></div>' +
        '<p class="dash-alert error" role="alert" hidden></p><div class="form-actions"><button type="button" class="role-btn" data-dd="ok">Change the due date</button></div>' +
        '<button type="button" class="back-link modal-close-btn" data-dd="no">Cancel</button></div>';
      document.body.appendChild(d);
      if (o.value && o.value >= today) d.querySelector("#dd-date").value = o.value;
      function finish(v) { if (d.open) d.close(); d.remove(); resolve(v); }
      d.querySelector('[data-dd="no"]').addEventListener("click", function () { finish(null); });
      d.addEventListener("cancel", function (e) { e.preventDefault(); finish(null); });
      d.querySelector('[data-dd="ok"]').addEventListener("click", function () {
        const date = d.querySelector("#dd-date").value, reason = d.querySelector("#dd-reason").value.trim(), err = d.querySelector(".dash-alert");
        if (!date || date < today) { err.textContent = "Choose a date from today on."; err.hidden = false; return; }
        if (reason.length < 4) { err.textContent = "Write the reason (at least 4 letters)."; err.hidden = false; return; }
        const only = o.narrow ? { program_id: d.querySelector("#dd-prog").value || null, semester: d.querySelector("#dd-sem").value ? parseInt(d.querySelector("#dd-sem").value, 10) : null,
          section: d.querySelector("#dd-sec").value.trim() || null } : {};
        finish(Object.assign({ installment: o.installments ? parseInt(d.querySelector("#dd-inst").value, 10) : null, date: date, reason: reason }, only));
      });
      if (o.narrow && o.preview) {                      // "N students; late fines Rs. X" as the choices change
        let timer = null;
        const show = function () {
          clearTimeout(timer);
          timer = setTimeout(async function () {
            const date = d.querySelector("#dd-date").value, box = d.querySelector("#dd-preview");
            if (!date || date < today) { box.textContent = "Choose the new date to see how many students it moves."; return; }
            const p = await o.preview({ installment: o.installments ? parseInt(d.querySelector("#dd-inst").value, 10) : null, date: date,
              program_id: d.querySelector("#dd-prog").value || null, semester: d.querySelector("#dd-sem").value ? parseInt(d.querySelector("#dd-sem").value, 10) : null,
              section: d.querySelector("#dd-sec").value.trim() || null });
            box.textContent = p ? p.students + " student" + (p.students === 1 ? "" : "s") + " on this instalment" +
              (p.with_late_fine ? "; " + p.with_late_fine + " with late fines of " + money(p.late_fine_total) + " so far (you will be asked to keep or remove them)" : "; no late fines") + "." : "";
          }, 300);
        };
        ["#dd-inst", "#dd-date", "#dd-prog", "#dd-sem"].forEach(function (s) { const el = d.querySelector(s); if (el) el.addEventListener("change", show); });
        d.querySelector("#dd-sec").addEventListener("input", show);
        show();
      }
      d.showModal();
    });
  }

  function money(n) {
    return window.VistAdmin && window.VistAdmin.formatMoney ? window.VistAdmin.formatMoney(n) : "Rs. " + Number(n || 0).toLocaleString("en-PK");
  }

  async function loadDashboard() {
    const result = await VA.fetchJson("/api/v1/fees/dashboard");
    if (!result.ok) {
      VA.showError(extractErrorMessage(result.body, "Could not load fee dashboard."));
      return;
    }
    VA.clearError();
    const d = result.body;
    document.getElementById("stat-collected").textContent = money(d.total_collected);
    document.getElementById("stat-charged").textContent = money(d.total_charged);
    document.getElementById("stat-outstanding").textContent = money(d.total_outstanding);
    document.getElementById("stat-overdue").textContent = money(d.total_overdue);
    document.getElementById("stat-overdue-count").textContent = d.overdue_assignment_count + " assignment(s)";
    document.getElementById("stat-structures").textContent = d.active_fee_structures;
  }

  async function loadFeeTypes() {
    const result = await VA.fetchJson("/api/v1/fees/types");
    if (!result.ok) return;
    const types = result.body || [];

    feeTypesTbody.innerHTML = "";
    if (types.length === 0) {
      feeTypesEmpty.hidden = false;
    } else {
      feeTypesEmpty.hidden = true;
      types.forEach(function (t) {
        const tr = document.createElement("tr");
        tr.innerHTML =
          "<td>" + VA.escapeHtml(t.code) + "</td>" +
          "<td>" + VA.escapeHtml(t.name) + "</td>" +
          "<td>" + VA.escapeHtml(t.description || "\u2014") + "</td>" +
          "<td>" + (t.is_active ? '<span class="status-pill active">Active</span>' : '<span class="status-pill dropped">Inactive</span>') + "</td>";
        feeTypesTbody.appendChild(tr);
      });
    }

    if (fsTypeSelect) {
      fsTypeSelect.innerHTML = '<option value="">Select&hellip;</option>';
      types
        .filter(function (t) { return t.is_active; })
        .forEach(function (t) {
          const opt = document.createElement("option");
          opt.value = t.id;
          opt.textContent = t.name;
          fsTypeSelect.appendChild(opt);
        });
    }
  }

  if (createFeeTypeForm) {
    createFeeTypeForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      createFeeTypeSubmit.disabled = true;
      feeTypeError.hidden = true;

      const payload = {
        code: document.getElementById("ft-code").value.trim(),
        name: document.getElementById("ft-name").value.trim(),
        description: document.getElementById("ft-description").value.trim() || null,
      };

      const result = await VA.fetchJson("/api/v1/fees/types", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      createFeeTypeSubmit.disabled = false;

      if (!result.ok) {
        feeTypeError.textContent = extractErrorMessage(result.body, "Could not create fee type.");
        feeTypeError.hidden = false;
        return;
      }

      createFeeTypeForm.reset();
      loadFeeTypes();
    });
  }

  async function loadPrograms() {
    const result = await VA.fetchJson("/api/v1/programs?active_only=true");
    if (!result.ok || !result.body) return;
    programsCache = result.body;

    if (fsProgramsList) {
      fsProgramsList.innerHTML = "";
      programsCache.forEach(function (p) {
        const label = document.createElement("label");
        label.className = "chip";
        label.style.cursor = "pointer";
        label.innerHTML =
          '<input type="checkbox" class="fs-program-checkbox" value="' + p.id + '" style="margin-right:5px;" />' +
          VA.escapeHtml(p.code);
        fsProgramsList.appendChild(label);
      });
    }
  }

  const fsCourseSelect = document.getElementById("fs-course");

  async function loadFeeCourses() {
    if (!fsCourseSelect) return;
    const result = await VA.fetchJson("/api/v1/academics/courses?active_only=true");
    if (!result.ok || !result.body) return;

    fsCourseSelect.innerHTML = '<option value="">None &mdash; use Programs/Semesters below instead</option>';
    result.body.forEach(function (c) {
      const opt = document.createElement("option");
      opt.value = c.id;
      opt.textContent = c.code + " \u2014 " + c.title;
      fsCourseSelect.appendChild(opt);
    });
  }

  function updateCourseScopeToggle() {
    if (!fsCourseSelect) return;
    const courseChosen = !!fsCourseSelect.value;
    document.querySelectorAll(".fs-program-checkbox, .fs-semester-checkbox").forEach(function (cb) {
      cb.disabled = courseChosen;
      if (courseChosen) cb.checked = false;
    });
  }

  if (fsCourseSelect) {
    fsCourseSelect.addEventListener("change", updateCourseScopeToggle);
  }

  function renderSemesterCheckboxes() {
    if (!fsSemestersList) return;
    fsSemestersList.innerHTML = "";
    for (let n = 1; n <= 12; n++) {
      const label = document.createElement("label");
      label.className = "chip";
      label.style.cursor = "pointer";
      label.innerHTML =
        '<input type="checkbox" class="fs-semester-checkbox" value="' + n + '" style="margin-right:5px;" />' +
        "Sem " + n;
      fsSemestersList.appendChild(label);
    }
  }

  async function loadStructures() {
    const result = await VA.fetchJson("/api/v1/fees/structures");
    if (!result.ok) {
      VA.showError(extractErrorMessage(result.body, "Could not load fee structures."));
      return;
    }
    VA.clearError();
    const structures = result.body || [];

    structuresTbody.innerHTML = "";
    if (structures.length === 0) {
      structuresEmpty.hidden = false;
    } else {
      structuresEmpty.hidden = true;
      structures.forEach(function (s) {
        let scope;
        if (s.course_id) {
          scope = "Subject: " + (s.course_label || "Unknown course") + " (every enrollment, incl. retakes)";
        } else {
          const programScope = s.program_names.length > 0 ? s.program_names.join(", ") : "All programs";
          const semesterScope = s.semester_numbers && s.semester_numbers.length > 0 ? "Sem " + s.semester_numbers.join(", ") : "All semesters";
          scope = programScope + " \u00b7 " + semesterScope;
        }
        const statusPill =
          s.status === "ACTIVE"
            ? '<span class="status-pill active">Active</span>'
            : s.status === "DRAFT"
            ? '<span class="status-pill suspended">Draft</span>'
            : '<span class="status-pill dropped">Closed</span>';

        const tr = document.createElement("tr");
        tr.innerHTML =
          "<td>" + VA.escapeHtml(s.name) + "</td>" +
          "<td>" + VA.escapeHtml(s.fee_type_name) + "</td>" +
          "<td>" + (s.term_label === "All batches" ? '<span title="Each student sees the term of their own batch">Each student\u2019s own term</span>' : VA.escapeHtml(s.term_label)) + "</td>" +
          '<td class="num">' + money(s.total_amount) + "</td>" +
          "<td>" + VA.escapeHtml(scope) + "</td>" +
          "<td>" + statusPill + "</td>" +
          '<td class="num">' + (s.late_fee_once ? '<small class="list-sub">Managed on Classes &amp; sections \u2192 Fees</small>' : "") +
          (!s.late_fee_once && (s.status === "DRAFT" || s.status === "ACTIVE")
            ? '<button type="button" class="row-action activate-structure-btn" data-id="' + s.id + '">' +
              (s.status === "DRAFT" ? "Activate" : "Re-check") + "</button>"
            : "") +
          (s.status === "ACTIVE" && !s.late_fee_once ? ' &middot; <button type="button" class="row-action undo-activation-btn" data-id="' + s.id + '">Undo activation\u2026</button>' : "") +
          (!s.late_fee_once && (s.status === "ACTIVE" || s.status === "DRAFT") ? ' &middot; <button type="button" class="row-action late-rate-btn" data-id="' + s.id + '" data-rate="' + (s.late_fee_per_day || 0) +
            '" data-name="' + VA.escapeHtml(s.name) + '">Late fee' + (s.late_fee_per_day ? " (" + money(s.late_fee_per_day) + (s.late_fee_once ? " once" : "/day") + ")" : "") + "\u2026</button>" : "") +
          (s.status === "ACTIVE" && !s.late_fee_once ? ' &middot; <button type="button" class="row-action due-all-btn" data-id="' + s.id + '" data-count="' + s.installment_count +
            '" data-name="' + VA.escapeHtml(s.name) + '">Change due date\u2026</button>' : "") +
          (!s.late_fee_once && s.term_label !== "Carried forward" ? ' &middot; <button type="button" class="row-action term-btn" data-id="' + s.id + '" data-term="' + VA.escapeHtml(s.term_label) +
            '" data-name="' + VA.escapeHtml(s.name) + '">Term\u2026</button>' : "") +
          (s.late_fee_once ? "" : ' &middot; <button type="button" class="row-action clone-structure-btn" data-id="' + s.id +
          '" data-name="' + VA.escapeHtml(s.name) + '" data-amount="' + s.total_amount + '">Clone &amp; Adjust</button>') +
          "</td>";
        structuresTbody.appendChild(tr);
      });

      structuresTbody.querySelectorAll(".clone-structure-btn").forEach(function (btn) {
        btn.addEventListener("click", async function () {
          const sourceName = btn.getAttribute("data-name");
          const sourceAmount = parseFloat(btn.getAttribute("data-amount"));

          const openTerms = window.VistTerms ? window.VistTerms.open().map(function (t) { return t.label; }) : [];
          const newTerm = (await window.VistAdmin.promptText('Term for the clone of "' + sourceName + '"' + (openTerms.length ? " (open terms: " + openTerms.join(", ") + ")" : "") + ":", openTerms[0] || ""));
          if (!newTerm) return;

          const pctInput = (await window.VistAdmin.promptText("Percentage change (e.g. 10 for a 10% increase, -5 for a 5% decrease, 0 for no change):", "10"));
          if (pctInput === null) return;
          const pct = parseFloat(pctInput);
          if (isNaN(pct)) {
            VA.showError("Enter a valid number for the percentage change.");
            return;
          }

          const effectiveFrom = (await window.VistAdmin.promptText("First installment due date for the new term (YYYY-MM-DD):", ""));
          if (!effectiveFrom) return;

          const preview = (sourceAmount * (1 + pct / 100)).toFixed(2);
          if (!(await window.VistAdmin.confirm('This will create a new DRAFT structure "' + newTerm + '" at ' + preview + " (currently " + sourceAmount.toFixed(2) + "). Continue?"))) {
            return;
          }

          btn.disabled = true;
          const result = await VA.fetchJson("/api/v1/fees/structures/" + btn.getAttribute("data-id") + "/clone", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ new_term_label: newTerm, percentage_change: pct, effective_from: effectiveFrom }),
          });
          btn.disabled = false;

          if (!result.ok) {
            VA.showError(extractErrorMessage(result.body, "Could not clone structure."));
            return;
          }

          structureSuccess.textContent =
            'Created "' + result.body.name + '" as a draft at ' + money(result.body.total_amount) + ". Activate it when ready.";
          structureSuccess.hidden = false;
          loadStructures();
        });
      });

      structuresTbody.querySelectorAll(".term-btn").forEach(function (btn) {
        btn.addEventListener("click", async function () {
          const open = window.VistTerms ? window.VistTerms.open() : [];
          const options = [{ value: "All batches", label: "Each student\u2019s own term (several batches)" }].concat(open.map(function (t) {
            return { value: t.label, label: t.label };
          }));
          const cur = btn.getAttribute("data-term");
          const pick = await VA.ask({ title: "Term for \u201c" + btn.getAttribute("data-name") + "\u201d",
            intro: "What fee screens, challans and receipts show from now on. \u201cEach student\u2019s own term\u201d shows every student the term of their own batch " +
              "(the batch is set on Courses \u2192 Academic terms). Amounts, instalments, payments and fines are not changed.",
            label: "Term", input: "select", value: options.some(function (o) { return o.value === cur; }) ? cur : "All batches", options: options, ok: "Change term" });
          if (pick == null || (pick === cur && cur !== "All batches")) return;
          const res = await VA.fetchJson("/api/v1/fees/structures/" + btn.getAttribute("data-id") + "/term", {
            method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ term_label: pick }) });
          if (!res.ok) { VA.showError(extractErrorMessage(res.body, "Could not change the term.")); return; }
          const b = res.body;
          VA.toast(pick === "All batches"
            ? "Each student now sees their own batch term (" + b.student_terms_filled + " filled in" +
              (b.students_without_batch_term ? "; " + b.students_without_batch_term + " students have no batch term yet: set it on Academic terms, then press Term\u2026 again" : "") + ")."
            : "Term changed to " + pick + ".");
          loadStructures();
        });
      });

      structuresTbody.querySelectorAll(".late-rate-btn").forEach(function (btn) {
        btn.addEventListener("click", async function () {
          const rate = await VA.ask({ title: "Daily late fee for \u201c" + btn.getAttribute("data-name") + "\u201d",
            intro: "Rs. charged for every day an instalment is unpaid after its due date (0 = no late fee). It counts for all late days, including days already late. " +
              "Doubling, grace days and the limits are set for all fees in Settings \u2192 Rules \u2192 Fees. Late fees already posted as fines stay as they are.",
            label: "Rs. per day", input: "number", value: btn.getAttribute("data-rate"), ok: "Next" });
          if (rate == null) return;
          const reason = await VA.ask({ title: "Reason for the change", label: "Reason (kept on record)", ok: "Save" });
          if (reason == null) return;
          const res = await VA.fetchJson("/api/v1/fees/structures/" + btn.getAttribute("data-id") + "/late-fee", {
            method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ late_fee_per_day: Number(rate), reason: reason }) });
          if (!res.ok) { VA.showError(extractErrorMessage(res.body, "Could not change the late fee.")); return; }
          VA.toast(res.body.late_fee_per_day ? "Late fee is now " + money(res.body.late_fee_per_day) + " a day." : "No late fee on this fee now.");
          loadStructures();
        });
      });

      structuresTbody.querySelectorAll(".due-all-btn").forEach(function (btn) {
        btn.addEventListener("click", async function () {
          const count = parseInt(btn.getAttribute("data-count"), 10) || 1;
          const url = function (inst) { return "/api/v1/fees/structures/" + btn.getAttribute("data-id") + "/installments/" + inst + "/due-date"; };
          if (!programsCache || !programsCache.length) await loadPrograms();
          const r = await dueDateDialog({
            title: "Change a due date on \u201c" + btn.getAttribute("data-name") + "\u201d",
            intro: "Moves the chosen instalment's due date for every student on this fee, or only for one program, semester or section. Instalments already paid in full stay as they are. Amounts never change; each open challan gets the new date and each student is told.",
            installments: count, narrow: true,
            preview: async function (p) {
              const x = await VA.fetchJson(url(p.installment), { method: "POST", headers: { "Content-Type": "application/json" }, quiet: true,
                body: JSON.stringify({ due_date: p.date, reason: "preview", preview: true, program_id: p.program_id, semester: p.semester, section: p.section }) });
              return x.ok ? x.body : null;
            },
          });
          if (!r) return;
          const res = await VA.withLateFine(function (extra) {
            return VA.fetchJson(url(r.installment), {
              method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify(Object.assign({ due_date: r.date, reason: r.reason, program_id: r.program_id, semester: r.semester, section: r.section }, extra)),
            });
          });
          if (!res) return;
          if (!res.ok) { VA.showError(extractErrorMessage(res.body, "Could not change the due date.")); return; }
          const b = res.body;
          VA.toast("Instalment " + r.installment + " now due " + r.date + " for " + b.changed + " student" + (b.changed === 1 ? "" : "s") +
            (b.already_paid ? "; " + b.already_paid + " already paid" : "") + (b.already_on_that_date ? "; " + b.already_on_that_date + " already on that date" : "") +
            (b.late_fines_kept ? ". Late fines kept: " + money(b.late_fines_kept) + " (" + b.with_late_fine_kept + " student" + (b.with_late_fine_kept === 1 ? "" : "s") + ", on Fines)" : "") +
            (b.late_fines_removed ? ". Late fines removed: " + money(b.late_fines_removed) : "") +
            (b.with_late_fee_already_posted ? ". " + b.with_late_fee_already_posted + " had a late fee already posted as a fine \u2014 waive those under Fines if they should not be charged." : "."));
        });
      });

      structuresTbody.querySelectorAll(".undo-activation-btn").forEach(function (btn) {
        btn.addEventListener("click", async function () {
          const why = await VA.ask({ title: "Undo this activation?", danger: true, ok: "Undo activation",
            intro: "Every charge this fee made is removed and it goes back to a draft you can correct. This only works while nobody has paid anything on it." });
          if (!why) return;
          const r = await VA.fetchJson("/api/v1/fees/structures/" + btn.getAttribute("data-id") + "/undo-activation", {
            method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason: why }) });
          if (!r.ok) { VA.showError(extractErrorMessage(r.body, "Could not undo it.")); return; }
          structureSuccess.textContent = "Activation undone: " + r.body.removed_charges + " charge(s) removed. The fee is a draft again.";
          structureSuccess.hidden = false;
          loadStructures(); loadAssignments(); loadDashboard();
        });
      });

      structuresTbody.querySelectorAll(".activate-structure-btn").forEach(function (btn) {
        btn.addEventListener("click", async function () {
          if (btn.textContent === "Activate" && !(await VA.confirm("Activate this fee? Every matching student (or employee) is charged now and gets bank challans. If something is wrong you can undo it until someone pays.", "Activate"))) return;
          btn.disabled = true;
          const result = await VA.fetchJson("/api/v1/fees/structures/" + btn.getAttribute("data-id") + "/activate", {
            method: "POST",
          });
          btn.disabled = false;
          if (!result.ok) {
            VA.showError(extractErrorMessage(result.body, "Could not activate structure."));
            return;
          }
          structureSuccess.textContent = "Charged " + result.body.newly_assigned + " newly-matching payer(s).";
          structureSuccess.hidden = false;
          loadStructures();
          loadAssignments();
          loadDashboard();
        });
      });
    }
  }

  if (createStructureForm) {
    createStructureForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      createStructureSubmit.disabled = true;
      structureError.hidden = true;
      structureSuccess.hidden = true;

      const courseId = fsCourseSelect && fsCourseSelect.value ? fsCourseSelect.value : null;
      // Mutually exclusive with program/semester scope, per backend
      // validation — omit them entirely rather than send empty arrays
      // vs. checked-then-unchecked ambiguity when a course is chosen.
      const programIds = courseId
        ? []
        : Array.from(document.querySelectorAll(".fs-program-checkbox:checked")).map(function (cb) {
            return cb.value;
          });
      const semesterNumbers = courseId
        ? []
        : Array.from(document.querySelectorAll(".fs-semester-checkbox:checked")).map(function (cb) {
            return parseInt(cb.value, 10);
          });

      const payload = {
        fee_type_id: fsTypeSelect.value,
        name: document.getElementById("fs-name").value.trim(),
        term_label: document.getElementById("fs-term").value.trim(),
        total_amount: parseFloat(document.getElementById("fs-amount").value),
        installment_count: parseInt(document.getElementById("fs-installments").value, 10),
        installment_interval_months: parseInt(document.getElementById("fs-interval").value, 10),
        effective_from: document.getElementById("fs-effective").value,
        late_fee_per_day: document.getElementById("fs-late-fee").value
          ? parseFloat(document.getElementById("fs-late-fee").value)
          : null,
        applies_to_students: document.getElementById("fs-applies-students").checked,
        applies_to_employees: document.getElementById("fs-applies-employees").checked,
        program_ids: programIds,
        semester_numbers: semesterNumbers,
        course_id: courseId,
      };

      const result = await VA.fetchJson("/api/v1/fees/structures", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      createStructureSubmit.disabled = false;

      if (!result.ok) {
        structureError.textContent = extractErrorMessage(result.body, "Could not create fee structure.");
        structureError.hidden = false;
        return;
      }

      structureSuccess.textContent = 'Created "' + result.body.name + '" as a draft. Activate it to start charging.';
      structureSuccess.hidden = false;
      createStructureForm.reset();
      document.getElementById("fs-applies-students").checked = true;
      updateCourseScopeToggle();
      loadStructures();
    });
  }

  // Fee assignments: one page at a time, searched and filtered on the server (it used to load every assignment at once).
  const asState = { page: 1, size: 25, total: 0, timer: null };
  function asFilters() {
    const p = new URLSearchParams({ page: String(asState.page), page_size: String(asState.size) });
    [["q", "as-q"], ["term_label", "as-term"], ["program_id", "as-program"], ["payer_type", "as-payer"], ["owing", "as-owing"], ["status", "as-status"]].forEach(function (pair) {
      const el = document.getElementById(pair[1]);
      if (el && el.value.trim()) p.set(pair[0], el.value.trim());
    });
    return p;
  }
  let canViewPrograms = false;
  async function loadAssignmentFilters() {
    // The program filter needs program.view (the accounts office does not have it): do not ask for what will be refused.
    const [s, pr] = await Promise.all([VA.fetchJson("/api/v1/fees/structures", { quiet: true }),
      canViewPrograms ? VA.fetchJson("/api/v1/programs", { quiet: true }) : Promise.resolve({ ok: false })]);
    const termSel = document.getElementById("as-term"), progSel = document.getElementById("as-program");
    if (termSel && s.ok) {
      const terms = Array.from(new Set(s.body.map(function (x) { return x.term_label; })
        .concat(window.VistTerms ? window.VistTerms.open().map(function (t) { return t.label; }) : [])
        .filter(function (x) { return x && x !== "All batches"; })));
      termSel.innerHTML = '<option value="">All terms</option>' + terms.map(function (t) { return '<option value="' + VA.escapeHtml(t) + '">' + VA.escapeHtml(t) + "</option>"; }).join("");
    }
    if (progSel && !pr.ok) progSel.hidden = true;           // nothing to filter by without the program list
    if (progSel && pr.ok) {
      progSel.innerHTML = '<option value="">All programs</option>' + pr.body.map(function (p) { return '<option value="' + p.id + '">' + VA.escapeHtml(p.code + " \u2014 " + p.name) + "</option>"; }).join("");
    }
  }
  ["as-term", "as-program", "as-payer", "as-owing", "as-status"].forEach(function (id) {
    const el = document.getElementById(id);
    if (el) el.addEventListener("change", function () { asState.page = 1; loadAssignments(); });
  });
  if (document.getElementById("as-q")) document.getElementById("as-q").addEventListener("input", function () {
    clearTimeout(asState.timer);
    asState.timer = setTimeout(function () { asState.page = 1; loadAssignments(); }, 300);
  });
  if (document.getElementById("as-prev")) {
    document.getElementById("as-prev").addEventListener("click", function () { if (asState.page > 1) { asState.page -= 1; loadAssignments(); } });
    document.getElementById("as-next").addEventListener("click", function () { if (asState.page * asState.size < asState.total) { asState.page += 1; loadAssignments(); } });
  }

  async function loadAssignments() {
    const result = await VA.fetchJson("/api/v1/fees/assignments?" + asFilters().toString());
    if (!result.ok) {
      VA.showError(extractErrorMessage(result.body, "Could not load fee assignments."));
      return;
    }
    VA.clearError();
    const assignments = result.body || [];
    asState.total = parseInt((result.headers && result.headers.get("X-Total-Count")) || String(assignments.length), 10);
    const info = document.getElementById("as-info");
    if (info) {
      const from = asState.total ? (asState.page - 1) * asState.size + 1 : 0;
      info.textContent = from + "\u2013" + Math.min(asState.page * asState.size, asState.total) + " of " + asState.total;
      document.getElementById("as-prev").disabled = asState.page <= 1;
      document.getElementById("as-next").disabled = asState.page * asState.size >= asState.total;
    }

    assignmentsTbody.innerHTML = "";
    document.getElementById("assignments-table").hidden = assignments.length === 0;
    if (assignments.length === 0) {
      assignmentsEmpty.hidden = false;
      return;
    }
    assignmentsEmpty.hidden = true;

    assignments.forEach(function (a) {
      const tr = document.createElement("tr");
      tr.innerHTML =
        "<td><strong>" + VA.escapeHtml(a.payer_name) + '</strong><small class="fn-sub">' + VA.escapeHtml([a.payer_guardian, a.payer_identifier, a.payer_type === "STUDENT" ? "Student" : "Staff"].filter(Boolean).join(" \u00b7 ")) + "</small></td>" +
        "<td>" + VA.escapeHtml(a.fee_structure_name) + (a.term_label ? '<small class="fn-sub">' + VA.escapeHtml(a.term_label) + "</small>" : "") + "</td>" +
        '<td class="num">' + money(a.total_payable) + "</td>" +
        '<td class="num">' + money(a.total_paid) + "</td>" +
        '<td class="num">' + money(a.total_remaining) + "</td>" +
        '<td class="num">' + money(a.total_due_now) + "</td>" +
        "<td>" + standingPillHtml(a.is_in_good_standing) + "</td>" +
        '<td class="crs-actions"><button type="button" class="sd-view manage-assignment-btn" data-id="' + a.id + '">Manage</button></td>';
      assignmentsTbody.appendChild(tr);
    });

    assignmentsTbody.querySelectorAll(".manage-assignment-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        openAssignmentModal(btn.getAttribute("data-id"));
      });
    });
  }

  async function loadLedger(assignmentId) {
    const result = await VA.fetchJson("/api/v1/fees/assignments/" + assignmentId + "/statement");
    const instTbody = document.getElementById("installments-tbody");
    ledgerTbody.innerHTML = "";
    instTbody.innerHTML = "";
    if (!result.ok || !result.body) return;
    const PILL = { PAID: ["active", "Paid"], PARTIAL: ["pending", "Partly paid"], OVERDUE: ["dropped", "Overdue"], UPCOMING: ["", "Not yet due"] };

    result.body.installments.forEach(function (r) {
      const pill = PILL[r.status] || ["", r.status];
      const tr = document.createElement("tr");
      tr.innerHTML =
        "<td>" + VA.escapeHtml(r.label) + "</td>" +
        "<td>" + VA.escapeHtml(r.due_date || "\u2014") + "</td>" +
        '<td class="num">' + money(r.charged) + "</td>" +
        '<td class="num">' + (r.concession ? money(r.concession) : "\u2014") + "</td>" +
        '<td class="num">' + money(r.paid) + "</td>" +
        '<td class="num"><strong>' + money(r.remaining) + "</strong></td>" +
        '<td><span class="status-pill ' + pill[0] + '">' + pill[1] + "</span>" +
          (r.late_fee > 0.005 ? '<br><small>late fee ' + money(r.late_fee) + (r.late_fee_posted ? " (" + money(r.late_fee_posted) + " posted)" : "") +
            (r.late_fee_rate_now ? " \u00b7 now " + money(r.late_fee_rate_now) + "/day" + (r.late_fee_rate_rises_on ? ", doubles on " + VA.escapeHtml(r.late_fee_rate_rises_on) : "") : "") + "</small>" : "") + "</td>" +
        '<td class="row-actions"></td>';
      if (r.remaining > 0.005) {
        const dueBtn = document.createElement("button");
        dueBtn.className = "role-btn small-btn";
        dueBtn.type = "button";
        dueBtn.textContent = "Change due date";
        dueBtn.addEventListener("click", async function () {
          const d = await dueDateDialog({ title: "Change the due date of " + r.label, intro: "Now due " + (r.due_date || "\u2014") + ". " + money(r.remaining) +
            " still to pay. The amount does not change; the open challan gets the new date and the student is told.", value: r.due_date });
          if (!d) return;
          const res = await VA.withLateFine(function (extra) {
            return VA.fetchJson("/api/v1/fees/assignments/" + assignmentId + "/installments/" + r.ledger_entry_id + "/due-date", {
              method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(Object.assign({ due_date: d.date, reason: d.reason }, extra)),
            });
          });
          if (!res) return;
          if (!res.ok) { VA.toast(extractErrorMessage(res.body, "Could not change the due date."), "error"); return; }
          VA.toast("Now due " + d.date + "." + (res.body.late_fine_kept ? " The late fine of " + money(res.body.late_fine_kept) + " so far is kept (on Fines)." : "") +
            (res.body.late_fine_removed ? " The late fine of " + money(res.body.late_fine_removed) + " was removed." : "") + (res.body.late_fee_already_posted ? " A late fee of " + money(res.body.late_fee_already_posted) +
            " was already posted as a fine; waive it under Fines if it should not be charged." : ""));
          loadLedger(assignmentId);
        });
        tr.querySelector(".row-actions").appendChild(dueBtn);
      }
      if (r.late_fee > r.late_fee_posted + 0.005) {
        const postFeeBtn = document.createElement("button");
        postFeeBtn.className = "role-btn small-btn";
        postFeeBtn.type = "button";
        postFeeBtn.textContent = "Post Late Fee";
        postFeeBtn.addEventListener("click", async function () {
          const lateFeeError = document.getElementById("late-fee-error");
          const lateFeeSuccess = document.getElementById("late-fee-success");
          lateFeeError.hidden = true;
          lateFeeSuccess.hidden = true;
          postFeeBtn.disabled = true;
          const res = await VA.fetchJson(
            "/api/v1/fees/assignments/" + assignmentId + "/installments/" + r.ledger_entry_id + "/post-late-fee",
            { method: "POST" }
          );
          postFeeBtn.disabled = false;
          if (!res.ok) {
            lateFeeError.textContent = extractErrorMessage(res.body, "Could not post late fee.");
            lateFeeError.hidden = false;
            return;
          }
          lateFeeSuccess.textContent = res.body.posted
            ? "Posted a " + money(res.body.amount) + " late fee \u2014 it is now a fine the payer must pay."
            : (res.body.message || "Nothing new to post for this installment.");
          lateFeeSuccess.hidden = false;
          loadLedger(assignmentId);
        });
        tr.querySelector(".row-actions").appendChild(postFeeBtn);
      }
      instTbody.appendChild(tr);
    });

    result.body.lines.forEach(function (l) {
      const adds = l.type === "DEBIT" || l.type === "REFUND" || l.type === "CREDIT_OUT";
      const when = l.paid_on || (l.created_at || "").slice(0, 10);
      const details = [];
      if (l.type === "DEBIT" && l.due_date) details.push("due " + l.due_date);
      if (l.applied_to && l.applied_to.length) {
        details.push("settled " + l.applied_to.map(function (a) { return a.installment + " (" + money(a.amount) + ")"; }).join(", "));
      } else if (l.type === "CREDIT" && l.what === "Payment") {
        details.push("extra: kept as credit");
      }
      if (l.payment_method) details.push(l.payment_method.replace(/_/g, " ").toLowerCase() + (l.payment_reference ? " #" + l.payment_reference : ""));
      if (l.description && l.type !== "DEBIT") details.push(l.description);
      const tr = document.createElement("tr");
      tr.innerHTML =
        "<td>" + VA.escapeHtml(when) + "</td>" +
        "<td><strong>" + VA.escapeHtml(l.what) + "</strong></td>" +
        '<td class="num">' + (adds ? money(l.amount) : "") + "</td>" +
        '<td class="num ok">' + (!adds ? money(l.amount) : "") + "</td>" +
        '<td class="num">' + money(l.balance) + "</td>" +
        "<td>" + VA.escapeHtml(details.join(" \u00b7 ")) +
          (l.receipt_number ? ' \u00b7 <a href="/api/v1/fees/receipts/' + encodeURIComponent(l.id) + '/pdf" target="_blank" rel="noopener">Receipt ' + VA.escapeHtml(l.receipt_number) + "</a>" : "") +
          (l.reversed ? ' <span class="status-pill dropped">Reversed</span>' : "") +
          (l.moved ? ' <span class="status-pill">Moved to another fee</span>' : "") + "</td>";
      if (l.type === "CREDIT" && !l.reversed && !l.moved) {
        const rev = document.createElement("button");
        rev.type = "button";
        rev.className = "role-btn small-btn secondary-btn";
        rev.textContent = "Reverse\u2026";
        rev.addEventListener("click", async function () {
          const reason = await VA.ask({ title: "Reverse this payment?", danger: true, ok: "Reverse payment",
            intro: money(l.amount) + (l.receipt_number ? ", receipt " + l.receipt_number : "") + ". Use this only for a payment recorded by mistake or a bounced cheque. The receipt will print as VOID and the amount will be owed again." });
          if (!reason) return;
          const res = await VA.fetchJson("/api/v1/fees/assignments/payments/" + l.id + "/reverse", {
            method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason: reason }) });
          if (!res.ok) { VA.toast(extractErrorMessage(res.body, "Could not reverse the payment."), "error"); return; }
          VA.toast("Payment reversed. The receipt now prints as VOID.");
          loadLedger(assignmentId); loadAssignments(); loadDashboard();
        });
        tr.lastElementChild.appendChild(document.createTextNode(" "));
        tr.lastElementChild.appendChild(rev);
        if (activePayer && activePayer.type === "STUDENT" && l.receipt_number) {
          const mv = document.createElement("button");
          mv.type = "button";
          mv.className = "role-btn small-btn secondary-btn";
          mv.textContent = "Move to another fee\u2026";
          mv.addEventListener("click", async function () {
            const acc = await VA.fetchJson("/api/v1/fees/accounts/students/" + activePayer.id);
            if (!acc.ok) { VA.toast(extractErrorMessage(acc.body, "Could not load this student's fees."), "error"); return; }
            const options = acc.body.assignments.filter(function (x) { return x.id !== assignmentId && x.status === "ACTIVE"; }).map(function (x) {
              return { value: x.id, label: x.fee_name + (x.term_label ? " (" + x.term_label + ")" : "") + " \u2014 still due " + money(x.remaining) };
            });
            if (!options.length) { VA.toast("This student has no other active fee to move the payment to.", "error"); return; }
            const to = await VA.ask({ title: "Move this payment", input: "select", options: options, value: options[0].value, label: "The fee it should have paid", ok: "Next",
              intro: money(l.amount) + ", receipt " + l.receipt_number + ". The receipt keeps its number and will name the right fee. An administrator approves the move." });
            if (!to) return;
            const reason = await VA.ask({ title: "Why is it on the wrong fee?", label: "Reason", min: 5, ok: "Send for approval",
              intro: "For example: tuition paid, entered on hostel by mistake." });
            if (!reason) return;
            const res = await VA.fetchJson("/api/v1/fees/assignments/payments/" + l.id + "/move", {
              method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ to_assignment_id: to, reason: reason }) });
            if (!res.ok) { VA.toast(extractErrorMessage(res.body, "Could not move the payment."), "error"); return; }
            VA.toast(res.body.message || "Sent for approval.");
            loadLedger(assignmentId); loadAssignments(); loadDashboard();
          });
          tr.lastElementChild.appendChild(document.createTextNode(" "));
          tr.lastElementChild.appendChild(mv);
        }
      }
      ledgerTbody.appendChild(tr);
    });
  }

  let activePayer = null;     // whose fee is open (for moving a payment to another of their fees)

  async function openAssignmentModal(assignmentId) {
    activeAssignmentId = assignmentId;
    assignmentModalError.hidden = true;
    assignmentModalSuccess.hidden = true;
    paymentAmount.value = "";
    paymentDescription.value = "";
    paymentReference.value = "";
    paymentPaidOn.value = "";
    assignmentModal.showModal();

    const result = await VA.fetchJson("/api/v1/fees/assignments/" + assignmentId);
    if (!result.ok) {
      assignmentModalError.textContent = extractErrorMessage(result.body, "Could not load assignment.");
      assignmentModalError.hidden = false;
      return;
    }

    const a = result.body;
    activePayer = { type: a.payer_type, id: a.payer_id };
    assignmentModalTitle.textContent = a.payer_name + (a.payer_guardian ? " " + a.payer_guardian : "") + " \u2014 " + a.fee_structure_name;
    assignmentDetailList.innerHTML =
      "<dt>Charged</dt><dd>" + money(a.total_charged) + "</dd>" +
      (a.total_concession ? "<dt>Discounts</dt><dd>" + money(a.total_concession) + "</dd>" : "") +
      "<dt>Paid</dt><dd>" + money(a.total_paid) + "</dd>" +
      "<dt>Still owed</dt><dd>" + money(a.total_remaining) + "</dd>" +
      "<dt>Overdue Principal</dt><dd>" + money(a.overdue_principal) + "</dd>" +
      "<dt>Late fee (not yet in Fines)</dt><dd>" + money(a.accrued_fine) + (a.accrued_fine > 0.005 ? ' <small class="list-sub">added to Fines when that instalment is paid</small>' : "") + "</dd>" +
      "<dt>Total Due Now</dt><dd><strong>" + money(a.total_due_now) + "</strong></dd>" +
      "<dt>Standing</dt><dd>" + standingPillHtml(a.is_in_good_standing) + "</dd>";
    assignmentStatusSelect.value = a.status;

    await loadLedger(assignmentId);
  }

  recordPaymentBtn.addEventListener("click", async function () {
    if (!activeAssignmentId) return;
    const amount = parseFloat(paymentAmount.value);
    if (!amount || amount <= 0) {
      assignmentModalError.textContent = "Enter a positive amount.";
      assignmentModalError.hidden = false;
      return;
    }
    if (paymentMethod.value !== "CASH" && !paymentReference.value.trim()) {
      assignmentModalError.textContent = "Enter the deposit slip, transaction or cheque number (needed to match the bank statement).";
      assignmentModalError.hidden = false;
      return;
    }
    recordPaymentBtn.disabled = true;
    assignmentModalError.hidden = true;
    assignmentModalSuccess.hidden = true;

    const result = await VA.withLateFine(function (extra) {
      return VA.fetchJson("/api/v1/fees/assignments/" + activeAssignmentId + "/payments", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.assign({
          amount: amount, description: paymentDescription.value.trim() || null, method: paymentMethod.value,
          reference: paymentReference.value.trim() || null, paid_on: paymentPaidOn.value || null,
        }, extra)),
      });
    }, { reasonField: "late_fine_reason" });
    if (!result) { recordPaymentBtn.disabled = false; return; }

    recordPaymentBtn.disabled = false;

    if (!result.ok) {
      assignmentModalError.textContent = extractErrorMessage(result.body, "Could not record payment.");
      assignmentModalError.hidden = false;
      return;
    }

    assignmentModalSuccess.textContent = "Payment recorded. The receipt is in the ledger below." +
      (result.body && result.body.late_fee_posted ? " This paid a late instalment, so its late fee of " + money(result.body.late_fee_posted) +
        " has been added to Fines; collect it there (Fines \u2192 Record payment)." : "");
    assignmentModalSuccess.hidden = false;
    paymentAmount.value = "";
    paymentDescription.value = "";
    paymentReference.value = "";
    paymentPaidOn.value = "";
    await openAssignmentModal(activeAssignmentId);
    loadAssignments();
    loadDashboard();
  });

  saveAssignmentStatusBtn.addEventListener("click", async function () {
    if (!activeAssignmentId) return;
    assignmentModalError.hidden = true;
    const status = assignmentStatusSelect.value;
    let reason = null;
    if (status !== "ACTIVE") {
      reason = await VA.ask({ title: status === "WAIVED" ? "Waive this fee?" : "Cancel this fee?", danger: true, ok: status === "WAIVED" ? "Waive it" : "Cancel it",
        intro: "Nothing more will be collected on it and its bank challans stop working. Money already paid stays recorded." });
      if (!reason) return;
    }
    saveAssignmentStatusBtn.disabled = true;

    const result = await VA.fetchJson("/api/v1/fees/assignments/" + activeAssignmentId + "/status", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status: status, reason: reason }),
    });

    saveAssignmentStatusBtn.disabled = false;

    if (!result.ok) {
      assignmentModalError.textContent = extractErrorMessage(result.body, "Could not update status.");
      assignmentModalError.hidden = false;
      return;
    }

    assignmentModalSuccess.textContent = result.body && result.body.pending_approval ? result.body.message : "Status updated.";
    assignmentModalSuccess.hidden = false;
    loadAssignments();
  });

  closeAssignmentModalBtn.addEventListener("click", function () {
    assignmentModal.close();
    document.dispatchEvent(new CustomEvent("fees:changed"));
  });
  // The Student accounts tab opens the same payment / status window for one of the student's fees.
  document.addEventListener("fees:open-assignment", function (event) { openAssignmentModal(event.detail.id); });

  document.addEventListener("vistadmin:ready", function (event) {
    // Fee types and fee structures follow the right, not the role: an accounts officer given "Fee structures and
    // challans" on Access control sees and uses them like an administrator.
    const perms = (event.detail && event.detail.me && event.detail.me.permissions) || [];
    const canSetUp = perms.indexOf("fee.manage") !== -1;
    canViewPrograms = perms.indexOf("program.view") !== -1;

    if (!canSetUp) {
      // Hide the tab BUTTONS themselves, not just the inner sections —
      // now that these live inside tab panels, hiding only the section
      // would leave an accounts officer able to click a "Fee Types" tab
      // that shows nothing. Land them on Assignments instead, which is
      // the tab they actually have access to.
      document.querySelectorAll('.portal-tab[data-tab="types"], .portal-tab[data-tab="structures"]').forEach(function (btn) {
        btn.hidden = true;
      });
      if (feeTypesSection) feeTypesSection.hidden = true;
      if (structuresSection) structuresSection.hidden = true;
      activateTab("accounts");
    } else {
      loadFeeTypes();
      loadPrograms();
      loadFeeCourses();
      renderSemesterCheckboxes();
      loadStructures();
    }

    loadDashboard();
    loadAssignmentFilters();
    loadAssignments();
  });
})();